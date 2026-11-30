"""Tests for pipeline_purpose.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_pipeline_purpose.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import pipeline_purpose as pp  # noqa: E402
import ticket_stages as ts  # noqa: E402


@pytest.fixture
def tmp_home(tmp_path, monkeypatch):
    """Fixture to replace HOME with a temp directory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


@pytest.fixture
def stages_dir(tmp_home):
    """Fixture to set up a stages directory."""
    d = tmp_home / ".claude" / "logs" / "ticket-stages"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── _last_pr_at ──────────────────────────────────────────────────────────

def test_last_pr_at_returns_none_when_no_stages_dir(tmp_home, monkeypatch):
    """When STAGES_DIR doesn't exist, return None."""
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_home / "nonexistent")
    result = pp._last_pr_at("G-Eskayo/marvin", "mac-mini-1")
    assert result is None


def test_last_pr_at_returns_none_when_no_matching_events(tmp_home, monkeypatch, stages_dir):
    """When no PR events exist for the repo/machine, return None."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    # Create a stage file with only failed events
    stage_file = stages_dir / "g-eskayo__marvin-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "executing", "status": "failed", "machine": "mac-mini-1", "timestamp": "2026-10-29T10:00:00+00:00"}
    ]))
    result = pp._last_pr_at("G-Eskayo/marvin", "mac-mini-1")
    assert result is None


def test_last_pr_at_returns_latest_pr_timestamp(tmp_home, monkeypatch, stages_dir):
    """Return the timestamp of the most recent 'done' event with a PR detail."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"

    pr_time_1 = datetime(2026, 10, 29, 10, 0, 0, tzinfo=timezone.utc)
    pr_time_2 = datetime(2026, 10, 29, 12, 0, 0, tzinfo=timezone.utc)

    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": pr_time_1.isoformat(), "detail": "PR raised: https://github.com/...#1"},
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": pr_time_2.isoformat(), "detail": "PR raised: https://github.com/...#2"},
    ]))
    result = pp._last_pr_at("G-Eskayo/marvin", "mac-mini-1")
    assert result == pr_time_2


def test_last_pr_at_ignores_other_machines(tmp_home, monkeypatch, stages_dir):
    """Only return PRs from the specified machine."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"

    pr_time = datetime(2026, 10, 29, 10, 0, 0, tzinfo=timezone.utc)

    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "macbook-pro-1",
         "timestamp": pr_time.isoformat(), "detail": "PR raised: https://github.com/...#1"},
    ]))
    result = pp._last_pr_at("G-Eskayo/marvin", "mac-mini-1")
    assert result is None


# ── _recent_failures ─────────────────────────────────────────────────────

def test_recent_failures_returns_empty_when_no_stages_dir(tmp_home, monkeypatch):
    """When STAGES_DIR doesn't exist, return empty list."""
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_home / "nonexistent")
    now = datetime.now(timezone.utc)
    result = pp._recent_failures("G-Eskayo/marvin", "mac-mini-1", now=now)
    assert result == []


def test_recent_failures_returns_latest_n_failures(tmp_home, monkeypatch, stages_dir):
    """Return the most recent n failures, newest first."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"

    fail_time_1 = datetime(2026, 10, 29, 10, 0, 0, tzinfo=timezone.utc)
    fail_time_2 = datetime(2026, 10, 29, 11, 0, 0, tzinfo=timezone.utc)
    fail_time_3 = datetime(2026, 10, 29, 12, 0, 0, tzinfo=timezone.utc)

    stage_file.write_text(json.dumps([
        {"stage": "executing", "status": "failed", "machine": "mac-mini-1",
         "timestamp": fail_time_1.isoformat(), "detail": "timeout"},
        {"stage": "verifying", "status": "failed", "machine": "mac-mini-1",
         "timestamp": fail_time_2.isoformat(), "detail": "test failed"},
        {"stage": "executing", "status": "failed", "machine": "mac-mini-1",
         "timestamp": fail_time_3.isoformat(), "detail": "build failed"},
    ]))
    # Use a now that's after all failures
    now = fail_time_3 + timedelta(hours=1)
    result = pp._recent_failures("G-Eskayo/marvin", "mac-mini-1", now=now, n=2)
    assert len(result) == 2
    assert result[0]["timestamp"] == fail_time_3.isoformat()
    assert result[1]["timestamp"] == fail_time_2.isoformat()


# ── _reason ──────────────────────────────────────────────────────────────

def test_reason_returns_unknown_when_no_tracked_tickets(tmp_home, monkeypatch, stages_dir):
    """When no tracked tickets exist for the repo, return 'unknown'."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    now = datetime.now(timezone.utc)
    result = pp._reason("G-Eskayo/marvin", "mac-mini-1", now, tickets=[])
    assert result == "unknown"


