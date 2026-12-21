"""Tests for run_ticket.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_run_ticket.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path
from subprocess import TimeoutExpired

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import run_ticket as rt  # noqa: E402
import ticket_stages as ts  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_ticket_stages(tmp_path, monkeypatch):
    # run()'s new ts.record_stage("done", ...) call writes to real
    # ~/.claude/logs/ticket-stages/<n>.json by default -- found live
    # 2026-10-01: every test here uses real-looking ticket numbers (20,
    # 27, 28...), and ran unmocked they wrote real files under the
    # account's actual ticket-stages directory.
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "ticket-stages")


def _passing_result(worktree_path=Path("/tmp/fake-worktree")):
    return {
        "passing": True, "worktree_path": worktree_path, "iterations": 1,
        "final_comparison": {"subsystem": "ticket-20", "verdict": "improved", "metrics": {}},
        "explanation": None,
    }


def _failing_result():
    return {
        "passing": False, "worktree_path": Path("/tmp/fake-worktree"), "iterations": 3,
        "final_comparison": {"subsystem": "ticket-20", "verdict": "unchanged", "metrics": {}},
        "explanation": "Did not reach a passing comparison after 3 iterations.",
    }


def test_run_calls_execute_ticket_with_the_right_ticket_ref_and_subsystem(monkeypatch):
    captured = {}

    def fake_execute_ticket(ticket_ref, subsystem, measure_fn):
        captured["ticket_ref"] = ticket_ref
        captured["subsystem"] = subsystem
        captured["measure_fn"] = measure_fn
        return _passing_result()

    monkeypatch.setattr(rt, "execute_ticket", fake_execute_ticket)
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {"suite": "pytest", "passed": 1, "failed": 0, "total": 1})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {"na": True, "reason": "no UI"})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://fake-pr", "reason": None})
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    rt.run(20)

    assert captured["ticket_ref"] == "G-Eskayo/marvin#20"
    assert captured["subsystem"] == "ticket-20"
    # marvin#1152: the affected tests, the same set before and after, a fresh measure per run (never shared state)
    assert isinstance(captured["measure_fn"], rt.PairedMeasure)


def test_each_run_gets_its_own_paired_measure(monkeypatch):
    seen = []
    monkeypatch.setattr(rt, "execute_ticket", lambda ref, sub, m: seen.append(m) or _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {"suite": "pytest", "passed": 1, "failed": 0, "total": 1})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {"na": True, "reason": "no UI"})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://fake-pr", "reason": None})
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    rt.run(20)
    rt.run(21)
    assert seen[0] is not seen[1]


def test_the_pr_reports_the_verify_reading_instead_of_running_the_whole_suite_again(monkeypatch):
    class Measured(rt.PairedMeasure):
        def test_results(self):
            return {"suite": "pytest (3 test files)", "passed": 7, "failed": 0, "total": 7}

    monkeypatch.setattr(rt, "PairedMeasure", Measured)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _passing_result())
    ran = []
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: ran.append(cmd) or {})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {"na": True, "reason": "no UI"})
    captured = {}
    monkeypatch.setattr(rt, "raise_mr", lambda ref, res, test_results=None, dev_evidence=None:
                        captured.update(tr=test_results) or {"raised": True, "pr_url": "http://fake-pr", "reason": None})
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    rt.run(20)
    assert ran == []
    assert captured["tr"]["passed"] == 7


def test_run_captures_test_results_and_dev_evidence_on_a_passing_result(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {"suite": "pytest", "passed": 11, "failed": 0, "total": 11})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {"na": True, "reason": "no UI"})

    captured = {}

    def fake_raise_mr(ticket_ref, execution_result, test_results=None, dev_evidence=None):
        captured["test_results"] = test_results
        captured["dev_evidence"] = dev_evidence
        return {"raised": True, "pr_url": "http://fake-pr", "reason": None}

    monkeypatch.setattr(rt, "raise_mr", fake_raise_mr)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    rt.run(20)

    assert captured["test_results"] == {"suite": "pytest", "passed": 11, "failed": 0, "total": 11}
    assert captured["dev_evidence"] == {"na": True, "reason": "no UI"}


def test_run_skips_evidence_capture_on_a_failing_result(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    capture_calls = []
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: capture_calls.append("test_results") or {})
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: capture_calls.append("dev_evidence") or {})

    captured = {}

    def fake_raise_mr(ticket_ref, execution_result, test_results=None, dev_evidence=None):
        captured["test_results"] = test_results
        captured["dev_evidence"] = dev_evidence
        return {"raised": False, "pr_url": None, "reason": "did not pass"}

    monkeypatch.setattr(rt, "raise_mr", fake_raise_mr)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    rt.run(20)

    assert capture_calls == []
    assert captured["test_results"] is None
    assert captured["dev_evidence"] is None


def test_run_comments_the_failure_reason_when_not_raised(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "3 iterations exhausted"})
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **kw: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a: 0)

    comments = []
    monkeypatch.setattr(rt, "_comment_failure", lambda issue_number, reason, **k: comments.append((issue_number, reason)))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    rt.run(20)

    assert comments == [(20, "3 iterations exhausted")]


def test_run_releases_the_claim_when_not_raised(monkeypatch):
    # G-Eskayo/marvin's real incident: 28 tickets got claimed then hit
    # Claude's own session/usage limit inside the nested planner/executor
    # calls, correctly did no work and returned raised=False -- but nothing
    # released claimed:<machine>, so every one of them was silently starved
    # from ever being retried by ticket_pipeline.py again.
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "nope"})
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a: 0)

    released = []
    monkeypatch.setattr(rt, "_release_claim", lambda issue_number, **kw: released.append(issue_number))

    rt.run(20)

    assert released == [20]


def test_run_does_not_release_a_claim_on_a_successful_raise(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://fake-pr", "reason": None})
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    released = []
    monkeypatch.setattr(rt, "_release_claim", lambda issue_number, **kw: released.append(issue_number))

    rt.run(20)

    assert released == []


def test_release_claim_removes_the_label_for_this_machine(monkeypatch):
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-2")

    released = []
    monkeypatch.setattr(rt, "_release", lambda issue_number, label, **kw: released.append((issue_number, label)))

    rt._release_claim(20)

    assert released == [(20, "mac-mini")]


def test_run_does_not_comment_on_a_successful_raise(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://fake-pr", "reason": None})

    comments = []
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: comments.append(a))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    rt.run(20)

    assert comments == []


def test_comment_failure_calls_gh_issue_comment(monkeypatch):
    calls = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    rt._comment_failure(20, "boom")
    assert calls[0][:4] == ["gh", "issue", "comment", "20"]
    assert "boom" in calls[0][-1]


def test_run_triggers_redispatch_on_a_successful_raise(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://fake-pr", "reason": None})

    calls = []
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: calls.append(True))

    rt.run(20)

    assert calls == [True]


def test_run_triggers_redispatch_even_when_not_raised(monkeypatch):
    # The machine is free either way -- a failed/non-passing ticket
    # shouldn't leave it idle until the next hourly cron tick either.
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "nope"})
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a: 0)
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **kw: None)

    calls = []
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: calls.append(True))

    rt.run(20)

    assert calls == [True]


def test_trigger_redispatch_calls_request_scan(monkeypatch):
    calls = []

    def fake_request_scan():
        calls.append(True)

    monkeypatch.setattr(rt.redispatch_trigger, "request_scan", fake_request_scan)
    rt._trigger_redispatch()

    assert len(calls) == 1


def test_run_recovers_when_execute_ticket_raises_unexpectedly(monkeypatch):
    # Real incident, 2026-08-31: the planner subprocess call inside
    # execute_ticket hit its own 300s timeout for two tickets in a row
    # (subprocess.TimeoutExpired, uncaught) -- run() had no try/except
    # around execute_ticket at all, so the whole process crashed before
    # ever reaching raise_mr/_comment_failure/_release_claim/
    # _trigger_redispatch. Both tickets stayed claimed forever, exactly
    # the failure mode _release_claim was built to prevent, reached
    # through a different, uncaught path.
    def raise_timeout(*a, **kw):
        raise TimeoutExpired(cmd=["claude"], timeout=300)

    monkeypatch.setattr(rt, "execute_ticket", raise_timeout)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a: 0)

    comments = []
    monkeypatch.setattr(rt, "_comment_failure", lambda issue_number, reason, **k: comments.append((issue_number, reason)))
    released = []
    monkeypatch.setattr(rt, "_release_claim", lambda issue_number, **kw: released.append(issue_number))
    redispatched = []
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: redispatched.append(True))

    outcome = rt.run(27)

    assert outcome["raised"] is False
    assert "300" in outcome["reason"] or "timed out" in outcome["reason"].lower()
    assert comments == [(27, outcome["reason"])]
    assert released == [27]
    assert redispatched == [True]


def test_run_parks_the_ticket_instead_of_releasing_at_the_failure_cap(monkeypatch):
    # G-Eskayo/marvin#28, 2026-09-04..06: release-claim-then-immediate-
    # redispatch with no cross-call cap spun ~6,900 back-to-back headless
    # sessions in 3 days on a ticket that never once made progress. This is
    # the guard: the 3rd consecutive identical-failure comment parks it
    # instead of releasing it back for another immediate re-claim.
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "unchanged"})
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda issue_number: rt.MAX_CONSECUTIVE_FAILURES - 1)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    released = []
    monkeypatch.setattr(rt, "_release_claim", lambda issue_number, **kw: released.append(issue_number))
    parked = []
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda issue_number, streak, **kw: parked.append((issue_number, streak)))

    rt.run(28)

    assert released == []
    assert parked == [(28, rt.MAX_CONSECUTIVE_FAILURES)]


def test_run_still_releases_below_the_failure_cap(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "unchanged"})
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda issue_number: 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    released = []
    monkeypatch.setattr(rt, "_release_claim", lambda issue_number, **kw: released.append(issue_number))
    parked = []
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda issue_number, streak, **kw: parked.append((issue_number, streak)))

    rt.run(28)

    assert released == [28]
    assert parked == []


def test_consecutive_failure_streak_counts_trailing_failure_comments(monkeypatch):
    comments = [
        {"body": "some unrelated human comment"},
        {"body": f"{rt.FAILURE_MARKER}: unchanged"},
        {"body": f"{rt.FAILURE_MARKER}: unchanged"},
    ]

    class FakeResult:
        returncode = 0
        stdout = __import__("json").dumps({"comments": comments})

    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: FakeResult())

    assert rt._consecutive_failure_streak(28) == 2


def test_consecutive_failure_streak_resets_on_a_human_comment(monkeypatch):
    comments = [
        {"body": f"{rt.FAILURE_MARKER}: unchanged"},
        {"body": "ok, I re-scoped this, try again"},
        {"body": f"{rt.FAILURE_MARKER}: unchanged"},
        {"body": f"{rt.FAILURE_MARKER}: unchanged"},
    ]

    class FakeResult:
        returncode = 0
        stdout = __import__("json").dumps({"comments": comments})

    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: FakeResult())

    assert rt._consecutive_failure_streak(28) == 2


def test_park_stuck_ticket_removes_ready_for_agent_label(monkeypatch):
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")
    calls = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: calls.append(cmd))

    rt._park_stuck_ticket(28, 3)

    assert calls[0][:3] == ["gh", "issue", "edit"] and "needs-info" in calls[0]   # state first (see below)
    assert calls[1][:3] == ["gh", "issue", "edit"]
    assert "--remove-label" in calls[1] and "ready-for-agent" in calls[1]
    # Also drops the claim: ticket_pipeline only dispatches ready-for-agent
    # tickets with NO claimed:* label, so a parked ticket that kept its claim
    # could never be revived by a human re-adding ready-for-agent (found
    # 2026-10-01 re-releasing parked tickets -- the label alone did nothing).
    assert "claimed:mac-mini" in calls[1]
    assert calls[2][:3] == ["gh", "issue", "comment"]
    assert "Still labeled" not in calls[2][-1]
    assert "add `ready-for-agent`" in calls[2][-1]


# ── a parked ticket gets a real state and the real cause (Gil, 2026-10-09) ──
# Parking used to only REMOVE ready-for-agent. With no state label left, the triage agent treated the ticket as
# new: a well-written one went straight back to ready-for-agent (another round of builds, the park comment having
# reset the failure streak), and #133 got needs-info for an unrelated template gap, the real cause lost.
# Written to break it: the add failing, the remove failing, no findings, a huge reason, findings that are noise.

def _park_calls(monkeypatch, **kw):
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")
    calls = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    rt._park_stuck_ticket(28, 3, **kw)
    return calls


def test_parking_adds_needs_info_before_removing_ready_for_agent(monkeypatch):
    calls = _park_calls(monkeypatch, reason="Final verdict: unchanged.")
    edits = [c for c in calls if c[:3] == ["gh", "issue", "edit"]]
    add = next(i for i, c in enumerate(edits) if "--add-label" in c and "needs-info" in c)
    rm = next(i for i, c in enumerate(edits) if "--remove-label" in c and "ready-for-agent" in c)
    assert add < rm                      # never a moment with no state label for triage to grab


def test_the_park_comment_carries_the_real_cause_and_the_findings(monkeypatch):
    calls = _park_calls(monkeypatch, reason="Final verdict: code review found must-fix issues.",
                        findings=["lib/a.py:3 — crashes on None", "lib/b.py:9 — wrong week"])
    body = [c for c in calls if c[:3] == ["gh", "issue", "comment"]][0][-1]
    assert rt.PARKED_MARKER in body
    assert "code review found must-fix issues" in body
    assert "- lib/a.py:3 — crashes on None" in body and "- lib/b.py:9 — wrong week" in body
    assert "needs-info" in body and "ready-for-agent" in body     # says how to send it back in


def test_a_park_without_findings_still_says_why(monkeypatch):
    body = [c for c in _park_calls(monkeypatch, reason="Final verdict: unchanged.")
            if c[:3] == ["gh", "issue", "comment"]][0][-1]
    assert "Final verdict: unchanged." in body and "Must-fix findings" not in body


def test_a_huge_reason_and_many_findings_are_capped(monkeypatch):
    body = [c for c in _park_calls(monkeypatch, reason="r" * 9000, findings=[f"f{i}" for i in range(40)])
            if c[:3] == ["gh", "issue", "comment"]][0][-1]
    assert "r" * 500 in body and "r" * 501 not in body
    assert "- f14" in body and "- f15" not in body and "25 more" in body


def test_a_failing_gh_call_never_stops_the_rest_of_the_park(monkeypatch):
    # e.g. the needs-info add hits a rate limit: the ticket must still stop being dispatched and still get the comment
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")
    calls = []

    def failing_run(cmd, **kw):
        calls.append(cmd)
        if kw.get("check"):
            raise rt.subprocess.CalledProcessError(1, cmd)
        return rt.subprocess.CompletedProcess(cmd, 1, "", "HTTP 403")
    monkeypatch.setattr(rt.subprocess, "run", failing_run)
    rt._park_stuck_ticket(28, 3, reason="unchanged")
    assert [c[:3] for c in calls] == [["gh", "issue", "edit"], ["gh", "issue", "edit"], ["gh", "issue", "comment"]]


def test_run_passes_the_cause_and_the_last_must_fix_findings_to_park(monkeypatch):
    res = _failing_result()
    res["final_comparison"] = {**res["final_comparison"], "verdict": "code review found must-fix issues",
                               "fix_these": ["lib/a.py:3 — crashes on None"]}
    res["explanation"] = "Did not reach a passing comparison after 3 iterations. Final verdict: code review found must-fix issues."
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: res)
    # A review-blocked build gathers evidence for its draft; here the draft couldn't be raised, so it still parks
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": res["explanation"]})
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda issue_number: rt.MAX_CONSECUTIVE_FAILURES - 1)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    got = {}
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda issue_number, streak, **kw: got.update(kw))
    rt.run(28)
    assert "must-fix" in got["reason"] and got["findings"] == ["lib/a.py:3 — crashes on None"]


def test_a_crash_before_any_result_still_parks_with_the_crash_as_the_cause(monkeypatch):
    def boom(*a):
        raise RuntimeError("planner timed out")
    monkeypatch.setattr(rt, "execute_ticket", boom)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda issue_number: rt.MAX_CONSECUTIVE_FAILURES - 1)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    got = {}
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda issue_number, streak, **kw: got.update(kw))
    rt.run(28)
    assert "planner timed out" in got["reason"] and got["findings"] == []


def test_run_recovers_when_raise_mr_itself_raises_unexpectedly(monkeypatch):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {})

    def raise_boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(rt, "raise_mr", raise_boom)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a: 0)

    released = []
    monkeypatch.setattr(rt, "_release_claim", lambda issue_number, **kw: released.append(issue_number))
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    outcome = rt.run(27)

    assert outcome["raised"] is False
    assert "boom" in outcome["reason"]
    assert released == [27]


# ── failures/successes feed the cross-ticket circuit breaker ────────────────

def test_a_failed_run_records_a_failure_for_the_circuit_breaker(monkeypatch):
    import failure_breaker as fb
    seen = []
    monkeypatch.setattr(fb, "record_failure", lambda ticket, reason, now=None: seen.append((ticket, reason)))
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda n: 0)
    for name in ("_comment_failure", "_release_claim", "_park_stuck_ticket", "_trigger_redispatch"):
        monkeypatch.setattr(rt, name, lambda *a, **k: None)

    rt.run(42)

    assert seen and seen[0][0] == 42 and "boom" in seen[0][1]


def test_a_successful_run_records_a_success_which_clears_the_breaker(monkeypatch):
    import failure_breaker as fb
    seen = []
    monkeypatch.setattr(fb, "record_success", lambda ticket, now=None: seen.append(ticket))
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **k: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **k: {"raised": True, "pr_url": "https://x/pr/1", "reason": None})
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda *a, **k: None)

    rt.run(43)

    assert seen == [43]


# ── tickets of another project (execution profile) ──────────────────────────

CC = "G-Eskayo/clarity-captions"
PROFILE = {"repo": CC, "base_branch": "main", "dispatch": "on", "machines": ["mac-mini-1"], "env": {}, "executor": {},
           "evidence": {"dev": {"na": "no simulator capture"}},
           "verify": [{"id": "core", "label": "Core tests", "command": ["swift", "test"], "required": True, "requires": ["swift"], "parser": "swift-test"}]}


class FakeMeasurer:
    def __init__(self, profile):
        self.profile = profile
        self.env = {"DEVELOPER_DIR": "/xcode"}
        self.report = {"tiers": [], "notes": []}

    def __call__(self, worktree):
        return {}

    def evidence(self, worktree=None):
        return {"suite": "Core tests", "passed": 60, "failed": 0, "total": 61}, {"na": True, "reason": "no simulator capture"}

    def pr_note(self):
        return "App build: not verified (needs xcodegen)"


def _profile_run_setup(monkeypatch, profile=PROFILE, clone=Path("/Users/me/Developer/clarity-captions")):
    import project_profile as pp
    monkeypatch.setattr(rt.pp, "load_profile", lambda repo, directory=None: profile if repo == CC else None)
    monkeypatch.setattr(rt.pp, "resolve_clone", lambda p, catalog=None, ensure=False: clone)
    monkeypatch.setattr(rt.pp, "Measurer", FakeMeasurer)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_load_catalog", lambda: {"projects": []})


def test_a_profile_ticket_runs_in_the_projects_clone_on_its_base_branch_with_its_own_measure(monkeypatch):
    _profile_run_setup(monkeypatch)
    seen = {}

    def fake_execute(ticket_ref, subsystem, measure, **kw):
        seen.update(ticket_ref=ticket_ref, subsystem=subsystem, measure=measure, **kw)
        return _passing_result()

    monkeypatch.setattr(rt, "execute_ticket", fake_execute)
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://pr", "reason": None})
    rt.run(7, repo=CC)
    assert seen["ticket_ref"] == f"{CC}#7"
    assert seen["subsystem"] == "clarity-captions-ticket-7"  # not "ticket-7": that name belongs to marvin's #7
    assert isinstance(seen["measure"], FakeMeasurer)
    assert seen["repo_path"] == Path("/Users/me/Developer/clarity-captions") and seen["base_branch"] == "main"
    assert callable(seen["executor"])


def test_a_profile_ticket_pr_carries_the_profiles_test_results_notes_and_dev_evidence(monkeypatch):
    _profile_run_setup(monkeypatch)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **k: _passing_result())
    got = {}
    monkeypatch.setattr(rt, "raise_mr", lambda ref, result, test_results=None, dev_evidence=None, **kw: got.update(t=test_results, d=dev_evidence) or {"raised": True, "pr_url": "u", "reason": None})
    rt.run(7, repo=CC)
    assert got["t"]["suite"] == "Core tests" and "not verified" in got["t"]["notes"]
    assert got["d"] == {"na": True, "reason": "no simulator capture"}


def test_a_failed_profile_ticket_is_handled_in_its_own_repo_and_feeds_its_own_breaker(monkeypatch):
    _profile_run_setup(monkeypatch)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **k: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "tests regressed"})
    calls = {}
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda n, repo=rt.REPO: calls.setdefault("streak", (n, repo)) and 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda n, reason, repo=rt.REPO, **k: calls.update(comment=(n, repo)))
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: calls.update(release=(n, repo)))
    import failure_breaker as fb
    monkeypatch.setattr(fb, "record_failure", lambda ticket, reason, now=None, project=fb.MARVIN: calls.update(breaker=(ticket, project)))
    rt.run(7, repo=CC)
    assert calls["comment"] == (7, CC) and calls["release"] == (7, CC) and calls["breaker"] == (7, CC)


def test_a_machine_without_the_toolchain_releases_the_claim_without_blaming_the_ticket(monkeypatch):
    _profile_run_setup(monkeypatch)
    import project_profile as pp

    def boom(*a, **k):
        raise pp.EnvMissing("core", ["xcode"])

    monkeypatch.setattr(rt, "execute_ticket", boom)
    calls = {"comment": 0, "breaker": 0, "park": 0}
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: calls.update(release=(n, repo)))
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: calls.update(comment=calls["comment"] + 1))
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **k: calls.update(park=calls["park"] + 1))
    import failure_breaker as fb
    monkeypatch.setattr(fb, "record_failure", lambda *a, **k: calls.update(breaker=calls["breaker"] + 1))
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a, **k: 2)  # even at the cap, this is not a strike
    out = rt.run(7, repo=CC)
    assert calls["release"] == (7, CC)
    assert (calls["comment"], calls["breaker"], calls["park"]) == (0, 0, 0)
    assert out["raised"] is False and "xcode" in out["reason"]


def test_a_timed_out_test_releases_the_claim_without_blaming_the_ticket(monkeypatch):
    _profile_run_setup(monkeypatch)

    def boom(*a, **k):
        raise rt.TestTimedOut(["pytest", "-q"], 1200, "partial output")

    monkeypatch.setattr(rt, "execute_ticket", boom)
    calls = {"gh_comment": 0, "breaker": 0, "park": 0}
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: calls.update(release=(n, repo)))
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: calls.update(gh_comment=calls["gh_comment"] + 1) if "comment" in cmd else None)
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **k: calls.update(park=calls["park"] + 1))
    import failure_breaker as fb
    monkeypatch.setattr(fb, "record_failure", lambda *a, **k: calls.update(breaker=calls["breaker"] + 1))
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a, **k: 2)  # timeout is never a strike, even at the cap
    out = rt.run(7)
    assert calls["release"] == (7, rt.REPO)
    # posts a comment and feeds the cross-ticket breaker (#881), but is no strike against the ticket
    assert (calls["gh_comment"], calls["breaker"], calls["park"]) == (1, 1, 0)
    assert out["raised"] is False and "timed out" in out["reason"]


def test_a_repo_without_a_profile_is_refused_not_run_with_marvins_assumptions(monkeypatch):
    _profile_run_setup(monkeypatch)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a, **k: 0)
    out = rt.run(3, repo="G-Eskayo/other")
    assert out["raised"] is False and "profile" in out["reason"]


def test_the_command_line_takes_a_plain_number_or_owner_repo_hash_number():
    assert rt.parse_ticket_arg("123") == (rt.REPO, 123)
    assert rt.parse_ticket_arg("G-Eskayo/clarity-captions#7") == ("G-Eskayo/clarity-captions", 7)
    with pytest.raises(ValueError):
        rt.parse_ticket_arg("not a ticket")


def test_gh_calls_for_another_project_name_that_project(monkeypatch):
    calls = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    rt._comment_failure(7, "why", repo=CC)
    assert calls[0][calls[0].index("--repo") + 1] == CC


# ── build output is dropped when a run ends (storage plan C3): a worktree otherwise keeps its
# dashboard/node_modules (marvin) or SwiftPM .build (clarity, 2.1 GiB) until the PR merges.

def _capture_drops(monkeypatch):
    drops = []
    monkeypatch.setattr(rt, "drop_build_output", lambda wt, rels: drops.append((wt, list(rels))) or [])
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    return drops


def test_build_output_dropped_after_a_raised_pr(monkeypatch):
    drops = _capture_drops(monkeypatch)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {"suite": "pytest", "passed": 1, "failed": 0, "total": 1})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {"na": True})
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://fake-pr", "reason": None})
    rt.run(20)
    assert drops == [(Path("/tmp/fake-worktree"), rt.MARVIN_BUILD_OUTPUT)]


def test_build_output_dropped_after_a_failed_run(monkeypatch):
    drops = _capture_drops(monkeypatch)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "no"})
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda n, **kw: 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **kw: None)
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **kw: None)
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **kw: None)
    rt.run(20)
    assert drops == [(Path("/tmp/fake-worktree"), rt.MARVIN_BUILD_OUTPUT)]


def test_no_worktree_means_nothing_to_drop(monkeypatch):
    drops = _capture_drops(monkeypatch)
    def boom(*a):
        raise RuntimeError("worktree creation failed")
    monkeypatch.setattr(rt, "execute_ticket", boom)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda n, **kw: 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **kw: None)
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **kw: None)
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **kw: None)
    rt.run(20)
    assert drops == []


def test_a_crash_while_dropping_never_breaks_the_run(monkeypatch):
    monkeypatch.setattr(rt, "drop_build_output", lambda wt, rels: (_ for _ in ()).throw(OSError("busy")))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a: _failing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "no"})
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda n, **kw: 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **kw: None)
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **kw: None)
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **kw: None)
    assert rt.run(20)["raised"] is False


# ── run_id scoped claim release (#255) ──────────────────────────────────────

def test_run_reads_marvin_run_id_from_the_environment(monkeypatch):
    monkeypatch.setenv("MARVIN_RUN_ID", "myrunid123")
    captured = {}

    def capture_run_id(*a, **kw):
        captured["run_id"] = rt.os.environ.get("MARVIN_RUN_ID")
        return _failing_result()

    monkeypatch.setattr(rt, "execute_ticket", capture_run_id)
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "nope"})
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a: 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **kw: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    rt.run(20)
    assert captured["run_id"] == "myrunid123"


def test_release_claim_with_matching_run_id_releases(monkeypatch, tmp_path):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    ts.record_stage(20, "claimed", "started", run_id="run123")
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")

    calls = []
    monkeypatch.setattr(rt, "_release", lambda n, l, run_id=None: calls.append((n, l, run_id)))

    rt._release_claim(20, run_id="run123")

    assert calls == [(20, "mac-mini", "run123")]


def test_release_claim_with_mismatched_run_id_skips_release(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    ts.record_stage(20, "claimed", "started", run_id="run123")
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")

    calls = []
    monkeypatch.setattr(rt, "_release", lambda n, l, run_id=None: calls.append((n, l, run_id)))

    rt._release_claim(20, run_id="other_run")

    # _release gets called with the mismatched run_id; the ownership check happens in _release
    assert calls == [(20, "mac-mini", "other_run")]


def test_release_claim_passes_run_id_to_release_from_env_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    monkeypatch.setenv("MARVIN_RUN_ID", "run456")
    monkeypatch.setattr(rt.pp, "load_profile", lambda repo, directory=None: None)

    release_calls = []
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: release_calls.append((n, repo, run_id)))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    def boom(*a, **kw):
        raise rt.pp.EnvMissing("core", ["xcode"])

    monkeypatch.setattr(rt, "execute_ticket", boom)

    rt.run(20)

    assert release_calls == [(20, rt.REPO, "run456")]


def test_release_claim_passes_run_id_to_release_from_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    monkeypatch.setenv("MARVIN_RUN_ID", "run789")
    monkeypatch.setattr(rt.pp, "load_profile", lambda repo, directory=None: None)

    release_calls = []
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: release_calls.append((n, repo, run_id)))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: None)

    def boom(*a, **kw):
        raise rt.TestTimedOut(["pytest"], 300, "output")

    monkeypatch.setattr(rt, "execute_ticket", boom)

    rt.run(20)

    assert release_calls == [(20, rt.REPO, "run789")]


def test_release_claim_passes_run_id_from_generic_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    monkeypatch.setenv("MARVIN_RUN_ID", "runABC")

    release_calls = []
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: release_calls.append((n, repo, run_id)))
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **kw: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda n, **kw: 0)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **kw: None)

    def boom(*a, **kw):
        raise RuntimeError("boom")

    monkeypatch.setattr(rt, "execute_ticket", boom)

    rt.run(20)

    assert release_calls == [(20, rt.REPO, "runABC")]


# ── TaskListTooVague handling (marvin#94) ──────────────────────────────────

def test_a_ticket_the_planner_calls_too_vague_goes_to_a_person_not_a_hidden_claim(monkeypatch):
    """P6 (2026-10-21): a too-vague ticket used to keep its claim "so it isn't re-dispatched", which hid it from the
    queue AND from people: ten tickets sat 5-11 days. Now it is parked in Needs you (needs-info, claim and
    ready-for-agent off), with the planner's reason, and no breaker strike (it is the ticket, not the system)."""
    from sandbox_orchestration import TaskListTooVague

    def boom(*a, **k):
        raise TaskListTooVague("Planning model could not produce a concrete task list: which API?", needs_person=True)

    monkeypatch.setattr(rt, "execute_ticket", boom)
    calls = {"release": 0, "breaker": 0, "park": None}
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: None)
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: calls.update(release=calls["release"] + 1))
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **k: calls.update(park=(a, k)))
    import failure_breaker as fb
    monkeypatch.setattr(fb, "record_failure", lambda *a, **k: calls.update(breaker=calls["breaker"] + 1))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    out = rt.run(20)

    assert calls["park"] is not None and calls["park"][0][0] == 20
    assert "which API?" in calls["park"][1]["reason"] and "too vague" in calls["park"][1]["headline"]
    assert calls["release"] == 0          # the park itself takes the claim off
    assert calls["breaker"] == 0
    assert out["raised"] is False and out["too_vague"] is True


