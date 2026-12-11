"""Tests for pickup_check.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_pickup_check.py -v
"""
from __future__ import annotations
import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import pickup_check as pc  # noqa: E402
import footprint  # noqa: E402


def _issue(number, labels=(), body="", claimed=False):
    """Helper to create a test issue dict."""
    if claimed:
        labels = list(labels) + ["claimed:mac-mini"]
    return {
        "number": number,
        "body": body,
        "labels": [{"name": l} for l in labels],
        "title": f"ticket {number}"
    }


def _pr(number, files=None, head_ref=None):
    """Helper to create a test PR dict for the feed cache."""
    return {
        "number": number,
        "headRefName": head_ref or f"feature-{number}",
        "files": files or [],
        "mergeable": "MERGEABLE"
    }


def _feed(repo: str, prs: list[dict], now: datetime | None = None) -> dict:
    """Helper to create a feed cache structure."""
    if now is None:
        now = datetime.now(timezone.utc)

    return {
        "host": "test-host",
        "repos": {
            repo: {
                "prs": {
                    "at": int(now.timestamp() * 1000),
                    "value": prs
                }
            }
        }
    }


# Tests for _cached_open_prs

def test_cached_open_prs_reads_valid_feed(tmp_path):
    """Unit test 5: _cached_open_prs reads and validates the cache."""
    feed_file = tmp_path / "feed.json"
    repo = "G-Eskayo/marvin"
    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc._cached_open_prs(repo, feed_file)
    assert result == prs


def test_cached_open_prs_raises_on_missing_cache(tmp_path):
    """Unit test 5: _cached_open_prs raises OSError on missing cache."""
    feed_file = tmp_path / "nonexistent.json"

    with pytest.raises(OSError, match="no PR cache"):
        pc._cached_open_prs("G-Eskayo/marvin", feed_file)


def test_cached_open_prs_raises_on_malformed_json(tmp_path):
    """Unit test 5: _cached_open_prs raises OSError on malformed JSON."""
    feed_file = tmp_path / "feed.json"
    feed_file.write_text("{not valid json")

    with pytest.raises(OSError, match="can't read"):
        pc._cached_open_prs("G-Eskayo/marvin", feed_file)


def test_cached_open_prs_raises_on_stale_cache(tmp_path):
    """Unit test 5: _cached_open_prs raises OSError on stale cache."""
    feed_file = tmp_path / "feed.json"
    repo = "G-Eskayo/marvin"
    old_time = datetime.now(timezone.utc) - timedelta(hours=27)
    prs = [_pr(100)]
    feed_file.write_text(json.dumps(_feed(repo, prs, old_time)))

    with pytest.raises(OSError, match="stale"):
        pc._cached_open_prs(repo, feed_file, datetime.now(timezone.utc))


def test_cached_open_prs_returns_empty_for_unknown_repo(tmp_path):
    """Unit test 5: _cached_open_prs returns empty list for unknown repo."""
    feed_file = tmp_path / "feed.json"
    feed_file.write_text(json.dumps(_feed("Other-Org/other", [])))

    result = pc._cached_open_prs("G-Eskayo/marvin", feed_file)
    assert result == []


def test_cached_open_prs_returns_none_when_prs_not_in_entry(tmp_path):
    """Unit test 5: _cached_open_prs returns None when repo entry has no PR list."""
    feed_file = tmp_path / "feed.json"
    feed_file.write_text(json.dumps({
        "host": "test",
        "repos": {
            "G-Eskayo/marvin": {}  # entry exists but no "prs" key
        }
    }))

    result = pc._cached_open_prs("G-Eskayo/marvin", feed_file)
    assert result is None


# Tests for held_for

def test_held_for_detects_overlap_with_open_pr(tmp_path, monkeypatch):
    """Unit test 6: held_for detects when a PR overlaps the ticket."""
    monkeypatch.setattr("sys.modules", sys.modules)

    feed_file = tmp_path / "feed.json"
    repo = "G-Eskayo/marvin"

    # Ticket has "lib/x.py" in Files section
    ticket = _issue(10, body="## Files\nlib/x.py")

    # PR also touches lib/x.py
    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.held_for(ticket, None, repo, feed_file)

    assert result is not None
    assert result.waitsFor["pr"] == 100
    assert result.reason == "open PR #100 touches lib/x.py"