def test_reason_returns_no_runs_dispatched_when_tracked_but_no_stages(tmp_home, monkeypatch, stages_dir):
    """When tracked tickets exist but no stage events, return 'no run was dispatched'."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    # Stage file doesn't exist, but we pass tickets=[1] to indicate tracked tickets
    now = datetime.now(timezone.utc)
    result = pp._reason("G-Eskayo/marvin", "mac-mini-1", now, tickets=[1])
    assert result == "no run was dispatched"


def test_reason_reports_recent_failures(tmp_home, monkeypatch, stages_dir):
    """When recent failures exist, report them."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"

    fail_time = datetime(2026, 10, 29, 10, 0, 0, tzinfo=timezone.utc)
    stage_file.write_text(json.dumps([
        {"stage": "verifying", "status": "failed", "machine": "mac-mini-1",
         "timestamp": fail_time.isoformat(), "detail": "test timed out"},
    ]))

    now = datetime(2026, 10, 29, 12, 0, 0, tzinfo=timezone.utc)
    result = pp._reason("G-Eskayo/marvin", "mac-mini-1", now, tickets=[1])
    assert "verifying" in result
    assert "failed" in result.lower()


# ── _eligible_machines ───────────────────────────────────────────────────

def test_eligible_machines_returns_empty_when_no_machines_in_profile(tmp_home, monkeypatch):
    """When profile has no machines, return empty list."""
    result = pp._eligible_machines("some-repo", {})
    assert result == []

    result = pp._eligible_machines("some-repo", {"machines": []})
    assert result == []


def test_eligible_machines_returns_marvin_machines_for_home_repo(tmp_home, monkeypatch):
    """For marvin (home repo), return MARVIN_MACHINES."""
    import ticket_pipeline
    result = pp._eligible_machines("G-Eskayo/marvin", {"machines": ["something-else"]})
    assert result == list(ticket_pipeline.MARVIN_MACHINES)


def test_eligible_machines_returns_profile_machines_for_other_repos(tmp_home, monkeypatch):
    """For non-home repos, return the profile's machines list."""
    result = pp._eligible_machines("other-org/other-repo", {"machines": ["mac-1", "mac-2"]})
    assert result == ["mac-1", "mac-2"]


# ── _red_escalation ──────────────────────────────────────────────────────

def test_red_escalation_returns_false_when_no_due_data(tmp_home, monkeypatch):
    """When due_for_repo returns None, return False."""
    import ticket_agents
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: None)
    now = datetime.now(timezone.utc)
    result = pp._red_escalation("G-Eskayo/marvin", now)
    assert result is False


def test_red_escalation_returns_false_when_not_hard(tmp_home, monkeypatch):
    """When hard is not set, return False."""
    import ticket_agents
    due = (datetime.now(timezone.utc) + timedelta(days=15)).isoformat()
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: {"date": due, "hard": False})
    now = datetime.now(timezone.utc)
    result = pp._red_escalation("G-Eskayo/marvin", now)
    assert result is False


def test_red_escalation_returns_true_within_30_days_when_hard(tmp_home, monkeypatch):
    """When hard is set and due within 30 days, return True."""
    import ticket_agents
    due = (datetime.now(timezone.utc) + timedelta(days=15)).isoformat()
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: {"date": due, "hard": True})
    now = datetime.now(timezone.utc)
    result = pp._red_escalation("G-Eskayo/marvin", now)
    assert result is True


def test_red_escalation_returns_false_beyond_30_days(tmp_home, monkeypatch):
    """When hard is set but due is > 30 days away, return False."""
    import ticket_agents
    due = (datetime.now(timezone.utc) + timedelta(days=45)).isoformat()
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: {"date": due, "hard": True})
    now = datetime.now(timezone.utc)
    result = pp._red_escalation("G-Eskayo/marvin", now)
    assert result is False


