"""Tests for ticket_pipeline.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_ticket_pipeline.py -v
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import threading
import time
import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import ticket_pipeline as tp  # noqa: E402
import ticket_stages as ts  # noqa: E402


# The memory guard reads this Mac's real pressure. During a merge gate's full suite that is often "warn", so every
# dispatch or launch here would wait and its test fail (#968 sent back, 2026-11-02). Tests run at normal pressure
# unless one sets its own level.
@pytest.fixture(autouse=True)
def _normal_memory_pressure(monkeypatch):
    monkeypatch.setenv("MARVIN_MEMORY_PRESSURE_LEVEL", "normal")
REAL_RETRY_NOT_BEFORE = tp._retry_not_before   # conftest stubs it for every test; captured before that


@pytest.fixture(autouse=True)
def _isolate_ticket_stages(tmp_path, monkeypatch):
    # _claim()'s new ts.record_stage("claimed", ...) call writes real
    # files by default -- same isolation fix as test_run_ticket.py, same
    # root cause.
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "ticket-stages")
    # Isolate the scan lock so tests never touch the real production lock file
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")


@pytest.fixture(autouse=True)
def _scan_as_the_primary(monkeypatch):
    """main() asks scanner_role whether this machine should scan. On the macbook (the standby, with the mac-mini's heartbeat fresh)
    the answer is no, which made 13 of these tests fail there and not on the mac-mini. The tests are about what a scan does, so
    they scan as the primary; the standby rule has its own tests (test_scanner_role.py)."""
    import scanner_role
    monkeypatch.setattr(scanner_role, "should_scan", lambda: (True, "primary"))
    monkeypatch.setattr(scanner_role, "write_heartbeat", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _parallel_dispatch_off_unless_a_test_says_otherwise(monkeypatch):
    """config/dispatch.json is the dashboard's setting and may be on on this machine; these tests are about what a scan
    does by default. The parallel rules have their own tests below."""
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: json.loads(json.dumps(tp.dispatch_concurrency.DEFAULTS)))


def _issue(number, created, labels=(), title="a ticket", body=""):
    return {"number": number, "title": title, "createdAt": created, "body": body,
            "labels": [{"name": l} for l in labels]}


def test_unclaimed_ready_tickets_filters_out_claimed(monkeypatch):
    import json
    import gh_env
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "claimed:mac-mini"]),
        _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
    ]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    result = tp._unclaimed_ready_tickets()
    assert [i["number"] for i in result] == [2]


def test_unclaimed_ready_tickets_sorted_oldest_first(monkeypatch):
    import json
    import gh_env
    issues = [
        _issue(5, "2026-03-01T00:00:00Z", labels=["ready-for-agent"]),
        _issue(3, "2026-01-01T00:00:00Z", labels=["ready-for-agent"]),
        _issue(4, "2026-02-01T00:00:00Z", labels=["ready-for-agent"]),
    ]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    result = tp._unclaimed_ready_tickets()
    assert [i["number"] for i in result] == [3, 4, 5]


def test_unclaimed_ready_tickets_returns_empty_on_gh_failure(monkeypatch):
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(
        returncode=1, stdout="", stderr="not authenticated"))
    assert tp._unclaimed_ready_tickets() == []


def test_label_for_device():
    assert tp._label_for_device("mac-mini-1") == "mac-mini"
    assert tp._label_for_device("macbook-pro-1") == "macbook-pro"


def test_main_dry_run_does_not_claim_or_dispatch(monkeypatch, capsys):
    import json
    import gh_env
    issues = [_issue(20, "2026-01-01T00:00:00Z", labels=["ready-for-agent"])]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: ("mac-mini-1", {"is_self": True}))
    claim_calls = []
    monkeypatch.setattr(tp, "_claim", lambda n, l, **kw: claim_calls.append((n, l)) or True)
    dispatch_calls = []
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: dispatch_calls.append((a, kw)))

    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py", "--dry-run"])
    tp.main()

    assert claim_calls == []
    assert dispatch_calls == []
    assert "dry-run" in capsys.readouterr().err


def test_main_no_tickets_does_nothing(monkeypatch, capsys):
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [])
    dispatch_calls = []
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: dispatch_calls.append((a, kw)))
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    tp.main()
    assert dispatch_calls == []
    assert "no unclaimed" in capsys.readouterr().err


def test_main_no_machine_available_does_not_claim(monkeypatch, capsys):
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [
        {"number": 20, "title": "x", "createdAt": "2026-01-01T00:00:00Z", "labels": []}
    ])
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: None)
    claim_calls = []
    monkeypatch.setattr(tp, "_claim", lambda n, l, **kw: claim_calls.append((n, l)) or True)
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    tp.main()
    assert claim_calls == []
    assert "no machine currently available" in capsys.readouterr().err


def test_claim_records_the_title_on_the_claimed_stage_event(monkeypatch, tmp_path):
    # Feedback, 2026-10-01: a bare ticket number is opaque -- this is the
    # one place in the flow that has the real GitHub title, so it's the
    # one place that must pass it through to ticket_stages.
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))
    tp._claim(20, "mac-mini", title="Versioning: VERSION + CHANGELOG.md bump on merge")
    events = ts.read_stages(20)
    assert events[0]["title"] == "Versioning: VERSION + CHANGELOG.md bump on merge"


def test_main_claims_and_dispatches_oldest_unclaimed(monkeypatch):
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [
        {"number": 20, "title": "paper-graph traversal", "createdAt": "2026-01-01T00:00:00Z", "labels": []}
    ])
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: ("mac-mini-1", {"is_self": True}))
    claim_calls = []
    monkeypatch.setattr(tp, "_claim", lambda n, l, **kw: claim_calls.append((n, l, kw.get("title"))) or True)
    dispatch_calls = []
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: dispatch_calls.append((a, kw)) or
                         SimpleNamespace(ok=True, device_id="mac-mini-1"))
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])

    tp.main()

    assert claim_calls == [(20, "mac-mini", "paper-graph traversal")]
    assert len(dispatch_calls) == 1
    args, kwargs = dispatch_calls[0]
    assert kwargs["target"] == "mac-mini-1"
    assert kwargs["mode"] == "async"
    assert "run_ticket.py 20" in args[0]
    assert "claude -p" not in args[0]  # no nested prompt-based session anymore (#95)


def test_main_releases_claim_if_dispatch_fails(monkeypatch):
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [
        {"number": 20, "title": "x", "createdAt": "2026-01-01T00:00:00Z", "labels": []}
    ])
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: ("mac-mini-1", {"is_self": True}))
    monkeypatch.setattr(tp, "_claim", lambda n, l, **kw: True)
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: SimpleNamespace(ok=False, error="boom"))
    release_calls = []
    monkeypatch.setattr(tp, "_release", lambda n, l, repo=tp.REPO, run_id=None: release_calls.append((n, l)))
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])

    tp.main()

    assert release_calls == [(20, "mac-mini")]


def test_build_wrapper_command_runs_run_ticket_script():
    command = tp._build_wrapper_command(20)
    assert tp.RUN_TICKET_SCRIPT in command
    assert f"{tp.RUN_TICKET_SCRIPT} 20" in command
    assert "dispatch_issue20.log" in command


# ── dispatch pauses while the cross-ticket circuit breaker is tripped ───────

def test_main_does_not_dispatch_while_the_breaker_is_tripped(monkeypatch, capsys):
    import failure_breaker as fb
    monkeypatch.setattr(fb, "tripped", lambda now=None: [
        {"signature": "measure:vitest-no-summary", "tickets": [32, 35, 37],
         "first_seen": "x", "last_seen": "y", "example": "e"}])
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [{"number": 99, "title": "t", "createdAt": "z", "labels": []}])
    monkeypatch.setattr(tp, "select_machine", lambda: ("mac-mini-1", {}))
    called = []
    monkeypatch.setattr(tp, "_claim", lambda *a, **k: called.append("claim") or True)
    monkeypatch.setattr(tp, "dispatch", lambda *a, **k: called.append("dispatch"))
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])

    tp.main()

    assert called == []
    assert "paused" in capsys.readouterr().err.lower()


# ── run log (Activity tab "Background work") ────────────────────────────────

def test_a_scan_with_nothing_ready_leaves_a_run_log_saying_so(monkeypatch):
    import json
    import job_events
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [])
    monkeypatch.setattr(tp.failure_breaker, "tripped", lambda now=None: [])
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    tp.main()
    run = json.loads((job_events.JOBS_DIR / "ticket-pipeline.json").read_text())["runs"][-1]
    assert run["status"] == "passed" and run["summary"] == "no ready tickets"
    steps = [s["step"] for s in run["steps"]]
    assert steps == ["Code freshness", "Board discovery", "Onboarding plans", "Project catalog", "Conflicted PRs", "Owner decisions", "Parked choices", "Box settle retry", "Circuit breaker", "Scanning tickets"]


def test_a_tripped_breaker_is_visible_in_the_run_log(monkeypatch):
    import json
    import job_events
    trip = {"signature": "measure:x", "tickets": [1, 2, 3], "first_seen": "t", "example": "e"}
    monkeypatch.setattr(tp.failure_breaker, "tripped", lambda now=None: [trip])
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    tp.main()
    run = json.loads((job_events.JOBS_DIR / "ticket-pipeline.json").read_text())["runs"][-1]
    assert "circuit breaker" in run["summary"]
    # Check that TRIPPED appears in one of the steps' details
    assert any("TRIPPED" in step.get("detail", "") for step in run["steps"])


def test_onboarding_refresh_failure_does_not_abort_scan(monkeypatch):
    """A raising refresh_all_onboarding_plans should not stop the rest of _scan."""
    import json
    import job_events
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [])
    monkeypatch.setattr(tp.failure_breaker, "tripped", lambda now=None: [])
    # Make refresh_all_onboarding_plans raise
    monkeypatch.setattr(tp.project_onboard, "refresh_all_onboarding_plans",
                        lambda repos, gh, dir: (_ for _ in ()).throw(Exception("network error")))
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])

    # Should not raise; scan should complete with "no ready tickets" summary
    tp.main()
    run = json.loads((job_events.JOBS_DIR / "ticket-pipeline.json").read_text())["runs"][-1]
    assert run["status"] == "passed"
    assert "no ready tickets" in run["summary"]


# ── what the dispatcher will and will not pick ──────────────────────────────

def _fake_gh(monkeypatch, issues):
    import gh_env
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)


def test_a_ticket_with_an_open_blocker_is_not_dispatched(monkeypatch):
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"]),
        {**_issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]), "body": "## Blocked by\n\n- #1"},
        {**_issue(3, "2026-01-03T00:00:00Z", labels=["ready-for-agent"]), "body": "## Blocked by\n\n- #99"},  # #99 is closed/absent
    ]
    _fake_gh(monkeypatch, issues)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [1, 3]


def test_higher_priority_goes_first_then_oldest(monkeypatch):
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"]),
        _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent", "priority:p0"]),
        _issue(3, "2026-01-03T00:00:00Z", labels=["ready-for-agent", "priority:p0"]),
        _issue(4, "2026-01-04T00:00:00Z", labels=["ready-for-agent", "priority:p3"]),
    ]
    _fake_gh(monkeypatch, issues)
    # p0s first (oldest first among equals); an unscored ticket counts as middle priority, so it comes before p3
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [2, 3, 1, 4]


def test_only_ready_unclaimed_unpinned_tickets_are_candidates(monkeypatch):
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["bug"]),                                  # not ready
        _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent", "pinned"]),             # a person has it
        _issue(3, "2026-01-03T00:00:00Z", labels=["ready-for-agent"]),
    ]
    _fake_gh(monkeypatch, issues)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [3]


def test_parent_prd_with_prd_title_is_not_dispatched(monkeypatch):
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"], title="PRD: MARVIN Activity Board"),
        _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"], title="A regular ticket"),
    ]
    _fake_gh(monkeypatch, issues)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [2]


def test_parent_prd_with_problem_statement_is_not_dispatched(monkeypatch):
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"],
               body="## Problem Statement\n\nThe problem here.\n\n## Solution\n\nThe solution."),
        _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
    ]
    _fake_gh(monkeypatch, issues)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [2]


def test_parent_prd_with_user_stories_is_not_dispatched(monkeypatch):
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"],
               body="## User Stories\n\n- As a user, I want\n"),
        _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
    ]
    _fake_gh(monkeypatch, issues)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [2]


def test_child_ticket_with_user_stories_addressed_is_dispatched(monkeypatch):
    # Child tickets generated from a PRD have "## User stories addressed" section.
    # These should NOT be treated as parent PRDs and should be dispatched.
    issues = [
        _issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"],
               body="## User stories addressed\n\nFrom #100\n\n## What to build\nX\n\n## Acceptance criteria\n- [ ] done\n"),
        _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
    ]
    _fake_gh(monkeypatch, issues)
    assert sorted([i["number"] for i in tp._unclaimed_ready_tickets()]) == [1, 2]


# ── dispatching other projects' tickets (execution profiles) ────────────────

CC = "G-Eskayo/clarity-captions"
CC_PROFILE = {"repo": CC, "base_branch": "main", "dispatch": "on", "machines": ["mac-mini-1"], "env": {}, "executor": {}, "evidence": {},
              "verify": [{"id": "core", "label": "Core", "command": ["swift", "test"], "required": True, "requires": ["swift"], "parser": "swift-test"}]}


def _ticket(n, created="2026-02-01T00:00:00Z", labels=(), title="t", body=None):
    t = {"number": n, "title": title, "createdAt": created, "labels": [{"name": l} for l in labels]}
    if body is not None:
        t["body"] = body
    return t


def _setup_projects(monkeypatch, marvin=(), cc=(), profile=CC_PROFILE, missing_here=()):
    """marvin's tickets come from the zero-argument call exactly as before; another project's from repo=..."""
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda repo=tp.REPO: list(marvin) if repo == tp.REPO else (list(cc) if repo == CC else []))
    monkeypatch.setattr(tp.pp, "dispatchable_repos", lambda directory=None: [CC] if profile and profile["dispatch"] == "on" else [])
    monkeypatch.setattr(tp.pp, "runnable_repos", lambda directory=None: [CC] if profile and profile["dispatch"] == "on" and profile.get("machines") else [])
    monkeypatch.setattr(tp.pp, "load_profile", lambda repo, directory=None: profile if repo == CC else None)
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: list(missing_here))
    monkeypatch.setattr(tp.failure_breaker, "tripped", lambda now=None, project=None: [])
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])


def _capture(monkeypatch, select=lambda target=None, **_: ("mac-mini-1", {"is_self": True})):
    got = {"claims": [], "dispatches": [], "releases": []}
    monkeypatch.setattr(tp, "select_machine", select)
    monkeypatch.setattr(tp, "_claim", lambda n, l, **kw: got["claims"].append((n, l, kw.get("repo"))) or True)
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: got["dispatches"].append((a, kw)) or SimpleNamespace(ok=True, device_id="mac-mini-1"))
    monkeypatch.setattr(tp, "_release", lambda n, l, repo=tp.REPO, run_id=None: got["releases"].append((n, l, repo)))
    return got


def test_a_ready_clarity_ticket_is_claimed_and_dispatched_with_its_repo_in_the_command(monkeypatch):
    _setup_projects(monkeypatch, cc=[_ticket(17, title="Auto-scroll")])
    got = _capture(monkeypatch)
    tp.main()
    assert got["claims"] == [(17, "mac-mini", CC)]
    args, kw = got["dispatches"][0]
    assert f"run_ticket.py {CC}#17" in args[0]
    assert kw["target"] == "mac-mini-1"
    assert kw["task_label"].startswith(f"ticket {CC}#17")  # qualified, so the dashboard never mistakes it for marvin's #17


def test_the_most_urgent_ticket_across_projects_goes_first(monkeypatch):
    _setup_projects(monkeypatch, marvin=[_ticket(5, "2026-01-01T00:00:00Z", labels=["priority:p3"])], cc=[_ticket(9, "2026-03-01T00:00:00Z", labels=["priority:p0"])])
    got = _capture(monkeypatch)
    tp.main()
    assert got["claims"][0][0] == 9 and got["claims"][0][2] == CC


def test_a_profile_with_dispatch_off_is_never_dispatched(monkeypatch):
    _setup_projects(monkeypatch, cc=[_ticket(17)], profile={**CC_PROFILE, "dispatch": "off"})
    got = _capture(monkeypatch)
    tp.main()
    assert got["claims"] == [] and got["dispatches"] == []


def test_one_projects_tripped_breaker_pauses_only_that_project(monkeypatch):
    _setup_projects(monkeypatch, marvin=[_ticket(5)], cc=[_ticket(9)])
    monkeypatch.setattr(tp.failure_breaker, "tripped", lambda now=None, project=None: [
        {"project": tp.REPO, "signature": "measure:vitest-no-summary", "tickets": [1, 2, 3], "first_seen": "x", "last_seen": "y", "example": "e"}])
    got = _capture(monkeypatch)
    tp.main()
    assert [c[0] for c in got["claims"]] == [9]  # marvin paused, clarity-captions carries on


def test_a_machine_that_cannot_run_the_projects_required_checks_is_not_used(monkeypatch):
    _setup_projects(monkeypatch, cc=[_ticket(17)], missing_here=["xcode"])
    got = _capture(monkeypatch)
    tp.main()
    assert got["claims"] == [] and got["dispatches"] == []


def test_only_machines_the_profile_allows_are_considered(monkeypatch):
    _setup_projects(monkeypatch, cc=[_ticket(17)])
    asked = []
    got = _capture(monkeypatch, select=lambda target=None, **_: asked.append(target) or None)
    tp.main()
    assert asked == ["mac-mini-1"] and got["claims"] == []


def test_a_failed_dispatch_releases_the_claim_in_the_right_repo(monkeypatch):
    _setup_projects(monkeypatch, cc=[_ticket(17)])
    got = _capture(monkeypatch)
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: SimpleNamespace(ok=False, error="boom"))
    tp.main()
    assert got["releases"] == [(17, "mac-mini", CC)]


def test_the_wrapper_command_for_another_project_names_it_and_logs_separately():
    command = tp._build_wrapper_command(7, CC)
    assert f"{tp.RUN_TICKET_SCRIPT} {CC}#7" in command
    assert "dispatch_clarity-captions_issue7.log" in command
    assert tp._build_wrapper_command(7).count("clarity") == 0  # marvin's command is unchanged


# ── a project that has never had a claim label ──────────────────────────────

def test_claiming_creates_the_label_the_first_time_a_project_needs_it(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        label_missing = cmd[:3] == ["gh", "issue", "edit"] and not any(c[:3] == ["gh", "label", "create"] for c in calls)
        return SimpleNamespace(returncode=1 if label_missing else 0, stdout="", stderr="'claimed:mac-mini' not found" if label_missing else "")

    monkeypatch.setattr(tp.subprocess, "run", fake_run)
    monkeypatch.setattr(tp.ts, "record_stage", lambda *a, **k: None)
    monkeypatch.setattr(tp, "_ensure_board", lambda *a, **k: None)
    assert tp._claim(21, "mac-mini", title="t", repo="G-Eskayo/clarity-captions") is True
    created = [c for c in calls if c[:3] == ["gh", "label", "create"]]
    assert created and created[0][3] == "claimed:mac-mini" and created[0][created[0].index("--repo") + 1] == "G-Eskayo/clarity-captions"
    assert [c[:3] for c in calls].count(["gh", "issue", "edit"]) == 2  # tried, created the label, tried again


def test_a_claim_that_fails_for_another_reason_is_not_retried_or_papered_over(monkeypatch):
    calls = []
    monkeypatch.setattr(tp.subprocess, "run", lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=1, stdout="", stderr="HTTP 403 forbidden"))
    assert tp._claim(21, "mac-mini", repo="G-Eskayo/clarity-captions") is False
    assert not any(c[:3] == ["gh", "label", "create"] for c in calls)


# ── never start a second ticket on a machine that is already running one ────

def test_a_machine_that_is_already_running_a_ticket_is_not_chosen_again_for_another_project(monkeypatch):
    # task_dispatch.select_machine(<explicit device>) skips the busy check for the local machine, so asking for the
    # profile's machine by name let a second ticket start on top of the first (found live 2026-10-05).
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": True}))
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: [])
    monkeypatch.setattr(tp, "_local_busy", lambda: True)
    assert tp._select_for_profile({"machines": ["mac-mini-1"]}) is None


def test_the_same_machine_is_chosen_once_it_is_free(monkeypatch):
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": True}))
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: [])
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    assert tp._select_for_profile({"machines": ["mac-mini-1"]})[0] == "mac-mini-1"


def test_a_remote_machine_is_not_blocked_by_this_machines_busy_flag(monkeypatch):
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": False}))
    monkeypatch.setattr(tp, "_local_busy", lambda: True)
    assert tp._select_for_profile({"machines": ["macbook-pro-1"]})[0] == "macbook-pro-1"  # select_machine already checked it


def test_select_for_profile_skips_machines_in_exclude_set(monkeypatch):
    """Excluded machines should be skipped entirely, even if they would be viable."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": False}))
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: [])
    result = tp._select_for_profile(
        {"machines": ["mac-mini-1", "macbook-pro-1"]},
        exclude={"mac-mini-1"}
    )
    assert result[0] == "macbook-pro-1"