def test_a_plan_without_a_task_list_is_an_ordinary_failure_with_a_backoff(monkeypatch):
    """The failure the ten stuck tickets actually had: the planner's text had no Task List. That is a bad run, not a
    vague ticket: strike, release, retry later (with the retry time in the comment), park only at the cap."""
    from sandbox_orchestration import TaskListTooVague

    def boom(*a, **k):
        raise TaskListTooVague("The planning run's output had no task list section (a bad run, retried)")

    monkeypatch.setattr(rt, "execute_ticket", boom)
    seen = {"comment": None, "release": 0, "park": 0, "breaker": 0}
    monkeypatch.setattr(rt, "_comment_failure", lambda n, reason, **k: seen.update(comment=(reason, k)))
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a, **k: 0)
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **k: seen.update(release=seen["release"] + 1))
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **k: seen.update(park=seen["park"] + 1))
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **k: seen.update(breaker=seen["breaker"] + 1))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    rt.run(20)

    assert seen["release"] == 1 and seen["park"] == 0 and seen["breaker"] == 1
    reason, kw = seen["comment"]
    assert "no task list section" in reason
    when, marker = kw["retry"]
    assert "marvin:retry-after" in marker and "min" in when


def test_too_vague_ticket_still_triggers_redispatch(monkeypatch):
    """Even a too-vague ticket should redispatch so other tickets can run."""
    from sandbox_orchestration import TaskListTooVague

    def boom(*a, **k):
        raise TaskListTooVague("Ambiguous requirement")

    monkeypatch.setattr(rt, "execute_ticket", boom)
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: None)

    redispatched = []
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: redispatched.append(True))

    rt.run(20)

    assert redispatched == [True]


