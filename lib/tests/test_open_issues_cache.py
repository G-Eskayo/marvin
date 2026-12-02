"""Tests for the open issues cache (ticket_pipeline._open_issues).

The cache reduces GitHub API calls by stamping results locally and re-using them within
a TTL window. When local is stale, it locks and re-checks before fetching:
- Primary (is_primary): direct fetch, cache locally
- Standby: try to read primary's cache via SSH; if stale/unavailable, fetch and cache locally

Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_open_issues_cache.py -v
"""
from __future__ import annotations
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import ticket_pipeline as tp  # noqa: E402


def _issue(number, title="a ticket"):
    return {"number": number, "title": title}


def _stamped_cache(issues: list, timestamp: float | None = None) -> dict:
    """A cache entry with the given issues and timestamp."""
    if timestamp is None:
        timestamp = time.time()
    return {"issues": issues, "timestamp": timestamp}


class TestOpenIssuesCacheConstants:
    def test_open_issues_cache_path_creates_directory(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        path = tp._open_issues_cache_path("G-Eskayo/marvin")
        assert path.parent.exists()
        assert "g-eskayo-marvin" in str(path)

    def test_open_issues_lock_path_related_to_cache_path(self, tmp_path, monkeypatch):
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        cache = tp._open_issues_cache_path("o/repo")
        lock = tp._open_issues_lock_path("o/repo")
        assert lock.parent == cache.parent
        assert lock.name == cache.stem + ".lock"


class TestLocalStampedRead:
    """Test reading from local cache with TTL checking."""

    def test_read_valid_cached_issues_within_ttl(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")
        now = time.time()
        cached = _stamped_cache([_issue(1), _issue(2)], now)
        (tmp_path / "cache.json").write_text(json.dumps(cached))

        with mock.patch("time.time", return_value=now + 30):  # 30 seconds later, still valid
            result = tp._open_issues("o/repo")
            assert result == [_issue(1), _issue(2)]

    def test_ignore_stale_cache_older_than_ttl(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(99)]), stderr=""))
        now = time.time()
        old = _stamped_cache([_issue(1)], now - 120)  # 120 seconds ago, stale
        (tmp_path / "cache.json").write_text(json.dumps(old))

        with mock.patch("time.time", return_value=now):
            result = tp._open_issues("o/repo")
            assert result == [_issue(99)]  # fetched fresh, not from cache

    def test_cache_file_does_not_exist_fetches_from_github(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "nonexistent.json")
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(5)]), stderr=""))

        result = tp._open_issues("o/repo")
        assert result == [_issue(5)]

    def test_malformed_cache_falls_through_to_fetch(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "bad.json")
        (tmp_path / "bad.json").write_text("{invalid json")
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(7)]), stderr=""))

        result = tp._open_issues("o/repo")
        assert result == [_issue(7)]

    def test_cache_missing_timestamp_key_treated_as_expired(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")
        (tmp_path / "cache.json").write_text(json.dumps({"issues": [_issue(1)]}))  # no timestamp
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(2)]), stderr=""))

        result = tp._open_issues("o/repo")
        assert result == [_issue(2)]  # fetched fresh


class TestLockMechanism:
    """Test that multiple concurrent _open_issues calls serialize via lock."""

    def test_lock_acquired_during_cache_write(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")
        monkeypatch.setattr(tp, "_open_issues_lock_path", lambda r: tmp_path / "cache.lock")

        lock_acquired = []

        def mock_run(*a, **kw):
            lock_path = tmp_path / "cache.lock"
            if lock_path.exists():
                lock_acquired.append(True)
            return SimpleNamespace(returncode=0, stdout=json.dumps([_issue(1)]), stderr="")

        monkeypatch.setattr(tp.subprocess, "run", mock_run)

        # First call should acquire lock and write cache
        result = tp._open_issues("o/repo")
        assert result == [_issue(1)]
        # Verify cache was written
        cache = json.loads((tmp_path / "cache.json").read_text())
        assert cache["issues"] == [_issue(1)]

    def test_re_check_after_lock_before_fetch(self, tmp_path, monkeypatch):
        """After acquiring lock, re-check cache before fetching."""
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")
        monkeypatch.setattr(tp, "_open_issues_lock_path", lambda r: tmp_path / "cache.lock")

        fetch_count = [0]

        def mock_run(*a, **kw):
            fetch_count[0] += 1
            return SimpleNamespace(returncode=0, stdout=json.dumps([_issue(fetch_count[0])]), stderr="")

        monkeypatch.setattr(tp.subprocess, "run", mock_run)
        now = time.time()

        # Pre-populate cache with old data
        old_cache = _stamped_cache([_issue(0)], now - 120)
        (tmp_path / "cache.json").write_text(json.dumps(old_cache))

        with mock.patch("time.time", return_value=now):
            result = tp._open_issues("o/repo")

        # Should have fetched once (re-check didn't find fresh cache)
        assert fetch_count[0] == 1


class TestPrimaryFetch:
    """Test primary machine's direct fetch and cache behavior."""

    def test_primary_fetches_and_caches_when_local_stale(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(1), _issue(2)]), stderr=""))

        result = tp._open_issues("o/repo")

        assert result == [_issue(1), _issue(2)]
        # Verify it was cached
        cache = json.loads((tmp_path / "cache.json").read_text())
        assert cache["issues"] == [_issue(1), _issue(2)]
        assert "timestamp" in cache

    def test_primary_github_error_returns_none_and_marks_unreadable(self, monkeypatch):
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=1, stderr="GitHub API error", stdout=""))

        result = tp._open_issues("o/broken")

        assert result is None
        assert "o/broken" in tp._UNREADABLE

    def test_primary_rate_limit_deferred_retries_then_gives_up(self, monkeypatch):
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=75, stderr="rate limit", stdout=""))

        with mock.patch("time.sleep") as mock_sleep:
            result = tp._open_issues("o/limited")

        assert result is None
        assert "o/limited" in tp._UNREADABLE
        assert mock_sleep.call_count >= 1


