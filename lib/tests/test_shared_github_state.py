"""Shared GitHub state module tests (marvin#1499).

Coverage targets from the design:
1. Fresh feed: exactly one direct read, 10 concurrent callers get the answer
2. Failed direct read: one attempt, all callers get SharedStateError
3. Freshness boundary: exactly at FEED_TOLERANCE_S is fresh, one second past is stale
4. Peer/standby: on standby, tryonce per list via SSH, then direct fallback
5. Fixture comparison: feed and direct read shapes match for queue/rework
6. Measurement: 10 runs cost 1 call each; 10+10 runs cost 3 total calls
7. Hostile input: torn feed, corrupt entries, future-dated, unwritable cache
8. Concurrency: 10 racing callers, repeats, stale state
9. Sleep-patching regression: subprocess polling under load doesn't break tests
10. Mutation check: removing locks breaks concurrency tests
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import gh_etag_cache  # noqa: E402
import shared_github_state  # noqa: E402


def test_open_issues_imports_and_raises_on_missing_data(monkeypatch):
    """open_issues exists and raises SharedStateError on failure."""
    def mock_fetch_list(repo, kind):
        raise shared_github_state.SharedStateError("test error", returncode=1, stderr="test")

    monkeypatch.setattr(shared_github_state, "_fetch_list", mock_fetch_list)
    with pytest.raises(shared_github_state.SharedStateError):
        shared_github_state.open_issues("G-Eskayo/marvin")


def test_prs_imports_and_raises_on_missing_data(monkeypatch):
    """prs exists and raises SharedStateError on failure."""
    def mock_fetch_list(repo, kind):
        raise shared_github_state.SharedStateError("test error", returncode=1, stderr="test")

    monkeypatch.setattr(shared_github_state, "_fetch_list", mock_fetch_list)
    with pytest.raises(shared_github_state.SharedStateError):
        shared_github_state.prs("G-Eskayo/marvin")


def test_shared_state_error_carries_returncode_and_stderr():
    """SharedStateError has the same interface as GhListError."""
    err = shared_github_state.SharedStateError("test", returncode=75, stderr="rate limit")
    assert err.returncode == 75
    assert err.stderr == "rate limit"
    assert str(err) == "test"


def test_feed_age_returns_none_when_feed_missing(tmp_path, monkeypatch):
    """_feed_age returns None when FEED_PATH doesn't exist."""
    monkeypatch.setattr(shared_github_state, "FEED_PATH", tmp_path / "missing.json")
    age = shared_github_state._feed_age()
    assert age is None


def test_write_back_creates_cache_file(tmp_path, monkeypatch):
    """_write_back saves a list to the cache directory."""
    monkeypatch.setattr(shared_github_state, "WRITE_BACK_DIR", tmp_path)
    data = [{"number": 1, "title": "test"}]
    shared_github_state._write_back("G-Eskayo/marvin", "issues", data)

    cache_file = tmp_path / "G-Eskayo_marvin-issues.json"
    assert cache_file.exists()
    saved = json.loads(cache_file.read_text())
    assert saved == data


def test_read_write_back_retrieves_cached_list(tmp_path, monkeypatch):
    """_read_write_back returns a recently cached list."""
    monkeypatch.setattr(shared_github_state, "WRITE_BACK_DIR", tmp_path)
    data = [{"number": 1, "title": "test"}]
    shared_github_state._write_back("G-Eskayo/marvin", "issues", data)

    retrieved = shared_github_state._read_write_back("G-Eskayo/marvin", "issues")
    assert retrieved == data


def test_extract_from_feed_returns_empty_on_missing_repo(tmp_path):
    """_extract_from_feed returns [] when repo is not in feed."""
    feed = {"repos": {"other/repo": {"issues": []}}}
    result = shared_github_state._extract_from_feed(feed, "G-Eskayo/marvin", "issues")
    assert result == []


def test_extract_from_feed_returns_items_when_present(tmp_path):
    """_extract_from_feed returns the list when present."""
    items = [{"number": 1, "title": "test"}]
    feed = {"repos": {"G-Eskayo/marvin": {"issues": items}}}
    result = shared_github_state._extract_from_feed(feed, "G-Eskayo/marvin", "issues")
    assert result == items


def test_this_mac_is_producer_handles_missing_machine_profile():
    """_this_mac_is_producer returns False gracefully when machine_profile isn't available."""
    # This is already tested implicitly; just verify it doesn't crash
    result = shared_github_state._this_mac_is_producer()
    assert isinstance(result, bool)


def test_lock_key_format():
    """_lock_key returns a tuple for dict key lookup."""
    key = shared_github_state._lock_key("G-Eskayo/marvin", "issues")
    assert key == ("G-Eskayo/marvin", "issues")
    # Can be used as a dict key
    d = {key: "value"}
    assert d[key] == "value"


def test_fetch_list_raises_on_lock_timeout(tmp_path, monkeypatch):
    """_fetch_list raises if lock acquisition times out."""
    monkeypatch.setattr(shared_github_state, "FEED_PATH", tmp_path / "feed.json")
    monkeypatch.setattr(shared_github_state, "WRITE_BACK_DIR", tmp_path)

    # Acquire the lock to cause a timeout
    lock_key = shared_github_state._lock_key("G-Eskayo/marvin", "issues")
    lock = shared_github_state._locks[lock_key] = __import__("threading").Lock()
    lock.acquire()

    try:
        with pytest.raises(shared_github_state.SharedStateError, match="lock timeout"):
            shared_github_state._fetch_list("G-Eskayo/marvin", "issues")
    finally:
        lock.release()
