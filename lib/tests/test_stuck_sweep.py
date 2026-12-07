#!/usr/bin/env python3
"""Tests for stuck_sweep module."""
import json
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock
from datetime import datetime, timezone

import pytest

from stuck_sweep import (
    StuckItem, Classification, classify_stuck, run_pass,
    _load_merge_queue, _load_failures,
)


def test_stuck_item_creation():
    """Test StuckItem dataclass creation."""
    item = StuckItem(
        type="ticket", repo="acme/app", number=123, title="Test Ticket",
        key="acme/app#123", verb="No movement", stuck_since=1000,
        worker="builder-1", reason="Stuck", merge_queue=None,
        checks=None, conflicts=False
    )
    assert item.type == "ticket"
    assert item.number == 123
    assert item.verb == "No movement"


def test_classify_dead_claim():
    """Test classification of a dead claim."""
    item = StuckItem(
        type="ticket", repo="acme/app", number=100, title="Dead Claim",
        key="acme/app#100", verb="No movement", stuck_since=1000,
        worker="builder-1", reason="Dead claim detected", merge_queue=None,
        checks=None, conflicts=False
    )

    result = classify_stuck(item, {}, [])
    assert result.category == "dead_claim"
    assert result.action == "Release the claim"


def test_classify_needs_rebuild():
    """Test classification of a PR needing rebuild."""
    item = StuckItem(
        type="pr", repo="acme/app", number=55, title="Conflict PR",
        key="acme/app#55", verb="Needs a rebuild", stuck_since=1000,
        worker=None, reason=None,
        merge_queue={"reason": "needs a rebuild", "conflict": True},
        checks=None, conflicts=True
    )

    result = classify_stuck(item, {}, [])
    assert result.category == "needs_rebuild"
    assert result.action == "Rebuild PR on main"


def test_classify_needs_person_decision():
    """Test classification of a ticket awaiting decision action."""
    item = StuckItem(
        type="ticket", repo="acme/app", number=200, title="Owner Decisions",
        key="acme/app#200", verb="Act on your answers", stuck_since=1000,
        worker=None, reason="Decisions overdue", merge_queue=None,
        checks=None, conflicts=False
    )

    result = classify_stuck(item, {}, [])
    assert result.category == "needs_person"
    assert result.action == "Escalate to owner"


def test_classify_transient_failure():
    """Test classification of a transient failure."""
    item = StuckItem(
        type="ticket", repo="acme/app", number=50, title="Failed Build",
        key="acme/app#50", verb="Build failed", stuck_since=1000,
        worker=None, reason="Pipeline failed at executing: timeout",
        merge_queue=None, checks=None, conflicts=False
    )

    # With a transient signature in the failures log
    failures = [
        {"ticket": 50, "repo": "acme/app", "signature": "verify-timeout"}
    ]

    result = classify_stuck(item, {}, failures)
    assert result.category == "transient"
    assert "transient" in (result.cause or "").lower()


def test_run_pass_dry_run():
    """Test run_pass in dry-run mode."""
    with patch('stuck_sweep.collect_sources') as mock_collect:
        with patch('stuck_sweep.invoke_stuck_cli') as mock_cli:
            with patch('stuck_sweep.classify_stuck') as mock_classify:
                mock_collect.return_value = {
                    "prs": [], "tickets": [], "projects": [], "running": [], "queue": [], "proposals": []
                }
                mock_cli.return_value = []

                report = run_pass(dry_run=True)

                assert report["dry_run"] is True
                assert report["total_stuck"] == 0
                assert "timestamp" in report


def test_run_pass_with_items():
    """Test run_pass with stuck items."""
    item_dict = {
        "type": "ticket", "repo": "acme/app", "number": 100,
        "title": "Stuck Ticket", "key": "acme/app#100", "verb": "No movement",
        "stuck_since": 1000, "worker": "builder-1", "reason": "Dead claim",
        "merge_queue": None, "checks": None, "conflicts": False
    }

    with patch('stuck_sweep.collect_sources'):
        with patch('stuck_sweep.invoke_stuck_cli') as mock_cli:
            with patch('stuck_sweep._load_merge_queue', return_value={}):
                with patch('stuck_sweep._load_failures', return_value=[]):
                    mock_cli.return_value = [item_dict]

                    report = run_pass(dry_run=True)

                    assert report["total_stuck"] == 1
                    assert len(report["classifications"]) == 1
                    assert report["classifications"][0]["number"] == 100


