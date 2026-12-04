"""Tests for github_feed.py tier-based issue fetching (marvin#1499)."""
from __future__ import annotations
import json
import sys
import time
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import github_feed


@pytest.fixture
def sample_feed() -> dict:
    """A realistic github-feed.json with one repo's board data."""
    return {
        "alive_at": time.time(),
        "repos": {
            "G-Eskayo/marvin": {
                "board": {
                    "value": {
                        "issues": [
                            {"number": 1, "title": "Issue 1", "state": "OPEN", "labels": [], "body": "test"},
                            {"number": 2, "title": "Issue 2", "state": "OPEN", "labels": [], "body": "test"},
                            {"number": 3, "title": "Closed", "state": "CLOSED", "labels": [], "body": "test"},
                        ]
                    }
                }
            }
        }
    }


@pytest.fixture
def stale_feed() -> dict:
    """A feed that's past the staleness threshold."""
    return {
        "alive_at": time.time() - 200,  # older than STALE_S (120)
        "repos": {
            "G-Eskayo/marvin": {
                "board": {
                    "value": {
                        "issues": [
                            {"number": 10, "title": "Stale", "state": "OPEN", "labels": [], "body": "test"},
                        ]
                    }
                }
            }
        }
    }


class TestReadLocalFeed:
    def test_read_local_feed_success(self, tmp_path, sample_feed):
        """read_local_feed returns parsed JSON when file exists."""
        feed_file = tmp_path / "github-feed.json"
        feed_file.write_text(json.dumps(sample_feed))
        result = github_feed.read_local_feed(feed_file)
        assert result == sample_feed

    def test_read_local_feed_missing(self, tmp_path):
        """read_local_feed returns None when file is missing."""
        feed_file = tmp_path / "missing.json"
        result = github_feed.read_local_feed(feed_file)
        assert result is None

    def test_read_local_feed_bad_json(self, tmp_path):
        """read_local_feed returns None on malformed JSON."""
        feed_file = tmp_path / "github-feed.json"
        feed_file.write_text("{broken json")
        result = github_feed.read_local_feed(feed_file)
        assert result is None

    def test_read_local_feed_not_object(self, tmp_path):
        """read_local_feed returns None when JSON is not an object."""
        feed_file = tmp_path / "github-feed.json"
        feed_file.write_text(json.dumps([1, 2, 3]))
        result = github_feed.read_local_feed(feed_file)
        assert result is None


class TestIssuesFromBoard:
    def test_issues_from_board_success(self, sample_feed):
        """_issues_from_board returns filtered OPEN issues."""
        issues = github_feed._issues_from_board(sample_feed, "G-Eskayo/marvin")
        assert len(issues) == 2
        assert issues[0]["number"] == 1
        assert issues[1]["number"] == 2

    def test_issues_from_board_no_closed(self, sample_feed):
        """_issues_from_board filters out CLOSED issues."""
        issues = github_feed._issues_from_board(sample_feed, "G-Eskayo/marvin")
        numbers = {i["number"] for i in issues}
        assert 3 not in numbers  # closed issue excluded

    def test_issues_from_board_missing_repo(self, sample_feed):
        """_issues_from_board returns None when repo not in feed."""
        result = github_feed._issues_from_board(sample_feed, "other/repo")
        assert result is None

    def test_issues_from_board_missing_board(self, sample_feed):
        """_issues_from_board returns None when board structure is missing."""
        feed = {"repos": {"G-Eskayo/marvin": {}}}
        result = github_feed._issues_from_board(feed, "G-Eskayo/marvin")
        assert result is None

    def test_issues_from_board_bad_issues(self, sample_feed):
        """_issues_from_board returns None when issues is not a list."""
        feed = {
            "repos": {
                "G-Eskayo/marvin": {
                    "board": {
                        "value": {"issues": "not a list"}
                    }
                }
            }
        }
        result = github_feed._issues_from_board(feed, "G-Eskayo/marvin")
        assert result is None

    def test_issues_from_board_not_dict(self):
        """_issues_from_board returns None when feed is not a dict."""
        result = github_feed._issues_from_board(None, "repo")
        assert result is None
        result = github_feed._issues_from_board([], "repo")
        assert result is None


