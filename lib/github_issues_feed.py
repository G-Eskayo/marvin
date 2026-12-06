#!/usr/bin/env python3
"""Shared GitHub issues feed with caching and remote fallback (ADR pending).

The github feed updates every minute; a fresh copy is fresher than querying GitHub directly.
If the feed is stale (older than TOLERANCE_S), try remote Macs before falling back to direct queries.
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import stamped  # noqa: E402

FEED_PATH = Path.home() / ".claude" / "logs" / "github-feed.json"
CACHE_DIR = Path.home() / ".claude" / "logs" / "github-issues-fallback"
TOLERANCE_S = 300
SSH_OPTS = ["-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]


def _cache_path(repo: str) -> Path:
    """Path to the per-repo fallback cache: github-issues-fallback/<repo>.json (replace / with _)."""
    safe_name = repo.replace("/", "_")
    return CACHE_DIR / f"{safe_name}.json"


def _cached_issues(repo: str, now: datetime | None = None) -> stamped.Copy:
    """Read the per-repo fallback cache."""
    return stamped.read(_cache_path(repo), now=now, default_tolerance_s=TOLERANCE_S)


def _cache_put(repo: str, issues: list[dict], now: datetime | None = None) -> None:
    """Write the per-repo fallback cache; silently swallow failures."""
    try:
        stamped.write(_cache_path(repo), {"issues": issues}, tolerance_s=TOLERANCE_S, now=now)
    except Exception:  # noqa: BLE001
        pass


def _local_copy(now: datetime | None = None) -> stamped.Copy:
    """Read the local github-feed.json."""
    return stamped.read(FEED_PATH, now=now, default_tolerance_s=TOLERANCE_S)


def _remote_copy(host: str, now: datetime | None = None, ssh_run=None) -> stamped.Copy:
    """Try to read github-feed.json from a remote Mac via SSH.

    Returns a missing Copy on any failure (timeout, non-zero exit, bad JSON).
    """
    if ssh_run is None:
        ssh_run = subprocess.run
    try:
        proc = ssh_run(
            ["ssh"] + SSH_OPTS + [host, "cat \"$HOME/.claude/logs/github-feed.json\""],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode != 0:
            return stamped.Copy(value=None, missing=True, stale=True, path=f"{host}:~/.claude/logs/github-feed.json")
        data = json.loads(proc.stdout)
        return stamped.from_data(data, now=now, default_tolerance_s=TOLERANCE_S, path=f"{host}:~/.claude/logs/github-feed.json")
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError, TypeError, AttributeError):
        return stamped.Copy(value=None, missing=True, stale=True, path=f"{host}:~/.claude/logs/github-feed.json")


_best_copy_cache: dict[tuple[int, str], stamped.Copy] = {}


def _best_copy(now: datetime | None = None, remote_macs=None, ssh_run=None) -> stamped.Copy:
    """Return the best available copy: local if fresh; else try each remote Mac; else local (stale/missing)."""
    if remote_macs is None:
        import machine_profile
        remote_macs = machine_profile.remote_macs
    if callable(remote_macs):
        remote_macs = remote_macs()
    if now is None:
        now = datetime.now(timezone.utc)
    cache_key = (int(now.timestamp()), str(sorted((remote_macs or {}).items())))
    if cache_key in _best_copy_cache:
        return _best_copy_cache[cache_key]
    local = _local_copy(now)
    if not local.stale:
        _best_copy_cache[cache_key] = local
        return local
    best = local
    for mac_id, mac_info in (remote_macs or {}).items():
        host = mac_info.get("host", mac_id)
        remote = _remote_copy(host, now, ssh_run=ssh_run)
        if not remote.stale:
            _best_copy_cache[cache_key] = remote
            return remote
        if best.missing or (remote.age_s is not None and best.age_s is not None and remote.age_s < best.age_s):
            best = remote
    _best_copy_cache[cache_key] = best
    return best


def open_issues(repo: str, *, now: datetime | None = None, remote_macs=None, ssh_run=None, direct=None) -> list[dict] | None:
    """Return open issues for `repo` with fallback chain: fresh feed → fresh cache → direct query.

    1. If the github-feed has a fresh entry for `repo`, filter and return state == "OPEN" issues.
    2. Else if fallback cache has a fresh entry for `repo`, return it.
    3. Else log a warning and call `direct(repo)` (default ticket_pipeline._open_issues); cache on success.

    Returns None on failure, never raises.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if direct is None:
        import ticket_pipeline as tp
        direct = tp._open_issues
    try:
        best = _best_copy(now, remote_macs=remote_macs, ssh_run=ssh_run)
        if not best.missing and best.value and not best.stale:
            repos = best.value.get("repos")
            if isinstance(repos, dict):
                feed_issues = repos.get(repo)
                if feed_issues is not None and isinstance(feed_issues, list):
                    return [i for i in feed_issues if isinstance(i, dict) and i.get("state") == "OPEN"]
    except (TypeError, AttributeError, KeyError):
        pass
    try:
        cached = _cached_issues(repo, now)
        if not cached.stale and cached.value:
            issues = cached.value.get("issues")
            if isinstance(issues, list):
                return issues
    except (TypeError, AttributeError, KeyError):
        pass
    print(
        f"[github-issues-feed] {repo}: shared GitHub state stale or missing, reading directly",
        file=sys.stderr,
    )
    result = direct(repo)
    if result is not None:
        _cache_put(repo, result, now)
    return result