def test_select_for_profile_records_refusal_reason_when_select_machine_returns_none(monkeypatch):
    """When select_machine returns None, a refusal reason should be recorded."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: None)
    refusals = []
    result = tp._select_for_profile({"machines": ["mac-mini-1"]}, refusals=refusals)
    assert result is None
    assert len(refusals) == 1
    assert "not available" in refusals[0]
    assert "mac-mini-1" in refusals[0]


def test_select_for_profile_records_refusal_reason_when_local_busy(monkeypatch):
    """When local machine is busy, a refusal reason should be recorded."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": True}))
    monkeypatch.setattr(tp, "_local_busy", lambda: True)
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: [])
    refusals = []
    result = tp._select_for_profile({"machines": ["mac-mini-1"]}, refusals=refusals)
    assert result is None
    assert len(refusals) == 1
    assert "busy" in refusals[0].lower()
    assert "mac-mini-1" in refusals[0]


def test_select_for_profile_records_refusal_reason_when_tools_missing(monkeypatch):
    """When required tools are missing, a refusal reason should be recorded."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": True}))
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: ["tool1", "tool2"])
    refusals = []
    result = tp._select_for_profile({"machines": ["mac-mini-1"]}, refusals=refusals)
    assert result is None
    assert len(refusals) == 1
    assert "lacks tools" in refusals[0].lower()
    assert "mac-mini-1" in refusals[0]
    assert "tool1" in refusals[0]


def test_select_for_profile_with_exclude_records_no_refusal_for_excluded_machines(monkeypatch):
    """Excluded machines should not add refusal reasons."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": False}))
    refusals = []
    result = tp._select_for_profile(
        {"machines": ["mac-mini-1", "macbook-pro-1"]},
        refusals=refusals,
        exclude={"mac-mini-1"}
    )
    assert result[0] == "macbook-pro-1"
    # mac-mini-1 was excluded, so no refusal recorded for it
    assert len(refusals) == 0


def test_select_for_profile_parallel_mode_with_exclude(monkeypatch):
    """In parallel mode, excluded machines should be skipped before concurrency checks."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": False}))
    monkeypatch.setattr(tp.dispatch_concurrency, "can_start_another",
                       lambda *a, **k: (True, ""))
    refusals = []
    result = tp._select_for_profile(
        {"machines": ["mac-mini-1", "macbook-pro-1"]},
        settings={"parallel": True},
        refusals=refusals,
        exclude={"mac-mini-1"}
    )
    assert result[0] == "macbook-pro-1"


# ── "busy" must mean a ticket is actually running, not merely that a flag file says so ─

def test_local_busy_is_true_when_a_ticket_process_is_alive_even_if_the_flag_was_cleared(monkeypatch):
    # The dispatch-state flag is one shared boolean: the first of two overlapping runs to finish resets it while the
    # other is still going, so the next scan saw "idle" and started a third (found live 2026-10-05).
    import importlib
    real = importlib.reload(tp)  # undo the suite-wide stub of _local_busy for this test
    monkeypatch.setattr(real, "_flag_busy", lambda: False)
    monkeypatch.setattr(real, "_ticket_process_alive", lambda: True)
    assert real._local_busy() is True


def test_local_busy_is_false_when_neither_the_flag_nor_a_process_says_so(monkeypatch):
    import importlib
    real = importlib.reload(tp)
    monkeypatch.setattr(real, "_flag_busy", lambda: False)
    monkeypatch.setattr(real, "_ticket_process_alive", lambda: False)
    assert real._local_busy() is False


def test_the_process_check_looks_for_run_ticket_and_treats_an_error_as_busy(monkeypatch):
    import importlib
    real = importlib.reload(tp)
    seen = []
    monkeypatch.setattr(real.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or SimpleNamespace(returncode=0, stdout="123\n"))
    assert real._ticket_process_alive() is True and "run_ticket.py" in " ".join(seen[0])
    monkeypatch.setattr(real.subprocess, "run", lambda cmd, **kw: SimpleNamespace(returncode=1, stdout=""))
    assert real._ticket_process_alive() is False
    monkeypatch.setattr(real.subprocess, "run", lambda cmd, **kw: (_ for _ in ()).throw(OSError("no pgrep")))
    assert real._ticket_process_alive() is True  # cannot tell -> assume busy


def test_unclaimed_ready_skips_tickets_that_already_have_work(monkeypatch):
    import json
    import gh_env
    issues = [_issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"]),
              _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
              _issue(3, "2026-01-03T00:00:00Z", labels=["ready-for-agent"])]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: {
        "prs": [{"number": 9, "body": "Closes #1", "headRefName": "x"}], "branches": [], "rescue": [],
        "commits": [("abc", "Add thing (issue #2)")]})
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [3]


def test_unclaimed_ready_still_dispatches_when_evidence_unreadable(monkeypatch):
    import json
    import gh_env
    issues = [_issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent"])]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: None)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [1]


def _mock_github_response(issues):
    """Create a mock subprocess.run response with proper HTTP headers for gh api --include calls.

    The etag cache expects REST format (created_at/updated_at), but tests pass caller format
    (createdAt/updatedAt). Convert for the HTTP response."""
    import json
    def mock_response(*a, **kw):
        # Convert caller format (createdAt/updatedAt) to REST format (created_at/updated_at) for the HTTP body
        rest_issues = []
        for issue in issues:
            rest_issue = {
                "number": issue.get("number"),
                "title": issue.get("title", ""),
                "created_at": issue.get("createdAt"),
                "updated_at": issue.get("updatedAt"),
                "body": issue.get("body", ""),
                "labels": [{"name": l["name"]} if isinstance(l, dict) else {"name": str(l)}
                           for l in (issue.get("labels") or [])],
            }
            rest_issues.append(rest_issue)
        body = json.dumps(rest_issues)
        # gh api --include outputs HTTP status line, headers, blank line, then body
        stdout = 'HTTP/2.0 200 OK\nEtag: "stub"\n\n' + body
        return SimpleNamespace(returncode=0, stdout=stdout, stderr="")
    return mock_response


def _stub_issues(monkeypatch, issues):
    import gh_etag_cache
    import gh_env
    mock_response = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock_response)
    monkeypatch.setattr(gh_env.subprocess, "run", mock_response)


PR_FACTS = {"prs": [{"number": 30, "body": "Closes #7", "headRefName": "pipeline/x-7"}],
            "branches": [], "rescue": [], "commits": []}


def test_a_sent_back_ticket_is_redispatched_even_though_its_old_pr_is_open(monkeypatch):
    _stub_issues(monkeypatch, [_issue(7, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "needs-reengagement"])])
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: PR_FACTS)
    monkeypatch.setattr(tp, "_attempts", lambda repo, n: 1)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [7]


def test_a_sent_back_ticket_goes_to_a_person_after_three_attempts(monkeypatch):
    _stub_issues(monkeypatch, [_issue(7, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "needs-reengagement"])])
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: PR_FACTS)
    monkeypatch.setattr(tp, "_attempts", lambda repo, n: 3)
    assert tp._unclaimed_ready_tickets() == []


def test_a_sent_back_ticket_with_commits_already_on_main_is_still_held(monkeypatch):
    _stub_issues(monkeypatch, [_issue(7, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "needs-reengagement"])])
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: {**PR_FACTS, "commits": [("abc", "Add it (issue #7)")]})
    monkeypatch.setattr(tp, "_attempts", lambda repo, n: 1)
    assert tp._unclaimed_ready_tickets() == []


def test_attempts_count_finished_attempts_not_claims(tmp_path, monkeypatch):
    """A claim that died before doing anything (a failed git fetch) must not use up a ticket's re-engagement budget."""
    ts.record_stage(7, "claimed", "started", "claimed:mac-mini", machine="m", repo="o/r")
    ts.record_stage(7, "done", "passed", "PR raised: https://github.com/o/r/pull/1", repo="o/r")
    ts.record_stage(7, "claimed", "started", "claimed:mac-mini", machine="m", repo="o/r")
    ts.record_stage(7, "done", "failed", "Unhandled exception: git fetch", repo="o/r")
    assert tp._attempts("o/r", 7) == 1


# ── conflicted PRs are sent back automatically, before a human wastes an approval on them ──

def _pr(number, ticket_ref, mergeable="CONFLICTING", labels=(), base_ref=None):
    return {"number": number, "body": f"Closes {ticket_ref}\n\nAutonomously implemented.", "mergeable": mergeable,
            "headRefName": f"pipeline/x-{number}", "baseRefName": base_ref or "main", "labels": [{"name": l} for l in labels]}


def _requeue(prs, issues, calls, now=None):
    """`now` maps a PR number to what GitHub says about it at send-back time; by default it hasn't changed."""
    def fake_run(cmd, **kw):
        calls.append(cmd)
        if "pr" in cmd and "view" in cmd:
            n = int(cmd[cmd.index("view") + 1])
            cur = (now or {}).get(n, next((p for p in prs if p["number"] == n), None))
            if isinstance(cur, Exception):
                return SimpleNamespace(returncode=1, stdout="", stderr=str(cur))
            return SimpleNamespace(returncode=0, stdout=__import__("json").dumps(cur), stderr="")
        out = prs if "pr" in cmd and "list" in cmd else issues if "issue" in cmd and "list" in cmd else ""
        return SimpleNamespace(returncode=0, stdout=__import__("json").dumps(out) if out != "" else "", stderr="")
    return fake_run


# ── a PR that moved on since the scan listed it is never sent back (#386) ──

def test_a_pr_repaired_by_another_scan_since_the_list_is_not_sent_back(monkeypatch):
    """2026-10-09: #358 was repaired and pushed at 21:39:53; an overlapping scan holding an older list sent #102 back
    33 s later and rebuilt it from scratch."""
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["dashboard/src/App.jsx"]})
    listed = {**_pr(358, "o/r#102"), "headRefOid": "old"}
    now = {358: {**listed, "headRefOid": "new", "mergeable": "MERGEABLE"}}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([listed], [{"number": 102, "labels": []}], calls, now))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert not any("needs-reengagement" in c for c in calls)


def test_a_pr_whose_head_moved_is_not_sent_back_even_if_github_still_says_conflicting(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": []})
    listed = {**_pr(358, "o/r#102"), "headRefOid": "old"}
    now = {358: {**listed, "headRefOid": "new"}}   # mergeability not recomputed yet
    monkeypatch.setattr(tp.subprocess, "run", _requeue([listed], [{"number": 102, "labels": []}], calls, now))
    assert tp._requeue_conflicted_prs("o/r") == []


def test_unknown_mergeability_at_send_back_time_waits_for_the_next_scan(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": []})
    listed = {**_pr(358, "o/r#102"), "headRefOid": "a"}
    now = {358: {**listed, "mergeable": "UNKNOWN"}}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([listed], [{"number": 102, "labels": []}], calls, now))
    assert tp._requeue_conflicted_prs("o/r") == []


def test_a_failed_recheck_never_sends_back(monkeypatch):
    for bad in (RuntimeError("gh down"), "not json", None, [], {"mergeable": None}):
        calls = []
        _repair(monkeypatch, {"outcome": "rebuild", "files": []})
        listed = {**_pr(358, "o/r#102"), "headRefOid": "a"}
        now = {358: bad}
        monkeypatch.setattr(tp.subprocess, "run", _requeue([listed], [{"number": 102, "labels": []}], calls, now))
        assert tp._requeue_conflicted_prs("o/r") == [], bad


def test_checks_that_went_green_since_the_list_are_not_sent_back(monkeypatch):
    calls = []
    red = [{"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}]
    listed = {**_pr(48, "o/r#34", "MERGEABLE"), "headRefOid": "a", "statusCheckRollup": red}
    now = {48: {**listed, "statusCheckRollup": [{"name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"}]}}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([listed], [{"number": 34, "labels": []}], calls, now))
    assert tp._requeue_conflicted_prs("o/r") == []


def test_a_pr_that_still_conflicts_on_the_same_commit_is_still_sent_back(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["a.py"]})
    listed = {**_pr(48, "o/r#34"), "headRefOid": "a"}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([listed], [{"number": 34, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == [34]


# ── the hold label stops the pipeline (#387) ──

def test_a_ticket_on_hold_is_never_sent_back(monkeypatch):
    for label in ("hold", "held", "pinned"):
        calls = []
        _repair(monkeypatch, {"outcome": "rebuild", "files": []})
        monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(358, "o/r#102")], [{"number": 102, "labels": [{"name": label}]}], calls))
        assert tp._requeue_conflicted_prs("o/r") == [], label
        assert not any("edit" in c or "comment" in c for c in calls), label


# ── one needs-a-person state (#605) ──

def test_a_ticket_with_a_person_is_never_sent_back_even_if_it_still_says_ready_for_agent(monkeypatch):
    """#81 and #218 on 2026-10-22: PR #359/#400 kept conflicting, and every scan re-added needs-reengagement."""
    for labels in (["ready-for-human"], ["needs-info"], ["ready-for-human", "ready-for-agent", "claimed:mac-mini"],
                   ["needs-info", "ready-for-agent"]):
        for already_sent_back in (False, True):
            calls = []
            seen = _repair(monkeypatch, {"outcome": "rebuild", "files": ["lib/health_checks.py"]})
            names = labels + (["needs-reengagement"] if already_sent_back else [])
            issues = [{"number": 81, "labels": [{"name": l} for l in names]}]
            monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(359, "o/r#81")], issues, calls))
            assert tp._requeue_conflicted_prs("o/r") == [], names
            assert not any("edit" in c or "comment" in c for c in calls), names
            assert seen == [], names     # no paid repair attempt on a person's ticket either