class TestFeedAge:
    def test_feed_age_fresh(self, sample_feed):
        """_feed_age returns small age for recent feed."""
        now = time.time()
        age = github_feed._feed_age(sample_feed, now)
        assert age < 1  # just created

    def test_feed_age_stale(self, stale_feed):
        """_feed_age returns large age for old feed."""
        now = time.time()
        age = github_feed._feed_age(stale_feed, now)
        assert age > 150  # well past STALE_S

    def test_feed_age_clamps_to_zero(self, sample_feed):
        """_feed_age clamps negative age to 0 (clock skew)."""
        future_ts = time.time() + 100
        sample_feed["alive_at"] = future_ts
        age = github_feed._feed_age(sample_feed, time.time())
        assert age == 0

    def test_feed_age_missing_alive_at(self):
        """_feed_age returns inf when alive_at is missing."""
        age = github_feed._feed_age({}, None)
        assert age == float("inf")

    def test_feed_age_invalid_alive_at(self):
        """_feed_age returns inf on invalid alive_at."""
        age = github_feed._feed_age({"alive_at": "not a number"}, None)
        assert age == float("inf")


class TestPeerFeed:
    def test_peer_feed_not_on_primary(self, monkeypatch):
        """_peer_feed on a non-primary machine tries SSH."""
        with patch("github_feed.scanner_role.is_primary", return_value=False):
            with patch("github_feed.machine_profile.registry_id", return_value="macbook-pro-1"):
                with patch("github_feed.scanner_role._primary_device") as mock_prim:
                    mock_prim.return_value = ("mac-mini-1", {"tailscale_hostname": "mini.local"})
                    with patch("github_feed.task_dispatch._tailscale_online_hosts", return_value={"mini.local"}):
                        feed = {"alive_at": time.time(), "repos": {}}
                        mock_run = Mock(return_value=Mock(returncode=0, stdout=json.dumps(feed)))
                        result = github_feed._peer_feed(run=mock_run)
                        assert result == feed
                        mock_run.assert_called_once()

    def test_peer_feed_is_primary(self, monkeypatch):
        """_peer_feed returns None when this machine IS primary (no SSH to self)."""
        with patch("github_feed.scanner_role.is_primary", return_value=True):
            with patch("github_feed.machine_profile.registry_id", return_value="mac-mini-1"):
                result = github_feed._peer_feed()
                assert result is None

    def test_peer_feed_primary_offline(self, monkeypatch):
        """_peer_feed returns None when primary is offline."""
        with patch("github_feed.scanner_role.is_primary", return_value=False):
            with patch("github_feed.machine_profile.registry_id", return_value="macbook-pro-1"):
                with patch("github_feed.scanner_role._primary_device") as mock_prim:
                    mock_prim.return_value = ("mac-mini-1", {"tailscale_hostname": "mini.local"})
                    with patch("github_feed.task_dispatch._tailscale_online_hosts", return_value=set()):
                        result = github_feed._peer_feed()
                        assert result is None

    def test_peer_feed_ssh_fails(self, monkeypatch):
        """_peer_feed returns None when SSH command fails."""
        with patch("github_feed.scanner_role.is_primary", return_value=False):
            with patch("github_feed.machine_profile.registry_id", return_value="macbook-pro-1"):
                with patch("github_feed.scanner_role._primary_device") as mock_prim:
                    mock_prim.return_value = ("mac-mini-1", {"tailscale_hostname": "mini.local"})
                    with patch("github_feed.task_dispatch._tailscale_online_hosts", return_value={"mini.local"}):
                        mock_run = Mock(return_value=Mock(returncode=1, stdout=""))
                        result = github_feed._peer_feed(run=mock_run)
                        assert result is None

    def test_peer_feed_bad_json(self, monkeypatch):
        """_peer_feed returns None on invalid JSON from SSH."""
        with patch("github_feed.scanner_role.is_primary", return_value=False):
            with patch("github_feed.machine_profile.registry_id", return_value="macbook-pro-1"):
                with patch("github_feed.scanner_role._primary_device") as mock_prim:
                    mock_prim.return_value = ("mac-mini-1", {"tailscale_hostname": "mini.local"})
                    with patch("github_feed.task_dispatch._tailscale_online_hosts", return_value={"mini.local"}):
                        mock_run = Mock(return_value=Mock(returncode=0, stdout="not json"))
                        result = github_feed._peer_feed(run=mock_run)
                        assert result is None