# ── nudge state ──────────────────────────────────────────────────────────

def test_nudge_state_loads_and_saves(tmp_home, monkeypatch):
    """Test nudge state persistence."""
    state_path = tmp_home / ".claude" / "logs" / "pipeline-purpose-state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(pp, "_nudge_state_path", lambda: state_path)

    # Save state
    state = {"key1": {"alerted": True, "since": "2026-10-29T10:00:00+00:00"}}
    pp._save_nudge_state(state)

    # Load it back
    loaded = pp._load_nudge_state()
    assert loaded == state


def test_nudge_state_returns_empty_dict_on_missing_file(tmp_home, monkeypatch):
    """When state file doesn't exist, return empty dict."""
    state_path = tmp_home / ".claude" / "logs" / "pipeline-purpose-state.json"
    monkeypatch.setattr(pp, "_nudge_state_path", lambda: state_path)

    loaded = pp._load_nudge_state()
    assert loaded == {}


# ── check_pipeline_purpose ───────────────────────────────────────────────

def test_check_pipeline_purpose_returns_empty_when_no_repos(tmp_home, monkeypatch):
    """When no dispatchable repos, return empty list."""
    import project_profile
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: [])

    results = pp.check_pipeline_purpose()
    assert results == []


def test_check_pipeline_purpose_yellow_when_old_pr_no_escalation(tmp_home, monkeypatch, stages_dir):
    """When PR is old but no red escalation, return yellow."""
    import project_profile
    import ticket_agents
    import ticket_pipeline
    import notify

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: ["G-Eskayo/marvin"])
    monkeypatch.setattr(project_profile, "load_profile", lambda repo: {"machines": ["mac-mini-1", "macbook-pro-1"]})
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: None)
    # Mock ready count > 0
    monkeypatch.setattr(ticket_pipeline, "_unclaimed_ready_tickets", lambda repo: [{"number": 1}])
    # Mock notify
    mock_notify = Mock()
    monkeypatch.setattr(notify, "notify", mock_notify)

    # Create a PR that's > 24h old (only on mac-mini-1)
    old_pr_time = _now() - timedelta(hours=36)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": old_pr_time.isoformat(), "detail": "PR raised: ..."}
    ]))

    results = pp.check_pipeline_purpose()

    # Should alert on both machines (both are eligible for marvin)
    assert len(results) == 2
    assert all(r["severity"] == "yellow" for r in results)
    assert all("purpose:pipeline" in r["id"] for r in results)
    # notify should have been called
    assert mock_notify.call_count == 2


def test_check_pipeline_purpose_red_with_escalation(tmp_home, monkeypatch, stages_dir):
    """When PR is old and repo has red escalation, return red."""
    import project_profile
    import ticket_agents
    import ticket_pipeline
    import notify

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: ["G-Eskayo/marvin"])
    monkeypatch.setattr(project_profile, "load_profile", lambda repo: {"machines": ["mac-mini-1", "macbook-pro-1"]})
    # Mock ready count > 0
    monkeypatch.setattr(ticket_pipeline, "_unclaimed_ready_tickets", lambda repo: [{"number": 1}])
    # Mock notify
    mock_notify = Mock()
    monkeypatch.setattr(notify, "notify", mock_notify)

    # Set up red escalation
    due = (_now() + timedelta(days=15)).isoformat()
    monkeypatch.setattr(ticket_agents, "due_for_repo",
                       lambda repo: {"date": due, "hard": True})

    # Create an old PR
    old_pr_time = _now() - timedelta(hours=36)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": old_pr_time.isoformat(), "detail": "PR raised: ..."}
    ]))

    results = pp.check_pipeline_purpose()

    # Should alert on both machines with red severity
    assert len(results) == 2
    assert all(r["severity"] == "red" for r in results)