def test_a_ticket_with_a_person_is_never_dispatched_whatever_else_it_carries():
    issues = [_issue(218, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "ready-for-human", "needs-reengagement"]),
              _issue(455, "2026-01-02T00:00:00Z", labels=["ready-for-agent", "needs-info"]),
              _issue(104, "2026-01-03T00:00:00Z", labels=["ready-for-agent"])]
    assert [i["number"] for i in tp._unclaimed_ready_tickets(issues=issues)] == [104]


def test_a_conflicting_pr_on_a_ticket_past_its_re_queues_hands_it_over_once_and_then_goes_quiet(monkeypatch):
    """The 2026-10-22 loop end to end, with the real send-back, the real refeed planner and the real dispatcher filter:
    labels and comments are applied to one in-memory ticket scan after scan while its PR keeps conflicting."""
    import ticket_agents as ta
    labels = {"ready-for-agent", "claimed:mac-mini"}
    comments: list[str] = []
    dispatched = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["lib/health_checks.py"]})
    for scan in range(6):
        calls = []
        issues = [{"number": 81, "labels": [{"name": l} for l in sorted(labels)]}]
        monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(359, "o/r#81")], issues, calls))
        tp._requeue_conflicted_prs("o/r")
        for c in calls:
            if "edit" in c:
                for i, a in enumerate(c):
                    if a == "--add-label":
                        labels.add(c[i + 1])
                    elif a == "--remove-label":
                        labels.discard(c[i + 1])
            elif "comment" in c:
                comments.append(c[c.index("--body") + 1])
        t = {"number": 81, "title": "t", "body": "", "labels": [{"name": l} for l in labels]}
        for a in ta.plan_refeed("o/r", [t], counts={81: 2}):    # already re-queued twice
            if a["op"] == "add_label":
                labels.add(a["arg"])
            elif a["op"] == "remove_label":
                labels.discard(a["arg"])
            elif a["op"] == "comment":
                comments.append(a["arg"])
        ready = tp._unclaimed_ready_tickets(issues=[{**t, "labels": [{"name": l} for l in labels],
                                                     "createdAt": "2026-01-01T00:00:00Z"}])
        dispatched += [scan for _ in ready]
    assert sum("It needs a person" in c for c in comments) == 1, comments
    assert sum("Sent back automatically" in c for c in comments) == 1, comments
    assert dispatched == []
    assert labels == {"ready-for-human"}


def test_sending_a_ticket_back_releases_its_claim_or_nothing_would_ever_rebuild_it(monkeypatch):
    """clarity-captions #51 sat 'sent back' for hours: it still carried claimed:mac-mini from the run that raised the PR,
    and the dispatcher only takes tickets with no claim, so the rebuild was never started."""
    calls = []
    issues = [{"number": 34, "labels": [{"name": "ready-for-agent"}, {"name": "claimed:mac-mini"}]}]
    monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(48, "o/r#34")], issues, calls))
    assert tp._requeue_conflicted_prs("o/r") == [34]
    edit = [c for c in calls if "edit" in c][0]
    assert "needs-reengagement" in edit
    assert edit[edit.index("--remove-label") + 1] == "claimed:mac-mini"


def test_a_conflicting_pr_sends_its_ticket_back_with_a_reason(monkeypatch):
    calls = []
    issues = [{"number": 34, "labels": [{"name": "ready-for-agent"}]}]
    monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(48, "o/r#34")], issues, calls))
    sent = tp._requeue_conflicted_prs("o/r")
    assert sent == [34]
    assert any("--add-label" in c and "needs-reengagement" in c for c in calls)
    comment = [c for c in calls if "comment" in c][0]
    assert "PR #48" in " ".join(comment) and "main" in " ".join(comment)


def test_only_conflicting_prs_whose_ticket_is_not_already_sent_back_are_touched(monkeypatch):
    calls = []
    prs = [_pr(48, "o/r#34", "MERGEABLE"), _pr(49, "o/r#35", "UNKNOWN"), _pr(50, "o/r#36"), _pr(51, "o/r#37")]
    issues = [{"number": 36, "labels": [{"name": "needs-reengagement"}]},                # already sent back
              {"number": 37, "labels": [{"name": "pinned"}]}]                            # a person's hands off
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, issues, calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert not any("--add-label" in c for c in calls)


def test_a_pr_with_no_ticket_reference_is_left_alone(monkeypatch):
    calls = []
    pr = {"number": 60, "body": "hand-made PR", "mergeable": "CONFLICTING", "headRefName": "x", "labels": []}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([pr], [], calls))
    assert tp._requeue_conflicted_prs("o/r") == []


def test_a_gh_failure_is_swallowed_not_fatal(monkeypatch):
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout="", stderr="boom"))
    assert tp._requeue_conflicted_prs("o/r") == []


def _pr_ci(number, ticket_ref, rollup, mergeable="MERGEABLE"):
    return {"number": number, "body": f"Closes {ticket_ref}", "mergeable": mergeable, "headRefName": "x", "statusCheckRollup": rollup}


def test_a_pr_with_failing_github_checks_is_sent_back_with_the_check_names(monkeypatch):
    calls = []
    prs = [_pr_ci(57, "o/r#9", [{"__typename": "CheckRun", "name": "swift test", "status": "COMPLETED", "conclusion": "FAILURE"}])]
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, [{"number": 9, "labels": [{"name": "ready-for-agent"}]}], calls))
    assert tp._requeue_conflicted_prs("o/r") == [9]
    comment = " ".join([c for c in calls if "comment" in c][0])
    assert "swift test" in comment and "#57" in comment


def test_checks_that_failed_for_the_runners_sake_or_are_still_running_do_not_send_a_pr_back(monkeypatch):
    calls = []
    prs = [_pr_ci(1, "o/r#1", [{"__typename": "CheckRun", "name": "a", "status": "COMPLETED", "conclusion": "CANCELLED"}]),
           _pr_ci(2, "o/r#2", [{"__typename": "CheckRun", "name": "a", "status": "COMPLETED", "conclusion": "TIMED_OUT"}]),
           _pr_ci(3, "o/r#3", [{"__typename": "CheckRun", "name": "a", "status": "IN_PROGRESS", "conclusion": None}]),
           _pr_ci(4, "o/r#4", [{"__typename": "CheckRun", "name": "a", "status": "COMPLETED", "conclusion": "SUCCESS"}]),
           _pr_ci(5, "o/r#5", [])]
    issues = [{"number": n, "labels": [{"name": "ready-for-agent"}]} for n in range(1, 6)]
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, issues, calls))
    assert tp._requeue_conflicted_prs("o/r") == []


def test_marvins_own_tickets_are_only_offered_to_the_machines_named_for_them(monkeypatch):
    """Marvin's own tickets name their machines here (the mac-mini first), not in a project profile."""
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [{"number": 20, "title": "x", "createdAt": "2026-01-01T00:00:00Z", "labels": []}])
    asked = []
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: asked.append(target) or None)
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    tp.main()
    assert asked == ["mac-mini-1", "macbook-pro-1"] and tp.MARVIN_MACHINES == ("mac-mini-1", "macbook-pro-1")


def _ready(number, created, labels=()):
    return {**_issue(number, created, labels=("ready-for-agent", *labels)), "body": ""}


def test_a_newer_ticket_on_a_hard_deadline_project_is_picked_before_older_plain_work(monkeypatch):
    import gh_env
    issues = [_ready(1, "2026-09-20T00:00:00Z"), _ready(2, "2026-10-05T00:00:00Z")]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    monkeypatch.setattr(tp, "_due_for", lambda repo: {"date": "2026-10-25", "hard": True} if repo == "G-Eskayo/captions" else None)
    plain = tp._unclaimed_ready_tickets(repo="G-Eskayo/other")
    deadline = tp._unclaimed_ready_tickets(repo="G-Eskayo/captions")
    candidates = [("G-Eskayo/other", plain[0]), ("G-Eskayo/captions", deadline[-1])]  # its NEWEST ticket
    assert min(candidates, key=lambda c: tp._order_key(c[1]))[0] == "G-Eskayo/captions"


def test_a_priority_label_a_person_set_still_wins_over_a_deadline(monkeypatch):
    import gh_env
    issues = [_ready(1, "2026-10-05T00:00:00Z", labels=("priority:p0",)), _ready(2, "2026-09-01T00:00:00Z")]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    monkeypatch.setattr(tp, "_due_for", lambda repo: {"date": "2026-10-08", "hard": True})
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [1, 2]


def test_ordering_survives_an_unreadable_deadline_source(monkeypatch):
    import gh_env
    issues = [_ready(4, "2026-02-01T00:00:00Z"), _ready(3, "2026-01-01T00:00:00Z")]
    mock = _mock_github_response(issues)
    monkeypatch.setattr(tp.subprocess, "run", mock)
    monkeypatch.setattr(gh_env.subprocess, "run", mock)
    def boom(repo):
        raise OSError("catalog unreadable")
    monkeypatch.setattr(tp, "_due_for", boom)
    assert [i["number"] for i in tp._unclaimed_ready_tickets()] == [3, 4]


def test_the_scan_starts_a_main_health_check_in_the_background_and_never_waits_for_it(monkeypatch):
    started = []
    monkeypatch.setattr(tp.subprocess, "Popen", lambda cmd, **kw: started.append((cmd, kw)) or SimpleNamespace())
    tp._refresh_main_health()
    cmd, kw = started[0]
    assert cmd[-2:] == [str(tp.Path(tp.__file__).with_name("main_health.py")), "refresh"]
    assert kw.get("start_new_session") is True       # detached: the scan does not wait on a ~1 minute test run
    monkeypatch.setattr(tp.subprocess, "Popen", lambda *a, **k: (_ for _ in ()).throw(OSError("no")))
    tp._refresh_main_health()                        # a failure to start it never breaks the scan


# ── parallel dispatch: the scan fills free slots (ADR 0052, ticket #195) ────

BOTH = ["mac-mini-1", "macbook-pro-1"]


def _parallel(monkeypatch, marvin=(), cc=(), total=2, per_project=1, local_used=0, inflight=None, disk=100, budget=90):
    both = {**CC_PROFILE, "machines": BOTH}
    _setup_projects(monkeypatch, marvin=marvin, cc=cc, profile=both)
    settings = {**tp.dispatch_concurrency.DEFAULTS, "parallel": True, "max_total": total, "max_per_project": per_project}
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: settings)
    monkeypatch.setattr(tp, "_local_slots_used", lambda: local_used)
    monkeypatch.setattr(tp, "_remote_reads", lambda: ({"macbook-pro-1": 0}, {"macbook-pro-1": float(disk)}))   # the laptop is reachable and idle
    monkeypatch.setattr(tp, "_inflight_by_repo", lambda repos: dict(inflight or {}))
    monkeypatch.setattr(tp, "_free_disk_gb", lambda: disk)
    monkeypatch.setattr(tp, "_github_budget_pct", lambda: budget)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", tuple(BOTH))
    return _capture(monkeypatch, select=lambda target=None, **_: (target, {"is_self": target == "mac-mini-1"}))


def _targets(got):
    return [kw["target"] for _a, kw in got["dispatches"]]


def test_with_parallel_off_a_scan_dispatches_exactly_one_ticket(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], cc=[_ticket(9)])
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: dict(tp.dispatch_concurrency.DEFAULTS))
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    tp.main()
    assert len(got["dispatches"]) == 1


def test_with_parallel_on_two_projects_each_get_a_ticket_in_the_same_scan(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], cc=[_ticket(9)])
    tp.main()
    assert sorted(c[0] for c in got["claims"]) == [5, 9]
    assert sorted(_targets(got)) == sorted(BOTH)            # one per machine, never two on the macbook's single slot


def test_two_tickets_of_one_project_are_not_started_together_while_its_limit_is_one(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5), _ticket(6, "2026-02-02T00:00:00Z")])
    tp.main()
    assert [c[0] for c in got["claims"]] == [5]


def test_a_higher_per_project_limit_lets_one_project_use_both_machines(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5), _ticket(6, "2026-02-02T00:00:00Z")], per_project=2)
    tp.main()
    assert [c[0] for c in got["claims"]] == [5, 6] and sorted(_targets(got)) == sorted(BOTH)


def test_a_ticket_already_in_flight_counts_against_its_projects_limit(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], cc=[_ticket(9)], inflight={tp.REPO: 1})
    tp.main()
    assert [c[0] for c in got["claims"]] == [9]


def test_the_total_limit_counts_tickets_already_running(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], cc=[_ticket(9)], total=2, inflight={tp.REPO: 0, CC: 0, "other": 1})
    tp.main()
    assert len(got["claims"]) == 1


def test_a_full_machine_does_not_stop_another_project_that_can_use_a_free_one(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], cc=[_ticket(9)], local_used=2)   # the mini is full
    monkeypatch.setattr(tp.pp, "load_profile", lambda repo, directory=None: {**CC_PROFILE, "machines": ["mac-mini-1"]} if repo == CC else None)
    tp.main()
    assert [c[0] for c in got["claims"]] == [5] and _targets(got) == ["macbook-pro-1"]


def test_a_guard_refusal_starts_nothing_and_says_why_in_the_scan_log(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], disk=9)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", ("mac-mini-1",))   # the disk guard reads this machine's disk, not the other's
    steps = []
    run = SimpleNamespace(step=lambda name, detail=None: steps.append((name, detail)), summary=lambda *a: None, fail=lambda *a: None)
    tp._scan(run, dry_run=False)
    assert got["claims"] == []
    assert any("disk 9 GB free" in (d or "") for _n, d in steps)


def test_a_failed_dispatch_in_one_project_does_not_stop_the_other(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], cc=[_ticket(9)])
    calls = []
    def flaky(*a, **kw):
        calls.append(kw["target"])
        return SimpleNamespace(ok=len(calls) > 1, error="boom")
    monkeypatch.setattr(tp, "dispatch", flaky)
    # The test capture's _release mock needs to accept the run_id parameter now
    monkeypatch.setattr(tp, "_release", lambda n, l, repo=tp.REPO, run_id=None: got["releases"].append((n, l, repo)))
    tp.main()
    assert len(calls) == 2 and len(got["releases"]) == 1


def test_in_flight_means_a_live_run_not_a_claim_label_that_outlives_it(monkeypatch):
    """Seven claimed tickets (six of them waiting in review) made the scan think parallel dispatch was already full."""
    import running_tickets
    monkeypatch.undo()   # the autouse fixtures stub scanning; this reads only running_tickets, which is stubbed next
    monkeypatch.setattr(running_tickets, "current", lambda: [{"machine": "mac-mini-1", "repo": tp.REPO, "number": 193}])
    assert tp._inflight_by_repo([tp.REPO, CC]) == {tp.REPO: 1, CC: 0}


def test_in_flight_counts_nothing_when_the_process_tables_cannot_be_read(monkeypatch):
    import running_tickets
    monkeypatch.setattr(running_tickets, "current", lambda: (_ for _ in ()).throw(OSError("boom")))
    assert tp._inflight_by_repo([tp.REPO]) == {tp.REPO: 0}


# ── bugs first (#237) ───────────────────────────────────────────────────────

from datetime import datetime, timezone  # noqa: E402


def _scored(number, labels=(), blocks=0, due=None, created="2026-10-01T00:00:00Z"):
    t = {"number": number, "createdAt": created, "labels": [{"name": l} for l in labels], "title": "t", "body": ""}
    now = datetime(2026, 10, 7, tzinfo=timezone.utc)
    t["_score"] = tp.ticket_policy.score_ticket(t, blocks, due, now)[0]
    return t


def _first(*tickets):
    return min(tickets, key=tp._order_key)["number"]


def test_a_bare_bug_is_picked_before_a_feature_that_unblocks_two():
    assert _first(_scored(1, ["enhancement"], blocks=2), _scored(2, ["bug"])) == 2


def test_with_the_same_priority_label_a_bug_is_picked_before_a_non_bug():
    older_feature = _scored(1, ["priority:p2", "enhancement"], blocks=3, created="2026-09-01T00:00:00Z")
    assert _first(older_feature, _scored(2, ["priority:p2", "bug"])) == 2


def test_a_feature_with_a_hard_deadline_three_days_away_still_beats_a_bare_bug():
    due = {"date": "2026-10-10", "hard": True}
    assert _first(_scored(1, ["bug"]), _scored(2, ["enhancement"], due=due)) == 2


def test_finishing_tickets_come_before_new_work_at_the_same_priority():
    # A ticket with _finishing set is ordered before those without
    new_work = _scored(1, ["priority:p2"])
    finishing = _scored(2, ["priority:p2"])
    finishing["_finishing"] = "needs-reengagement"
    assert _first(new_work, finishing) == 2