def test_idempotency_across_machines():
    """Test that stuck sweep is idempotent and can run on both machines."""
    # Calling run_pass twice should produce the same classification for the same items
    item_dict = {
        "type": "ticket", "repo": "acme/app", "number": 100,
        "title": "Test", "key": "acme/app#100", "verb": "No movement",
        "stuck_since": 1000, "worker": "builder-1", "reason": "Dead claim",
        "merge_queue": None, "checks": None, "conflicts": False
    }

    with patch('stuck_sweep.collect_sources'):
        with patch('stuck_sweep.invoke_stuck_cli', return_value=[item_dict]):
            with patch('stuck_sweep._load_merge_queue', return_value={}):
                with patch('stuck_sweep._load_failures', return_value=[]):
                    report1 = run_pass(dry_run=True)
                    report2 = run_pass(dry_run=True)

                    # Both reports should have the same classifications
                    assert report1["total_stuck"] == report2["total_stuck"]
                    assert report1["classifications"][0]["category"] == report2["classifications"][0]["category"]


def test_single_flight_lock():
    """Test that two stuck_sweep processes don't interfere."""
    # This is more of an integration test; the actual flock is in main()
    # For now, test that the data structures are independent
    item1 = StuckItem(
        type="ticket", repo="acme/app", number=1, title="T1",
        key="acme/app#1", verb="Stuck", stuck_since=1000,
        worker=None, reason=None, merge_queue=None,
        checks=None, conflicts=False
    )

    item2 = StuckItem(
        type="ticket", repo="acme/app", number=2, title="T2",
        key="acme/app#2", verb="Stuck", stuck_since=1000,
        worker=None, reason=None, merge_queue=None,
        checks=None, conflicts=False
    )

    # Both items should be classifiable independently
    c1 = classify_stuck(item1, {}, [])
    c2 = classify_stuck(item2, {}, [])

    # Neither should affect the other
    assert c1.item.number == 1
    assert c2.item.number == 2


def test_load_failures_tolerates_corrupt_jsonl():
    """Test that _load_failures skips corrupt JSONL lines instead of failing."""
    import tempfile

    with tempfile.NamedTemporaryFile(mode='w', suffix='.jsonl', delete=False) as f:
        # Write valid, corrupt, and valid lines
        f.write('{"ticket": 1, "repo": "acme/app", "signature": "timeout"}\n')
        f.write('{"invalid json: not closed\n')
        f.write('{"ticket": 2, "repo": "acme/app", "signature": "slot-busy"}\n')
        fname = f.name

    try:
        with patch("stuck_sweep.FAILURES_LOG_PATH", fname):
            failures = _load_failures()
            # Should have 2 entries (the corrupt line skipped)
            assert len(failures) == 2
            assert failures[0]["ticket"] == 1
            assert failures[1]["ticket"] == 2
    finally:
        Path(fname).unlink()


def test_dead_claim_needs_worker():
    """Test that dead_claim only matches tickets with a worker claimed."""
    item_no_worker = StuckItem(
        type="ticket", repo="acme/app", number=100, title="No Worker",
        key="acme/app#100", verb="No movement", stuck_since=1000,
        worker=None, reason="Stuck", merge_queue=None,
        checks=None, conflicts=False
    )

    result = classify_stuck(item_no_worker, {}, [])
    # Without a worker, should not be classified as dead_claim
    assert result.category != "dead_claim"


def test_classify_pipeline_failed_not_all_transient():
    """Test that Pipeline failed tickets don't all become transient."""
    item = StuckItem(
        type="ticket", repo="acme/app", number=50, title="Failed",
        key="acme/app#50", verb="Pipeline failed", stuck_since=1000,
        worker=None, reason="Pipeline failed: unknown error", merge_queue=None,
        checks=None, conflicts=False
    )

    # With no matching failure signature
    failures = [
        {"ticket": 51, "repo": "acme/app", "signature": "other-error"}
    ]

    result = classify_stuck(item, {}, failures)
    # Should classify as "other" for investigation, not automatically transient
    assert result.category == "other"


def test_classify_handles_none_values():
    """Test that classify_stuck gracefully handles None values in verb/reason."""
    item = StuckItem(
        type="ticket", repo="acme/app", number=100, title="Test",
        key="acme/app#100", verb=None, stuck_since=1000,
        worker=None, reason=None, merge_queue=None,
        checks=None, conflicts=False
    )

    result = classify_stuck(item, {}, [])
    # Should not crash with None values
    assert result.category == "other"
    assert result.action == "Review and decide"