def test_check_pipeline_purpose_no_alert_when_pr_recent(tmp_home, monkeypatch, stages_dir):
    """When PR is recent (within window), no alert."""
    import project_profile
    import ticket_agents
    import ticket_pipeline
    import notify

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: ["G-Eskayo/marvin"])
    monkeypatch.setattr(project_profile, "load_profile", lambda repo: {"machines": ["mac-mini-1", "macbook-pro-1"]})
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: None)
    # Mock ready count > 0
    monkeypatch.setattr(ticket_pipeline, "_unclaimed_ready_tickets", lambda repo: [{"number": 1}])
    # Mock notify (should not be called)
    mock_notify = Mock()
    monkeypatch.setattr(notify, "notify", mock_notify)

    # Create a PR that's within the window for both machines
    recent_pr_time = _now() - timedelta(hours=12)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": recent_pr_time.isoformat(), "detail": "PR raised: ..."},
        {"stage": "done", "status": "passed", "machine": "macbook-pro-1",
         "timestamp": recent_pr_time.isoformat(), "detail": "PR raised: ..."}
    ]))

    results = pp.check_pipeline_purpose()

    assert len(results) == 0
    # notify should not be called
    assert mock_notify.call_count == 0


def test_check_pipeline_purpose_synth_mac_mini_2026_10_29_30(tmp_home, monkeypatch, stages_dir):
    """AC1: Synthetic fixture from Mac mini's 2026-10-29/30 shape."""
    import project_profile
    import ticket_agents
    import ticket_pipeline
    import notify

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: ["G-Eskayo/marvin"])
    monkeypatch.setattr(project_profile, "load_profile", lambda repo: {"machines": ["mac-mini-1", "macbook-pro-1"]})
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: None)
    # Mock ready count > 0
    monkeypatch.setattr(ticket_pipeline, "_unclaimed_ready_tickets", lambda repo: [{"number": 1}])
    # Mock notify
    mock_notify = Mock()
    monkeypatch.setattr(notify, "notify", mock_notify)

    # Synthetic: 3 consecutive verifying/failed/"timed out" events on mac-mini-1 (use recent times)
    now = _now()
    base_time = now - timedelta(hours=4)

    stage_file = stages_dir / "g-eskayo__marvin-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "verifying", "status": "failed", "machine": "mac-mini-1",
         "timestamp": base_time.isoformat(), "detail": "timed out after 60s"},
        {"stage": "verifying", "status": "failed", "machine": "mac-mini-1",
         "timestamp": (base_time + timedelta(hours=1)).isoformat(), "detail": "timed out after 60s"},
        {"stage": "verifying", "status": "failed", "machine": "mac-mini-1",
         "timestamp": (base_time + timedelta(hours=2)).isoformat(), "detail": "timed out after 60s"},
    ]))

    results = pp.check_pipeline_purpose()

    # mac-mini-1 should alert with failure reason; macbook-pro-1 with no runs
    assert len(results) == 2
    mini_result = [r for r in results if "mac-mini-1" in r["id"]][0]
    assert "failed" in mini_result["detail"].lower()
    assert "verifying" in mini_result["detail"]
    assert mini_result["severity"] == "yellow"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── Defect tests (must-fix issues from code review) ───────────────────

def test_check_pipeline_purpose_no_alert_when_ready_zero(tmp_home, monkeypatch, stages_dir):
    """DEFECT #1: check never checks ready-ticket count. Should not alert when ready=0."""
    import project_profile
    import ticket_agents
    import ticket_pipeline
    import notify

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: ["G-Eskayo/marvin"])
    monkeypatch.setattr(project_profile, "load_profile", lambda repo: {"machines": ["mac-mini-1"]})
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: None)
    # Mock ready count = 0
    monkeypatch.setattr(ticket_pipeline, "_unclaimed_ready_tickets", lambda repo: [])
    # Mock notify (should not be called)
    mock_notify = Mock()
    monkeypatch.setattr(notify, "notify", mock_notify)

    # Create an old PR (would trigger alert if ready check didn't work)
    old_pr_time = _now() - timedelta(hours=36)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": old_pr_time.isoformat(), "detail": "PR raised: ..."}
    ]))

    results = pp.check_pipeline_purpose()

    # Should NOT alert because ready_count is 0
    assert len(results) == 0, f"Expected no alerts when ready=0, got: {results}"
    # notify should not be called
    assert mock_notify.call_count == 0