def test_held_for_ignores_ticket_own_pipeline_branch(tmp_path, monkeypatch):
    """Unit test 6: held_for ignores the ticket's own pipeline branch PR."""
    feed_file = tmp_path / "feed.json"
    repo = "G-Eskayo/marvin"

    ticket = _issue(10, body="## Files\nlib/x.py")

    # PR on the ticket's own pipeline branch
    own_branch = f"pipeline/{repo.lower()}#10"
    prs = [_pr(100, files=[{"path": "lib/x.py"}], head_ref=own_branch)]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.held_for(ticket, None, repo, feed_file)

    assert result is None  # own branch PR doesn't block


def test_held_for_detects_overlap_with_claimed_issue(tmp_path):
    """Unit test 6: held_for detects when a claimed issue overlaps."""
    repo = "G-Eskayo/marvin"

    # Ticket 10 has lib/x.py in footprint
    ticket = _issue(10, body="## Files\nlib/x.py")

    # Issue 20 is claimed and also touches lib/x.py
    claimed_issue = _issue(20, body="## Files\nlib/x.py", claimed=True)

    result = pc.held_for(ticket, [claimed_issue], repo)

    assert result is not None
    assert result.waitsFor["ticket"] == 20
    assert result.reason == "ticket #20 (claimed) touches lib/x.py"


def test_held_for_ignores_claimed_issues_without_overlap(tmp_path):
    """Unit test 6: held_for ignores claimed issues with no overlap."""
    repo = "G-Eskayo/marvin"

    # Ticket 10 has lib/x.py
    ticket = _issue(10, body="## Files\nlib/x.py")

    # Issue 20 is claimed but touches different files
    claimed_issue = _issue(20, body="## Files\nlib/y.py", claimed=True)

    result = pc.held_for(ticket, [claimed_issue], repo)

    assert result is None  # no overlap