def test_wip_cap_filters_out_new_work_when_too_much_finishing():
    import dispatch_concurrency as dc
    # Create issues list with some finishing and some new work
    new1 = {"number": 1, "title": "new", "createdAt": "2026-10-01T00:00:00Z",
            "labels": [{"name": "ready-for-agent"}]}
    new2 = {"number": 2, "title": "new2", "createdAt": "2026-10-02T00:00:00Z",
            "labels": [{"name": "ready-for-agent"}]}
    finishing1 = {"number": 3, "title": "finishing", "createdAt": "2026-10-03T00:00:00Z",
                  "labels": [{"name": "ready-for-agent"}, {"name": "needs-reengagement"}]}
    finishing2 = {"number": 4, "title": "finishing2", "createdAt": "2026-10-04T00:00:00Z",
                  "labels": [{"name": "ready-for-agent"}, {"name": tp.ticket_policy.FINDINGS_PENDING_LABEL}]}
    finishing3 = {"number": 5, "title": "finishing3", "createdAt": "2026-10-05T00:00:00Z",
                  "labels": [{"name": "ready-for-agent"}, {"name": "review-findings"}]}
    all_issues = [new1, new2, finishing1, finishing2, finishing3]

    # With a wip_cap of 2, only 2 finishing tickets fit
    result = tp._unclaimed_ready_tickets(repo=tp.REPO, issues=all_issues, wip_cap=2)
    # New work should be filtered out since we have >= 2 finishing
    new_numbers = [i["number"] for i in result if i["number"] in (1, 2)]
    finishing_numbers = [i["number"] for i in result if i["number"] in (3, 4, 5)]
    assert len(new_numbers) == 0, "new work should be filtered when WIP cap exceeded"
    assert len(finishing_numbers) > 0, "finishing tickets should be included"


def test_wip_cap_exempt_includes_bug_and_owner_decisions():
    # Bugs, owner-decisions, main-red, and finishing tickets are all exempt from WIP cap; regular tickets are not.
    bug = {"number": 1, "title": "bug", "createdAt": "2026-10-01T00:00:00Z",
           "labels": [{"name": "ready-for-agent"}, {"name": "bug"}]}
    owner_decision = {"number": 2, "title": "decision", "createdAt": "2026-10-02T00:00:00Z",
                      "labels": [{"name": "ready-for-agent"}, {"name": "owner-decisions"}]}
    main_red = {"number": 3, "title": "main-red", "createdAt": "2026-10-03T00:00:00Z",
                "labels": [{"name": "ready-for-agent"}, {"name": "main-red"}]}
    finishing = {"number": 4, "title": "finishing", "createdAt": "2026-10-04T00:00:00Z",
                 "labels": [{"name": "ready-for-agent"}, {"name": "needs-reengagement"}], "_finishing": "needs-reengagement"}
    regular1 = {"number": 5, "title": "regular1", "createdAt": "2026-10-05T00:00:00Z",
                "labels": [{"name": "ready-for-agent"}]}
    regular2 = {"number": 6, "title": "regular2", "createdAt": "2026-10-06T00:00:00Z",
                "labels": [{"name": "ready-for-agent"}]}
    all_issues = [bug, owner_decision, main_red, finishing, regular1, regular2]

    # With wip_cap=1 and one finishing ticket (wip_count=1), no filtering needed: cap not exceeded
    result = tp._unclaimed_ready_tickets(repo=tp.REPO, issues=all_issues, wip_cap=1)
    numbers = [i["number"] for i in result]
    assert 1 in numbers, "bug should be in result"
    assert 2 in numbers, "owner-decisions should be in result"
    assert 3 in numbers, "main-red should be in result"
    assert 4 in numbers, "finishing should be in result"
    # Regular tickets should be in result when cap not exceeded (wip_count=1 is not > wip_cap=1)
    assert 5 in numbers, "regular1 should be in result when cap not exceeded"
    assert 6 in numbers, "regular2 should be in result when cap not exceeded"

    # Now test with wip_cap=0: wip_count=1 > wip_cap=0, so only exempt tickets are kept
    result_capped = tp._unclaimed_ready_tickets(repo=tp.REPO, issues=all_issues, wip_cap=0)
    numbers_capped = [i["number"] for i in result_capped]
    assert 1 in numbers_capped, "bug should be in result even with cap exceeded"
    assert 2 in numbers_capped, "owner-decisions should be in result even with cap exceeded"
    assert 3 in numbers_capped, "main-red should be in result even with cap exceeded"
    assert 4 in numbers_capped, "finishing is exempt so should be in result even with cap exceeded"
    # Regular tickets should NOT be in result when cap is exceeded
    assert 5 not in numbers_capped, "regular1 should be filtered by WIP cap"
    assert 6 not in numbers_capped, "regular2 should be filtered by WIP cap"


import ticket_pipeline as _tp_for_refresh  # noqa: E402
_REAL_REFRESH_CATALOG = _tp_for_refresh._refresh_catalog  # captured before the autouse isolation fixture swaps it out


# 2026-10-07: on the mini the in-process catalog refresh blocked in opendir() on ~/Documents (a TCC prompt nobody
# can answer on a headless Mac) and the whole pipeline run hung for hours: no dispatch, no Activity updates.
# The refresh now runs as a child process with a time limit; a hang costs one refresh, never the run.
def test_catalog_refresh_runs_in_a_child_process_with_a_time_limit(monkeypatch, capsys):
    import subprocess
    import ticket_pipeline as tp
    monkeypatch.setattr(tp.project_catalog, "is_stale", lambda path, age: True)
    calls = []

    def hung(args, **kw):
        calls.append((args, kw.get("timeout")))
        raise subprocess.TimeoutExpired(args, kw.get("timeout"))
    _REAL_REFRESH_CATALOG(run=hung)
    assert calls and calls[0][0][-1] == "refresh" and calls[0][1] and calls[0][1] <= 300
    assert "timed out" in capsys.readouterr().err


def test_catalog_refresh_is_skipped_when_fresh(monkeypatch):
    import ticket_pipeline as tp
    monkeypatch.setattr(tp.project_catalog, "is_stale", lambda path, age: False)
    calls = []
    _REAL_REFRESH_CATALOG(run=lambda *a, **k: calls.append(a))
    assert calls == []


# ── scan summary with circuit breaker ───────────────────────────────────────

def test_scan_summary_reports_breaker_even_when_dispatchable_project_has_no_ready_tickets(monkeypatch):
    """2026-10-07: breaker tripped for one project, another project has zero ready tickets.
    The summary must report "stopped by circuit breaker", not "no ready tickets" (which is true but
    misleading when the real stopper is the breaker)."""
    import failure_breaker as fb

    monkeypatch.setattr(fb, "tripped", lambda now=None: [
        {"project": "owner/other-project", "signature": "failure", "tickets": [1, 2, 3],
         "first_seen": "2026-10-07T00:00:00Z", "example": "error"}])

    summaries = []

    def capture_summary(msg):
        summaries.append(msg)

    # Simulate the scenario: breaker tripped for 'owner/other-project', but we're checking
    # G-Eskayo/marvin which has zero ready tickets.
    run = SimpleNamespace(
        step=lambda *a, **k: None,
        summary=capture_summary,
        fail=lambda *a: None
    )

    # Mock the conditions that trigger the fix:
    # - failure_breaker.tripped() returns one trip
    # - repos list is not empty (G-Eskayo/marvin is dispatchable and not paused)
    # - pools is empty (no ready tickets in G-Eskayo/marvin or other dispatchable repos)

    monkeypatch.setattr(tp, "REPO", "G-Eskayo/marvin")
    monkeypatch.setattr(tp.pp, "dispatchable_repos", lambda: ["owner/other-project"])
    monkeypatch.setattr(tp.pp, "runnable_repos", lambda: ["owner/other-project"])
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda repo=None: [])
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: {"parallel": False})

    tp._scan(run, dry_run=False)

    # Check that the summary mentions the breaker, not merely "no ready tickets".
    assert any("circuit breaker" in s.lower() for s in summaries)


# ── ADR 0058: the hourly onboarding pass applies the safe pieces, and stands down when GitHub's budget is low ──

def test_onboarding_pass_applies_safe_pieces_and_reports_them(monkeypatch):
    calls = {}
    monkeypatch.setattr(tp.board_registry, "list_boards", lambda: [{"repo": "o/a"}, {"repo": "o/b"}])
    monkeypatch.setattr(tp.project_onboard, "refresh_all_onboarding_plans",
                        lambda repos, apply_safe=False: calls.update(repos=repos, apply_safe=apply_safe) or
                        {"ok": ["o/a"], "failed": [("o/b", "x")], "applied": {"o/a": ["labels"]}})
    msg = tp._refresh_onboarding_plans(budget=lambda: 80.0, min_pct=20)
    assert calls == {"repos": ["o/a", "o/b"], "apply_safe": True}
    assert "1 refreshed" in msg and "1 failed" in msg and "applied: a (labels)" in msg


def test_onboarding_pass_stands_down_when_the_github_budget_is_low(monkeypatch):
    monkeypatch.setattr(tp.board_registry, "list_boards", lambda: [{"repo": "o/a"}])
    called = []
    monkeypatch.setattr(tp.project_onboard, "refresh_all_onboarding_plans", lambda *a, **k: called.append(1))
    msg = tp._refresh_onboarding_plans(budget=lambda: 5.0, min_pct=20)
    assert called == [] and "budget" in msg


def test_onboarding_pass_reports_skipped_count(monkeypatch):
    """When repos are skipped due to unchanged pushedAt, the message should report skip count."""
    monkeypatch.setattr(tp.board_registry, "list_boards", lambda: [{"repo": "o/a"}, {"repo": "o/b"}])
    monkeypatch.setattr(tp.project_onboard, "refresh_all_onboarding_plans",
                        lambda repos, apply_safe=False:
                        {"ok": ["o/a"], "failed": [], "applied": {}, "skipped": ["o/b"]})
    msg = tp._refresh_onboarding_plans(budget=lambda: 80.0, min_pct=20)
    assert "1 refreshed" in msg and "1 skipped (unchanged since last plan)" in msg


# ── cheap repair before any rebuild (2026-10-09, #314) ──────────────────────

def _repair(monkeypatch, outcome):
    seen = []
    def fake(repo, pr, base_override=None):
        seen.append({"number": pr["number"], "base_override": base_override})
        return outcome
    monkeypatch.setattr(tp, "_try_conflict_repair", fake)
    return seen


def test_a_conflict_the_repair_resolves_is_pushed_and_never_sent_back(monkeypatch):
    calls = []
    seen = _repair(monkeypatch, {"outcome": "repaired", "detail": "both sides added to lib/tests/test_x.py; tests pass"})
    monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(48, "o/r#34")], [{"number": 34, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert len(seen) == 1 and seen[0]["number"] == 48 and seen[0]["base_override"] is None
    assert not any("needs-reengagement" in c for c in calls)
    comment = [c for c in calls if "comment" in c][0]
    assert comment[1:4] == ["pr", "comment", "48"] and "both sides added" in " ".join(comment)


def test_a_hand_made_pr_is_never_sent_for_an_agent_rebuild_it_is_flagged_once(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["lib/x.py"]})
    pr = {**_pr(48, "o/r#34"), "headRefName": "marvin-304-purpose-metrics"}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([pr], [{"number": 34, "labels": []}], calls))
    monkeypatch.setattr(tp, "_flagged_before", lambda url, sha: False)
    marks = []
    monkeypatch.setattr(tp, "_mark_flagged", lambda url, sha: marks.append(url))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert not any("needs-reengagement" in c for c in calls)
    comment = " ".join([c for c in calls if "comment" in c][0])
    assert "lib/x.py" in comment and "by hand" in comment
    assert marks


def test_a_hand_made_pr_already_flagged_for_this_commit_is_not_commented_again(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["lib/x.py"]})
    pr = {**_pr(48, "o/r#34"), "headRefName": "marvin-304-purpose-metrics"}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([pr], [{"number": 34, "labels": []}], calls))
    monkeypatch.setattr(tp, "_flagged_before", lambda url, sha: True)
    tp._requeue_conflicted_prs("o/r")
    assert not any("comment" in c for c in calls)