# ── P6 (2026-10-21): a failed model run, retries with backoff, and Needs you ─
import json as _json  # noqa: E402
from sandbox_orchestration import ModelRunFailed  # noqa: E402


class _Thread:
    """A fake gh for one ticket thread: answers `issue view --json comments` and records posted comments."""
    def __init__(self, bodies=()):
        self.comments = [{"body": b} for b in bodies]
        self.posted, self.edits = [], []

    def __call__(self, cmd, **kw):
        if cmd[:3] == ["gh", "issue", "view"]:
            return rt.subprocess.CompletedProcess(cmd, 0, _json.dumps({"comments": self.comments}), "")
        if cmd[:3] == ["gh", "issue", "comment"]:
            body = cmd[cmd.index("--body") + 1]
            self.posted.append(body)
            self.comments.append({"body": body})
        if cmd[:3] == ["gh", "issue", "edit"]:
            self.edits.append(cmd)
        return rt.subprocess.CompletedProcess(cmd, 0, "", "")


def _model_down(monkeypatch, thread, run_id="run1"):
    monkeypatch.setenv("MARVIN_RUN_ID", run_id)

    def boom(*a, **k):
        raise ModelRunFailed("ticket-planner", 1, "Claude AI usage limit reached|1760590800")
    monkeypatch.setattr(rt, "execute_ticket", boom)
    monkeypatch.setattr(rt.subprocess, "run", thread)
    seen = {"release": [], "park": 0, "redispatch": 0}
    monkeypatch.setattr(rt, "_release_claim", lambda n, repo=rt.REPO, run_id=None: seen["release"].append((n, run_id)))
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **k: seen.update(park=seen["park"] + 1))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: seen.update(redispatch=seen["redispatch"] + 1))
    return seen