def test_check_pipeline_purpose_alerts_when_ready_gt_zero_and_old_pr(tmp_home, monkeypatch, stages_dir):
    """When ready_count > 0 and PR is old, should alert."""
    import project_profile
    import ticket_agents
    import ticket_pipeline
    import notify

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: ["other-org/other-repo"])
    monkeypatch.setattr(project_profile, "load_profile", lambda repo: {"machines": ["mac-mini-1"]})
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: None)
    # Mock ready count = 1
    monkeypatch.setattr(ticket_pipeline, "_unclaimed_ready_tickets", lambda repo: [{"number": 1}])
    # Mock notify
    mock_notify = Mock()
    monkeypatch.setattr(notify, "notify", mock_notify)

    # Create an old PR
    old_pr_time = _now() - timedelta(hours=36)
    stage_file = stages_dir / "other-org__other-repo-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": old_pr_time.isoformat(), "detail": "PR raised: ..."}
    ]))

    results = pp.check_pipeline_purpose()

    # Should alert because ready > 0 and PR is old
    assert len(results) == 1
    assert results[0]["severity"] in ("yellow", "red")


def test_recent_failures_bounded_window(tmp_home, monkeypatch, stages_dir):
    """DEFECT #10: _recent_failures should bound by time window."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"

    now = datetime(2026, 10, 29, 12, 0, 0, tzinfo=timezone.utc)
    old_fail = datetime(2026, 10, 27, 10, 0, 0, tzinfo=timezone.utc)  # > 24h old
    recent_fail = datetime(2026, 10, 29, 10, 0, 0, tzinfo=timezone.utc)  # < 24h old

    stage_file.write_text(json.dumps([
        {"stage": "executing", "status": "failed", "machine": "mac-mini-1",
         "timestamp": old_fail.isoformat(), "detail": "old timeout"},
        {"stage": "verifying", "status": "failed", "machine": "mac-mini-1",
         "timestamp": recent_fail.isoformat(), "detail": "recent failure"},
    ]))

    result = pp._recent_failures("G-Eskayo/marvin", "mac-mini-1", now=now, n=3)

    # Should only return the recent failure, not the old one
    assert len(result) == 1
    assert result[0]["detail"] == "recent failure"


def test_recent_failures_all_tickets(tmp_home, monkeypatch, stages_dir):
    """DEFECT #10: _recent_failures collects newest across all tickets, not just first n tickets."""
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    now = datetime(2026, 10, 29, 12, 0, 0, tzinfo=timezone.utc)

    # Create two stage files with different timestamps
    stage_file_1 = stages_dir / "g-eskayo__marvin-1.json"
    stage_file_2 = stages_dir / "g-eskayo__marvin-2.json"

    fail_time_1 = datetime(2026, 10, 29, 10, 0, 0, tzinfo=timezone.utc)
    fail_time_2 = datetime(2026, 10, 29, 11, 0, 0, tzinfo=timezone.utc)
    fail_time_3 = datetime(2026, 10, 29, 9, 0, 0, tzinfo=timezone.utc)

    stage_file_1.write_text(json.dumps([
        {"stage": "executing", "status": "failed", "machine": "mac-mini-1",
         "timestamp": fail_time_1.isoformat(), "detail": "fail 1"},
        {"stage": "verifying", "status": "failed", "machine": "mac-mini-1",
         "timestamp": fail_time_3.isoformat(), "detail": "fail 3"},
    ]))

    stage_file_2.write_text(json.dumps([
        {"stage": "executing", "status": "failed", "machine": "mac-mini-1",
         "timestamp": fail_time_2.isoformat(), "detail": "fail 2"},
    ]))

    result = pp._recent_failures("G-Eskayo/marvin", "mac-mini-1", now=now, n=2)

    # Should return the 2 newest (fail 2 and fail 1), not (fail 1 and fail 3) from first ticket
    assert len(result) == 2
    assert result[0]["timestamp"] == fail_time_2.isoformat()
    assert result[1]["timestamp"] == fail_time_1.isoformat()


def test_eligible_machines_respects_home_repo(tmp_home, monkeypatch):
    """DEFECT #12: _eligible_machines should check home repo even when profile has empty machines."""
    import ticket_pipeline
    import ticket_stages

    # Monkeypatch MARVIN_REPO to a known value
    monkeypatch.setattr(ts, "MARVIN_REPO", "G-Eskayo/marvin")
    monkeypatch.setattr(ticket_pipeline, "MARVIN_MACHINES", ["mac-mini-1", "macbook-pro-1"])

    # Home repo with empty machines list - should still return MARVIN_MACHINES
    result = pp._eligible_machines("G-Eskayo/marvin", {"machines": []})
    assert result == ["mac-mini-1", "macbook-pro-1"]

    # Home repo with None profile - should still return MARVIN_MACHINES
    result = pp._eligible_machines("G-Eskayo/marvin", None)
    assert result == ["mac-mini-1", "macbook-pro-1"]