def test_a_pipeline_pr_with_a_real_conflict_is_sent_back_naming_the_files(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["lib/a.py", "lib/b.py"]})
    monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(48, "o/r#34")], [{"number": 34, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == [34]
    comment = " ".join([c for c in calls if "comment" in c][0])
    assert "lib/a.py" in comment and "lib/b.py" in comment


def test_out_of_repair_budget_waits_for_the_next_scan_instead_of_rebuilding(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "later"})
    monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(48, "o/r#34")], [{"number": 34, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert not any("needs-reengagement" in c or "comment" in c for c in calls)


def test_failing_checks_are_not_a_conflict_and_skip_the_repair(monkeypatch):
    calls = []
    seen = _repair(monkeypatch, {"outcome": "repaired", "detail": "x"})
    pr = {**_pr(48, "o/r#34", "MERGEABLE"), "statusCheckRollup": [{"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE"}]}
    monkeypatch.setattr(tp.subprocess, "run", _requeue([pr], [{"number": 34, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == [34]
    assert seen == []


def test_a_sent_back_ticket_whose_pr_still_conflicts_gets_the_repair_and_the_flag_cleared(monkeypatch):
    """#257 sat 12 hours: sent back a minute after its PR was raised, still claimed, so never rebuilt -- and the scan
    skipped it because it was already sent back. A repair needs no rebuild at all."""
    calls = []
    seen = _repair(monkeypatch, {"outcome": "repaired", "detail": "both sides only added lines in lib/tests/x.py"})
    issues = [{"number": 255, "labels": [{"name": "needs-reengagement"}, {"name": "claimed:mac-mini"}]}]
    monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(257, "o/r#255")], issues, calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert len(seen) == 1 and seen[0]["number"] == 257 and seen[0]["base_override"] is None
    edit = [c for c in calls if "edit" in c and "issue" in c][0]
    assert edit[edit.index("--remove-label") + 1] == "needs-reengagement"


def test_a_sent_back_ticket_the_repair_cannot_fix_is_left_as_it_is(monkeypatch):
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["a.py"]})
    issues = [{"number": 255, "labels": [{"name": "needs-reengagement"}]}]
    monkeypatch.setattr(tp.subprocess, "run", _requeue([_pr(257, "o/r#255")], issues, calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert not any("comment" in c or "edit" in c for c in calls)


# ── stacked PRs: repair against their base PR's branch, not main (marvin#1700) ──

def test_stacked_base_finds_a_pr_whose_base_matches_another_prs_head():
    """Test 5: _stacked_base returns a branch when it's another open PR's headRefName."""
    pr_base = _pr(100, "o/r#50", base_ref="feature/base")
    pr_head = _pr(101, "o/r#51", base_ref="main")
    pr_head["headRefName"] = "feature/base"
    pr_list = [pr_base, pr_head]
    assert tp._stacked_base(pr_base, pr_list) == "feature/base"


def test_stacked_base_returns_none_when_base_matches_no_pr():
    """Test 6: _stacked_base returns None when no other PR has this PR's baseRefName as headRefName."""
    pr1 = _pr(100, "o/r#50", base_ref="feature/other")
    pr2 = _pr(101, "o/r#51", base_ref="main")
    pr_list = [pr1, pr2]
    assert tp._stacked_base(pr1, pr_list) is None


def test_stacked_base_excludes_self():
    """Test 7: _stacked_base doesn't match a PR against itself."""
    pr = _pr(100, "o/r#50", base_ref="feature/base")
    pr["headRefName"] = "feature/base"
    pr_list = [pr]
    assert tp._stacked_base(pr, pr_list) is None


def test_stacked_base_handles_missing_fields():
    """Test 8: _stacked_base handles PRs without baseRefName gracefully."""
    pr1 = _pr(100, "o/r#50")
    del pr1["baseRefName"]
    pr2 = _pr(101, "o/r#51", base_ref="main")
    pr_list = [pr1, pr2]
    assert tp._stacked_base(pr1, pr_list) is None


def test_a_stacked_pr_conflict_uses_base_label_in_repair_success_comment(monkeypatch):
    """Test 9: when a stacked PR is repaired, the comment uses the base PR's branch name."""
    calls = []
    seen = _repair(monkeypatch, {"outcome": "repaired", "detail": "both sides added lines"})
    # Create two PRs: one is the base (101), one depends on it (100)
    pr_base = _pr(101, "o/r#51", base_ref="main")
    pr_stacked = _pr(100, "o/r#50", base_ref="pipeline/x-101")
    pr_base["headRefName"] = "pipeline/x-101"
    prs = [pr_stacked, pr_base]
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, [{"number": 50, "labels": []}, {"number": 51, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    comment = [c for c in calls if "comment" in c and "100" in str(c)][0]
    assert "pipeline/x-101" in " ".join(comment)


def test_a_stacked_pr_conflict_uses_base_label_in_repair_failure_comment(monkeypatch):
    """Test 10: when a stacked PR repair fails, the comment uses the base PR's branch name."""
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["a.py"]})
    pr_base = _pr(101, "o/r#51", base_ref="main")
    pr_stacked = _pr(100, "o/r#50", base_ref="pipeline/x-101")
    pr_base["headRefName"] = "pipeline/x-101"
    pr_stacked["headRefName"] = "not-pipeline-made"  # hand-made
    prs = [pr_stacked, pr_base]
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, [{"number": 50, "labels": []}, {"number": 51, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    comment = [c for c in calls if "comment" in c and "100" in str(c)][0]
    assert "pipeline/x-101" in " ".join(comment) and "rebase it onto" in " ".join(comment)


def test_stacked_pr_failed_repair_logs_and_continues_instead_of_sending_back(monkeypatch):
    """Test 11: when a stacked PR's repair fails, it's not sent back; just left for next scan."""
    calls = []
    seen = _repair(monkeypatch, {"outcome": "rebuild", "files": ["a.py"]})
    pr_base = _pr(101, "o/r#51", base_ref="main")
    pr_stacked = _pr(100, "o/r#50", base_ref="pipeline/x-101")
    pr_base["headRefName"] = "pipeline/x-101"
    prs = [pr_stacked, pr_base]
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, [{"number": 50, "labels": []}, {"number": 51, "labels": []}], calls))
    result = tp._requeue_conflicted_prs("o/r")
    assert result == []  # not sent back
    assert not any("needs-reengagement" in c for c in calls)
    assert len(seen) == 1 and seen[0]["number"] == 100 and seen[0]["base_override"] == "pipeline/x-101"


def test_stacked_pr_in_needs_reengagement_path_uses_base_override(monkeypatch):
    """Test 12: a sent-back stacked PR is repaired against its base PR's branch."""
    calls = []
    seen = _repair(monkeypatch, {"outcome": "repaired", "detail": "both added lines"})
    pr_base = _pr(101, "o/r#51", base_ref="main")
    pr_stacked = _pr(100, "o/r#50", base_ref="pipeline/x-101")
    pr_base["headRefName"] = "pipeline/x-101"
    prs = [pr_stacked, pr_base]
    issues = [{"number": 50, "labels": [{"name": "needs-reengagement"}]}, {"number": 51, "labels": []}]
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, issues, calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert len(seen) == 1 and seen[0]["number"] == 100 and seen[0]["base_override"] == "pipeline/x-101"


def test_orphaned_base_pr_is_skipped_entirely(monkeypatch):
    """Test 13: a PR with a non-default base that doesn't match any open PR is skipped."""
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["a.py"]})
    pr = _pr(100, "o/r#50", base_ref="feature/orphaned")
    monkeypatch.setattr(tp.subprocess, "run", _requeue([pr], [{"number": 50, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert not any("comment" in c or "edit" in c for c in calls)


def test_orphaned_base_in_review_findings_pr_is_skipped(monkeypatch):
    """Test 14: review-findings PRs with orphaned bases are also skipped."""
    calls = []
    _repair(monkeypatch, {"outcome": "rebuild", "files": ["a.py"]})
    pr = _pr(100, "o/r#50", base_ref="feature/orphaned", labels=["review-findings"])
    pr["body"] = "Part of o/r#50\n\nReview findings."
    monkeypatch.setattr(tp.subprocess, "run", _requeue([pr], [{"number": 50, "labels": []}], calls))
    assert tp._requeue_conflicted_prs("o/r") == []
    assert not any("comment" in c or "edit" in c for c in calls)


def test_needs_reengagement_stacked_pr_uses_base_override(monkeypatch):
    """Test 15: needs-reengagement path respects stacked PR base."""
    calls = []
    seen = _repair(monkeypatch, {"outcome": "rebuild", "files": ["a.py"]})
    pr_base = _pr(101, "o/r#51", base_ref="main")
    pr_stacked = _pr(100, "o/r#50", base_ref="pipeline/x-101")
    pr_base["headRefName"] = "pipeline/x-101"
    prs = [pr_stacked, pr_base]
    issues = [{"number": 50, "labels": [{"name": "needs-reengagement"}]}, {"number": 51, "labels": []}]
    monkeypatch.setattr(tp.subprocess, "run", _requeue(prs, issues, calls))
    tp._requeue_conflicted_prs("o/r")
    assert len(seen) == 1 and seen[0]["base_override"] == "pipeline/x-101"


# ── scan lock: prevent concurrent scans from claiming the same ticket (#255) ──

def test_scan_lock_reads_the_patched_path_at_call_time(tmp_path, monkeypatch):
    # 2026-10-09: the default was bound at import, so patching SCAN_LOCK_PATH did nothing and every test that ran
    # main() took the REAL ~/.claude/dispatch/scan.lock -- waiting out the 120 s timeout whenever the live pipeline
    # held it, which stalled merge-gate test runs (and the owner's Approve) for many minutes.
    lock = tmp_path / "isolated" / "scan.lock"
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", lock)
    with tp._scan_lock():
        assert lock.exists()


def test_scan_lock_reads_the_patched_timeout_at_call_time(tmp_path, monkeypatch):
    import fcntl
    lock = tmp_path / "scan.lock"
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", lock)
    monkeypatch.setattr(tp, "SCAN_LOCK_TIMEOUT_S", 0.2)
    holder = open(lock, "w")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)   # someone else holds it
    try:
        start = time.time()
        with tp._scan_lock():
            pass
        assert time.time() - start < 5, "must honor the patched timeout, not the 120 s default"
    finally:
        holder.close()


def test_scan_lock_acquires_and_releases_exclusive_access(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    acquired = []
    with tp._scan_lock():
        acquired.append(True)
    assert acquired == [True]


def test_scan_lock_has_configurable_timeout(tmp_path, monkeypatch):
    # The timeout is configurable via SCAN_LOCK_TIMEOUT_S
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    monkeypatch.setattr(tp, "SCAN_LOCK_TIMEOUT_S", 42)
    # If timeout works, this should acquire the lock immediately
    with tp._scan_lock():
        pass


def test_claim_records_run_id_in_the_stage_event(monkeypatch, tmp_path):
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))
    tp._claim(20, "mac-mini", title="t", run_id="abc123")
    events = ts.read_stages(20)
    assert events[0]["run_id"] == "abc123"


def test_dispatch_one_generates_a_run_id_and_passes_it_to_claim_and_command(monkeypatch, tmp_path):
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))
    calls = {"claims": [], "commands": []}

    def mock_claim(n, l, **kw):
        calls["claims"].append(kw.get("run_id"))
        return True

    def mock_dispatch(cmd, **kw):
        calls["commands"].append(cmd)
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(tp, "_claim", mock_claim)
    monkeypatch.setattr(tp, "dispatch", mock_dispatch)
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: ("mac-mini-1", {"is_self": True}))

    run = SimpleNamespace(step=lambda *a: None, summary=lambda *a: None, fail=lambda *a: None)
    ticket = {"number": 20, "title": "t"}

    tp._dispatch_one(tp.REPO, ticket, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])

    assert len(calls["claims"]) == 1
    assert len(calls["commands"]) == 1
    assert calls["claims"][0] is not None and len(calls["claims"][0]) == 12  # uuid hex[:12]
    assert f"MARVIN_RUN_ID={calls['claims'][0]}" in calls["commands"][0]


def test_dispatch_one_retry_loop_skips_memory_held_machine_and_tries_next(monkeypatch, tmp_path, capsys):
    """When memory guard rejects the first machine, dispatch_one should retry with the next machine."""
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "ticket-stages")
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    import memory_guard
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))

    calls = {"select": [], "claim": [], "dispatch": []}
    machine_sequence = iter([("mac-mini-1", {"is_self": True}), ("macbook-pro-1", {"is_self": False})])

    def mock_select(*a, **k):
        try:
            machine = next(machine_sequence)
            calls["select"].append(machine[0])
            return machine
        except StopIteration:
            return None

    guard_calls = []
    def mock_memory_guard(ticket, cmd, path, key=""):
        guard_calls.append(len(guard_calls))
        # First call: reject mac-mini-1 (is_self)
        # Second call: accept macbook-pro-1
        if len(guard_calls) == 1:
            return {"ok": False, "message": "memory pressure too high"}
        return {"ok": True}

    def mock_claim(n, l, **kw):
        calls["claim"].append(l)
        return True

    def mock_dispatch(cmd, **kw):
        calls["dispatch"].append(kw["target"])
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(tp, "_select_for_profile", mock_select)
    monkeypatch.setattr(memory_guard, "guard", mock_memory_guard)
    monkeypatch.setattr(tp, "_claim", mock_claim)
    monkeypatch.setattr(tp, "dispatch", mock_dispatch)

    run = SimpleNamespace(step=lambda *a: None, summary=lambda *a: None, fail=lambda *a: None)
    ticket = {"number": 20, "title": "t"}

    result = tp._dispatch_one(tp.REPO, ticket, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])

    # Should have selected both machines, claimed and dispatched on the second
    assert calls["select"] == ["mac-mini-1", "macbook-pro-1"]
    assert calls["dispatch"] == ["macbook-pro-1"]
    assert result == "started"


def test_dispatch_one_returns_memory_when_memory_guard_rejects_all_machines(monkeypatch, tmp_path, capsys):
    """When memory guard rejects all machines, should return 'memory' not 'no-machine'."""
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "ticket-stages")
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    import memory_guard
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))

    machine_sequence = iter([("mac-mini-1", {"is_self": True}), ("macbook-pro-1", {"is_self": True})])

    def mock_select(*a, **k):
        try:
            return next(machine_sequence)
        except StopIteration:
            return None

    def mock_memory_guard(*a, **k):
        return {"ok": False, "message": "memory pressure too high"}

    monkeypatch.setattr(tp, "_select_for_profile", mock_select)
    monkeypatch.setattr(memory_guard, "guard", mock_memory_guard)

    run = SimpleNamespace(step=lambda *a: None, summary=lambda *a: None, fail=lambda *a: None)
    ticket = {"number": 20, "title": "t"}

    result = tp._dispatch_one(tp.REPO, ticket, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])

    assert result == "memory"


def test_dispatch_one_returns_no_machine_when_all_machines_unavailable_for_non_memory_reasons(monkeypatch, tmp_path, capsys):
    """When all machines are unavailable for non-memory reasons, should return 'no-machine'."""
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "ticket-stages")
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))

    monkeypatch.setattr(tp, "_select_for_profile", lambda *a, **k: None)

    run = SimpleNamespace(step=lambda *a: None, summary=lambda *a: None, fail=lambda *a: None)
    ticket = {"number": 20, "title": "t"}

    result = tp._dispatch_one(tp.REPO, ticket, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])

    assert result == "no-machine"


def test_dispatch_one_bounded_retry_loop_respects_max_iterations(monkeypatch, tmp_path):
    """The retry loop should not exceed the number of available machines."""
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "ticket-stages")
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0, stdout="", stderr=""))

    select_calls = []
    expected_max_iterations = len(tp.MARVIN_MACHINES) + 1

    def mock_select(*a, **k):
        select_calls.append(1)
        # Always return an is_self device; ignore exclude to test the bound
        return ("mac-mini-1", {"is_self": True})

    monkeypatch.setattr(tp, "_select_for_profile", mock_select)

    # Mock memory guard to always reject
    import memory_guard
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": False, "message": "memory pressure too high"})

    run = SimpleNamespace(step=lambda *a: None, summary=lambda *a: None, fail=lambda *a: None)
    ticket = {"number": 20, "title": "t"}

    result = tp._dispatch_one(tp.REPO, ticket, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])

    # Should call select exactly max_iterations times before breaking
    assert len(select_calls) == expected_max_iterations
    assert len(select_calls) <= len(tp.MARVIN_MACHINES) + 1
    assert result == "memory"


def test_release_with_matching_run_id_releases_the_claim(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    ts.record_stage(20, "claimed", "started", run_id="run123")

    calls = []
    monkeypatch.setattr(tp.subprocess, "run", lambda cmd, **kw: calls.append(cmd))

    tp._release(20, "mac-mini", run_id="run123")

    assert len(calls) == 1
    assert "--remove-label" in calls[0]


def test_release_with_mismatched_run_id_skips_the_release(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    ts.record_stage(20, "claimed", "started", run_id="run123")

    calls = []
    monkeypatch.setattr(tp.subprocess, "run", lambda cmd, **kw: calls.append(cmd))

    tp._release(20, "mac-mini", run_id="other_run")

    assert not calls
    assert "skipping release" in capsys.readouterr().err


def test_release_without_run_id_always_releases(monkeypatch, tmp_path):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    ts.record_stage(20, "claimed", "started", run_id="run123")

    calls = []
    monkeypatch.setattr(tp.subprocess, "run", lambda cmd, **kw: calls.append(cmd))

    tp._release(20, "mac-mini")

    assert len(calls) == 1
    assert "--remove-label" in calls[0]


def test_two_concurrent_scans_dispatch_a_ticket_only_once(monkeypatch, tmp_path):
    """Regression test for #255: concurrent scans must not both claim the same ticket.
    The second scan should see the first scan's claim and skip the ticket."""
    import threading
    import time

    monkeypatch.setattr(tp.failure_breaker, "tripped", lambda now=None: [])
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])

    # State: the ticket starts unclaimed
    ticket_state = {"claimed": False}
    claim_order = []

    def stateful_unclaimed_ready_tickets():
        # The ticket is only "unclaimed ready" until someone claims it
        if ticket_state["claimed"]:
            return []
        return [{"number": 20, "title": "x", "createdAt": "2026-01-01T00:00:00Z", "labels": []}]

    def mock_select_machine(target=None):
        return ("mac-mini-1", {"is_self": True})

    def mock_claim(n, l, **kw):
        claim_order.append(("claim", n, kw.get("run_id")))
        # Simulate a race window: the claim takes time, during which the second
        # scan could try to claim the same ticket if the lock weren't held
        time.sleep(0.05)
        ticket_state["claimed"] = True
        return True

    def mock_dispatch(cmd, **kw):
        claim_order.append(("dispatch", cmd))
        return SimpleNamespace(ok=True, device_id="mac-mini-1")

    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", stateful_unclaimed_ready_tickets)
    monkeypatch.setattr(tp, "select_machine", mock_select_machine)
    monkeypatch.setattr(tp, "_claim", mock_claim)
    monkeypatch.setattr(tp, "dispatch", mock_dispatch)
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    monkeypatch.setattr(tp, "SCAN_LOCK_TIMEOUT_S", 1)

    # Run two scans concurrently: the lock should serialize them
    results = []

    # The scan that waits must wait long enough for the other to finish, and must not scan without the lock (as
    # main() does). With a 1 s wait and the scan run regardless, a busy machine (the suite in parallel, 2026-10-21)
    # let the waiter time out and claim too: a timing flake in the test, not a race in the pipeline.
    def run_scan():
        try:
            with tp._scan_lock(tmp_path / "scan.lock", 30) as got:
                if not got:
                    results.append("lock busy")
                    return
                tp._scan(
                    SimpleNamespace(
                        step=lambda *a, **k: None,
                        summary=lambda *a: None,
                        fail=lambda *a: None,
                    ),
                    dry_run=False,
                )
            results.append("completed")
        except Exception as e:
            results.append(f"failed: {e}")

    t1 = threading.Thread(target=run_scan)
    t2 = threading.Thread(target=run_scan)
    t1.start()
    t2.start()
    t1.join(timeout=60)
    t2.join(timeout=60)

    # Both threads should have completed: the second waited for the lock, then found the ticket already claimed
    assert results == ["completed", "completed"], f"Threads did not complete: {results}"

    # The ticket should have been claimed exactly once (not twice)
    claims = [x for x in claim_order if x[0] == "claim"]
    assert len(claims) == 1, f"Ticket was claimed {len(claims)} times, expected 1: {claims}"
    assert claims[0][1] == 20, "Claim should be for ticket #20"

    # The dispatch should have happened exactly once
    dispatches = [x for x in claim_order if x[0] == "dispatch"]
    assert len(dispatches) == 1, f"Dispatch happened {len(dispatches)} times, expected 1"


# Research tickets (Gil 2026-12-01, #1470): their own lane, one at a time, next to build work.
def test_research_goes_first_next_to_builds_when_none_is_running():
    issues = [_issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "research"]),
              _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
              _issue(3, "2026-01-03T00:00:00Z", labels=["ready-for-agent", "research"]),
              _issue(4, "2026-01-04T00:00:00Z", labels=["ready-for-agent"])]
    assert [i["number"] for i in tp._unclaimed_ready_tickets(issues=issues)] == [1, 2, 4]


def test_a_running_research_ticket_holds_back_more_research_but_not_builds():
    issues = [_issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "research"]),
              _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
              _issue(5, "2026-01-05T00:00:00Z", labels=["ready-for-agent", "research", "claimed:mac-mini"])]
    assert [i["number"] for i in tp._unclaimed_ready_tickets(issues=issues)] == [2]


def test_research_alone_runs_one_at_a_time():
    issues = [_issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "research"]),
              _issue(3, "2026-01-03T00:00:00Z", labels=["ready-for-agent", "research"])]
    assert [i["number"] for i in tp._unclaimed_ready_tickets(issues=issues)] == [1]
    running = issues + [_issue(5, "2026-01-05T00:00:00Z", labels=["ready-for-agent", "research", "claimed:mac-mini"])]
    assert tp._unclaimed_ready_tickets(issues=running) == []


def test_held_research_is_never_offered_even_with_its_own_lane():
    issues = [_issue(1, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "research", "held"]),
              _issue(2, "2026-01-02T00:00:00Z", labels=["ready-for-agent"])]
    assert [i["number"] for i in tp._unclaimed_ready_tickets(issues=issues)] == [2]


def test_a_ticket_on_hold_is_never_dispatched():
    issues = [_issue(102, "2026-01-01T00:00:00Z", labels=["ready-for-agent", "hold"]),
              _issue(103, "2026-01-02T00:00:00Z", labels=["ready-for-agent", "held"]),
              _issue(104, "2026-01-03T00:00:00Z", labels=["ready-for-agent"])]
    assert [i["number"] for i in tp._unclaimed_ready_tickets(issues=issues)] == [104]


# ── a busy scan lock skips the scan instead of running alongside it (#385) ──