def test_a_usage_limit_releases_the_claim_with_a_retry_time_and_no_strike(monkeypatch):
    thread = _Thread()
    seen = _model_down(monkeypatch, thread)
    out = rt.run(454)
    assert out["model_unavailable"] and seen["release"] == [(454, "run1")] and seen["park"] == 0
    assert len(thread.posted) == 1
    body = thread.posted[0]
    assert rt.MODEL_MARKER in body and rt.FAILURE_MARKER not in body and "marvin:retry-after" in body
    import failure_breaker as fb
    assert fb.signature(out["reason"]) == "model-unavailable"     # the breaker groups every ticket hit by it
    assert any(r.get("sig") == "model-unavailable" for r in fb._read())


def test_repeated_usage_limit_releases_wait_longer_each_time(monkeypatch):
    import ticket_policy as pol
    from datetime import datetime, timezone
    monkeypatch.setattr(rt, "_machine_load", lambda: None)
    waits = []
    thread = _Thread()
    for _ in range(3):
        _model_down(monkeypatch, thread)
        before = datetime.now(timezone.utc)
        rt.run(454)
        waits.append((pol.retry_not_before([{"body": thread.posted[-1]}], before) - before).total_seconds())
    assert waits[0] < waits[1] < waits[2]
    assert rt._consecutive_failure_streak(454) == 0     # never a strike, so never parked for the service's fault


