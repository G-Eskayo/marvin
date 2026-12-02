#!/usr/bin/env python3
"""GitHub feed reader: coalesced access to open issues and PRs with multi-tier fallback.

Tier 1: local copy (~/.claude/logs/github-feed.json) if fresh per feed-tolerance decision
Tier 2: peer copy via /copy/github-feed on primary host's webhook server over Tailscale
Tier 3: direct gh call, coalesced across concurrent callers (per feed-fallback-persist decision)

Each caller sees at most one real gh call per cache-miss window, even with concurrent reads.
"""
from __future__ import annotations

import fcntl
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stamped  # noqa: E402
import machine_profile  # noqa: E402
import peer_care  # noqa: E402

FEED_PATH = Path.home() / ".claude" / "logs" / "github-feed.json"
FEED_TOLERANCE_S = 60


class FeedError(Exception):
    pass


_lock = threading.Lock()
_condition = threading.Condition(_lock)
_pending: dict[str, dict] = {}  # repo -> {"result": dict | None, "fetching": bool}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _read_local_feed(repo: str, tolerance_s: int = FEED_TOLERANCE_S, path: Path = FEED_PATH) -> dict | None:
    """Read one repo's data from the local copy, returning None if missing, stale, or malformed."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None

    copy = stamped.from_data(data, default_tolerance_s=tolerance_s, path=str(path))
    if copy.stale or copy.missing:
        return None
    return copy.value.get("repos", {}).get(repo)


def _read_peer_feed(repo: str, primary_id: str) -> dict | None:
    """Fetch from the primary host's webhook /copy/github-feed endpoint."""
    primary_host = peer_care.ts_host(primary_id)
    url = f"http://{primary_host}:{peer_care.WEBHOOK_PORT}/copy/github-feed"
    try:
        with urllib.request.urlopen(url, timeout=5) as res:
            data = json.loads(res.read())
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, json.JSONDecodeError):
        return None

    copy = stamped.from_data(data, default_tolerance_s=FEED_TOLERANCE_S, path=url)
    if copy.stale or copy.missing:
        return None
    return copy.value.get("repos", {}).get(repo)


def read_feed(repo: str) -> dict:
    """The repo's feed entry (prs + board), or raise FeedError if unavailable. Coalesces concurrent reads."""
    tolerance = FEED_TOLERANCE_S

    local = _read_local_feed(repo, tolerance)
    if local is not None:
        return local

    is_primary = machine_profile.is_primary_host()
    if not is_primary:
        primary_id = machine_profile.primary_device_id()
        if primary_id:
            peer = _read_peer_feed(repo, primary_id)
            if peer is not None:
                return peer

    with _condition:
        if repo in _pending:
            entry = _pending[repo]
            if entry["result"] is not None:
                return entry["result"]
            if entry["fetching"]:
                _condition.wait()
                return _pending[repo]["result"]
        _pending[repo] = {"result": None, "fetching": True}

    try:
        prs_proc = subprocess.run(
            ["gh", "pr", "list", "--repo", repo, "--state", "open", "--limit", "1000",
             "--json", "number,title,url,isDraft,body,files"],
            capture_output=True, text=True, timeout=30
        )
        if prs_proc.returncode != 0:
            raise FeedError(f"gh pr list failed for {repo}: {prs_proc.stderr[:200]}")
        prs = json.loads(prs_proc.stdout)

        issues_proc = subprocess.run(
            ["gh", "issue", "list", "--repo", repo, "--state", "open", "--limit", "1000",
             "--json", "number,title,state,stateReason,labels,body,url,createdAt,updatedAt,closedAt"],
            capture_output=True, text=True, timeout=30
        )
        if issues_proc.returncode != 0:
            raise FeedError(f"gh issue list failed for {repo}: {issues_proc.stderr[:200]}")
        issues = json.loads(issues_proc.stdout)

        result = {
            "prs": {"at": int(_now().timestamp() * 1000), "value": prs},
            "board": {"at": int(_now().timestamp() * 1000), "value": {"issues": issues, "prs": prs}}
        }
        with _condition:
            _pending[repo]["result"] = result
            _pending[repo]["fetching"] = False
            _condition.notify_all()
        return result
    except FeedError:
        with _condition:
            if repo in _pending:
                _pending[repo]["fetching"] = False
                _condition.notify_all()
        raise
    except Exception as e:
        with _condition:
            if repo in _pending:
                _pending[repo]["fetching"] = False
                _condition.notify_all()
        raise FeedError(f"Failed to read {repo} from GitHub: {e}") from e


def open_issues(repo: str) -> list[dict]:
    """List of open issues for the repo, coalesced across concurrent readers."""
    feed = read_feed(repo)
    board = feed.get("board", {})
    if not isinstance(board, dict):
        raise FeedError(f"Malformed board data for {repo}")
    issues = board.get("value", {}).get("issues")
    if not isinstance(issues, list):
        raise FeedError(f"No issues list in board for {repo}")
    return issues


def open_prs(repo: str) -> list[dict]:
    """List of open PRs for the repo, coalesced across concurrent readers."""
    feed = read_feed(repo)
    prs_entry = feed.get("prs", {})
    if not isinstance(prs_entry, dict):
        raise FeedError(f"Malformed PR entry for {repo}")
    prs = prs_entry.get("value")
    if not isinstance(prs, list):
        raise FeedError(f"No PR list for {repo}")
    return prs