def test_a_busy_scan_lock_reports_it_was_not_acquired(tmp_path, monkeypatch):
    import fcntl
    lock = tmp_path / "scan.lock"
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", lock)
    monkeypatch.setattr(tp, "SCAN_LOCK_TIMEOUT_S", 0.2)
    with tp._scan_lock() as got:
        assert got is True
    holder = open(lock, "w")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with tp._scan_lock() as got:
            assert got is False
    finally:
        holder.close()
    with tp._scan_lock() as got:   # freed when the holder goes away
        assert got is True


def test_main_skips_the_scan_while_another_scan_holds_the_lock(tmp_path, monkeypatch, capsys):
    import fcntl
    lock = tmp_path / "scan.lock"
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", lock)
    monkeypatch.setattr(tp, "SCAN_LOCK_TIMEOUT_S", 0.2)
    scans = []
    monkeypatch.setattr(tp, "_scan", lambda run, dry_run: scans.append(dry_run))
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    holder = open(lock, "w")
    fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        tp.main()
    finally:
        holder.close()
    assert scans == []
    assert "another scan" in capsys.readouterr().err
    tp.main()
    assert scans == [False]


def test_concurrent_mains_run_one_scan_at_a_time(tmp_path, monkeypatch):
    monkeypatch.setattr(tp, "SCAN_LOCK_PATH", tmp_path / "scan.lock")
    monkeypatch.setattr(tp, "SCAN_LOCK_TIMEOUT_S", 0.1)
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    active, peak = [0], [0]
    gate = threading.Lock()

    def slow_scan(run, dry_run):
        with gate:
            active[0] += 1; peak[0] = max(peak[0], active[0])
        time.sleep(0.5)
        with gate:
            active[0] -= 1

    monkeypatch.setattr(tp, "_scan", slow_scan)
    threads = [threading.Thread(target=tp.main) for _ in range(4)]
    [t.start() for t in threads]; [t.join() for t in threads]
    assert peak[0] == 1


# ── retry backoff at dispatch (P6, 2026-10-21) ─────────────────────────────
from datetime import datetime as _dt, timedelta as _td, timezone as _tz  # noqa: E402
import ticket_policy as _pol  # noqa: E402


def test_a_ticket_waiting_out_its_retry_time_is_skipped_and_the_next_one_runs(monkeypatch):
    later = _dt.now(_tz.utc) + _td(minutes=30)
    _setup_projects(monkeypatch, marvin=[_ticket(563, "2026-01-01T00:00:00Z"), _ticket(570, "2026-01-02T00:00:00Z")])
    monkeypatch.setattr(tp, "_retry_not_before", lambda repo, t, now=None: later if t["number"] == 563 else None)
    got = _capture(monkeypatch)
    tp.main()   # parallel off: still one ticket per scan, just not the one that is backing off
    assert [c[0] for c in got["claims"]] == [570]


def test_when_every_ticket_is_backing_off_nothing_is_claimed_and_the_scan_ends(monkeypatch):
    later = _dt.now(_tz.utc) + _td(minutes=30)
    _setup_projects(monkeypatch, marvin=[_ticket(n) for n in range(1, 40)])
    monkeypatch.setattr(tp, "_retry_not_before", lambda repo, t, now=None: later)
    got = _capture(monkeypatch)
    tp.main()
    assert got["claims"] == [] and got["dispatches"] == []


def _gh_comments(monkeypatch, comments=None, rc=0, raw=None):
    calls = []
    def run(cmd, **kw):
        calls.append(cmd)
        out = raw if raw is not None else json.dumps({"comments": comments or []})
        return SimpleNamespace(returncode=rc, stdout=out, stderr="")
    monkeypatch.setattr(tp.subprocess, "run", run)
    return calls


def test_retry_time_is_read_from_the_tickets_own_failure_comment(monkeypatch):
    now = _dt(2026, 10, 21, 20, 0, tzinfo=_tz.utc)
    _gh_comments(monkeypatch, [{"body": "Automated verification timed out: x\n" + _pol.retry_marker(now + _td(minutes=20))}])
    t = {"number": 563, "updatedAt": "2026-10-21T19:50:00Z"}
    assert REAL_RETRY_NOT_BEFORE("G-Eskayo/marvin", t, now) == now + _td(minutes=20)
    assert REAL_RETRY_NOT_BEFORE("G-Eskayo/marvin", t, now + _td(minutes=21)) is None   # its time has come


def test_an_old_ticket_costs_no_github_call(monkeypatch):
    calls = _gh_comments(monkeypatch, [])
    now = _dt(2026, 10, 21, tzinfo=_tz.utc)
    assert REAL_RETRY_NOT_BEFORE("G-Eskayo/marvin", {"number": 1, "updatedAt": "2026-10-01T00:00:00Z"}, now) is None
    assert calls == []


def test_unreadable_comments_never_block_a_dispatch(monkeypatch):
    now = _dt(2026, 10, 21, tzinfo=_tz.utc)
    t = {"number": 1, "updatedAt": "2026-10-21T00:00:00Z"}
    for kwargs in ({"rc": 1}, {"raw": "not json"}, {"raw": json.dumps([1])}, {"raw": json.dumps({"comments": None})}):
        _gh_comments(monkeypatch, **kwargs)
        assert REAL_RETRY_NOT_BEFORE("G-Eskayo/marvin", t, now) is None, kwargs
    def boom(cmd, **kw):
        raise OSError("gh missing")
    monkeypatch.setattr(tp.subprocess, "run", boom)
    assert REAL_RETRY_NOT_BEFORE("G-Eskayo/marvin", t, now) is None
    _gh_comments(monkeypatch, [])
    assert REAL_RETRY_NOT_BEFORE("G-Eskayo/marvin", {"number": 1}, now) is None   # no updatedAt: checked, nothing found


def test_a_project_with_no_machines_is_not_scanned_and_logs_nothing_per_ticket(monkeypatch, capsys):
    no_machines = {**CC_PROFILE, "machines": []}
    _setup_projects(monkeypatch, cc=[_ticket(2, title="Edit the home page")], profile=no_machines)
    got = _capture(monkeypatch)
    tp.main()
    assert got["claims"] == []
    assert "no suitable machine" not in capsys.readouterr().err


def test_live_runs_is_none_when_any_machine_cannot_be_read(monkeypatch):
    import running_tickets
    def current(unreadable=None):
        unreadable.append("macbook-pro-1")
        return [{"machine": "mac-mini-1", "repo": tp.REPO, "number": 5}]
    monkeypatch.setattr(running_tickets, "current", current)
    assert tp._live_runs() is None
    monkeypatch.setattr(running_tickets, "current", lambda unreadable=None: [{"machine": "m", "repo": tp.REPO, "number": 5}])
    assert tp._live_runs() == {(tp.REPO, 5)}
    def boom(unreadable=None):
        raise RuntimeError("ps failed")
    monkeypatch.setattr(running_tickets, "current", boom)
    assert tp._live_runs() is None


# ── refuse to dispatch while this Mac's own code is stale (marvin#458) ─────────

def _ready_one(monkeypatch, called):
    monkeypatch.setattr(tp.failure_breaker, "tripped", lambda now=None, project=None: [])
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda repo=None: [{"number": 99, "title": "t", "createdAt": "z", "labels": []}])
    monkeypatch.setattr(tp, "_select_for_profile", lambda *a, **k: ("this-mac-1", {}))
    monkeypatch.setattr(tp, "_retry_not_before", lambda *a, **k: None)
    monkeypatch.setattr(tp, "_claim", lambda *a, **k: called.append("claim") or True)
    monkeypatch.setattr(tp, "dispatch", lambda *a, **k: called.append("dispatch") or SimpleNamespace(ok=True, error=""))
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])


def _last_run():
    import job_events
    return json.loads((job_events.JOBS_DIR / "ticket-pipeline.json").read_text())["runs"][-1]


@pytest.mark.parametrize("freshness", [
    {"state": "stale", "detail": "", "behind": 5, "oldest_hours": 70.0},
    {"state": "stuck", "detail": "an unresolved merge conflict is already sitting in the working tree", "behind": None, "oldest_hours": None},
    {"state": "stuck", "detail": "1 stash(es) left over from a previous failed WIP-restore", "behind": None, "oldest_hours": None},
])
def test_stale_or_stuck_code_dispatches_nothing_and_says_why_once(monkeypatch, capsys, freshness):
    called = []
    _ready_one(monkeypatch, called)
    monkeypatch.setattr(tp.failure_breaker, "code_freshness", lambda *a, **k: freshness)
    tp.main()
    assert called == []
    err = [l for l in capsys.readouterr().err.splitlines() if "dispatch PAUSED" in l]
    assert len(err) == 1 and "code sync is stuck" in err[0] and "repo:sync" in err[0]
    run = _last_run()
    assert "stale code" in run["summary"]
    assert any(s["step"] == "Code freshness" and "PAUSED" in s["detail"] for s in run["steps"])


def test_stale_code_pauses_every_project_not_just_marvin(monkeypatch):
    called = []
    _ready_one(monkeypatch, called)
    monkeypatch.setattr(tp.pp, "runnable_repos", lambda: ["someone/other"])
    monkeypatch.setattr(tp.failure_breaker, "code_freshness", lambda *a, **k: {"state": "stale", "detail": "", "behind": 1, "oldest_hours": 3.0})
    tp.main()
    assert called == []


def test_the_guard_runs_before_anything_that_changes_github(monkeypatch):
    # Stale code also decides which PRs to send back and what ticket agents apply: none of it may run.
    called = []
    _ready_one(monkeypatch, called)
    monkeypatch.setattr(tp, "_requeue_all", lambda repos: called.append("requeue") or [])
    monkeypatch.setattr(tp, "_run_ticket_agents", lambda step, summary: called.append("agents"))
    monkeypatch.setattr(tp, "_refresh_onboarding_plans", lambda: called.append("onboarding") or "")
    monkeypatch.setattr(tp.failure_breaker, "code_freshness", lambda *a, **k: {"state": "stale", "detail": "", "behind": 1, "oldest_hours": 3.0})
    tp.main()
    assert called == []


def test_current_code_dispatches_as_before(monkeypatch):
    called = []
    _ready_one(monkeypatch, called)
    tp.main()
    assert called == ["claim", "dispatch"]
    assert any(s["step"] == "Code freshness" and s["detail"].startswith("current") for s in _last_run()["steps"])


def test_unknown_freshness_fails_open_with_a_logged_warning(monkeypatch, capsys):
    called = []
    _ready_one(monkeypatch, called)
    monkeypatch.setattr(tp.failure_breaker, "code_freshness", lambda *a, **k: {
        "state": "unknown", "detail": "no origin/main ref in ~/.agents (never fetched?)", "behind": None, "oldest_hours": None})
    tp.main()
    assert called == ["claim", "dispatch"]
    assert "WARNING" in capsys.readouterr().err and "origin/main" in _last_run()["steps"][0]["detail"]


def test_dispatch_resumes_by_itself_once_the_checkout_catches_up(monkeypatch):
    called = []
    _ready_one(monkeypatch, called)
    monkeypatch.setattr(tp.failure_breaker, "code_freshness", lambda *a, **k: {"state": "stale", "detail": "", "behind": 2, "oldest_hours": 9.0})
    tp.main()
    assert called == []
    monkeypatch.setattr(tp.failure_breaker, "code_freshness", lambda *a, **k: {"state": "current", "detail": "", "behind": 0, "oldest_hours": None})
    tp.main()
    assert called == ["claim", "dispatch"]


def test_dry_run_reports_the_pause_without_recording_anything(monkeypatch, capsys):
    called = []
    _ready_one(monkeypatch, called)
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py", "--dry-run"])
    monkeypatch.setattr(tp.failure_breaker, "code_freshness", lambda *a, **k: {"state": "stale", "detail": "", "behind": 1, "oldest_hours": 3.0})
    tp.main()
    assert called == [] and "dispatch PAUSED" in capsys.readouterr().err


# ── plan first, credit for overflow (#849): credit slots open on top while that Mac's credit is ready ────

def _credit(monkeypatch, ready: dict, **kw):
    got = _parallel(monkeypatch, **kw)
    settings = {**tp.dispatch_concurrency.load(), "credit_slots": {"mac-mini-1": 2}}
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: settings)
    monkeypatch.setattr(tp, "_credit_readiness", lambda s: dict(ready))
    return got


def _many(n):
    return [_ticket(5 + i, f"2026-02-{i + 1:02d}T00:00:00Z") for i in range(n)]


def test_with_the_minis_credit_ready_two_more_tickets_start_on_the_mini(monkeypatch):
    got = _credit(monkeypatch, {"mac-mini-1": True}, marvin=_many(6), total=3, per_project=3, local_used=2)
    tp.main()
    assert _targets(got).count("mac-mini-1") == 2 and _targets(got).count("macbook-pro-1") == 1


def test_without_credit_the_plans_limits_hold(monkeypatch):
    got = _credit(monkeypatch, {"mac-mini-1": False}, marvin=_many(6), total=3, per_project=3, local_used=2)
    tp.main()
    assert _targets(got) == ["macbook-pro-1"]


def test_a_readiness_probe_that_fails_opens_nothing(monkeypatch):
    got = _parallel(monkeypatch, marvin=_many(6), total=3, per_project=3, local_used=2)
    settings = {**tp.dispatch_concurrency.load(), "credit_slots": {"mac-mini-1": 2}}
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: settings)
    monkeypatch.setattr(tp, "_machine_registry", lambda: {"mac-mini-1": {"is_self": True}})
    monkeypatch.setattr(tp.dispatch_concurrency, "credit_ready_local", lambda *a, **k: (_ for _ in ()).throw(OSError("x")))
    tp.main()
    assert _targets(got) == ["macbook-pro-1"]


def test_credit_readiness_only_asks_machines_that_have_credit_slots(monkeypatch):
    asked = []
    monkeypatch.setattr(tp.dispatch_concurrency, "credit_ready_local", lambda *a, **k: asked.append("local") or True)
    monkeypatch.setattr(tp.dispatch_concurrency, "credit_ready_remote", lambda host, **k: asked.append(host) or True)
    monkeypatch.setattr(tp, "_machine_registry", lambda: {"mac-mini-1": {"is_self": False, "tailscale_hostname": "mini"},
                                                          "macbook-pro-1": {"is_self": True, "tailscale_hostname": "mbp"}})
    ready = tp._credit_readiness({"credit_slots": {"mac-mini-1": 2, "macbook-pro-1": 0}})
    assert ready == {"mac-mini-1": True} and asked == ["mini"]


# ── memory guard (marvin#845): checked before the claim, so a waiting ticket stays unclaimed and ready ────────

def _one_ready(monkeypatch, device=("mac-mini-1", {"is_self": True})):
    monkeypatch.setattr(tp, "_unclaimed_ready_tickets", lambda: [
        {"number": 845, "title": "memory guard", "createdAt": "2026-01-01T00:00:00Z", "labels": []}])
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: device)
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])


def test_under_memory_pressure_this_mac_neither_claims_nor_dispatches_and_queues_a_rescan(monkeypatch, capsys):
    import memory_guard
    _one_ready(monkeypatch)
    seen = []
    monkeypatch.setattr(memory_guard, "guard", lambda what, argv, cwd, **k: seen.append((what, argv, k.get("key"))) or
                        {"ok": False, "queued": True, "message": f"The Mac mini's memory is under pressure, so {what} waits."})
    monkeypatch.setattr(tp, "_claim", lambda *a, **k: pytest.fail("no claim while memory is under pressure"))
    monkeypatch.setattr(tp, "dispatch", lambda *a, **k: pytest.fail("no dispatch while memory is under pressure"))
    tp.main()
    what, argv, key = seen[0]
    assert what == "#845" and key == "ticket-pipeline"
    assert argv[-1].endswith("ticket_pipeline.py"), "when pressure drops the scan runs again and picks the ticket up"


def test_with_normal_memory_the_ticket_is_claimed_and_dispatched(monkeypatch):
    import memory_guard
    _one_ready(monkeypatch)
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})
    claimed = []
    monkeypatch.setattr(tp, "_claim", lambda n, l, **kw: claimed.append(n) or True)
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: SimpleNamespace(ok=True, device_id="mac-mini-1"))
    tp.main()
    assert claimed == [845]


def test_another_macs_dispatch_does_not_read_this_macs_memory(monkeypatch):
    import memory_guard
    _one_ready(monkeypatch, device=("macbook-pro-1", {"is_self": False}))
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: pytest.fail("not this Mac's memory"))
    monkeypatch.setattr(tp, "_claim", lambda n, l, **kw: True)
    sent = []
    monkeypatch.setattr(tp, "dispatch", lambda *a, **kw: sent.append(kw["target"]) or SimpleNamespace(ok=True, device_id="macbook-pro-1"))
    tp.main()
    assert sent == ["macbook-pro-1"]


# ── box builds (marvin #951): a Linux-safe ticket can go to a VM on mac-mini-2012 ──────────────────────────────────

def _box_env(monkeypatch, routes=(True, None), start_ok=True, claim_ok=True):
    import box_build
    calls = {"claims": [], "starts": [], "releases": [], "dispatches": []}
    monkeypatch.setattr(box_build, "routes", lambda repo, ticket, settings: routes)
    monkeypatch.setattr(box_build, "start", lambda ref, run_id: calls["starts"].append((ref, run_id)) or start_ok)
    monkeypatch.setattr(tp, "_claim", lambda n, label, **kw: calls["claims"].append((n, label, kw)) or claim_ok)
    monkeypatch.setattr(tp, "_release", lambda n, label, *a, **kw: calls["releases"].append((n, label)))
    monkeypatch.setattr(tp, "dispatch", lambda cmd, **kw: calls["dispatches"].append(cmd) or SimpleNamespace(ok=True))
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: ("mac-mini-1", {"is_self": True}))
    run = SimpleNamespace(step=lambda *a: None, summary=lambda *a: None, fail=lambda *a: calls.setdefault("fail", a))
    return calls, run