def test_model_releases_neither_count_nor_reset_the_failure_streak(monkeypatch):
    f, m, t = rt.FAILURE_MARKER, rt.MODEL_MARKER, rt.TIMEOUT_MARKER
    monkeypatch.setattr(rt.subprocess, "run", _Thread([f, m, f, m, t]))
    assert rt._trailing_streaks(9) == (2, 1)
    monkeypatch.setattr(rt.subprocess, "run", _Thread([f, "a person: try the other API", m, f]))
    assert rt._trailing_streaks(9) == (1, 0)
    monkeypatch.setattr(rt.subprocess, "run", _Thread([]))
    assert rt._trailing_streaks(9) == (0, 0)


def test_garbage_comment_history_counts_as_nothing(monkeypatch):
    for out in ("not json", _json.dumps({"comments": "x"}), _json.dumps([1, 2]), _json.dumps({"comments": [None, 5, "s"]})):
        monkeypatch.setattr(rt.subprocess, "run", lambda cmd, out=out, **kw: rt.subprocess.CompletedProcess(cmd, 0, out, ""))
        assert rt._trailing_streaks(9) == (0, 0)
        assert rt._trailing_model_failures(9) == 0
    def raises(cmd, **kw):
        raise FileNotFoundError("gh")
    monkeypatch.setattr(rt.subprocess, "run", raises)
    assert rt._trailing_streaks(9) == (0, 0)


def test_a_timeout_on_a_loaded_machine_waits_longer_before_the_retry(monkeypatch):
    import ticket_policy as pol
    from datetime import datetime, timezone
    def run_once(load):
        thread = _Thread()
        monkeypatch.setattr(rt, "_machine_load", lambda: load)
        def boom(*a, **k):
            raise rt.TestTimedOut(["pytest"], 1200, "...")
        monkeypatch.setattr(rt, "execute_ticket", boom)
        monkeypatch.setattr(rt.subprocess, "run", thread)
        monkeypatch.setattr(rt, "_release_claim", lambda *a, **k: None)
        monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
        before = datetime.now(timezone.utc)
        rt.run(563)
        body = thread.posted[-1]
        assert rt.TIMEOUT_MARKER in body
        return (pol.retry_not_before([{"body": body}], before) - before).total_seconds()
    idle, loaded = run_once(0.3), run_once(3.0)
    assert 850 < idle < 950 and loaded > 2.5 * idle


def test_timeouts_alone_end_in_needs_you_at_the_retry_cap(monkeypatch):
    thread = _Thread([rt.TIMEOUT_MARKER] * (rt.MAX_CONSECUTIVE_RETRIES - 1))
    def boom(*a, **k):
        raise rt.TestTimedOut(["pytest"], 1200, "...")
    monkeypatch.setattr(rt, "execute_ticket", boom)
    monkeypatch.setattr(rt.subprocess, "run", thread)
    parked, released = [], []
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda n, streak, **k: parked.append((n, streak)))
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **k: released.append(a))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    rt.run(563)
    assert parked == [(563, rt.MAX_CONSECUTIVE_RETRIES)] and released == []


def test_a_park_tells_gil_and_names_the_ticket(monkeypatch):
    import mr_notification
    sent = []
    monkeypatch.setattr(mr_notification, "notify_needs_you", lambda ref, why, url=None: sent.append((ref, why, url)))
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")
    thread = _Thread()
    monkeypatch.setattr(rt.subprocess, "run", thread)
    rt._park_stuck_ticket(28, 3, repo="G-Eskayo/clarity-captions", reason="unchanged")
    assert sent == [("clarity-captions#28", "unchanged", "https://github.com/G-Eskayo/clarity-captions/issues/28")]
    assert any("needs-info" in e for e in thread.edits)


def test_a_broken_notifier_never_stops_the_park(monkeypatch):
    import mr_notification
    def broken(*a, **k):
        raise RuntimeError("notifier gone")
    monkeypatch.setattr(mr_notification, "notify_needs_you", broken)
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")
    thread = _Thread()
    monkeypatch.setattr(rt.subprocess, "run", thread)
    rt._park_stuck_ticket(28, 3, reason="unchanged")
    assert len(thread.posted) == 1 and len(thread.edits) == 2


# ── only a person (or a hand-off to one) resets the failure streak (#605) ──
# #81 failed 5 times before parking on 2026-10-22: the conflict checker's and ticket agents' own comments sat between
# its failures and each one reset the count. Written to break it: every kind of MARVIN comment interleaved, a person
# quoting a marker, a park in the middle, garbage comments, the real #81 thread shape.

def _streaks(monkeypatch, bodies):
    import json as _json
    comments = [b if isinstance(b, dict) or b is None else {"body": b} for b in bodies]

    class FakeResult:
        returncode = 0
        stdout = _json.dumps({"comments": comments})

    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: FakeResult())
    return rt._trailing_streaks(81)


FAIL = f"{rt.FAILURE_MARKER}: Did not reach a passing comparison after 3 iterations"
TIMEOUT = f"{rt.TIMEOUT_MARKER}: pytest ran past 1200s"
CONFLICT = ("PR #359 now conflicts with main in lib/health_checks.py (the same lines changed on both sides, so it could "
            "not be resolved automatically). Sent back automatically: the pipeline will rebuild it on the current main "
            "and update the same PR.")
RED = "PR #359's GitHub checks failed: tests. Sent back automatically: the pipeline will rebuild it on the current main and update the same PR."
REQUEUE = "> *Automated ticket agent:* re-queued for the pipeline (attempt 2 of 2). The comments above, including the denial feedback, are requirements for the next attempt."
TRIAGED = "> *This was generated by AI during triage.*\n\nThis ticket is missing:\n\n- acceptance criteria"
REPAIRED = "PR #359's conflict with main was resolved automatically and pushed, so no rebuild is needed: the sent-back flag is cleared."
MODEL = f"{rt.MODEL_MARKER}: usage limit"


def test_marvins_own_comments_between_failures_neither_count_nor_reset_the_streak(monkeypatch):
    assert _streaks(monkeypatch, [FAIL, CONFLICT, REQUEUE, FAIL, TRIAGED, RED, MODEL, FAIL, REPAIRED]) == (3, 0)
    assert _streaks(monkeypatch, [FAIL, CONFLICT, TIMEOUT, REQUEUE, TIMEOUT]) == (1, 2)


def test_a_persons_comment_still_resets_it(monkeypatch):
    assert _streaks(monkeypatch, [FAIL, FAIL, "ok, I re-scoped this, try again", CONFLICT, FAIL]) == (1, 0)


def test_a_person_quoting_a_bot_line_mid_comment_is_still_a_person(monkeypatch):
    quoted = f"Why does it keep saying '{rt.ticket_policy.SENT_BACK_MARKER}'? I fixed the conflict by hand."
    assert _streaks(monkeypatch, [FAIL, FAIL, quoted, FAIL]) == (1, 0)
    assert _streaks(monkeypatch, [FAIL, FAIL, f"see {rt.ticket_policy.AGENT_COMMENT_PREFIX} above, it's wrong", FAIL]) == (1, 0)


def test_a_hand_off_to_a_person_ends_the_streak_so_a_requeue_by_label_starts_fresh(monkeypatch):
    """Gil sends a parked ticket back by labels alone (the park comment says how); one more failure must not re-park it."""
    park = f"**{rt.PARKED_MARKER}** (3 in a row), so it stops being re-dispatched.\n\n{rt.ticket_policy.HANDOFF_MARKER}"
    legacy_park = f"**{rt.PARKED_MARKER}** (3 in a row), so it stops being re-dispatched."
    legacy_refeed = "> *Automated ticket agent:* this was sent back 2 times and still was not accepted. It needs a person."
    for handoff in (park, legacy_park, legacy_refeed):
        assert _streaks(monkeypatch, [FAIL, FAIL, FAIL, handoff, CONFLICT, FAIL]) == (1, 0), handoff


def test_a_passing_run_ends_the_streak(monkeypatch):
    assert _streaks(monkeypatch, [FAIL, FAIL, "Verification passed. Pull request raised: https://x/pull/359", CONFLICT, FAIL]) == (1, 0)


def test_garbage_comments_are_a_person_never_a_crash(monkeypatch):
    assert _streaks(monkeypatch, [FAIL, None, FAIL]) == (1, 0)
    assert _streaks(monkeypatch, [FAIL, {"body": None}, FAIL]) == (1, 0)
    assert _streaks(monkeypatch, [FAIL, {"body": 42}, FAIL]) == (1, 0)
    assert _streaks(monkeypatch, []) == (0, 0)