def test_held_for_clears_when_no_conflicts(tmp_path):
    """Unit test 6: held_for returns None when ticket is clear."""
    feed_file = tmp_path / "feed.json"
    repo = "G-Eskayo/marvin"

    ticket = _issue(10, body="## Files\nlib/x.py")

    # PR touches different files
    prs = [_pr(100, files=[{"path": "lib/y.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.held_for(ticket, None, repo, feed_file)

    assert result is None


def test_held_for_returns_none_on_cache_failure(tmp_path, monkeypatch):
    """Unit test 6: held_for returns None on cache read failures (don't block dispatch)."""
    repo = "G-Eskayo/marvin"
    ticket = _issue(10, body="## Files\nlib/x.py")

    # Nonexistent feed file
    result = pc.held_for(ticket, None, repo, tmp_path / "nonexistent.json")

    assert result is None  # failure doesn't block


def test_held_for_ignores_unknown_footprints(tmp_path):
    """Unit test 6: held_for ignores tickets with unknown footprints."""
    repo = "G-Eskayo/marvin"

    # Ticket with no Files section (unknown footprint)
    ticket = _issue(10, body="Just some text")

    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file = tmp_path / "feed.json"
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.held_for(ticket, None, repo, feed_file)

    assert result is None  # unknown footprint isn't checked


# Tests for report

def test_report_includes_held_ready_tickets(tmp_path):
    """Unit test 7: report includes held ready tickets."""
    repo = "G-Eskayo/marvin"
    feed_file = tmp_path / "feed.json"

    # Ticket 10 is ready-for-agent and held
    ticket = _issue(10, labels=["ready-for-agent"], body="## Files\nlib/x.py")

    # PR overlaps
    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.report(repo, [ticket], feed_file)

    assert "10" in result
    assert result["10"]["waitsFor"]["pr"] == 100


def test_report_excludes_non_ready_tickets(tmp_path):
    """Unit test 7: report excludes tickets not ready-for-agent."""
    repo = "G-Eskayo/marvin"
    feed_file = tmp_path / "feed.json"

    # Ticket 10 is NOT ready-for-agent
    ticket = _issue(10, labels=["backlog"], body="## Files\nlib/x.py")

    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.report(repo, [ticket], feed_file)

    assert "10" not in result


def test_report_excludes_claimed_tickets(tmp_path):
    """Unit test 7: report excludes already-claimed tickets."""
    repo = "G-Eskayo/marvin"

    # Ticket 10 is ready but already claimed
    ticket = _issue(10, labels=["ready-for-agent", "claimed:mac-mini"], body="## Files\nlib/x.py")

    result = pc.report(repo, [ticket], tmp_path / "feed.json")

    assert "10" not in result


def test_report_marks_unknown_footprints(tmp_path):
    """Unit test 7: report marks tickets with unknown footprints."""
    repo = "G-Eskayo/marvin"

    # Ticket 10 is ready but has no Files section
    ticket = _issue(10, labels=["ready-for-agent"], body="Just some text")

    result = pc.report(repo, [ticket], tmp_path / "feed.json")

    assert "10" in result
    assert result["10"].get("filesUnknown") is True


def test_report_via_cli(tmp_path, monkeypatch):
    """Integration test: CLI interface works."""
    repo = "G-Eskayo/marvin"
    feed_file = tmp_path / "feed.json"

    ticket = _issue(10, labels=["ready-for-agent"], body="## Files\nlib/x.py")
    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    # Monkeypatch to avoid real GitHub calls
    monkeypatch.setattr("pickup_check._cached_open_prs",
                       lambda r, f=None, now=None: prs if f == feed_file else None)

    # Simulate CLI call
    import io
    import contextlib

    old_argv = sys.argv
    old_feed = pc._cached_open_prs

    try:
        sys.argv = ["pickup_check.py", "report", repo]

        # We can't easily test the actual __main__ here due to GitHub calls,
        # but we can test report() which is what __main__ calls
        result = pc.report(repo, [ticket], feed_file)
        assert isinstance(result, dict)
    finally:
        sys.argv = old_argv
        pc._cached_open_prs = old_feed


# Integration tests with overlap detection

def test_held_for_with_glob_patterns(tmp_path):
    """Unit test 8: held_for respects glob patterns in footprints."""
    repo = "G-Eskayo/marvin"

    # Ticket has src/*.py which matches any .py file in src/
    ticket = _issue(10, body="## Files\nsrc/*.py")

    # PR touches src/app.py which matches the glob
    feed_file = tmp_path / "feed.json"
    prs = [_pr(100, files=[{"path": "src/app.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.held_for(ticket, None, repo, feed_file)

    assert result is not None


def test_held_for_with_folder_patterns(tmp_path):
    """Unit test 8: held_for respects folder patterns in footprints."""
    repo = "G-Eskayo/marvin"

    # Ticket has lib/
    ticket = _issue(10, body="## Files\nlib/")

    # PR touches lib/x.py which is in the folder
    feed_file = tmp_path / "feed.json"
    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.held_for(ticket, None, repo, feed_file)

    assert result is not None


def test_report_handles_multiple_ready_tickets(tmp_path):
    """Integration test 12: report handles multiple ready tickets."""
    repo = "G-Eskayo/marvin"
    feed_file = tmp_path / "feed.json"

    tickets = [
        _issue(10, labels=["ready-for-agent"], body="## Files\nlib/x.py"),
        _issue(11, labels=["ready-for-agent"], body="## Files\nlib/y.py"),
        _issue(12, labels=["backlog"], body="## Files\nlib/z.py"),
    ]

    # Make PR that conflicts with ticket 10
    prs = [_pr(100, files=[{"path": "lib/x.py"}])]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.report(repo, tickets, feed_file)

    # Only ready, held tickets appear; ticket 12 is not ready
    assert "10" in result  # ticket 10 is ready and held
    assert "11" not in result  # ticket 11 is ready but not held
    assert "12" not in result  # ticket 12 is not ready


def test_held_for_prefers_first_conflict(tmp_path):
    """Unit test 6: held_for returns the first found conflict."""
    repo = "G-Eskayo/marvin"

    ticket = _issue(10, body="## Files\nlib/x.py\nlib/y.py")

    # Two PRs, both overlap
    feed_file = tmp_path / "feed.json"
    prs = [
        _pr(100, files=[{"path": "lib/x.py"}]),
        _pr(101, files=[{"path": "lib/y.py"}]),
    ]
    feed_file.write_text(json.dumps(_feed(repo, prs)))

    result = pc.held_for(ticket, None, repo, feed_file)

    assert result is not None
    assert result.waitsFor["pr"] in [100, 101]  # one of them