def test_a_box_routed_ticket_is_claimed_for_the_box_and_never_dispatched_to_a_mac_or_the_box_host(monkeypatch):
    calls, run = _box_env(monkeypatch)
    out = tp._dispatch_one(tp.REPO, {"number": 21, "title": "t"}, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])
    assert out == "started"
    assert calls["claims"][0][1] == "mac-mini-2012" and calls["claims"][0][2]["repo"] == tp.REPO
    assert calls["starts"] == [("G-Eskayo/marvin#21", calls["claims"][0][2]["run_id"])]
    assert calls["dispatches"] == [], "a box build never runs as a dispatched command (on a Mac or on the box host)"


def test_a_box_runner_that_cannot_start_gives_the_claim_back(monkeypatch):
    calls, run = _box_env(monkeypatch, start_ok=False)
    out = tp._dispatch_one(tp.REPO, {"number": 21, "title": "t"}, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])
    assert out == "failed" and calls["releases"] == [(21, "mac-mini-2012")]


def test_a_lost_claim_race_starts_nothing(monkeypatch):
    calls, run = _box_env(monkeypatch, claim_ok=False)
    out = tp._dispatch_one(tp.REPO, {"number": 21, "title": "t"}, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])
    assert out == "failed" and calls["starts"] == []


def test_a_ticket_the_box_wont_take_goes_to_the_macs_as_before(monkeypatch):
    calls, run = _box_env(monkeypatch, routes=(False, "#21 stays on a Mac: it mentions 'Xcode'"))
    out = tp._dispatch_one(tp.REPO, {"number": 21, "title": "t"}, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])
    assert out == "started" and calls["starts"] == [] and len(calls["dispatches"]) == 1
    assert calls["claims"][0][1] == "mac-mini"


def test_a_crashing_box_router_never_stops_the_macs(monkeypatch):
    import box_build
    calls, run = _box_env(monkeypatch)
    monkeypatch.setattr(box_build, "routes", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    out = tp._dispatch_one(tp.REPO, {"number": 21, "title": "t"}, 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])
    assert out == "started" and calls["starts"] == [] and len(calls["dispatches"]) == 1


def test_a_dry_run_claims_nothing_for_the_box(monkeypatch):
    calls, run = _box_env(monkeypatch)
    assert tp._dispatch_one(tp.REPO, {"number": 21, "title": "t"}, 1, run.step, run.summary, run.fail, True, {}, {}, 0, []) == "started"
    assert calls["claims"] == [] and calls["starts"] == []


def test_the_box_has_its_own_claim_label_never_the_m4_minis():
    assert tp._label_for_device("mac-mini-2012") == "mac-mini-2012"
    assert tp._label_for_device("mac-mini-1") == "mac-mini"


# ── the box takes a later Linux-safe ticket when no Mac can take the head of the queue (2026-11-12) ────────────────
# Live, 2026-11-12: 21 marvin tickets carried linux-ok, the box was online with a free slot, and a merge on the Mini
# made every scan skip each project at its first ticket, so the box was never asked and built nothing since 10-30.

def _no_mac_box(monkeypatch, marvin, routes):
    import box_build
    got = _parallel(monkeypatch, marvin=marvin, total=4, per_project=4)
    asked, starts = [], []
    monkeypatch.setattr(tp, "_select_for_profile", lambda *a, **k: None)
    monkeypatch.setattr(box_build, "routes", lambda repo, ticket, settings: asked.append(ticket["number"]) or routes(ticket))
    monkeypatch.setattr(box_build, "start", lambda ref, run_id: starts.append(ref) or True)
    return got, asked, starts


def _linux(t):
    # Mock for box_build.routes that checks label first, then auto-decides if needed (AC 2).
    if any(l["name"] == "linux-ok" for l in t.get("labels", [])):
        return (True, None)
    # Auto-decide: check if ticket text looks Mac-only. For test purposes, any ticket with backtick-quoted
    # files or no Mac keywords is considered linux-safe; otherwise it needs a Mac.
    import re
    text = " ".join(str(v or "") for v in [t.get("title"), t.get("body")])
    text_lower = text.lower()
    # Check for Mac keywords
    for keyword in ("macos", "xcode", "swift", "launchd", "electron"):
        if re.search(r"\b" + keyword + r"\b", text_lower):
            return (False, f"#{t['number']} looks Mac-only: mentions '{keyword}'")
    # Check for planned files (backtick-quoted)
    planned_files = [m.group(1) for m in re.finditer(r"`([^`]+)`", text)]
    if planned_files:
        # Has files: check if all are safe (simple heuristic: .py, .sh, .md, .json are safe)
        safe_exts = (".py", ".sh", ".md", ".json", ".yml", ".yaml", ".txt", ".cfg", ".ini", ".toml")
        for f in planned_files:
            if not any(f.lower().endswith(ext) for ext in safe_exts):
                return (False, f"#{t['number']} looks Mac-only: names file {f}")
        # All planned files are safe
        return (True, None)
    # No files named and no Mac keywords: needs a Mac (conservative)
    return (False, f"#{t['number']} looks Mac-only: no specific files mentioned")


def test_when_no_mac_can_take_the_first_ticket_the_box_builds_a_later_linux_ok_one(monkeypatch):
    got, asked, starts = _no_mac_box(monkeypatch, [_ticket(5), _ticket(6, "2026-02-02T00:00:00Z", labels=["linux-ok"])], _linux)
    tp.main()
    assert starts == ["G-Eskayo/marvin#6"]
    assert [c[0] for c in got["claims"]] == [6] and got["claims"][0][1] == "mac-mini-2012"
    assert got["dispatches"] == []


def test_box_fallback_now_asks_about_unlabelled_tickets_too(monkeypatch):
    # AC 2 test 10: _box_fallback now auto-decides linux-safety from text instead of requiring the linux-ok label.
    # The head ticket (5) is Mac-only (mentions xcode), so _dispatch_one tries it and fails, calling _box_fallback.
    # _box_fallback auto-decides tickets 6 and 7 as safe (Python files in backticks).
    # With parallel dispatch, both 6 and 7 are eventually dispatched in separate iterations.
    got, asked, starts = _no_mac_box(monkeypatch,
                                      [_ticket(5, title="Fix xcode build", body="xcode issue in `ios/app.swift`"),
                                       _ticket(6, "2026-02-02T00:00:00Z", body="update `lib/y.py`"),
                                       _ticket(7, "2026-02-03T00:00:00Z", body="add `lib/z.py`")],
                                      _linux)
    tp.main()
    # _dispatch_one asks about 5 in each iteration; _box_fallback asks about 6, then 7.
    # Parallel dispatch allows both 6 and 7 to be dispatched.
    assert asked == [5, 6, 5, 7, 5] and len(starts) == 2 and all(s in ["G-Eskayo/marvin#6", "G-Eskayo/marvin#7"] for s in starts)


def test_a_box_wide_refusal_stops_the_search_instead_of_asking_about_every_ticket(monkeypatch):
    tickets = [_ticket(5)] + [_ticket(n, f"2026-02-0{n - 4}T00:00:00Z", labels=["linux-ok"]) for n in (6, 7, 8)]
    got, asked, starts = _no_mac_box(monkeypatch, tickets, lambda t: (False, "mac-mini-2012 is offline"))
    tp.main()
    assert asked == [5, 6] and starts == []


def test_the_box_takes_one_ticket_per_scan_when_parallel_dispatch_is_off(monkeypatch):
    tickets = [_ticket(5), _ticket(6, "2026-02-02T00:00:00Z", labels=["linux-ok"]), _ticket(7, "2026-02-03T00:00:00Z", labels=["linux-ok"])]
    got, asked, starts = _no_mac_box(monkeypatch, tickets, _linux)
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: dict(tp.dispatch_concurrency.DEFAULTS))
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    tp.main()
    assert len(starts) <= 1


# ── evidence lookup should work correctly across multi-project scenarios ──

def test_a_pr_that_closes_multiple_tickets_excludes_all_of_them(monkeypatch):
    """One PR closing multiple tickets: PR closes #7 and #8, control #9 ready-for-agent.
    Only #9 stays ready; #7 and #8 are excluded by the open PR."""
    _stub_issues(monkeypatch, [
        _issue(7, "2026-01-01T00:00:00Z", labels=["ready-for-agent"]),
        _issue(8, "2026-01-02T00:00:00Z", labels=["ready-for-agent"]),
        _issue(9, "2026-01-03T00:00:00Z", labels=["ready-for-agent"]),
    ])
    pr_facts = {
        "prs": [{"number": 100, "body": "Closes #7\nCloses #8", "headRefName": "fix/both"}],
        "branches": [], "rescue": [], "commits": []
    }
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: pr_facts)
    result = tp._unclaimed_ready_tickets()
    assert [i["number"] for i in result] == [9]


def test_a_pr_closed_without_merging_makes_ticket_ready_again(monkeypatch):
    """PR that closes a ticket is later closed without merging: ticket ready again on next read.
    Proves no caching of old exclusion state."""
    issues = [_issue(7, "2026-01-01T00:00:00Z", labels=["ready-for-agent"])]
    _stub_issues(monkeypatch, issues)

    pr_facts_with_open_pr = {
        "prs": [{"number": 100, "body": "Closes #7", "headRefName": "fix/7"}],
        "branches": [], "rescue": [], "commits": []
    }
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: pr_facts_with_open_pr)
    result_first = tp._unclaimed_ready_tickets()
    assert [i["number"] for i in result_first] == []

    pr_facts_without_pr = {"prs": [], "branches": [], "rescue": [], "commits": []}
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: pr_facts_without_pr)
    result_second = tp._unclaimed_ready_tickets()
    assert [i["number"] for i in result_second] == [7]


# ── a scan that can't start anything is blocked, not passed (marvin#1421) ─────────────────────────────────────────
# 11-23 to 11-30: every scan found ~197 ready tickets, started none (disk under the guard, the MacBook asleep) and was
# marked passed, so nothing told the owner for a week.

def _scan_run():
    rec = {"steps": [], "blocked": None}
    run = SimpleNamespace(step=lambda name, detail=None: rec["steps"].append((name, detail)), summary=lambda *a: None,
                          fail=lambda *a: None, block=lambda why: rec.update(blocked=why))
    return run, rec


def _no_box(monkeypatch, running=()):
    import box_build
    monkeypatch.setattr(box_build, "running", lambda: list(running))


def test_ready_tickets_and_nothing_started_or_running_is_blocked_with_the_reason(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], disk=9)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", ("mac-mini-1",))
    _no_box(monkeypatch)
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert got["claims"] == []
    assert rec["blocked"] and "disk 9 GB free" in rec["blocked"]


def test_a_busy_machine_is_not_a_stall(monkeypatch):
    # "mac-mini-1 is full: 1 of 1 slots in use" means work is happening
    got = _parallel(monkeypatch, marvin=[_ticket(5)], local_used=9, inflight={tp.REPO: 1}, per_project=4)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", ("mac-mini-1",))
    _no_box(monkeypatch)
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert got["claims"] == [] and rec["blocked"] is None


def test_a_box_build_running_is_not_a_stall(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)], disk=9)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", ("mac-mini-1",))
    _no_box(monkeypatch, running=[{"run_id": "abc"}])
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert rec["blocked"] is None


def test_a_scan_that_started_a_ticket_is_not_blocked(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)])
    _no_box(monkeypatch)
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert got["claims"] and rec["blocked"] is None


def test_nothing_ready_is_not_blocked(monkeypatch):
    _parallel(monkeypatch)
    _no_box(monkeypatch)
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert rec["blocked"] is None


def test_a_dry_run_never_blocks(monkeypatch):
    _parallel(monkeypatch, marvin=[_ticket(5)], disk=9)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", ("mac-mini-1",))
    _no_box(monkeypatch)
    run, rec = _scan_run()
    tp._scan(run, dry_run=True)
    assert rec["blocked"] is None


def test_parallel_off_with_no_machine_is_blocked_too(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)])
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: dict(tp.dispatch_concurrency.DEFAULTS))
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: None)
    monkeypatch.setattr(tp, "_inflight_by_repo", lambda repos: {})
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    _no_box(monkeypatch)
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert got["claims"] == [] and rec["blocked"] and "not available" in rec["blocked"]


def test_parallel_off_with_a_ticket_running_here_is_not_blocked(monkeypatch):
    _parallel(monkeypatch, marvin=[_ticket(5)])
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: dict(tp.dispatch_concurrency.DEFAULTS))
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: None)
    monkeypatch.setattr(tp, "_inflight_by_repo", lambda repos: {})
    monkeypatch.setattr(tp, "_local_busy", lambda: True)
    _no_box(monkeypatch)
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert rec["blocked"] is None


def test_an_unreadable_running_count_never_blocks(monkeypatch):
    # can't tell whether anything is running: say nothing rather than raise a false alarm
    _parallel(monkeypatch, marvin=[_ticket(5)], disk=9)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", ("mac-mini-1",))
    import box_build
    monkeypatch.setattr(box_build, "running", lambda: (_ for _ in ()).throw(OSError("ssh")))
    run, rec = _scan_run()
    tp._scan(run, dry_run=False)
    assert rec["blocked"] is None


def test_main_records_a_blocked_run_in_the_run_log(monkeypatch):
    import job_events
    _parallel(monkeypatch, marvin=[_ticket(5)], disk=9)
    monkeypatch.setattr(tp, "MARVIN_MACHINES", ("mac-mini-1",))
    _no_box(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["ticket_pipeline.py"])
    tp.main()
    last = json.loads((job_events.JOBS_DIR / "ticket-pipeline.json").read_text())["runs"][-1]
    assert last["status"] == "blocked" and "disk 9 GB" in last["error"]


# ── a remote Mac fills its machine_slots under parallel dispatch (#1474) ──────

def _remote_parallel(monkeypatch, remote_used, slots=2):
    calls = []
    def select(target=None, **kw):
        calls.append(kw)
        return (target, {"is_self": False})
    monkeypatch.setattr(tp, "select_machine", select)
    settings = {**tp.dispatch_concurrency.DEFAULTS, "parallel": True, "max_total": 5, "max_per_project": 4,
                "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": slots}, "remote_used": remote_used}
    monkeypatch.setattr(tp, "_free_disk_gb", lambda: 100)
    monkeypatch.setattr(tp, "_github_budget_pct", lambda: 90)
    return settings, calls


def test_a_remote_mac_with_one_live_ticket_and_two_slots_is_offered(monkeypatch):
    settings, calls = _remote_parallel(monkeypatch, {"macbook-pro-1": 1})
    assert tp._select_for_profile({"machines": ["macbook-pro-1"]}, settings)[0] == "macbook-pro-1"
    assert calls == [{"ignore_busy": True}]   # its single busy flag no longer speaks for two slots


def test_a_remote_mac_whose_slots_are_full_is_refused(monkeypatch):
    settings, _ = _remote_parallel(monkeypatch, {"macbook-pro-1": 2})
    refusals = []
    assert tp._select_for_profile({"machines": ["macbook-pro-1"]}, settings, refusals=refusals) is None
    assert refusals


def test_this_scans_own_dispatch_counts_on_top_of_the_live_ones(monkeypatch):
    settings, _ = _remote_parallel(monkeypatch, {"macbook-pro-1": 1})
    assert tp._select_for_profile({"machines": ["macbook-pro-1"]}, settings, taken={"macbook-pro-1": 1}) is None


def test_a_remote_mac_that_cannot_be_read_is_never_assumed_free(monkeypatch):
    settings, _ = _remote_parallel(monkeypatch, {})   # read failed: not in the map
    refusals = []
    assert tp._select_for_profile({"machines": ["macbook-pro-1"]}, settings, refusals=refusals) is None
    assert any("couldn't read" in r for r in refusals)


def test_with_parallel_off_the_busy_flag_still_decides(monkeypatch):
    calls = []
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **kw: calls.append(kw) or (target, {"is_self": False}))
    tp._select_for_profile({"machines": ["macbook-pro-1"]})
    assert calls == [{}]


def test_remote_slots_used_counts_live_tickets_per_reachable_mac(monkeypatch):
    import running_tickets
    def current(unreadable=None, disk=None):
        unreadable.append("macbook-air-1")
        return [{"machine": "macbook-pro-1", "repo": "r", "number": 1}, {"machine": "macbook-pro-1", "repo": "r", "number": 2},
                {"machine": "mac-mini-1", "repo": "r", "number": 3}]
    monkeypatch.setattr(running_tickets, "current", current)
    monkeypatch.setattr(tp, "_remote_macs", lambda: ["macbook-pro-1", "macbook-air-1"])
    assert tp._remote_slots_used() == {"macbook-pro-1": 2}


def test_remote_slots_used_is_empty_when_nothing_can_be_read(monkeypatch):
    import running_tickets
    def boom(unreadable=None, disk=None):
        raise OSError("no network")
    monkeypatch.setattr(running_tickets, "current", boom)
    monkeypatch.setattr(tp, "_remote_macs", lambda: ["macbook-pro-1"])
    assert tp._remote_slots_used() == {}