def test_the_real_81_thread_would_have_parked_at_the_third_failure(monkeypatch):
    """2026-10-22 09:50 to 15:55 UTC: two failures, a refeed loop line, then the ticket kept going. Replayed with the
    same comment kinds (minus the hand-off, which no longer leaves it dispatchable), the third failure parks."""
    thread = [CONFLICT, REQUEUE, CONFLICT, MODEL, CONFLICT, FAIL, FAIL, CONFLICT, REQUEUE, FAIL]
    failures, _ = _streaks(monkeypatch, thread)
    assert failures >= rt.MAX_CONSECUTIVE_FAILURES


def test_the_park_comment_is_marked_as_a_hand_off(monkeypatch):
    for kw in ({"reason": "x"}, {"reason": "x", "headline": "**The planner says this ticket is too vague to build**"}):
        calls = _park_calls(monkeypatch, **kw)
        body = [c for c in calls if c[:3] == ["gh", "issue", "comment"]][0][-1]
        assert rt.ticket_policy.automated_comment(body) == "handoff"
        assert rt.ticket_policy.HANDOFF_MARKER in body


# ── build / settle split (marvin #951: a box build runs build() in its VM, the Mac runs settle()) ──────────────────

def test_settle_releases_the_named_claim_not_this_machines(monkeypatch):
    released = []
    monkeypatch.setattr(rt, "_release", lambda n, label, *a, **kw: released.append(label))
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a, **k: 0)
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")
    rt.settle(20, {"raised": False, "pr_url": None, "reason": "nope"}, [], run_id="r1", claim_label="mac-mini-2012")
    assert released == ["mac-mini-2012"]


def test_settle_parks_with_the_named_claim(monkeypatch):
    edits = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **k: edits.append(cmd))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a, **k: 2)
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt.machine_profile, "registry_id", lambda: "mac-mini-1")
    rt.settle(20, {"raised": False, "pr_url": None, "reason": "nope"}, ["x"], claim_label="mac-mini-2012")
    assert any("claimed:mac-mini-2012" in c for c in edits) and not any("claimed:mac-mini" in c for c in edits)


def test_build_only_prints_one_parseable_line_and_does_no_bookkeeping(monkeypatch, capsys):
    import json
    did = []
    monkeypatch.setattr(rt, "build", lambda n, repo=rt.REPO: ({"raised": False, "pr_url": None, "reason": "r" * 5000,
                                                               "timed_out": True, "worktree": object()}, ["f"] * 80))
    for name in ("settle", "_release_claim", "_comment_failure", "_trigger_redispatch"):
        monkeypatch.setattr(rt, name, lambda *a, _n=name, **k: did.append(_n))
    monkeypatch.setattr(rt.sys, "argv", ["run_ticket.py", "--build-only", "G-Eskayo/marvin#20"])
    with pytest.raises(SystemExit) as e:
        rt.main()
    assert e.value.code == 0 and did == []
    lines = [l for l in capsys.readouterr().out.splitlines() if l.startswith(rt.BUILD_OUTCOME_PREFIX)]
    data = json.loads(lines[-1][len(rt.BUILD_OUTCOME_PREFIX):])
    assert data["timed_out"] and len(data["reason"]) <= 2000 and data["reason"].endswith("r" * 50) and len(data["findings"]) == 50 and "worktree" not in data


@pytest.mark.parametrize("argv", [["--build-only"], ["--build-only", "1", "2"], ["--build-only", "nope"]])
def test_build_only_with_bad_arguments_exits_1(monkeypatch, argv):
    monkeypatch.setattr(rt.sys, "argv", ["run_ticket.py", *argv])
    with pytest.raises(SystemExit) as e:
        rt.main()
    assert e.value.code == 1


def test_run_is_still_build_then_settle(monkeypatch):
    seen = []
    monkeypatch.setattr(rt, "build", lambda n, repo=rt.REPO: ({"raised": True, "pr_url": "u", "reason": None}, []))
    monkeypatch.setattr(rt, "settle", lambda n, o, f, **k: seen.append((n, o, k)) or o)
    monkeypatch.setenv("MARVIN_RUN_ID", "rid")
    rt.run(20)
    assert seen == [(20, {"raised": True, "pr_url": "u", "reason": None}, {"repo": rt.REPO, "run_id": "rid"})]


def test_a_long_reason_keeps_its_end_where_the_cause_is():
    line = rt.build_only_line({"raised": False, "reason": "Command [huge prompt " + "x" * 9000 + "] timed out after 900 seconds"}, [])
    assert line.rstrip().endswith('"findings": []}') and "timed out after 900 seconds" in line and "Command [huge" in line


# ── #881: every outcome that isn't a success feeds the cross-ticket breaker ─────────────────────────────────────────
# 2026-10-29/30: 20 builds on 11 tickets timed out at 1200 s in a row and nothing stopped them, because the timed_out
# branch skipped failure_breaker.record_failure. Classifying an outcome decides whose strike it is and how it is retried,
# never whether it is counted. The one named exception is env_missing (rt.BREAKER_EXEMPT says why).

def _outcome_kinds():
    import project_profile as pp
    from sandbox_orchestration import ModelRunFailed, TaskListTooVague
    return {
        "timed_out": lambda: (_ for _ in ()).throw(rt.TestTimedOut(["pytest", "-q"], 1200, "....sss..")),
        "model_unavailable": lambda: (_ for _ in ()).throw(ModelRunFailed("executor", 1, "You've hit your usage limit")),
        "too_vague": lambda: (_ for _ in ()).throw(TaskListTooVague("the ticket says nothing", needs_person=True)),
        "too_vague_no_task_list": lambda: (_ for _ in ()).throw(TaskListTooVague("no task list in the plan")),
        "unhandled_exception": lambda: (_ for _ in ()).throw(RuntimeError("worktree creation failed")),
        "disk_full_mid_build": lambda: (_ for _ in ()).throw(OSError(28, "No space left on device")),
        "failed_build": lambda: _failing_result(),
        "env_missing": lambda: (_ for _ in ()).throw(pp.EnvMissing("core", ["xcode"])),
    }


def _quiet_run(monkeypatch, execute, streak=0):
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **k: execute())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": False, "pr_url": None, "reason": "3 iterations exhausted"})
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a, **k: streak)
    monkeypatch.setattr(rt, "_trailing_streaks", lambda *a, **k: [streak])
    monkeypatch.setattr(rt, "_trailing_model_failures", lambda *a, **k: 0)
    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(rt, "drop_build_output", lambda *a, **k: [])
    monkeypatch.setattr(rt.disk_triggers, "preflight", lambda what: {"ok": True})


@pytest.mark.parametrize("kind", sorted(_outcome_kinds()))
@pytest.mark.parametrize("streak", [0, 10])   # a first failure, and one that parks the ticket
def test_every_non_success_outcome_feeds_the_breaker_unless_it_is_a_named_exception(monkeypatch, kind, streak):
    _quiet_run(monkeypatch, _outcome_kinds()[kind], streak=streak)
    recorded = []
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda ticket, reason, **k: recorded.append((ticket, reason)))
    out = rt.run(20)
    assert out["raised"] is False
    if kind in rt.BREAKER_EXEMPT:
        assert recorded == []
    else:
        assert len(recorded) == 1 and recorded[0][0] == 20, f"{kind} skipped the cross-ticket breaker"


def test_the_exemptions_are_named_with_a_reason_and_only_env_missing_and_too_vague():
    assert set(rt.BREAKER_EXEMPT) == {"env_missing", "too_vague"}
    assert all(isinstance(why, str) and len(why) > 20 for why in rt.BREAKER_EXEMPT.values())


# ── disk-full handling ──────────────────────────────────────────────────────────

def test_preflight_disk_check_refuses_when_disk_is_full(monkeypatch):
    """When disk_triggers.preflight returns ok=False, build() should return early with disk_full: True."""
    _quiet_run(monkeypatch, _passing_result)
    monkeypatch.setattr(rt.disk_triggers, "preflight",
                       lambda what: {"ok": False, "message": "Not starting: disk is low"})
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    out, findings = rt.build(20)
    assert out["raised"] is False
    assert out["disk_full"] is True
    assert out["reason"] == "Not starting: disk is low"


def test_settle_disk_full_releases_claim_and_posts_comment(monkeypatch):
    """settle() should release the claim and post a comment for disk_full outcomes."""
    released = []
    commented = []
    monkeypatch.setattr(rt, "_release_claim", lambda n, **k: released.append(n))
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: (
        commented.append(cmd) if "issue" in str(cmd) else None))
    monkeypatch.setattr(rt, "_feed_breaker", lambda n, r, repo, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_trailing_streaks", lambda n, **k: (0, 0))
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda n, tries, **k: None)
    outcome = {"raised": False, "pr_url": None, "reason": "No space left on device", "disk_full": True}
    rt.settle(20, outcome)
    assert released == [20]
    assert any(rt.DISK_MARKER in str(c) for c in commented)


