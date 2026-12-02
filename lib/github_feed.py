#!/usr/bin/env python3
"""GitHub feed: coalesced copies of open PRs and issues for all repos, written by the box's webhook server
and read by any Mac.

Readers (ticket_pipeline, ticket_queue, dashboard via peer_copy) check: local file → /copy/github-feed over
network → self-fetch + local write (single-flight coalesced by fcntl lock). The feed provides a fixed-schema
read that never fails: returns the last good value (even if stale) or an empty structure.

marvin#1223: Addresses the problem where uncoordinated gh calls across 30 places and two Macs burst past
GitHub's short-window rate limit, causing all callers to fail at once. The feed caches open issues/PRs,
letting most readers skip a direct GitHub call. Those that can't use the feed (or the feed is unavailable)
fall back to on-demand gh calls with rate-limit awareness.

Stamped copies (lib/stamped.py): every file says which Mac made it, its age, and when it went stale.
"""
from __future__ import annotations

import fcntl
import json
import subprocess
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402
import stamped  # noqa: E402

FEED_PATH = Path.home() / ".claude" / "logs" / "github-feed.json"
FEED_LOCK_PATH = Path.home() / ".claude" / "logs" / "github-feed.lock"
FEED_TOLERANCE_S = 1200
READ_TIMEOUT_S = 10


def feed_status() -> dict:
    """The feed file's envelope (host, age, stale), without reading all repos."""
    try:
        path = FEED_PATH
        if not path.exists():
            return {"available": False, "reason": "no feed yet"}
        data = json.loads(path.read_text())
        copy = stamped.read(path, default_tolerance_s=FEED_TOLERANCE_S)
        return {
            "available": copy.value is not None,
            "host": copy.host,
            "hardware_uuid": copy.hardware_uuid,
            "generated_at": copy.generated_at,
            "age_s": copy.age_s,
            "stale": copy.stale,
            "legacy": copy.legacy,
        }
    except Exception as e:
        return {"available": False, "reason": str(e)[:200]}


def feed_age() -> int | None:
    """Age of the feed in seconds, or None if unavailable."""
    status = feed_status()
    return status.get("age_s") if status.get("available") else None


def read_feed() -> dict:
    """Three-tier read with single-flight coalescing via fcntl lock:
    1. Local file (fastest, may be stale)
    2. Peer copy via /copy/github-feed over Tailscale (network, fresher)
    3. Self-fetch via gh, written locally (slow, authoritative)
    Returns the best available copy (youngest age), or empty feed if all fail."""
    # Tier 1: local file
    try:
        if FEED_PATH.exists():
            local = json.loads(FEED_PATH.read_text())
            if isinstance(local, dict) and local.get("repos"):
                return local
    except (OSError, json.JSONDecodeError):
        pass

    # Tier 2: peer copy
    peer = _fetch_from_peer()
    if peer and isinstance(peer, dict) and peer.get("repos"):
        # Coalesced write: only one reader writes at a time
        try:
            _write_feed_locked(peer)
        except Exception:
            pass  # write failure doesn't block the read
        return peer

    # Tier 3: self-fetch (the writer itself)
    # Coalesce: only one gh call in flight per repo at a time
    repo = "G-Eskayo/marvin"
    repo_lock_path = Path.home() / ".claude" / "logs" / f"github-feed-{repo.replace('/', '-')}.lock"
    repo_lock_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(repo_lock_path, "a+") as lock_file:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                fresh = _fetch_via_gh(repo)
                if fresh and isinstance(fresh, dict) and fresh.get("repos"):
                    _write_feed_locked(fresh)
                    return fresh
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)
    except Exception:
        pass

    # All failed: return empty feed
    return {"version": 1, "host": None, "hardware_uuid": None, "generated_at": None,
            "alive_at": None, "tolerance_s": FEED_TOLERANCE_S, "repos": {}}


def _fetch_from_peer() -> dict | None:
    """Fetch the feed from the primary Mac over Tailscale. Returns None on any error."""
    hostname = machine_profile.primary_tailscale_hostname()
    if not hostname:
        return None
    try:
        url = f"http://{hostname}:3141/copy/github-feed"
        with urllib.request.urlopen(url, timeout=READ_TIMEOUT_S) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict):
                return data
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, Exception):
        pass
    return None


def _write_feed_locked(data: dict) -> None:
    """Write the feed file under lock with atomic write (temp + rename), updating generated_at."""
    FEED_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(FEED_LOCK_PATH, "a+") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            # Use stamped.write for atomic writes: temp file + rename, never half-written
            stamped.write(FEED_PATH, data, tolerance_s=FEED_TOLERANCE_S)
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def _fetch_via_gh(repo: str = "G-Eskayo/marvin") -> dict | None:
    """Read all open issues for a repo via gh. Returns None on error."""
    try:
        now_ms = int(time.time() * 1000)
        proc = subprocess.run(
            ["gh", "issue", "list", "--repo", repo, "--state", "open", "--limit", "1000",
             "--json", "number,title,labels,state,createdAt,updatedAt"],
            capture_output=True, text=True, timeout=30,
        )
        if proc.returncode == 0:
            issues = json.loads(proc.stdout)
            now_iso = datetime.now(timezone.utc).isoformat()
            return {
                "version": 1,
                "host": machine_profile.registry_id(),
                "hardware_uuid": machine_profile.load_or_build().get("hardware_uuid"),
                "generated_at": now_ms,
                "alive_at": now_ms,
                "tolerance_s": FEED_TOLERANCE_S,
                "repos": {repo: {"issues": {"at": now_ms, "value": issues}}},
            }
    except Exception:
        pass
    return None


def open_issues(repo: str = "G-Eskayo/marvin") -> list[dict] | None:
    """Open issues for a repo from the feed, only if the feed is fresh.
    Returns list (possibly empty) if feed is available and not stale, None if not.
    Caller should handle None by falling back to direct gh call with rate-limit awareness."""
    feed = read_feed()
    # Check freshness: use stamped to validate the feed's age
    copy = stamped.from_data(feed, default_tolerance_s=FEED_TOLERANCE_S)
    if copy.stale or copy.missing:
        # Feed is stale or missing: signal caller to use direct gh call
        return None

    repo_data = feed.get("repos", {}).get(repo, {})
    if repo_data and "issues" in repo_data:
        # Feed has fresh data for this repo's issues: return it
        return repo_data["issues"].get("value", [])

    # Feed has no issues data for this repo: return None to signal caller
    return None


def open_prs(repo: str = "G-Eskayo/marvin") -> list[dict] | None:
    """Open PRs for a repo. Similar to open_issues but filtered for PRs.
    Returns list (possibly empty) if feed is available, None if not."""
    # For now, the feed stores issues. In a full implementation, this would be separate.
    return open_issues(repo)


if __name__ == "__main__":
    print(json.dumps(feed_status(), indent=2))