def test_with_parallel_on_the_dispatch_itself_skips_the_remote_busy_flag(monkeypatch):
    # #1474 follow-up: the selector skipped the busy flag but dispatch() asked select_machine again without it, so a
    # laptop already running one ticket refused the second at the last step and the claim was released.
    got = _parallel(monkeypatch, marvin=[_ticket(5)])
    tp.main()
    assert got["dispatches"] and all(kw.get("ignore_busy") is True for _a, kw in got["dispatches"])


def test_with_parallel_off_the_dispatch_keeps_the_busy_flag(monkeypatch):
    got = _parallel(monkeypatch, marvin=[_ticket(5)])
    monkeypatch.setattr(tp.dispatch_concurrency, "load", lambda path=None: dict(tp.dispatch_concurrency.DEFAULTS))
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    tp.main()
    assert got["dispatches"] and all(not kw.get("ignore_busy") for _a, kw in got["dispatches"])


# ── box settles GitHub refused (#1486) ─────────────────────────────────────────

def _box_scan_state(monkeypatch, tmp_path):
    """_live_runs over the real running_tickets/box_build readers, with no other Mac and an empty box."""
    import box_build
    import running_tickets
    import task_dispatch
    monkeypatch.setattr(box_build, "SETTLE_QUEUE_DIR", tmp_path / "box-settle-queue")
    monkeypatch.setattr(box_build, "RECORDS_DIR", tmp_path / "box")
    monkeypatch.setattr(box_build, "LOG_PATH", tmp_path / "box-builds.jsonl")
    monkeypatch.setattr(task_dispatch, "registry_id", lambda: "mac-mini-1")
    monkeypatch.setattr(task_dispatch, "remote_devices", lambda: {})
    monkeypatch.setattr(running_tickets, "_local_ps", lambda: "")
    return box_build


def _stale_releases(live, hours_idle=7):
    from datetime import timedelta
    import ticket_agents as ta
    now = datetime.now(timezone.utc)
    t = {"number": 961, "title": "t", "body": "", "labels": [{"name": "claimed:mac-mini-2012"}],
         "createdAt": (now - timedelta(days=2)).isoformat(), "updatedAt": (now - timedelta(hours=hours_idle)).isoformat()}
    running = None if live is None else {n for r, n in live if r == tp.REPO}
    return [a for a in ta.plan_stale_claims(tp.REPO, [t], set(), now, running=running) if a["op"] == "remove_label"]


def test_a_box_claim_with_a_queued_settle_is_not_released_by_the_scan(monkeypatch, tmp_path):
    bb = _box_scan_state(monkeypatch, tmp_path)
    assert bb._queue_settle(961, {"raised": False}, [], repo=tp.REPO, run_id="abc123", claim_label=bb.CLAIM_LABEL)
    live = tp._live_runs()
    assert live == {(tp.REPO, 961)}
    assert _stale_releases(live) == []


def test_a_box_claim_with_no_build_and_no_queued_settle_is_released_by_the_scan(monkeypatch, tmp_path):
    """Acceptance: claimed by the box, no record running, no pending settle -> the scan's stale-claim pass releases it."""
    _box_scan_state(monkeypatch, tmp_path)
    live = tp._live_runs()
    assert live == set()
    [act] = _stale_releases(live)
    assert act["arg"] == "claimed:mac-mini-2012"


def test_an_unreadable_box_queue_never_lets_the_dead_claim_rule_guess(monkeypatch, tmp_path):
    bb = _box_scan_state(monkeypatch, tmp_path)
    def boom(*a, **k):
        raise bb.SettleQueueUnreadable("permission denied")
    monkeypatch.setattr(bb, "active_tickets", boom)
    live = tp._live_runs()
    assert live is None
    assert _stale_releases(live) == []   # 7h idle: only the 48h untouched rule may release now


def test_the_scan_retries_queued_box_settles_and_says_what_happened(monkeypatch, tmp_path):
    bb = _box_scan_state(monkeypatch, tmp_path)
    import run_ticket
    calls = []
    monkeypatch.setattr(run_ticket, "settle", lambda n, o, f, **k: calls.append(n) or dict(o))
    assert tp._retry_box_settles() == "none pending"
    bb._queue_settle(961, {"raised": False}, [], repo=tp.REPO, run_id="abc123", claim_label=bb.CLAIM_LABEL)
    assert tp._retry_box_settles() == "1 settled" and calls == [961]
    bb._queue_settle(962, {"raised": False}, [], repo=tp.REPO, run_id="abc124", claim_label=bb.CLAIM_LABEL)
    def refused(*a, **k):
        raise RuntimeError("gh-gate: cooldown")
    monkeypatch.setattr(run_ticket, "settle", refused)
    assert tp._retry_box_settles() == "1 retry failed"
    import fcntl
    with open(bb.SETTLE_QUEUE_DIR / bb.SETTLE_LOCK_NAME, "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        assert tp._retry_box_settles() == "another scan is retrying them"
    monkeypatch.setattr(bb, "retry_pending_settles", lambda: 1 / 0)
    assert tp._retry_box_settles().startswith("skipped")


# ── disk-free GB monitoring ──────────────────────────────────────────────────

def test_remote_reads_gets_tickets_and_disk_from_one_read_per_mac(monkeypatch):
    """#960 review: one ssh per remote Mac per scan gives both its live tickets and its free disk; the dispatch-state
    read (a second ssh, 10 s timeout each when the laptop sleeps) is never made."""
    import running_tickets
    import task_dispatch
    calls = []

    def current(unreadable=None, disk=None):
        calls.append(1)
        unreadable.append("macbook-air-1")
        disk["macbook-pro-1"] = 120.0
        return [{"machine": "macbook-pro-1", "repo": "r", "number": 1}]
    monkeypatch.setattr(running_tickets, "current", current)
    monkeypatch.setattr(task_dispatch, "_read_remote_dispatch_state", lambda host: (_ for _ in ()).throw(AssertionError("second ssh")))
    monkeypatch.setattr(tp, "_remote_macs", lambda: ["macbook-pro-1", "macbook-air-1"])
    used, disk = tp._remote_reads()
    assert calls == [1]
    assert used == {"macbook-pro-1": 1}
    assert disk == {"macbook-pro-1": 120.0}   # the asleep air has no entry: the selector reads None and refuses it


def test_remote_reads_nothing_readable(monkeypatch):
    import running_tickets
    monkeypatch.setattr(running_tickets, "current", lambda unreadable=None, disk=None: 1 / 0)
    monkeypatch.setattr(tp, "_remote_macs", lambda: ["macbook-pro-1"])
    assert tp._remote_reads() == ({}, {})


def test_select_for_profile_parallel_refuses_low_remote_disk(monkeypatch):
    """In parallel mode, a remote machine with low disk should be refused."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: (target, {"is_self": False}))
    refusals = []
    result = tp._select_for_profile(
        {"machines": ["macbook-pro-1"]},
        settings={
            "parallel": True,
            "max_total": 2,
            "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1},
            "remote_disk_gb": {"macbook-pro-1": 2.0},
            "guards": {"min_disk_gb": 15, "min_github_budget_pct": 20},
        },
        refusals=refusals
    )
    assert result is None
    assert any("macbook-pro-1" in r and "disk" in r for r in refusals)


def test_select_for_profile_parallel_self_unaffected_by_remote_disk(monkeypatch):
    """When picking self in parallel mode, remote disk status doesn't matter."""
    monkeypatch.setattr(tp, "select_machine", lambda target=None, **_: ("mac-mini-1", {"is_self": True}))
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    monkeypatch.setattr(tp, "_free_disk_gb", lambda: 50.0)
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: [])
    result = tp._select_for_profile(
        {"machines": ["mac-mini-1"]},
        settings={
            "parallel": True,
            "max_total": 2,
            "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1},
            "remote_disk_gb": {"macbook-pro-1": 0.5},
            "guards": {"min_disk_gb": 15, "min_github_budget_pct": 20},
        }
    )
    assert result[0] == "mac-mini-1"


def test_select_for_profile_parallel_both_machines_low_leaves_pool_unclaimed(monkeypatch):
    """When all machines have low disk, neither should be selected."""
    def mock_select_machine(target=None, **_):
        if target == "mac-mini-1":
            return (target, {"is_self": True})
        elif target == "macbook-pro-1":
            return (target, {"is_self": False, "tailscale_hostname": "laptop.ts"})
        return None

    monkeypatch.setattr(tp, "select_machine", mock_select_machine)
    monkeypatch.setattr(tp, "_local_busy", lambda: False)
    monkeypatch.setattr(tp, "_free_disk_gb", lambda: 10.0)
    monkeypatch.setattr(tp.pp, "missing_here", lambda p: [])

    result = tp._select_for_profile(
        {"machines": ["mac-mini-1", "macbook-pro-1"]},
        settings={
            "parallel": True,
            "max_total": 2,
            "machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1},
            "remote_disk_gb": {"macbook-pro-1": 1.0},
            "guards": {"min_disk_gb": 15, "min_github_budget_pct": 20},
        },
        refusals=[]
    )
    assert result is None


# --- _open_issues with gh_etag_cache integration ---

def test_open_issues_calls_cached_issue_list(monkeypatch, tmp_path):
    """_open_issues uses gh_etag_cache.cached_issue_list."""
    import gh_etag_cache

    monkeypatch.setattr(gh_etag_cache, "CACHE_DIR", tmp_path / "cache")

    called = []
    def mock_list(repo, *, state, limit):
        called.append((repo, state, limit))
        return [{"number": 1, "title": "issue 1", "createdAt": "2026-10-01T00:00:00Z"}]

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)

    result = tp._open_issues(repo="o/test")

    assert called == [("o/test", "open", 1000)]
    assert result == [{"number": 1, "title": "issue 1", "createdAt": "2026-10-01T00:00:00Z"}]
    assert "o/test" not in tp._UNREADABLE


def test_open_issues_records_unreadable_on_error(monkeypatch, tmp_path):
    """_open_issues records repo in _UNREADABLE on failure."""
    import gh_etag_cache

    monkeypatch.setattr(gh_etag_cache, "CACHE_DIR", tmp_path / "cache")
    tp._UNREADABLE.clear()

    def mock_list(repo, *, state, limit):
        raise gh_etag_cache.GhListError("test error", 1, "gh: test error")

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)

    result = tp._open_issues(repo="o/test")

    assert result is None
    assert "o/test" in tp._UNREADABLE
    assert "test error" in tp._UNREADABLE["o/test"]


def test_open_issues_retries_on_rate_limit(monkeypatch, tmp_path):
    """_open_issues retries on rate limit error."""
    import gh_etag_cache

    monkeypatch.setattr(gh_etag_cache, "CACHE_DIR", tmp_path / "cache")
    tp._UNREADABLE.clear()

    attempts = []
    def mock_list(repo, *, state, limit):
        attempts.append(1)
        if len(attempts) < 2:
            raise gh_etag_cache.GhListError("deferred", 75, "gh-gate: API rate limit: background call deferred")
        return [{"number": 1}]

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)
    # Mock time.sleep to avoid waiting in tests
    monkeypatch.setattr(tp, "_sleep", lambda s: None)

    result = tp._open_issues(repo="o/test")

    assert len(attempts) == 2  # First attempt failed, second succeeded
    assert result == [{"number": 1}]
    assert "o/test" not in tp._UNREADABLE


def test_open_issues_gives_up_after_retries(monkeypatch, tmp_path):
    """_open_issues stops retrying after LIST_RETRIES attempts."""
    import gh_etag_cache

    monkeypatch.setattr(gh_etag_cache, "CACHE_DIR", tmp_path / "cache")
    tp._UNREADABLE.clear()

    attempts = []
    def mock_list(repo, *, state, limit):
        attempts.append(1)
        raise gh_etag_cache.GhListError("deferred", 75, "gh-gate: API rate limit: background call deferred")

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)
    monkeypatch.setattr(tp, "_sleep", lambda s: None)

    result = tp._open_issues(repo="o/test")

    # Should retry LIST_RETRIES + 1 times total (0, 1, 2)
    assert len(attempts) == tp.LIST_RETRIES + 1
    assert result is None
    assert "o/test" in tp._UNREADABLE


def test_open_issues_clears_unreadable_on_success(monkeypatch, tmp_path):
    """_open_issues removes repo from _UNREADABLE on success."""
    import gh_etag_cache

    monkeypatch.setattr(gh_etag_cache, "CACHE_DIR", tmp_path / "cache")

    # Pre-populate _UNREADABLE
    tp._UNREADABLE["o/test"] = "previous error"

    def mock_list(repo, *, state, limit):
        return [{"number": 1}]

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)

    result = tp._open_issues(repo="o/test")

    assert result == [{"number": 1}]
    assert "o/test" not in tp._UNREADABLE


def test_the_conflict_resolver_may_actually_edit_in_dont_ask(monkeypatch, tmp_path):
    """#1670: tools="Read,Edit" in dontAsk without Edit allowed refused every edit, so every repair failed."""
    import marvin_launcher
    seen = {}

    class R:
        cost_usd, text, exit_code = 0.0, "", 0

    def fake_launch(kind, prompt, **kw):
        seen.update(kw)
        return R()

    monkeypatch.setattr(marvin_launcher, "launch", fake_launch)
    tp._resolve_hunks_with_model(str(tmp_path), "resolve")
    allowed = {t.strip().split("(")[0] for t in (seen.get("allowed_tools") or "").split(",")}
    assert "Edit" in allowed or seen.get("permission_mode") in (None, "acceptEdits")


# ── #1544 review findings ──

def test_within_a_tier_a_labelled_ticket_still_beats_an_unlabelled_bug():
    # ADR 0086 §3 keeps the old rule "labelled first, then bugs (#237)"; the draft had silently swapped them
    labelled = {"number": 1, "title": "a", "createdAt": "2026-10-02T00:00:00Z", "_score": 12.0,
                "labels": [{"name": "priority:p1"}, {"name": "enhancement"}]}
    bug = {"number": 2, "title": "b", "createdAt": "2026-10-01T00:00:00Z", "_score": 12.0, "labels": [{"name": "bug"}]}
    assert tp.ticket_policy.priority_for(12.0) == "priority:p1"     # same tier, one by label, one by score
    assert _first(labelled, bug) == 1


def _stale_ticket():
    return {"number": 20, "title": "old spec", "createdAt": "2026-08-01T00:00:00Z", "labels": [{"name": "ready-for-agent"}]}


def test_the_spec_recheck_reads_the_stamped_list_and_never_lists_issues_again(monkeypatch):
    import spec_recheck
    finishing = {"number": 30, "title": "newer work", "createdAt": "2026-12-01T00:00:00Z", "labels": [], "_finishing": "review-findings"}
    monkeypatch.setitem(tp._SCAN_ISSUES_CACHE, tp.REPO, [_stale_ticket(), finishing])
    monkeypatch.setattr(tp, "_open_issues", lambda *a, **k: (_ for _ in ()).throw(AssertionError("listed issues again")))
    seen = []
    monkeypatch.setattr(spec_recheck, "is_stale", lambda t, now: True)
    monkeypatch.setattr(spec_recheck, "check", lambda t, cands: seen.append([c["number"] for c in cands]) or {"verdict": "supersede", "reason": "x"})
    edits = []
    monkeypatch.setattr(tp.subprocess, "run", lambda cmd, **k: edits.append(cmd) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    run = SimpleNamespace(step=lambda *a: None, summary=lambda *a: None, fail=lambda *a: None)
    out = tp._dispatch_one(tp.REPO, _stale_ticket(), 1, run.step, run.summary, run.fail, False, {}, {}, 0, [])
    assert seen == [[30]] and out == "superseded"


def test_the_ready_list_leaves_its_stamped_issues_for_the_recheck(monkeypatch):
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: None)
    monkeypatch.setattr(tp, "_score_ready", lambda *a, **k: None)
    tp._SCAN_ISSUES_CACHE.pop(tp.REPO, None)
    t = {"number": 1, "title": "a", "createdAt": "2026-10-01T00:00:00Z", "labels": [{"name": "ready-for-agent"}, {"name": "needs-reengagement"}], "_score": 0.0}
    tp._unclaimed_ready_tickets(repo=tp.REPO, issues=[t], wip_cap=5)
    cached = tp._SCAN_ISSUES_CACHE.get(tp.REPO)
    assert cached and cached[0].get("_finishing") == "needs-reengagement"


def test_the_low_priority_wrapper_command_really_runs_with_its_run_id(tmp_path, monkeypatch):
    # #1479 review: the draft built `nice -n 10 MARVIN_RUN_ID=x python …`; nice can't exec an assignment, so every
    # dispatched ticket died with 127. Run the real built command with stand-ins for python and the script.
    import subprocess
    fake_py = tmp_path / "python"
    fake_py.write_text('#!/bin/sh\necho "RUN:$MARVIN_RUN_ID:$2"\n')
    fake_py.chmod(0o755)
    monkeypatch.setattr(tp, "VENV_PYTHON", str(fake_py))
    monkeypatch.setattr(tp, "RUN_TICKET_SCRIPT", "run_ticket.py")
    command = tp._build_wrapper_command(20, run_id="abc123")
    home = tmp_path / "home"; home.mkdir()
    r = subprocess.run(["/bin/bash", "-c", command], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin:/usr/sbin", "HOME": str(home)})
    assert r.returncode == 0, r.stderr
    assert (home / "dispatch_issue20.log").read_text().strip() == "RUN:abc123:20"
