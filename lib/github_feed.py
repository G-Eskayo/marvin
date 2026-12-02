#!/usr/bin/env python3
"""github_feed.py: Python port of electron/main/github_feed.js.

The feed is a stamped JSON file at ~/.claude/logs/github-feed.json with shape:
  { version: 1, host, alive_at, repos: { "owner/name": { prs: { at, value: [...] },
    board: { at, value: {...} }, merged_prs: { at, value: [...] } } } }

Times are ms since the epoch on the Mini's clock. The box reads and caches it.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

FEED_NAME = "github-feed.json"
FEED_PATH = Path.home() / ".claude" / "logs" / FEED_NAME
STALE_MS = 10 * 60_000  # 10 minutes

UTC = timezone.utc


class FeedError(Exception):
    """Errors from the feed, never auth-related."""
    pass


def _is_obj(v) -> bool:
    return v and isinstance(v, dict) and not isinstance(v, bool)


def read_feed(path: Path | None = None, read_fn=None, mtime_fn=None):
    """The feed or why there is none. `copied_at` is the copy's mtime on this machine's clock. Never throws."""
    path = Path(path or FEED_PATH)
    if read_fn is None:
        read_fn = lambda p: p.read_text()
    if mtime_fn is None:
        mtime_fn = lambda p: (p.stat().st_mtime * 1000)  # convert to ms

    text = None
    try:
        text = read_fn(path)
    except (OSError, ValueError):
        return {"feed": None, "copied_at": None, "problem": "missing"}

    feed = None
    try:
        feed = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return {"feed": None, "copied_at": None, "problem": "unreadable"}

    if not _is_obj(feed) or not _is_obj(feed.get("repos")):
        return {"feed": None, "copied_at": None, "problem": "unreadable"}

    copied_at = None
    try:
        copied_at = mtime_fn(path)
    except (OSError, ValueError):
        copied_at = None

    return {"feed": feed, "copied_at": copied_at, "problem": None}


def feed_age(got: dict, now: int | None = None) -> int | None:
    """Age in ms of the box's view of GitHub: older of when box copied the feed and Mini looked at GitHub."""
    if now is None:
        now = int(datetime.now(UTC).timestamp() * 1000)

    feed = got.get("feed")
    copied_at = got.get("copied_at")

    ages = []
    if copied_at is not None and isinstance(copied_at, (int, float)) and copied_at > 0:
        ages.append(max(0, now - int(copied_at)))

    alive_at = feed.get("alive_at") if feed else None
    if alive_at is not None and isinstance(alive_at, (int, float)) and alive_at > 0:
        ages.append(max(0, now - int(alive_at)))

    return max(ages) if ages else None


def _ago_text(ms: int | None) -> str:
    if ms is None:
        return "never"
    m = round(ms / 60_000)
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m} min ago"
    if m < 48 * 60:
        return f"{round(m / 60)} h ago"
    return f"{round(m / 1440)} days ago"


def feed_status(got: dict, now: int | None = None) -> dict:
    """One line for the screen: { from: 'mini', state: 'fresh' | 'stale' | 'missing', age_ms, text }."""
    if now is None:
        now = int(datetime.now(UTC).timestamp() * 1000)

    if not got.get("feed"):
        return {
            "from": "mini",
            "state": "missing",
            "age_ms": None,
            "text": "The Mini isn't answering: no GitHub data from it yet on this machine."
        }

    age_ms = feed_age(got, now)
    if age_ms is None or age_ms > STALE_MS:
        return {
            "from": "mini",
            "state": "stale",
            "age_ms": age_ms,
            "text": f"The Mini isn't answering: GitHub data last read from it {_ago_text(age_ms)}."
        }

    return {
        "from": "mini",
        "state": "fresh",
        "age_ms": age_ms,
        "text": f"Read from the Mini, {_ago_text(age_ms)}."
    }


LIGHT_FIELDS = ["number", "title", "url"]


class FeedSource:
    """The box's answers from the cached feed, with mtime-based caching."""

    def __init__(self, path: Path | None = None, read_fn=None, mtime_fn=None, now_fn=None):
        self.path = Path(path or FEED_PATH)
        self.read_fn = read_fn or (lambda p: p.read_text())
        self.mtime_fn = mtime_fn or (lambda p: p.stat().st_mtime * 1000)
        self.now_fn = now_fn or (lambda: int(datetime.now(UTC).timestamp() * 1000))
        self.cache = None
        self.cache_key = None

    def _stat(self) -> int | str:
        try:
            return self.mtime_fn(self.path)
        except (OSError, ValueError):
            return "none"

    def _current(self) -> dict:
        key = self._stat()
        if self.cache and key == self.cache_key and key != "none":
            return self.cache
        self.cache = read_feed(self.path, self.read_fn, self.mtime_fn)
        self.cache_key = key
        return self.cache

    def _entry(self, repo: str, kind: str) -> dict:
        got = self._current()
        if not got.get("feed"):
            raise FeedError(feed_status(got, self.now_fn())["text"])
        e = (got.get("feed", {}).get("repos", {}).get(repo) or {}).get(kind)
        if not _is_obj(e) or e.get("value") is None:
            raise FeedError(f"{repo} isn't in the Mini's GitHub feed yet.")
        return e

    def open_prs(self, repo: str, light: bool = False) -> list:
        """Full PR list from the feed, or just number/title/url if light=True."""
        e = self._entry(repo, "prs")
        if not isinstance(e.get("value"), list):
            raise FeedError(f"{repo}'s PR list in the Mini's feed is unreadable.")
        prs = e["value"]
        if not light:
            return prs
        return [{f: p.get(f) for f in LIGHT_FIELDS} for p in prs]

    def board(self, repo: str) -> dict:
        """The board data: issues, prs, holdComments."""
        v = self._entry(repo, "board").get("value")
        if not _is_obj(v) or not isinstance(v.get("issues"), list) or not isinstance(v.get("prs"), list):
            raise FeedError(f"{repo}'s board in the Mini's feed is unreadable.")
        return {
            "issues": v["issues"],
            "prs": v["prs"],
            "holdComments": v.get("holdComments") if _is_obj(v.get("holdComments")) else {}
        }

    def merged_prs(self, repo: str) -> list:
        """Merged PR list from the feed."""
        e = self._entry(repo, "merged_prs")
        if not isinstance(e.get("value"), list):
            raise FeedError(f"{repo}'s merged PR list in the Mini's feed is unreadable.")
        return e["value"]

    def open_issues(self, repo: str) -> list:
        """Open issues list from the feed (from board data)."""
        board = self.board(repo)
        return board.get("issues", [])

    def read_at(self, repo: str, kind: str = "prs") -> int | None:
        """When the Mini read this repo's list from GitHub (its clock), or None."""
        at = (self._current().get("feed", {}).get("repos", {}).get(repo) or {}).get(kind, {}).get("at")
        return at if isinstance(at, (int, float)) else None

    def status(self) -> dict:
        """The feed status line for the screen."""
        return feed_status(self._current(), self.now_fn())


def create_feed_source(path: Path | None = None, read_fn=None, mtime_fn=None, now_fn=None) -> FeedSource:
    """Create a feed source with optional overrides for testing."""
    return FeedSource(path, read_fn, mtime_fn, now_fn)