def test_guard_tier_consulted(tmp_home, monkeypatch, stages_dir):
    """DEFECT #8: guard tier should actually consult failure_breaker, can_start_another, memory_guard."""
    import failure_breaker
    import dispatch_concurrency
    import memory_guard

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)

    # Mock the guard functions to return proper types
    # code_trip returns dict or None
    monkeypatch.setattr(failure_breaker, "code_trip", lambda repo: {
        "example": "stale code on this machine"
    })
    monkeypatch.setattr(dispatch_concurrency, "load", lambda: {"parallel": True})
    # can_start_another returns (bool, str | None)
    monkeypatch.setattr(dispatch_concurrency, "can_start_another",
                       lambda m, s, **kw: (False, "no slots on " + m))
    # memory_guard.check returns dict
    monkeypatch.setattr(memory_guard, "check", lambda w: {"ok": True, "message": ""})

    now = datetime.now(timezone.utc)
    result = pp._reason("G-Eskayo/marvin", "mac-mini-1", now, tickets=[])

    # Should return the stale code message from guard tier
    assert "stale code" in result


def test_failure_breaker_exception_handled(tmp_home, monkeypatch, stages_dir):
    """DEFECT #9: failure_breaker.tripped() exceptions should degrade to next tier, not crash."""
    import failure_breaker
    import dispatch_concurrency
    import memory_guard

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)

    # Mock failure_breaker to raise an exception
    def raising_tripped(*args, **kwargs):
        raise RuntimeError("breaker check failed")

    monkeypatch.setattr(failure_breaker, "tripped", raising_tripped)
    monkeypatch.setattr(failure_breaker, "code_trip", lambda repo: None)
    monkeypatch.setattr(dispatch_concurrency, "load", lambda: {"parallel": False})
    monkeypatch.setattr(memory_guard, "check", lambda w: {"ok": True, "message": ""})

    now = datetime.now(timezone.utc)
    result = pp._reason("G-Eskayo/marvin", "mac-mini-1", now, tickets=[])

    # Should degrade to next tier (which is "unknown" for empty tickets)
    assert result == "unknown"


def test_local_only_flag_filters_machines(tmp_home, monkeypatch, stages_dir):
    """DEFECT #3: --local flag should filter to local machine only."""
    import project_profile
    import ticket_pipeline
    import ticket_agents
    import machine_profile
    import notify

    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(project_profile, "dispatchable_repos", lambda: ["G-Eskayo/marvin"])
    monkeypatch.setattr(project_profile, "load_profile", lambda repo: {"machines": ["mac-mini-1", "macbook-pro-1"]})
    monkeypatch.setattr(ticket_pipeline, "_unclaimed_ready_tickets", lambda repo: [{"number": 1}])
    monkeypatch.setattr(ticket_agents, "due_for_repo", lambda repo: None)
    # Mock machine_profile.registry_id to return "mac-mini-1"
    monkeypatch.setattr(machine_profile, "registry_id", lambda: "mac-mini-1")
    # Mock notify
    mock_notify = Mock()
    monkeypatch.setattr(notify, "notify", mock_notify)

    # Create stages for both machines
    old_pr_time = _now() - timedelta(hours=36)
    stage_file = stages_dir / "g-eskayo__marvin-1.json"
    stage_file.write_text(json.dumps([
        {"stage": "done", "status": "passed", "machine": "mac-mini-1",
         "timestamp": old_pr_time.isoformat(), "detail": "PR raised: ..."},
        {"stage": "done", "status": "passed", "machine": "macbook-pro-1",
         "timestamp": old_pr_time.isoformat(), "detail": "PR raised: ..."},
    ]))

    # Call with local_only=True
    results = pp.check_pipeline_purpose(local_only=True)

    # Should only have results for local machine
    assert all("mac-mini-1" in r["id"] for r in results)
    assert not any("macbook-pro-1" in r["id"] for r in results)