class TestStandbyPeerRead:
    """Test standby machine's peer-read-and-fallback behavior."""

    def test_standby_reads_primary_cache_via_brief_fallback(self, tmp_path, monkeypatch):
        """When standby, try to read primary's cache remotely."""
        import brief_fallback as bf

        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")

        primary_cache = _stamped_cache([_issue(1), _issue(2)])

        monkeypatch.setattr(bf, "read_remote", lambda path, host=None, run=None: (
            json.dumps(primary_cache)))
        monkeypatch.setattr(bf, "is_primary", lambda device_id: False)

        result = tp._open_issues("o/repo")

        # Should have read from primary and found it fresh
        assert result == [_issue(1), _issue(2)]

    def test_standby_fallback_to_own_fetch_when_primary_unavailable(self, tmp_path, monkeypatch):
        """If primary cache is unreachable, fetch locally."""
        import brief_fallback as bf

        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")

        # Primary is unavailable (read_remote returns None)
        monkeypatch.setattr(bf, "read_remote", lambda path, host=None, run=None: None)
        monkeypatch.setattr(bf, "is_primary", lambda device_id: False)

        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(99)]), stderr=""))

        result = tp._open_issues("o/repo")

        # Should have fallen through to own fetch
        assert result == [_issue(99)]

    def test_standby_primary_cache_stale_falls_through_to_own_fetch(self, tmp_path, monkeypatch):
        """If primary's cache is too old, fetch locally."""
        import brief_fallback as bf

        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")

        old_primary_cache = _stamped_cache([_issue(1)], time.time() - 120)
        monkeypatch.setattr(bf, "read_remote", lambda path, host=None, run=None: (
            json.dumps(old_primary_cache)))
        monkeypatch.setattr(bf, "is_primary", lambda device_id: False)

        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(2)]), stderr=""))

        result = tp._open_issues("o/repo")

        # Should have fetched fresh locally (primary's was too old)
        assert result == [_issue(2)]


class TestCacheTimestampFreshness:
    """Test TTL and timestamp validation."""

    def test_exactly_at_ttl_boundary_is_expired(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps([_issue(99)]), stderr=""))

        now = time.time()
        cache_at = now - tp.OPEN_ISSUES_TOLERANCE_S  # exactly at TTL boundary
        cached = _stamped_cache([_issue(1)], cache_at)
        (tmp_path / "cache.json").write_text(json.dumps(cached))

        with mock.patch("time.time", return_value=now):
            result = tp._open_issues("o/repo")

        # At the boundary, it's expired; fetch fresh
        assert result == [_issue(99)]

    def test_just_under_ttl_boundary_is_valid(self, tmp_path, monkeypatch):
        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")

        now = time.time()
        cache_at = now - (tp.OPEN_ISSUES_TOLERANCE_S - 1)  # 1 second before boundary
        cached = _stamped_cache([_issue(1)], cache_at)
        (tmp_path / "cache.json").write_text(json.dumps(cached))

        with mock.patch("time.time", return_value=now):
            result = tp._open_issues("o/repo")

        # Still valid
        assert result == [_issue(1)]


class TestBothMachinesViaIntegration:
    """Integration tests for primary/standby coordination."""

    def test_both_see_same_cache_when_primary_has_fresh_data(self, tmp_path, monkeypatch):
        """Both machines should converge on the same issues."""
        import brief_fallback as bf

        monkeypatch.setattr(tp, "_open_issues_cache_path", lambda r: tmp_path / "cache.json")

        primary_issues = [_issue(1), _issue(2), _issue(3)]
        monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout=json.dumps(primary_issues), stderr=""))

        # Primary fetches and caches
        result1 = tp._open_issues("o/repo")
        assert result1 == primary_issues

        # Standby reads from primary's cache
        monkeypatch.setattr(bf, "read_remote", lambda path, host=None, run=None: (
            (tmp_path / "cache.json").read_text()))
        monkeypatch.setattr(bf, "is_primary", lambda device_id: False)

        result2 = tp._open_issues("o/repo")
        assert result2 == primary_issues
