"""Stuck sweep: identify and fix items stuck in progress.

Port of next_step.js's stuck classification to Python, plus repair actions.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import stuck_sweep as ss  # noqa: E402

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=timezone.utc)
NOW_MS = NOW.timestamp() * 1000


@pytest.fixture
def sample_ticket():
    """A basic ticket structure."""
    return {
        "repo": "G-Eskayo/marvin",
        "number": 1298,
        "title": "Stuck sweep feature",
        "labels": ["p1"],
        "createdAt": "2026-12-01T10:00:00Z",
        "updatedAt": "2026-12-06T11:00:00Z",
        "column": "ready",
        "reason": ""
    }


@pytest.fixture
def sample_pr():
    """A basic PR structure."""
    return {
        "repo": "G-Eskayo/marvin",
        "number": 1299,
        "title": "Implement stuck sweep",
        "createdAt": "2026-12-02T10:00:00Z",
        "mergeQueue": None
    }


def test_keyOf_formats_repo_number_pair():
    assert ss.keyOf("G-Eskayo/marvin", 1298) == "G-Eskayo/marvin#1298"
    assert ss.keyOf(None, 100) == "G-Eskayo/marvin#100"


def test_ms_to_timestamp_converts_epoch_ms_to_datetime():
    ms = NOW_MS
    result = ss.ms_to_timestamp(ms)
    assert result is not None
    assert abs((result - NOW).total_seconds()) < 1


def test_ms_to_timestamp_handles_none():
    assert ss.ms_to_timestamp(None) is None


def test_last_event_time_reads_timestamp_field():
    events = [
        {"stage": "claimed", "timestamp": "2026-12-06T11:00:00Z"},
        {"stage": "planning", "timestamp": "2026-12-06T11:30:00Z"}
    ]
    result = ss.last_event_time(events)
    assert result is not None
    assert result.hour == 11
    assert result.minute == 30


def test_last_event_time_reads_t_field_as_alternative():
    events = [
        {"stage": "claimed", "t": "2026-12-06T11:00:00Z"}
    ]
    result = ss.last_event_time(events)
    assert result is not None


def test_last_event_time_returns_none_for_empty_list():
    assert ss.last_event_time([]) is None


def test_run_start_prefers_claimed_event():
    events = [
        {"stage": "claimed", "timestamp": "2026-12-06T10:00:00Z"},
        {"stage": "planning", "timestamp": "2026-12-06T10:30:00Z"}
    ]
    result = ss.run_start(events)
    assert result is not None
    assert result.hour == 10
    assert result.minute == 0


def test_run_start_falls_back_to_first_event():
    events = [
        {"stage": "planning", "timestamp": "2026-12-06T10:00:00Z"}
    ]
    result = ss.run_start(events)
    assert result is not None
    assert result.hour == 10


def test_classify_cause_identifies_dead_claim_no_slots(tmp_path, monkeypatch):
    """When a claimed machine has no slots in use, it's a dead claim."""
    monkeypatch.setattr(
        ss.dc, "slots_in_use",
        lambda m: []  # No active tasks
    )
    item = {
        "type": "ticket",
        "number": 100,
        "labels": ["claimed:mac-mini-1"]
    }
    cause, detail = ss.classify_cause(item)
    assert cause == "dead_claim"
    assert "mac-mini-1" in detail


def test_classify_cause_identifies_transient_failure():
    """A transient failure signature triggers the transient cause."""
    item = {"type": "ticket", "number": 100}
    cause, detail = ss.classify_cause(
        item,
        last_failure_detail="Simulator produced no result after 3 retries"
    )
    assert cause == "transient"
    assert "transient" in detail.lower()


def test_classify_cause_identifies_needs_rebuild_pr():
    """A PR with needs-rebuild reason gets that classification."""
    item = {
        "type": "pr",
        "number": 200,
        "merge_queue": {"reason": "PR needs a rebuild per the queue"}
    }
    cause, detail = ss.classify_cause(item)
    assert cause == "needs_rebuild"


def test_classify_cause_returns_other_as_default():
    """When no special classification applies."""
    item = {"type": "ticket", "number": 100}
    cause, detail = ss.classify_cause(item)
    assert cause == "other"


def test_build_stuck_list_identifies_owner_decisions_stuck(sample_ticket):
    """Ticket with owner-decisions label (not held) is stuck."""
    sample_ticket["labels"] = ["owner-decisions"]
    sources = {
        "tickets": [sample_ticket],
        "prs": [],
        "running": [],
        "queue": [],
        "events": {}
    }
    stuck = ss.build_stuck_list(sources, {"now": NOW})
    assert len(stuck) == 1
    assert stuck[0]["reason"] == "owner-decisions not acted on"


def test_build_stuck_list_ignores_held_owner_decisions():
    """Owner-decisions with hold label is not stuck."""
    ticket = {
        "repo": "G-Eskayo/marvin",
        "number": 100,
        "labels": ["owner-decisions", "hold"],
        "title": "Held ticket",
        "column": "ready"
    }
    sources = {
        "tickets": [ticket],
        "prs": [],
        "running": [],
        "queue": [],
        "events": {}
    }
    stuck = ss.build_stuck_list(sources, {"now": NOW})
    assert len(stuck) == 0


def test_build_stuck_list_identifies_no_rebuild_pr():
    """PR with needs-rebuild reason is stuck."""
    pr = {
        "repo": "G-Eskayo/marvin",
        "number": 200,
        "title": "Some PR",
        "createdAt": "2026-12-01T00:00:00Z",
        "mergeQueue": {"reason": "PR needs a rebuild per merge queue"}
    }
    sources = {
        "tickets": [],
        "prs": [pr],
        "running": [],
        "queue": [],
        "events": {}
    }
    stuck = ss.build_stuck_list(sources, {"now": NOW})
    assert len(stuck) == 1
    assert stuck[0]["type"] == "pr"
    assert stuck[0]["cause"] == "needs_rebuild"


def test_build_stuck_list_empty_sources_returns_empty_list():
    """Empty sources returns no stuck items."""
    sources = {
        "tickets": [],
        "prs": [],
        "running": [],
        "queue": [],
        "events": {}
    }
    stuck = ss.build_stuck_list(sources, {"now": NOW})
    assert len(stuck) == 0