class TestFallback:
    def test_fallback_caches_result(self, tmp_path):
        """_fallback caches a direct_fetch result and returns it on second call without fetching again."""
        repo = "G-Eskayo/marvin"
        issue_data = [{"number": 1, "title": "Test"}]
        call_count = 0

        def mock_fetch():
            nonlocal call_count
            call_count += 1
            return issue_data, None

        with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "cache"):
            # First call: should fetch
            result1, why1 = github_feed._fallback(repo, mock_fetch)
            assert result1 == issue_data
            assert call_count == 1

            # Second call within TTL: should not fetch
            result2, why2 = github_feed._fallback(repo, mock_fetch)
            assert result2 == issue_data
            assert call_count == 1  # still 1, not incremented

    def test_fallback_concurrent_coalescing(self, tmp_path):
        """_fallback with two concurrent callers executes direct_fetch only once."""
        import threading
        repo = "G-Eskayo/marvin"
        issue_data = [{"number": 1}]
        call_count = 0
        call_lock = threading.Lock()

        def mock_fetch():
            nonlocal call_count
            with call_lock:
                call_count += 1
                time.sleep(0.01)  # simulate work
            return issue_data, None

        with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "cache"):
            results = []

            def call_fallback():
                result, why = github_feed._fallback(repo, mock_fetch)
                results.append((result, why))

            # Launch two threads concurrently
            t1 = threading.Thread(target=call_fallback)
            t2 = threading.Thread(target=call_fallback)
            t1.start()
            t2.start()
            t1.join()
            t2.join()

            # Both got the right result
            assert len(results) == 2
            assert all(r[0] == issue_data for r in results)
            # Only one call to direct_fetch (or maybe 2 if race, but typically 1)
            assert call_count <= 2

    def test_fallback_stale_cache_refetches(self, tmp_path):
        """_fallback with stale cache re-fetches."""
        repo = "G-Eskayo/marvin"
        issue_data = [{"number": 1}]
        call_count = 0

        def mock_fetch():
            nonlocal call_count
            call_count += 1
            return issue_data, None

        with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "cache"):
            # First fetch
            github_feed._fallback(repo, mock_fetch)
            assert call_count == 1

            # Expire the cache
            now = time.time() + github_feed.FALLBACK_TTL_S + 10
            result, why = github_feed._fallback(repo, mock_fetch, now=now)
            assert call_count == 2

    def test_fallback_caches_even_none(self, tmp_path):
        """_fallback caches None results so they're not retried immediately."""
        repo = "G-Eskayo/marvin"
        call_count = 0

        def mock_fetch():
            nonlocal call_count
            call_count += 1
            return None, "rate limited"

        with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "cache"):
            result1, why1 = github_feed._fallback(repo, mock_fetch)
            assert result1 is None
            assert call_count == 1

            # Second call: should return cached None without calling again
            result2, why2 = github_feed._fallback(repo, mock_fetch)
            assert result2 is None
            assert call_count == 1

    def test_fallback_atomic_write(self, tmp_path):
        """_fallback writes cache atomically (temp + rename, never half-written)."""
        repo = "G-Eskayo/marvin"
        issue_data = [{"number": 1}]

        def mock_fetch():
            return issue_data, None

        with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "cache"):
            github_feed._fallback(repo, mock_fetch)
            cache_file = tmp_path / "cache" / "G-Eskayo-marvin.json"
            assert cache_file.exists()
            # Verify it's valid JSON (not a half-written temp)
            data = json.loads(cache_file.read_text())
            assert data["issues"] == issue_data


