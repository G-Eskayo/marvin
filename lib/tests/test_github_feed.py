#!/usr/bin/env python3
"""Tests for github_feed.py: local/peer/fallback tier stacking, coalescing, schema validation."""
import json
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import github_feed as gf
import stamped


def test_local_feed_missing():
    """Missing local file returns None."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "missing.json"
        assert gf._read_local_feed("any/repo", 60, path) is None


def test_local_feed_malformed():
    """Malformed JSON returns None."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "bad.json"
        path.write_text("not json")
        assert gf._read_local_feed("any/repo", 60, path) is None


def test_local_feed_stale():
    """Stale feed (older than tolerance) returns None."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "stale.json"
        old_time = (datetime.now(timezone.utc).timestamp() - 200) * 1000
        data = {
            "version": 1,
            "generated_at": old_time,
            "alive_at": old_time,
            "tolerance_s": 60,
            "repos": {"test/repo": {"board": {"at": old_time, "value": {}}}}
        }
        path.write_text(json.dumps(data))
        assert gf._read_local_feed("test/repo", 60, path) is None


def test_local_feed_fresh():
    """Fresh feed returns repo data."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = Path(tmpdir) / "fresh.json"
        now = datetime.now(timezone.utc).timestamp() * 1000
        data = {
            "version": 1,
            "generated_at": now,
            "alive_at": now,
            "tolerance_s": 60,
            "repos": {
                "test/repo": {
                    "prs": {"at": now, "value": [{"number": 1, "title": "PR 1"}]},
                    "board": {"at": now, "value": {"issues": [{"number": 10}], "prs": []}}
                }
            }
        }
        path.write_text(json.dumps(data))
        result = gf._read_local_feed("test/repo", 60, path)
        assert result is not None
        assert "prs" in result
        assert "board" in result


def test_open_issues_schema():
    """open_issues extracts issues from board.value.issues."""
    with mock.patch("github_feed.read_feed") as mock_read:
        mock_read.return_value = {
            "prs": {"at": 0, "value": []},
            "board": {"at": 0, "value": {"issues": [{"number": 1, "title": "Issue 1"}], "prs": []}}
        }
        result = gf.open_issues("test/repo")
        assert len(result) == 1
        assert result[0]["title"] == "Issue 1"


def test_open_prs_schema():
    """open_prs extracts PRs from prs.value."""
    with mock.patch("github_feed.read_feed") as mock_read:
        mock_read.return_value = {
            "prs": {"at": 0, "value": [{"number": 2, "title": "PR 2"}]},
            "board": {"at": 0, "value": {"issues": [], "prs": []}}
        }
        result = gf.open_prs("test/repo")
        assert len(result) == 1
        assert result[0]["title"] == "PR 2"


def test_coalesced_fallback():
    """Concurrent callers on a cache miss result in exactly one gh call."""
    call_count = [0]
    results = []
    errors = []

    def mock_gh_call(*args, **kwargs):
        time.sleep(0.1)
        call_count[0] += 1
        return mock.MagicMock(
            returncode=0,
            stdout=json.dumps([{"number": 1, "title": "Item"}])
        )

    with mock.patch("github_feed.subprocess.run", side_effect=mock_gh_call):
        with mock.patch("github_feed._read_local_feed", return_value=None):
            with mock.patch("github_feed.machine_profile.is_primary_host", return_value=True):
                def caller(repo):
                    try:
                        result = gf.read_feed(repo)
                        results.append(result)
                    except Exception as e:
                        errors.append(e)

                threads = [threading.Thread(target=caller, args=("test/repo",)) for _ in range(3)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()

    assert call_count[0] == 2, f"Expected 2 calls (1 PR list + 1 issue list), got {call_count[0]}"
    assert len(results) == 3
    assert len(errors) == 0


if __name__ == "__main__":
    test_local_feed_missing()
    test_local_feed_malformed()
    test_local_feed_stale()
    test_local_feed_fresh()
    test_open_issues_schema()
    test_open_prs_schema()
    test_coalesced_fallback()
    print("All tests passed!")
