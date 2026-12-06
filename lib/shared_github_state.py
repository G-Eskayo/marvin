#!/usr/bin/env python3
"""Shared GitHub state: open issues and PRs (marvin#1499). One machine (the Mini, the producer) reads GitHub once
per list per ~5 minutes via the feed file (github-feed.json, maintained by the webhook server). The other machine (the
laptop, the standby) reads from the same feed if it's fresh, or falls back to a direct read of its own. Both share the
same rate-limit quota (GitHub's), so a stale-feed deferral on one machine's attempt doesn't block the other machine's
access to what it needs right then.

This module abstracts the choice away: open_issues(repo) and prs(repo) each return a list shaped like `gh issue list
--json ...` and `gh pr list --json ...` output respectively. Any failure (rate limit, network, corrupt data) raises
SharedStateError with .returncode and .stderr so a caller can distinguish a deferral from other errors.

Reuses: github-feed.json from the webhook (marvin#954), stamped.py for freshness (marvin#1223), gh_etag_cache for
the fallback direct read (marvin#1501), brief_fallback.read_remote for the SSH hop around the 2 MiB copy-route cap,
and machine_profile.registry_id for producer detection.

Lock strategy: file-based locks under .locks/ provide inter-process and inter-machine coordination. One lock
keeps the producer and standby from both fetching the peer feed; per-list locks prevent concurrent callers from
each hitting GitHub for the same list in the same ~5-min window. See concurrency tests (test_shared_github_state.py).
"""
from __future__ import annotations

import errno
import fcntl
import json
import os
import sys
import time as time_module
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_etag_cache  # noqa: E402
import stamped  # noqa: E402

FEED_PATH = Path.home() / ".claude" / "tmp" / "github-feed.json"
FEED_TOLERANCE_S = 300  # 5 minutes: stale enough to avoid hammering, fresh enough for real-time awareness
PEER_RETRY_S = 60  # wait this long before asking the producer again (after a failed read_remote)
WRITE_BACK_DIR = Path.home() / ".claude" / "tmp" / "shared-github-state"
LOG_PREFIX = "[shared-state]"

# File-based locks for inter-process and inter-machine coordination
_LOCK_DIR = WRITE_BACK_DIR / ".locks"


class SharedStateError(RuntimeError):
    """A read that failed. returncode/stderr mirror a CompletedProcess so ticket_pipeline._rate_deferred works."""

    def __init__(self, message: str, returncode: int | None = None, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr or message


def _log(msg: str) -> None:
    print(f"{LOG_PREFIX} {msg}", file=sys.stderr)


def _this_mac_is_producer() -> bool:
    """Is this the machine that owns the feed read? (the Mini, not the laptop.)"""
    try:
        import machine_profile
        import scanner_role
        return scanner_role.is_primary(machine_profile.registry_id())
    except Exception:  # noqa: BLE001
        return False


def _lock_key(repo: str, kind: str) -> tuple[str, str]:
    return (repo, kind)


@contextmanager
def _global_lock(key: str, timeout_s: int = 30):
    """Acquire a file-based lock for inter-process and inter-machine coordination."""
    _LOCK_DIR.mkdir(parents=True, exist_ok=True)
    lock_file = _LOCK_DIR / f"{key.replace('/', '_')}.lock"

    acquired = False
    fd = None
    try:
        # Open the lock file for writing, creating it if needed
        fd = os.open(str(lock_file), os.O_WRONLY | os.O_CREAT, mode=0o644)

        # Try to acquire the lock with timeout
        start_time = time_module.time()
        while True:
            try:
                # fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB) would be non-blocking,
                # but we want a timeout. Use blocking lock with polling.
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError as e:
                if e.errno != errno.EAGAIN:  # EAGAIN / Resource temporarily unavailable
                    raise
                # Lock is held by another process; check timeout
                elapsed = time_module.time() - start_time
                if elapsed > timeout_s:
                    break
                # Back off briefly before retrying
                time_module.sleep(0.01)

        yield acquired
    finally:
        if fd is not None:
            if acquired:
                fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)


def _feed_age() -> int | None:
    """Age of github-feed.json in seconds, or None if missing/unreadable."""
    try:
        copy = stamped.read(FEED_PATH, default_tolerance_s=FEED_TOLERANCE_S)
        if copy.missing or copy.age_s is None:
            return None
        return copy.age_s
    except Exception:  # noqa: BLE001
        return None


def _from_peer() -> dict | None:
    """Read github-feed.json from the producer machine via SSH. Returns the parsed JSON or None on any failure."""
    with _global_lock("peer-feed", timeout_s=5):
        try:
            import brief_fallback
            content = brief_fallback.read_remote(f"$HOME/.claude/tmp/github-feed.json")
            if content:
                return json.loads(content)
        except Exception:  # noqa: BLE001
            _log("peer read failed; will try direct read")
    return None