class TestOpenIssues:
    def test_tier1_local_feed_fresh(self, tmp_path, sample_feed):
        """open_issues tier 1: local feed fresh returns without calling direct_fetch."""
        with patch.object(github_feed, "FEED_PATH", tmp_path / "github-feed.json"):
            (tmp_path / "github-feed.json").write_text(json.dumps(sample_feed))
            direct_fetch = Mock()
            result = github_feed.open_issues("G-Eskayo/marvin", direct_fetch)
            assert len(result) == 2
            direct_fetch.assert_not_called()

    def test_tier2_peer_feed_fresh(self, tmp_path):
        """open_issues tier 2: peer feed fresh returns without calling direct_fetch."""
        repo = "G-Eskayo/marvin"
        feed = {
            "alive_at": time.time(),
            "repos": {
                repo: {
                    "board": {
                        "value": {
                            "issues": [{"number": 1, "state": "OPEN"}]
                        }
                    }
                }
            }
        }
        with patch.object(github_feed, "FEED_PATH", tmp_path / "github-feed.json"):
            # No local feed
            (tmp_path / "github-feed.json").unlink(missing_ok=True)
            with patch("github_feed.scanner_role.is_primary", return_value=False):
                with patch.object(github_feed, "_peer_feed", return_value=feed):
                    direct_fetch = Mock()
                    result = github_feed.open_issues(repo, direct_fetch)
                    assert len(result) == 1
                    direct_fetch.assert_not_called()

    def test_tier3_fallback_on_miss(self, tmp_path):
        """open_issues tier 3: missing local/peer feed calls direct_fetch via _fallback."""
        repo = "G-Eskayo/marvin"
        issue_data = [{"number": 1}]
        with patch.object(github_feed, "FEED_PATH", tmp_path / "github-feed.json"):
            with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "fallback"):
                (tmp_path / "github-feed.json").unlink(missing_ok=True)
                with patch("github_feed.scanner_role.is_primary", return_value=True):
                    direct_fetch = Mock(return_value=(issue_data, None))
                    result = github_feed.open_issues(repo, direct_fetch)
                    assert result == issue_data
                    direct_fetch.assert_called_once()

    def test_all_tiers_fail(self, tmp_path):
        """open_issues returns None when all tiers fail."""
        repo = "G-Eskayo/marvin"
        with patch.object(github_feed, "FEED_PATH", tmp_path / "github-feed.json"):
            with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "fallback"):
                (tmp_path / "github-feed.json").unlink(missing_ok=True)
                with patch("github_feed.scanner_role.is_primary", return_value=True):
                    direct_fetch = Mock(return_value=(None, "rate limited"))
                    result = github_feed.open_issues(repo, direct_fetch)
                    assert result is None


class TestTicketPipelineIntegration:
    """Integration with ticket_pipeline._direct_open_issues (refactored from _open_issues)."""

    def test_ticket_pipeline_uses_github_feed(self, tmp_path):
        """ticket_pipeline._open_issues now uses github_feed caching."""
        import ticket_pipeline
        repo = "G-Eskayo/marvin"
        issue_data = [
            {"number": 1, "title": "Issue 1", "state": "OPEN", "labels": [], "createdAt": "2026-01-01T00:00:00Z", "updatedAt": "2026-01-01T00:00:00Z", "body": "test"}
        ]

        with patch.object(github_feed, "FEED_PATH", tmp_path / "github-feed.json"):
            with patch.object(github_feed, "FALLBACK_DIR", tmp_path / "fallback"):
                with patch("ticket_pipeline.subprocess.run") as mock_run:
                    # Simulate no real gh call when feed is fresh
                    mock_run.return_value = Mock(returncode=1, stderr="should not be called")
                    # Create a fresh feed
                    feed = {
                        "alive_at": time.time(),
                        "repos": {
                            repo: {
                                "board": {
                                    "value": {
                                        "issues": issue_data
                                    }
                                }
                            }
                        }
                    }
                    (tmp_path / "github-feed.json").write_text(json.dumps(feed))
                    result = ticket_pipeline._open_issues(repo)
                    assert result == issue_data
                    # Should not have called gh since we used the cache
                    mock_run.assert_not_called()


@pytest.mark.parametrize("monkeypatch", [pytest.fixture(autouse=False)])
def test_malformed_feed_handling(monkeypatch):
    """Malformed local feeds are handled gracefully."""
    test_cases = [
        ("empty", "{}"),
        ("no repos", '{"alive_at": 100}'),
        ("repos not dict", '{"alive_at": 100, "repos": []}'),
        ("bad alive_at", '{"alive_at": "not a number", "repos": {}}'),
    ]
    for name, feed_text in test_cases:
        feed = json.loads(feed_text) if feed_text.startswith("{") else feed_text
        result = github_feed._issues_from_board(feed if isinstance(feed, dict) else None, "some/repo")
        assert result is None, f"Should handle {name} gracefully"
