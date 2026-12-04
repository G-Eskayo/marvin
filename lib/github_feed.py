#!/usr/bin/env python3
"""Python twin of github_feed.js read-only tier (marvin#954): coalesce repeated `_open_issues` calls
into a single GitHub fetch by reading from the primary Mac's local feed, via SSH if needed, with a fallback
per-repo cache (fcntl-locked, atomic writes) for coalescing multiple concurrent/sequential callers.

The three tiers:
1. Local feed fresh and has this repo → return its open issues (zero calls, primary Mac only).
2. Not primary → try peer SSH fetch; if fresh and has this repo → return (one SSH round trip, cached).
3. Otherwise → _fallback: per-repo lock + cache, coalesce direct_fetch callers within FALLBACK_TTL_S.

Design: lib/github_feed.py in the design doc for ticket marvin#1499.
"""
from __future__ import annotations
import fcntl
import json
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

FEED_PATH = Path.home() / ".claude" / "logs" / "github-feed.json"
STALE_S = 120  # Decision: 120s staleness threshold (matches peer_copy.js's CACHE_MS pattern)
FALLBACK_TTL_S = STALE_S  # Same value as staleness threshold
FALLBACK_DIR = Path.home() / ".claude" / "logs" / "github-feed-fallback"


def read_local_feed(path: Path | None = None) -> dict | None:
    """Local github-feed.json, or None if missing/unreadable/non-object."""
    path = path or FEED_PATH
    try:
        content = path.read_text()
        data = json.loads(content)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _feed_age(feed: dict, now: float | None = None) -> float:
    """Age of the feed in seconds, clamped to >= 0 for clock skew (matching github_feed.js Math.max(0, ...))."""
    if not isinstance(feed, dict):
        return float("inf")
    alive_at = feed.get("alive_at")
    if alive_at is None:
        return float("inf")
    try:
        ts = float(alive_at)
        age = (now if now is not None else time.time()) - ts
        return max(0, age)
    except (TypeError, ValueError):
        return float("inf")


def _issues_from_board(feed: dict | None, repo: str) -> list[dict] | None:
    """Open issues from feed["repos"][repo]["board"]["value"]["issues"], or None if shape is wrong."""
    if not isinstance(feed, dict):
        return None
    repos = feed.get("repos")
    if not isinstance(repos, dict):
        return None
    repo_data = repos.get(repo)
    if not isinstance(repo_data, dict):
        return None
    board = repo_data.get("board")
    if not isinstance(board, dict):
        return None
    value = board.get("value")
    if not isinstance(value, dict):
        return None
    issues = value.get("issues")
    if not isinstance(issues, list):
        return None
    # Filter to open issues only
    return [i for i in issues if isinstance(i, dict) and i.get("state") == "OPEN"]


def _peer_feed(run=subprocess.run) -> dict | None:
    """Fetch the primary Mac's feed over SSH, or None if unreachable/invalid/unparseable."""
    try:
        import machine_profile
        import scanner_role
        import task_dispatch
    except (ImportError, AttributeError):
        return None

    if scanner_role.is_primary(machine_profile.registry_id()):
        # This IS the primary: don't SSH to self, return None to trigger _fallback
        return None

    _dev, info = scanner_role._primary_device()
    if not info:
        return None

    host = info.get("tailscale_hostname")
    if not host or host not in task_dispatch._tailscale_online_hosts():
        return None

    try:
        proc = run(
            ["ssh", *task_dispatch.SSH_OPTS, host, 'cat "$HOME/.claude/logs/github-feed.json"'],
            capture_output=True, text=True, timeout=10
        )
        if proc.returncode != 0:
            return None
        data = json.loads(proc.stdout)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _sanitize_repo_name(repo: str) -> str:
    """Repo name as a safe filename: replace / with -, remove other unsafe chars."""
    return repo.replace("/", "-").replace(":", "-").replace(" ", "_")


def _fallback(repo: str, direct_fetch, now: float | None = None) -> tuple[list[dict] | None, str | None]:
    """Per-repo fcntl-locked cache with atomic writes: coalesce concurrent/sequential direct_fetch calls
    within FALLBACK_TTL_S, or fetch once and cache the result (even None).

    Returns (issues, reason): issues list (or None), and a string explaining why (for logging/debugging).
    """
    now = now or time.time()
    FALLBACK_DIR.mkdir(parents=True, exist_ok=True)
    cache_name = _sanitize_repo_name(repo)
    cache_file = FALLBACK_DIR / f"{cache_name}.json"
    lock_file = FALLBACK_DIR / f"{cache_name}.lock"

    lock_file.parent.mkdir(parents=True, exist_ok=True)

    # Open lock file (create if needed) and acquire exclusive lock
    try:
        lock_fd = open(lock_file, "w")
    except OSError:
        # If we can't create the lock, do an unlocked fetch (best effort)
        try:
            issues, why = direct_fetch()
            return issues, why or "fetch succeeded but no detail"
        except Exception:
            return None, "direct_fetch failed"

    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)

        # Under the lock: check if cache is fresh
        try:
            if cache_file.exists():
                cache_data = json.loads(cache_file.read_text())
                cached_at = cache_data.get("cached_at", 0)
                cache_age = now - cached_at
                if cache_age < FALLBACK_TTL_S:
                    # Cache is fresh, return cached result
                    return cache_data.get("issues"), cache_data.get("reason")
        except (OSError, ValueError):
            pass

        # Cache is missing or stale: call direct_fetch once
        try:
            issues, why = direct_fetch()
        except Exception as e:
            issues, why = None, f"direct_fetch raised: {e}"

        # Write cache atomically (temp file + rename)
        try:
            temp_file = cache_file.with_suffix(".tmp")
            cache_data = {"cached_at": now, "issues": issues, "reason": why}
            temp_file.write_text(json.dumps(cache_data))
            temp_file.replace(cache_file)
        except OSError:
            pass  # Cache write failed, but we still return the fetched result

        return issues, why
    finally:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            lock_fd.close()
        except OSError:
            pass


def open_issues(repo: str, direct_fetch, *, now: float | None = None) -> list[dict] | None:
    """Coalesce repeated GitHub fetches: tier 1 (local feed fresh), tier 2 (peer SSH if not primary),
    tier 3 (fallback cache + direct_fetch). Returns issues list or None."""
    now = now or time.time()

    # Tier 1: local feed fresh and has this repo
    local = read_local_feed()
    if local is not None:
        age = _feed_age(local, now)
        if age < STALE_S:
            issues = _issues_from_board(local, repo)
            if issues is not None:
                return issues

    # Tier 2: try peer SSH if not primary
    try:
        import scanner_role
        import machine_profile
        if not scanner_role.is_primary(machine_profile.registry_id()):
            peer = _peer_feed()
            if peer is not None:
                age = _feed_age(peer, now)
                if age < STALE_S:
                    issues = _issues_from_board(peer, repo)
                    if issues is not None:
                        return issues
    except (ImportError, AttributeError):
        pass

    # Tier 3: fallback cache + direct_fetch
    issues, why = _fallback(repo, direct_fetch, now)
    return issues