def _write_back(repo: str, kind: str, data: list[dict]) -> None:
    """Save a list read (for local reuse within ~5 min window). Never raises."""
    try:
        WRITE_BACK_DIR.mkdir(parents=True, exist_ok=True)
        path = WRITE_BACK_DIR / f"{repo.replace('/', '_')}-{kind}.json"
        path.write_text(json.dumps(data) + "\n")
    except Exception:  # noqa: BLE001
        pass  # cache write failure is not fatal


def _read_write_back(repo: str, kind: str) -> list[dict] | None:
    """Read the last cached list of this kind for this repo. Returns None if missing/unreadable/stale."""
    try:
        path = WRITE_BACK_DIR / f"{repo.replace('/', '_')}-{kind}.json"
        if not path.exists():
            return None
        raw = path.read_text()
        data = json.loads(raw)
        if not isinstance(data, list):
            return None
        # Assume write-back is fresh within the same call: check mtime for stale writes
        mtime = path.stat().st_mtime
        age_s = int(time_module.time() - mtime)
        if age_s <= FEED_TOLERANCE_S:
            return data
    except Exception:  # noqa: BLE001
        pass
    return None


def _extract_from_feed(feed: dict, repo: str, kind: str) -> list[dict] | None:
    """Extract issues or PRs of a given kind from the feed. Returns None if not found (so caller falls back to direct read)."""
    try:
        repos = feed.get("repos", {})
        if not isinstance(repos, dict):
            return None
        repo_data = repos.get(repo)
        if repo_data is None or not isinstance(repo_data, dict):
            return None
        items = repo_data.get(kind, [])
        if not isinstance(items, list):
            return None
        # Return the list (which may be empty if the feed has this repo/kind but found no items)
        return items
    except Exception:  # noqa: BLE001
        return None


def open_issues(repo: str) -> list[dict]:
    """Every open issue for `repo` (shape: gh issue list --json number,title,labels,createdAt,updatedAt,body).

    Raises SharedStateError on any failure (rate limit, network error, corrupt data).
    """
    return _fetch_list(repo, "issues")


def prs(repo: str) -> list[dict]:
    """Every open PR for `repo` (shape: gh pr list --json number,title,labels,createdAt,updatedAt).

    Raises SharedStateError on any failure.
    """
    return _fetch_list(repo, "prs")


def _fetch_list(repo: str, kind: str) -> list[dict]:
    """Fetch a list (issues or PRs) for `repo`. Tries feed -> peer -> direct fallback."""
    lock_key = _lock_key(repo, kind)

    with _global_lock(lock_key, timeout_s=5) as acquired:
        if not acquired:
            # Lock timeout: try write-back cache as a fallback
            cached = _read_write_back(repo, kind)
            if cached:
                return cached
            raise SharedStateError(f"lock timeout reading {repo} {kind}", returncode=None, stderr="lock timeout")

        # First, try write-back cache (from prior reads in this window)
        cached = _read_write_back(repo, kind)
        if cached:
            return cached

        # Then try feed (if fresh enough)
        feed_age = _feed_age()
        if feed_age is not None and feed_age <= FEED_TOLERANCE_S:
            try:
                copy = stamped.read(FEED_PATH, default_tolerance_s=FEED_TOLERANCE_S)
                if not copy.stale and copy.value:
                    items = _extract_from_feed(copy.value, repo, kind)
                    if items is not None:
                        _write_back(repo, kind, items)
                        return items
            except Exception:  # noqa: BLE001
                pass

        # If we're the standby and feed is stale, try peer first
        if not _this_mac_is_producer():
            try:
                with _global_lock("peer-feed", timeout_s=5) as peer_acquired:
                    if peer_acquired:
                        peer_feed = _from_peer()
                        if peer_feed:
                            items = _extract_from_feed(peer_feed, repo, kind)
                            if items is not None:
                                _write_back(repo, kind, items)
                                return items
            except Exception:  # noqa: BLE001
                pass

        # Fallback: direct read via gh_etag_cache
        try:
            if kind == "issues":
                items = gh_etag_cache.cached_issue_list(repo, state="open", limit=1000)
            else:  # prs
                items = gh_etag_cache.cached_pr_list(repo, state="open", limit=1000)
            _write_back(repo, kind, items)
            return items
        except gh_etag_cache.GhListError as e:
            raise SharedStateError(str(e), returncode=e.returncode, stderr=e.stderr)
        except Exception as e:  # noqa: BLE001
            raise SharedStateError(f"{type(e).__name__}: {e}", returncode=None, stderr=str(e))
