"""PR #1666's review findings on the approved-look build (marvin#729), each driven through the real raise_mr / build
code with a recording fake for `gh`, never a re-statement of the code under test."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import mr_raiser as mr  # noqa: E402
import run_ticket as rt  # noqa: E402
import ticket_stages as ts  # noqa: E402

REF = "G-Eskayo/marvin#729"
URL = "https://github.com/G-Eskayo/marvin/pull/1666"
DESIGN_BODY = (
    "Part of G-Eskayo/marvin#729\n\nThe approved look.\n\n<!-- marvin:mockup docs/design/729/index.html -->\n\n"
    "## Decisions\n<!-- marvin:decisions -->\n### layout: Which layout?\n- [x] A: cards\n- [ ] B: list\n\n"
    "## Notes\nanything\n\n<!-- marvin:approved-look rounds=1 -->\n"
)


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "ticket-stages")


class FakeGh:
    """subprocess.run stand-in: records argv; `gh pr create` reports the PR already exists (a re-raise)."""

    def __init__(self, body=DESIGN_BODY, draft=True):
        self.calls: list[list[str]] = []
        self.body = body
        self.draft = draft

    def __call__(self, argv, *a, **kw):
        argv = list(argv)
        self.calls.append(argv)
        ok = lambda out="": SimpleNamespace(returncode=0, stdout=out, stderr="")  # noqa: E731
        if argv[:3] == ["gh", "pr", "create"]:
            if kw.get("check"):
                raise subprocess.CalledProcessError(1, argv, stderr="a pull request for branch already exists")
            return SimpleNamespace(returncode=1, stdout="", stderr="already exists")
        if argv[:3] == ["gh", "pr", "view"]:
            if "-q" in argv and argv[argv.index("-q") + 1] == ".url":
                return ok(URL + "\n")
            return ok(json.dumps({"isDraft": self.draft, "url": URL, "body": self.body, "state": "OPEN"}))
        if argv[:3] == ["gh", "pr", "edit"] and "--body" in argv:
            self.body = argv[argv.index("--body") + 1]
        return ok("")

    def edits(self, *words):
        return [c for c in self.calls if all(w in c for w in words)]


def _result(passing, round_num=2, comparison=True):
    fc = {"subsystem": "ticket-729", "verdict": "improved" if passing else "regressed", "metrics": {},
          "approved_look_round": round_num} if comparison else None
    return {"passing": passing, "worktree_path": Path("/tmp/wt-729"), "iterations": 1, "final_comparison": fc,
            "explanation": None if passing else "not there yet"}


@pytest.fixture
def gh(monkeypatch):
    fake = FakeGh()
    monkeypatch.setattr(mr.subprocess, "run", fake)
    monkeypatch.setattr(mr, "_commit_and_push", lambda wt, ref: "pipeline/g-eskayo/marvin#729")
    monkeypatch.setattr(mr, "_default_comment_draft_on_ticket", lambda *a, **k: None)
    return fake


QUIET = dict(comment_on_ticket=lambda *a: None, notify=lambda *a: {}, fit_check=lambda *a: None)


def test_finding_1_a_passing_approved_look_build_becomes_a_ready_pr_and_the_label_goes(gh):
    out = mr.raise_mr(REF, _result(passing=True), **QUIET)
    assert out["raised"] and not out.get("draft")
    assert gh.edits("gh", "pr", "ready", URL) and not gh.edits("--undo")
    assert gh.body.startswith("Closes G-Eskayo/marvin#729")
    # the ticket and the PR both lose approved-look, so no round 2 is ever dispatched
    assert gh.edits("issue", "edit", "729", "--remove-label", mr.APPROVED_LOOK_LABEL)
    assert gh.edits("pr", "edit", URL, "--remove-label", mr.APPROVED_LOOK_LABEL)


def test_finding_1_a_failing_approved_look_build_stays_a_draft_with_its_round(gh):
    out = mr.raise_mr(REF, _result(passing=False, round_num=2), **QUIET)
    assert out["raised"] and out["draft"]
    assert mr.approved_look_rounds(gh.body) == 2
    assert not gh.edits("issue", "edit", "--remove-label", mr.APPROVED_LOOK_LABEL)


@pytest.mark.parametrize("passing", [True, False])
def test_finding_4_rewriting_the_body_keeps_the_designs_mockup_and_answered_decisions(gh, passing):
    mr.raise_mr(REF, _result(passing=passing), **QUIET)
    assert "<!-- marvin:mockup docs/design/729/index.html -->" in gh.body
    assert "<!-- marvin:decisions -->" in gh.body and "- [x] A: cards" in gh.body
    assert gh.body.count("<!-- marvin:decisions -->") == 1
    assert "## Notes" not in gh.body   # only the design's own blocks are carried, not the old prose


def test_finding_4_blocks_already_in_the_new_body_are_not_doubled(gh):
    gh.body = "Part of x\n\n<!-- marvin:approved-look rounds=1 -->\n"   # no design blocks to carry
    mr.raise_mr(REF, _result(passing=False), **QUIET)
    assert "marvin:mockup" not in gh.body and "marvin:decisions" not in gh.body


def test_record_approved_look_round_rewrites_only_the_marker(monkeypatch):
    fake = FakeGh()
    monkeypatch.setattr(mr.subprocess, "run", fake)
    assert mr.record_approved_look_round(URL, DESIGN_BODY, 3) is True
    assert mr.approved_look_rounds(fake.body) == 3
    assert fake.body.replace("rounds=3", "rounds=1") == DESIGN_BODY


def test_record_approved_look_round_adds_a_marker_to_a_body_without_one(monkeypatch):
    fake = FakeGh()
    monkeypatch.setattr(mr.subprocess, "run", fake)
    mr.record_approved_look_round(URL, "Part of x", 1)
    assert mr.approved_look_rounds(fake.body) == 1


# ── finding 2: a round that raised nothing still counts, so the cap fires ──

@pytest.fixture
def build_world(monkeypatch):
    marks = []
    monkeypatch.setattr(rt, "_ticket_now", lambda n, repo: {"state": "OPEN", "labels": {mr.APPROVED_LOOK_LABEL}})
    monkeypatch.setattr(rt, "_findings_pr", lambda branch, repo: ("ok", {"isDraft": True, "state": "OPEN", "body": DESIGN_BODY, "url": URL}))
    monkeypatch.setattr(rt.disk_triggers, "preflight", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(rt, "PairedMeasure", lambda: SimpleNamespace(test_results=lambda: None))
    monkeypatch.setattr(rt, "_drop_build_output", lambda *a: None)
    monkeypatch.setattr(rt, "_retire_worktree", lambda *a: None)
    monkeypatch.setattr(rt, "record_approved_look_round", lambda url, body, n: marks.append((url, n)) or True)
    return marks


@pytest.mark.parametrize("result", [
    {"passing": False, "worktree_path": None, "iterations": 0, "final_comparison": None, "explanation": "branch gone", "branch_unavailable": True},
    {"passing": False, "worktree_path": Path("/tmp/x"), "iterations": 0, "final_comparison": None, "explanation": "model failed before any comparison"},
])
def test_finding_2_a_round_with_no_comparison_is_still_recorded(build_world, monkeypatch, result):
    monkeypatch.setattr(rt, "execute_approved_look_ticket", lambda *a, **k: dict(result))
    outcome, _ = rt.build(729)
    assert not outcome["raised"]
    assert build_world == [(URL, 2)]   # round 1 was on the draft; this attempt was round 2


def test_finding_2_after_the_cap_the_ticket_is_parked_not_run_again(build_world, monkeypatch):
    body = DESIGN_BODY.replace("rounds=1", f"rounds={rt.REVIEW_ROUND_CAP}")
    monkeypatch.setattr(rt, "_findings_pr", lambda branch, repo: ("ok", {"isDraft": True, "state": "OPEN", "body": body, "url": URL}))
    parked = []
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **k: parked.append(a))
    ran = []
    monkeypatch.setattr(rt, "execute_approved_look_ticket", lambda *a, **k: ran.append(1))
    outcome, _ = rt.build(729)
    assert outcome.get("parked") and parked and not ran


def test_finding_2_a_raised_round_is_recorded_by_the_raise_not_twice(build_world, monkeypatch):
    monkeypatch.setattr(rt, "execute_approved_look_ticket", lambda *a, **k: _result(passing=False))
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **k: {"raised": True, "pr_url": URL, "draft": True, "reason": "x"})
    monkeypatch.setattr(rt, "capture_dev_evidence", lambda *a, **k: None)
    monkeypatch.setattr(rt, "ticket_touches_ui", lambda *a: False)
    monkeypatch.setattr(rt, "test_command_for", lambda *a: "true")
    monkeypatch.setattr(rt, "capture_test_results", lambda *a, **k: None)
    monkeypatch.setattr(rt, "suite_timeout", lambda *a: 1)
    outcome, _ = rt.build(729)
    assert outcome["raised"] and build_world == []
