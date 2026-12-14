"""Pickup holds (PRD #1676): skip a ready-for-agent ticket if it overlaps with open work.

    ~/.agents/venv/bin/python -m pytest lib/tests/test_pickup_check.py -v
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import footprint
import main_red
import owner_decisions
import pickup_check


def _ticket(number: int, body: str, labels: list[str] | None = None) -> dict:
    return {
        "number": number,
        "body": body,
        "labels": [{"name": l} for l in (labels or [])] if labels else [],
    }


def _pr(number: int, branch: str, files: list[str] | None = None) -> dict:
    return {
        "number": number,
        "headRefName": branch,
        "files": files or [],
    }


def _make_feed(repo: str, prs: list[dict], now: datetime) -> dict:
    return {
        "host": "mac-mini",
        "repos": {
            repo: {
                "prs": {
                    "at": now.timestamp() * 1000,
                    "value": prs,
                }
            }
        }
    }


# ── _cached_open_prs tests ──────────────────────────────────────────────

def test_cached_open_prs_reads_prs_from_feed(tmp_path):
    """Read PRs from the cached feed for a repo."""
    now = datetime.now(timezone.utc)
    feed = _make_feed("G-Eskayo/marvin", [_pr(1, "feature/x", ["lib/a.py"])], now)
    feed_file = tmp_path / "feed.json"
    feed_file.write_text(json.dumps(feed))

    prs = pickup_check._cached_open_prs("G-Eskayo/marvin", feed_file, now)
    assert len(prs) == 1
    assert prs[0]["number"] == 1


def test_cached_open_prs_raises_on_missing_feed(tmp_path):
    """Raise OSError when feed file doesn't exist."""
    with pytest.raises(OSError, match="no PR cache"):
        pickup_check._cached_open_prs("G-Eskayo/marvin", tmp_path / "missing.json")


def test_cached_open_prs_raises_on_malformed_feed(tmp_path):
    """Raise OSError when feed is not valid JSON."""
    feed_file = tmp_path / "feed.json"
    feed_file.write_text("not json")
    with pytest.raises(OSError, match="can't read"):
        pickup_check._cached_open_prs("G-Eskayo/marvin", feed_file)


def test_cached_open_prs_raises_on_stale_feed(tmp_path):
    """Raise OSError when feed data is older than FEED_MAX_AGE_H."""
    old_time = datetime.now(timezone.utc) - timedelta(hours=27)
    feed = _make_feed("G-Eskayo/marvin", [], old_time)
    feed_file = tmp_path / "feed.json"
    feed_file.write_text(json.dumps(feed))

    now = datetime.now(timezone.utc)
    with pytest.raises(OSError, match="stale"):
        pickup_check._cached_open_prs("G-Eskayo/marvin", feed_file, now)


# ── held_for tests ──────────────────────────────────────────────────

def test_held_for_skips_main_red_tickets():
    """Never hold main-red tickets; they have priority."""
    ticket = _ticket(1, "## Files\n- lib/a.py", [main_red.LABEL])
    assert pickup_check.held_for(ticket) is None


def test_held_for_skips_owner_decisions_tickets():
    """Never hold owner-decisions tickets; they need a person."""
    ticket = _ticket(1, "## Files\n- lib/a.py", [owner_decisions.FOLLOWUP_LABEL])
    assert pickup_check.held_for(ticket) is None


def test_held_for_returns_none_on_unknown_footprint():
    """Return None if the ticket's footprint is unknown (can't check for conflicts)."""
    ticket = _ticket(1, "No files section")
    assert pickup_check.held_for(ticket) is None


def test_held_for_detects_overlap_with_open_pr(tmp_path):
    """Return HoldReason when ticket overlaps with an open PR."""
    now = datetime.now(timezone.utc)
    pr = _pr(5, "pipeline/feature#555", ["lib/a.py", "lib/b.py"])
    feed = _make_feed("G-Eskayo/marvin", [pr], now)
    feed_file = tmp_path / "feed.json"
    feed_file.write_text(json.dumps(feed))

    ticket = _ticket(1, "## Files\n- lib/a.py\n- config/x.json")
    hold = pickup_check.held_for(ticket, repo="G-Eskayo/marvin", feed_path=feed_file, now=now)

    assert hold is not None
    assert hold.waitsFor == {"repo": "G-Eskayo/marvin", "pr": 5}
    assert "waits for PR #5" in hold.reason


def test_held_for_excludes_ticket_own_branch():
    """Don't hold on a PR that's on the ticket's own pipeline branch."""
    now = datetime.now(timezone.utc)
    # PR on pipeline/g-eskayo/marvin#1 (the ticket's own branch)
    pr = _pr(5, "pipeline/g-eskayo/marvin#1", ["lib/a.py"])
    feed = _make_feed("G-Eskayo/marvin", [pr], now)

    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(feed, f)
        feed_file = Path(f.name)

    try:
        ticket = _ticket(1, "## Files\n- lib/a.py")
        with patch("sandbox_orchestration._branch_for", return_value="pipeline/g-eskayo/marvin#1"):
            hold = pickup_check.held_for(ticket, repo="G-Eskayo/marvin", feed_path=feed_file, now=now)
            assert hold is None
    finally:
        feed_file.unlink()