def test_settle_disk_full_does_not_retry(monkeypatch):
    """settle() disk_full should not go through the retry logic like timed_out does."""
    commented = []
    monkeypatch.setattr(rt, "_release_claim", lambda n, **k: None)
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: commented.append(cmd))
    monkeypatch.setattr(rt, "_feed_breaker", lambda n, r, repo, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_trailing_streaks", lambda n, **k: (0, 0))
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda n, tries, **k: None)
    outcome = {"raised": False, "pr_url": None, "reason": "ENOSPC", "disk_full": True}
    rt.settle(20, outcome)
    # Check that only one comment was posted (no retry marker)
    issue_comments = [c for c in commented if isinstance(c, list) and "issue" in str(c)]
    assert len(issue_comments) == 1
    assert "machine fault" in str(issue_comments[0])


def test_three_disk_full_failures_trip_the_breaker(monkeypatch, tmp_path):
    """Three disk-full failures across different tickets should trip the breaker."""
    monkeypatch.setattr(rt.failure_breaker, "LOG_PATH", tmp_path / "pipeline-failures.jsonl")
    for ticket in (100, 101, 102):
        _quiet_run(monkeypatch, _passing_result)
        monkeypatch.setattr(rt.disk_triggers, "preflight",
                           lambda what: {"ok": False, "message": "OSError: [Errno 28] No space left on device"})
        monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
        rt.run(ticket)
    trips = rt.failure_breaker.tripped()
    assert [t["signature"] for t in trips] == ["disk-full"]
    assert trips[0]["tickets"] == [100, 101, 102]


def test_three_tickets_timing_out_trip_the_real_breaker_and_one_ticket_three_times_does_not(monkeypatch, tmp_path):
    monkeypatch.setattr(rt.failure_breaker, "LOG_PATH", tmp_path / "pipeline-failures.jsonl")
    dots = ["............", "...........................sssssss.", "....................................."]
    for n, d in zip((779, 462, 881), dots):
        _quiet_run(monkeypatch, lambda d=d: (_ for _ in ()).throw(rt.TestTimedOut(["pytest"], 1200, d)))
        rt.run(n)
    trips = rt.failure_breaker.tripped()
    assert [t["signature"] for t in trips] == ["verify-timeout"] and trips[0]["tickets"] == [462, 779, 881]

    monkeypatch.setattr(rt.failure_breaker, "LOG_PATH", tmp_path / "other.jsonl")
    for d in dots:
        _quiet_run(monkeypatch, lambda d=d: (_ for _ in ()).throw(rt.TestTimedOut(["pytest"], 1200, d)))
        rt.run(779)
    assert rt.failure_breaker.tripped() == []


def test_a_breaker_log_that_cannot_be_written_never_stops_the_run_from_releasing_its_claim(monkeypatch):
    released = []
    _quiet_run(monkeypatch, lambda: (_ for _ in ()).throw(rt.TestTimedOut(["pytest"], 1200, "...")))
    monkeypatch.setattr(rt, "_release_claim", lambda n, **k: released.append(n))
    def unwritable(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(rt.failure_breaker, "record_failure", unwritable)
    out = rt.run(20)
    assert out["raised"] is False and released == [20]


def test_a_profile_projects_verify_is_untouched_by_the_paired_measure(monkeypatch):
    """marvin#1152 changes marvin's measure only: a project with its own profile verify keeps pp.Measurer, which keeps
    execute_ticket's single up-front baseline (no paired_baseline) and never gets a MARVIN_BASE."""
    import project_profile as pp
    _profile_run_setup(monkeypatch)
    seen = {}
    monkeypatch.setattr(rt, "execute_ticket", lambda ref, sub, measure, **kw: seen.update(m=measure) or _passing_result())
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: {"raised": True, "pr_url": "http://pr", "reason": None})
    rt.run(7, repo=CC)
    assert isinstance(seen["m"], FakeMeasurer) and not isinstance(seen["m"], rt.PairedMeasure)
    assert not hasattr(pp.Measurer, "paired_baseline")
    monkeypatch.delenv("MARVIN_BASE", raising=False)
    assert "MARVIN_BASE" not in pp.build_env({"verify": []})


# ── a finished run's worktree leaves the machine (Gil, 2026-12-01) ────────────

def test_retire_worktree_moves_only_this_runs_worktree_with_the_finished_policy(monkeypatch, tmp_path):
    import cleanup_sweep, cold_store
    calls = []
    monkeypatch.setattr(cold_store, "default_drive", lambda: "DRIVE")
    monkeypatch.setattr(cleanup_sweep, "move_worktrees_to_cold",
                        lambda drive, **kw: calls.append((drive, kw)) or {"moved": [], "kept": []})
    rt._retire_worktree(tmp_path / "wt")
    (drive, kw), = calls
    assert drive == "DRIVE" and kw["policy"] == "finished" and kw["only"] == {str(tmp_path / "wt")}
    assert kw["running"]() == set()   # this run is ending: its own ticket must not hold its worktree back


def test_retire_worktree_never_fails_the_run(monkeypatch, tmp_path):
    import cold_store
    def boom():
        raise cold_store.ColdError(cold_store.UNREACHABLE, "drive unplugged")
    monkeypatch.setattr(cold_store, "default_drive", boom)
    rt._retire_worktree(tmp_path / "wt")   # no exception
    rt._retire_worktree(None)


# ── review-blocked builds become a draft PR (Gil, 2026-12-02) ────────────────

def _review_blocked():
    return {
        "passing": False, "worktree_path": Path("/tmp/fake-worktree"), "iterations": 3,
        "final_comparison": {"subsystem": "ticket-20", "verdict": "code review found must-fix issues", "metrics": {},
                             "fix_these": ["lib/a.py:1 a race"]},
        "explanation": "Did not reach a passing comparison after 3 iterations.",
    }


def test_a_review_blocked_build_gets_its_test_results_for_the_draft(monkeypatch):
    seen = {}
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **k: _review_blocked())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {"passed": 5})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {"na": "x"})
    monkeypatch.setattr(rt, "raise_mr", lambda ref, result, test_results=None, dev_evidence=None: seen.update(tr=test_results) or
                        {"raised": True, "pr_url": "https://x/pr/2", "reason": "review", "draft": True})
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda *a, **k: None)
    rt.run(44)
    assert seen["tr"] == {"passed": 5}


def test_a_draft_is_not_a_failure_strike_and_not_a_breaker_success(monkeypatch):
    import failure_breaker as fb
    events = []
    monkeypatch.setattr(fb, "record_success", lambda *a, **k: events.append("success"))
    monkeypatch.setattr(fb, "record_failure", lambda *a, **k: events.append("failure"))
    for name in ("_comment_failure", "_park_stuck_ticket", "_release_claim"):
        monkeypatch.setattr(rt, name, lambda *a, n=name, **k: events.append(n))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda *a, **k: events.append("redispatch"))
    rt.settle(45, {"raised": True, "pr_url": "https://x/pr/3", "reason": "review", "draft": True}, ["f"])
    assert events == ["redispatch"]
    last = ts.read_stages(45)[-1]
    assert last["stage"] == "done" and "draft" in last["detail"].lower()


def test_build_only_line_carries_the_draft_flag():
    line = rt.build_only_line({"raised": True, "pr_url": "u", "reason": None, "draft": True}, [])
    assert '"draft": true' in line


# ── network-down detection (preflight check and settle handling) ────────────

@pytest.fixture(autouse=True)
def _network_ready_fixture(monkeypatch):
    # Mock network_reachability.ready() to return True by default for all tests,
    # so network checks don't block other test scenarios. Specific tests can override.
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: True)


def test_build_checks_network_preflight_and_returns_network_down_if_unavailable(monkeypatch):
    import network_reachability as nr
    import error_log
    import re
    monkeypatch.setattr(nr, "ready", lambda **k: False)
    monkeypatch.setattr(nr, "unreachable_message", lambda **k: "unreachable: api.anthropic.com")
    # Mock check_domain to return False for api.anthropic.com so the reason contains it
    def fake_check_domain(domain, port=443, timeout=5.0):
        return domain != "api.anthropic.com"
    monkeypatch.setattr(nr, "check_domain", fake_check_domain)

    outcome, findings = rt.build(20)

    assert outcome["network_down"] is True
    assert "api.anthropic.com" in outcome["reason"]
    assert re.search(error_log.NETWORK_ERROR_PATTERN, outcome["reason"], re.I), f"Reason does not match NETWORK_ERROR_PATTERN: {outcome['reason']}"
    assert findings == []


def test_run_handles_network_down_with_backoff_like_model_unavailable(monkeypatch):
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: False)
    monkeypatch.setattr(nr, "unreachable_message", lambda **k: "unreachable: github.com")
    # Mock check_domain to return False for github.com so the reason contains it
    def fake_check_domain(domain, port=443, timeout=5.0):
        return domain != "github.com"
    monkeypatch.setattr(nr, "check_domain", fake_check_domain)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    comments = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: comments.append(cmd) if cmd[1:3] == ["issue", "comment"] else None)

    outcome = rt.run(20)

    assert outcome["network_down"] is True
    assert any(rt.NETWORK_MARKER in str(c) for c in comments)