def test_held_for_detects_overlap_with_claimed_issue(tmp_path):
    """Return HoldReason when ticket overlaps with a claimed issue."""
    now = datetime.now(timezone.utc)
    feed = _make_feed("G-Eskayo/marvin", [], now)
    feed_file = tmp_path / "feed.json"
    feed_file.write_text(json.dumps(feed))

    ticket1 = _ticket(1, "## Files\n- lib/a.py")
    ticket2 = _ticket(2, "## Files\n- lib/a.py\n- lib/b.py", ["claimed:mac-mini"])

    hold = pickup_check.held_for(ticket1, issues=[ticket1, ticket2], repo="G-Eskayo/marvin", feed_path=feed_file, now=now)

    assert hold is not None
    assert hold.waitsFor == {"repo": "G-Eskayo/marvin", "ticket": 2}
    assert "waits for #2" in hold.reason


def test_held_for_ignores_unclaimed_issues():
    """Don't hold on issues without claimed: label."""
    now = datetime.now(timezone.utc)
    feed = _make_feed("G-Eskayo/marvin", [], now)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(feed, f)
        feed_file = Path(f.name)

    try:
        ticket1 = _ticket(1, "## Files\n- lib/a.py")
        ticket2 = _ticket(2, "## Files\n- lib/a.py", ["ready-for-agent"])  # not claimed:*

        hold = pickup_check.held_for(ticket1, issues=[ticket1, ticket2], repo="G-Eskayo/marvin", feed_path=feed_file, now=now)
        assert hold is None
    finally:
        feed_file.unlink()


def test_held_for_ignores_the_ticket_itself_in_claimed_issues():
    """Don't hold a ticket on its own claimed state (self-reference)."""
    now = datetime.now(timezone.utc)
    feed = _make_feed("G-Eskayo/marvin", [], now)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(feed, f)
        feed_file = Path(f.name)

    try:
        ticket = _ticket(1, "## Files\n- lib/a.py", ["claimed:mac-mini"])

        hold = pickup_check.held_for(ticket, issues=[ticket], repo="G-Eskayo/marvin", feed_path=feed_file, now=now)
        assert hold is None
    finally:
        feed_file.unlink()


def test_held_for_degrades_gracefully_on_feed_error():
    """Return None if the feed can't be read (never stall the scan)."""
    ticket = _ticket(1, "## Files\n- lib/a.py")
    # Provide a path that doesn't exist
    hold = pickup_check.held_for(ticket, repo="G-Eskayo/marvin", feed_path=Path("/nonexistent/feed.json"))
    assert hold is None


# ── report tests ────────────────────────────────────────────────────

def test_report_returns_empty_dict_on_no_issues():
    """Return empty dict when no issues are provided."""
    result = pickup_check.report("G-Eskayo/marvin", issues=[])
    assert result == {}


def test_report_ignores_non_ready_for_agent_tickets():
    """Only check ready-for-agent tickets."""
    now = datetime.now(timezone.utc)
    feed = _make_feed("G-Eskayo/marvin", [], now)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(feed, f)
        feed_file = Path(f.name)

    try:
        ticket = _ticket(1, "## Files\n- lib/a.py", ["backlog"])
        result = pickup_check.report("G-Eskayo/marvin", [ticket], feed_file, now)
        assert result == {}
    finally:
        feed_file.unlink()


def test_report_includes_held_tickets():
    """Include held tickets in the report with their reasons."""
    now = datetime.now(timezone.utc)
    pr = _pr(5, "pipeline/feature#555", ["lib/a.py"])
    feed = _make_feed("G-Eskayo/marvin", [pr], now)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(feed, f)
        feed_file = Path(f.name)

    try:
        ticket = _ticket(1, "## Files\n- lib/a.py", ["ready-for-agent"])
        result = pickup_check.report("G-Eskayo/marvin", [ticket], feed_file, now)

        assert "1" in result
        assert "waitsFor" in result["1"]
        assert result["1"]["waitsFor"]["pr"] == 5
    finally:
        feed_file.unlink()


def test_report_marks_unknown_footprints():
    """Mark tickets with unknown footprints as filesUnknown in the report."""
    now = datetime.now(timezone.utc)
    feed = _make_feed("G-Eskayo/marvin", [], now)
    with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
        json.dump(feed, f)
        feed_file = Path(f.name)

    try:
        ticket = _ticket(1, "No files section", ["ready-for-agent"])
        result = pickup_check.report("G-Eskayo/marvin", [ticket], feed_file, now)

        assert "1" in result
        assert result["1"].get("filesUnknown") is True
    finally:
        feed_file.unlink()