def test_settle_releases_network_down_with_backoff_and_comment(monkeypatch):
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **k: None)
    comments = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: comments.append(cmd))
    monkeypatch.setattr(rt, "_feed_breaker", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    outcome = rt.settle(20, {"raised": False, "network_down": True, "reason": "unreachable: github.com"})

    assert outcome["network_down"] is True
    comment_cmd = [c for c in comments if c[:3] == ["gh", "issue", "comment"]][0]
    assert rt.NETWORK_MARKER in comment_cmd[-1]
    assert "unreachable: github.com" in comment_cmd[-1]


def test_trailing_network_failures_counts_network_marker_comments(monkeypatch):
    comments = [
        {"body": "some human comment"},
        {"body": f"{rt.NETWORK_MARKER}: unreachable"},
        {"body": f"{rt.NETWORK_MARKER}: unreachable"},
    ]

    class FakeResult:
        returncode = 0
        stdout = __import__("json").dumps({"comments": comments})

    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: FakeResult())

    assert rt._trailing_network_failures(20) == 2


def test_trailing_streaks_skips_network_marker_like_model_marker(monkeypatch):
    # Network and model failures should not count toward the failure streak
    # (they are environment problems, not ticket problems)
    comments = [
        {"body": f"{rt.FAILURE_MARKER}: unchanged"},
        {"body": f"{rt.NETWORK_MARKER}: unreachable"},  # skipped
        {"body": f"{rt.NETWORK_MARKER}: unreachable"},  # skipped
        {"body": f"{rt.MODEL_MARKER}: rate limit"},      # skipped
        {"body": f"{rt.FAILURE_MARKER}: unchanged"},
    ]

    class FakeResult:
        returncode = 0
        stdout = __import__("json").dumps({"comments": comments})

    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: FakeResult())

    failures, timeouts = rt._trailing_streaks(20)
    assert failures == 2  # only the two non-skipped FAILURE_MARKERs
    assert timeouts == 0


def test_build_only_line_carries_network_down_flag():
    line = rt.build_only_line({"raised": False, "pr_url": None, "reason": "unreachable", "network_down": True}, [])
    assert '"network_down": true' in line


def test_mid_build_exception_matching_network_pattern_is_not_network_down_when_network_is_up(monkeypatch):
    # Code review 2026-12-07: an exception matching NETWORK_ERROR_PATTERN could be a local failure
    # (test server refusing connections, subprocess timeout), not actual network-down. Only classify
    # as network_down if the preflight ready() also returns False.
    import network_reachability as nr

    def boom(*a, **k):
        # Exception that matches NETWORK_ERROR_PATTERN but is actually a local failure
        raise RuntimeError("ECONNREFUSED: test server on localhost refused connection")

    monkeypatch.setattr(rt, "execute_ticket", boom)
    # Network is actually UP (ready() returns True)
    monkeypatch.setattr(nr, "ready", lambda **k: True)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda n, **k: 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt.failure_breaker, "record_failure", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_release_claim", lambda *a, **k: None)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    outcome = rt.run(20)

    # Should NOT be marked as network_down since ready() returned True
    assert outcome["raised"] is False
    assert not outcome.get("network_down", False)
    assert "ECONNREFUSED" in outcome["reason"]


def test_mid_build_exception_matching_network_pattern_is_network_down_when_network_is_down(monkeypatch):
    # The network is up at the preflight and drops mid-build: the build really starts, its exception matches the
    # network pattern, and the re-check (ready(timeout_s=5)) says down. (#964 review: the old test never got past the
    # preflight, and reached the real network through check_domain.)
    import network_reachability as nr
    started = []

    def boom(*a, **k):
        started.append(1)
        raise RuntimeError("connection timed out when reaching api.anthropic.com")

    monkeypatch.setattr(rt, "execute_ticket", boom)
    answers = iter([True, False])           # preflight: up; mid-build re-check: down
    monkeypatch.setattr(nr, "ready", lambda **k: next(answers))
    monkeypatch.setattr(nr, "check_domain", lambda *a, **k: (_ for _ in ()).throw(AssertionError("live network")))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    comments = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: comments.append(cmd) if cmd[1:3] == ["issue", "comment"] else None)

    outcome = rt.run(20)

    assert started == [1], "the build itself must run: this is the mid-build path"
    assert outcome["raised"] is False and outcome.get("network_down") is True
    assert outcome["reason"] == "RuntimeError: connection timed out when reaching api.anthropic.com"   # failure_detail.describe


def test_mid_build_network_pattern_with_the_network_up_is_a_plain_failure(monkeypatch):
    import network_reachability as nr

    def boom(*a, **k):
        raise RuntimeError("connection refused by the local test server")

    monkeypatch.setattr(rt, "execute_ticket", boom)
    monkeypatch.setattr(nr, "ready", lambda **k: True)
    monkeypatch.setattr(nr, "check_domain", lambda *a, **k: (_ for _ in ()).throw(AssertionError("live network")))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: None)
    outcome = rt.run(20)
    assert not outcome.get("network_down") and outcome["reason"].startswith("Unhandled exception:")


# ── code review (#960): the preflight itself can never crash build() before settle ─────────────────────────────

def test_a_preflight_that_raises_is_an_outcome_not_a_crash(monkeypatch):
    _quiet_run(monkeypatch, _passing_result)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    def boom(what):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(rt.disk_triggers, "preflight", boom)
    out, _ = rt.build(20)   # must return, so settle releases the claim
    assert out["raised"] is False
    assert out["disk_full"] is True
    assert "No space left on device" in out["reason"]


def test_a_preflight_that_raises_something_else_is_an_unhandled_exception_outcome(monkeypatch):
    _quiet_run(monkeypatch, _passing_result)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt.disk_triggers, "preflight", lambda what: 1 / 0)
    out, _ = rt.build(20)
    assert out["raised"] is False and out["reason"].startswith("Unhandled exception")
    assert not out.get("disk_full")


def test_a_refusal_without_a_message_still_has_a_reason(monkeypatch):
    _quiet_run(monkeypatch, _passing_result)
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt.disk_triggers, "preflight", lambda what: {"ok": False})
    out, _ = rt.build(20)
    assert out["disk_full"] is True
    assert "disk" in out["reason"].lower()


def test_a_crash_at_pr_create_releases_the_claim_and_records_gh_s_stderr_not_the_command(monkeypatch):
    # marvin#240: on #161 the final `gh pr create` failed, the claim stayed for 5 h, and the stage log's detail was
    # the first 300 characters of the command, cut mid-body, with gh's actual reason nowhere.
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **kw: _passing_result())
    monkeypatch.setattr(rt, "test_command_for", lambda wt: ["pytest", "-q"])
    monkeypatch.setattr(rt, "capture_test_results", lambda wt, cmd, **kw: {"suite": "pytest", "passed": 1, "failed": 0, "total": 1})
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda wt: False)
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda wt, touches_ui: {"na": True, "reason": "no UI"})
    def boom(*a, **kw):
        raise rt.subprocess.CalledProcessError(1, ["gh", "pr", "create", "--title", "T", "--body", "B" * 4000],
                                               stderr="GraphQL: API rate limit already exceeded for user ID 1.\n")
    monkeypatch.setattr(rt, "raise_mr", boom)
    monkeypatch.setattr(rt, "_consecutive_failure_streak", lambda *a: 0)
    monkeypatch.setattr(rt, "_comment_failure", lambda *a, **k: None)
    released = []
    monkeypatch.setattr(rt, "_release_claim", lambda issue_number, **kw: released.append(issue_number))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)

    outcome = rt.run(161)

    assert released == [161]
    assert "rate limit already exceeded" in outcome["reason"] and "BBBB" not in outcome["reason"]
    detail = "".join(f.read_text() for f in ts.STAGES_DIR.rglob("*161*.json"))
    assert "rate limit already exceeded" in detail and "BBBB" not in detail


def test_a_git_or_gh_command_failing_on_dns_mid_build_is_network_down_from_its_stderr(monkeypatch):
    """A failed git/gh call raises CalledProcessError: str() of it is only "Command [...] returned non-zero exit
    status 128", and "Could not resolve host" is in its stderr. The network check must read what failure_detail
    reads (#240), or a real outage mid-push is filed as a ticket failure."""
    import subprocess
    import network_reachability as nr

    def boom(*a, **k):
        raise subprocess.CalledProcessError(128, ["git", "push", "origin", "pipeline/x"], output="",
                                            stderr="fatal: unable to access 'https://github.com/o/r.git/': Could not resolve host: github.com\n")

    monkeypatch.setattr(rt, "execute_ticket", boom)
    answers = iter([True, False])           # preflight: up; mid-build re-check: down
    monkeypatch.setattr(nr, "ready", lambda **k: next(answers))
    monkeypatch.setattr(nr, "check_domain", lambda *a, **k: (_ for _ in ()).throw(AssertionError("live network")))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: None)

    outcome = rt.run(20)

    assert outcome.get("network_down") is True
    assert "Could not resolve host" in outcome["reason"] and "pipeline/x" not in outcome["reason"]
