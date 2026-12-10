"""PR #1558's code-review findings, each pinned by a test that failed first (ticket 1542). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_review_findings_fixes.py -v

The review listed ten must-fix findings; two more were found while fixing them:
  - the ~30 drafts already waiting were written before the hidden findings block existed, so the parser read none of
    them and every one would have been parked to a person instead of finished;
  - Gil's standing rule "finish old work before new" decides the lane Decision (B: one finishing ticket at a time,
    ahead of new builds), and the round cap is 3, as elsewhere.
"""
from __future__ import annotations
import json
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import mr_raiser  # noqa: E402
import sandbox_orchestration as so  # noqa: E402
import metrics_registry as mr  # noqa: E402
import run_ticket as rt  # noqa: E402
import ticket_pipeline as tp  # noqa: E402
import ticket_stages as ts  # noqa: E402


@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    monkeypatch.setattr(ts, "STAGES_DIR", tmp_path / "stages")
    monkeypatch.setattr(mr_raiser.machine_profile, "registry_id", lambda: "test-machine")
    monkeypatch.setattr(mr_raiser, "_ticket_title", lambda ref: None)
    monkeypatch.setattr(mr, "METRICS_DIR", tmp_path / "metrics")
    # Mock network_reachability.ready() to return True by default for all tests
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: True)


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo_with_draft_branch(tmp_path, monkeypatch):
    """origin with main and a pipeline branch one commit ahead of an older main; main has moved on since."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "T")
    (repo / "a.txt").write_text("a\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    _git(repo, "branch", "-M", "main")
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", "main")
    split = _git(repo, "rev-parse", "HEAD")
    branch = so._branch_for("G-Eskayo/marvin#77")
    _git(repo, "checkout", "-q", "-b", branch)
    (repo / "b.txt").write_text("the draft's work\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "draft work")
    _git(repo, "push", "-q", "origin", branch)
    _git(repo, "checkout", "-q", "main")
    (repo / "c.txt").write_text("main moved\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "main moved")
    _git(repo, "push", "-q", "origin", "main")
    monkeypatch.setattr(so, "WORKTREES_ROOT", tmp_path / "wt-root")
    return repo, split


# ── mr_raiser: the findings block ──────────────────────────────────────────────────────────────────────────────────

def test_findings_appear_once_in_a_draft_body_not_twice():
    text = mr_raiser._format_open_findings(["the baseline is None", "the worktree leaks"])
    assert text.count("the baseline is None") == 1
    assert mr_raiser.parse_open_findings(text) == ["the baseline is None", "the worktree leaks"]


def test_drafts_written_before_the_hidden_block_still_parse():
    # PR #1558's own body, as the pipeline wrote it on 2026-12-04 (shortened): no marker, the list under the heading.
    legacy = ("## Code Review\n\n⚠ **Not ready to merge: code review left must-fix findings the builder could not clear "
              "in its rounds.** The tests and metrics passed. Fix these on this branch, then mark the PR ready:\n\n"
              "- lib/sandbox_orchestration.py:_iterate — baseline stays `None`.\n"
              "- lib/run_ticket.py:build — `raise_mr` runs anyway.\n\n"
              "<!-- marvin:mutation-check -->\n## Mutation Score\n\n- `lib/x.py` line 3 (flip-bool): `a = True`\n")
    assert mr_raiser.parse_open_findings(legacy) == [
        "lib/sandbox_orchestration.py:_iterate — baseline stays `None`.",
        "lib/run_ticket.py:build — `raise_mr` runs anyway.",
    ]


def test_a_body_with_neither_form_has_no_findings():
    assert mr_raiser.parse_open_findings("## Code Review\n\nPassed: no must-fix issues.\n\n- a note\n") == []


def test_60_findings_round_trip_unchanged():
    many = [f"finding {i}: something specific at line {i}" for i in range(60)]
    assert mr_raiser.parse_open_findings(mr_raiser._format_open_findings(many)) == many


def test_review_rounds_read_from_the_body_legacy_is_zero():
    assert mr_raiser.review_rounds("") == 0
    assert mr_raiser.review_rounds(mr_raiser._format_open_findings(["x"])) == 0
    assert mr_raiser.review_rounds(mr_raiser._format_open_findings(["x"], rounds=2)) == 2
    assert mr_raiser.review_rounds("<!-- marvin:review-findings rounds=junk -->") == 0


def test_the_draft_pr_body_records_the_rounds_the_run_carried(monkeypatch):
    bodies = []

    def fake_run(cmd, **kw):
        if cmd[:3] == ["gh", "pr", "create"]:
            bodies.append(cmd[cmd.index("--body") + 1])
        return subprocess.CompletedProcess(cmd, 0, "https://github.com/G-Eskayo/marvin/pull/9\n", "")
    monkeypatch.setattr(mr_raiser.subprocess, "run", fake_run)
    mr_raiser._default_open_draft_pr("G-Eskayo/marvin#77", "b", {"subsystem": "ticket-77", "verdict": "x", "metrics": {}, "review_rounds": 2}, ["still broken"])
    assert mr_raiser.review_rounds(bodies[0]) == 2
    assert mr_raiser.parse_open_findings(bodies[0]) == ["still broken"]


# ── sandbox_orchestration: the baseline ────────────────────────────────────────────────────────────────────────────

class _RecordingMeasure:
    """Measures nothing; records the HEAD of each tree it is asked about and leaves junk behind like a real build."""
    def __init__(self, fail=False):
        self.heads, self.fail = [], fail

    def __call__(self, wt):
        self.heads.append(_git(wt, "rev-parse", "HEAD"))
        (Path(wt) / "build-output.log").write_text("untracked\n")
        if self.fail:
            raise RuntimeError("pytest crashed")
        return {"tests_passed": {"value": 5, "direction": "higher"}}


def test_the_baseline_is_measured_at_the_merge_base_and_handed_to_the_loop(repo_with_draft_branch, monkeypatch):
    repo, split = repo_with_draft_branch
    seen = {}

    def fake_iterate(worktree_path, *a, **kw):
        seen.update(kw)
        return {"passing": False, "iterations": 1, "final_comparison": {"verdict": "x"}}
    monkeypatch.setattr(so, "_iterate", fake_iterate)
    m = _RecordingMeasure()
    out = so.execute_review_findings_ticket("G-Eskayo/marvin#77", "ticket-77", m, ["fix it"], executor=lambda *a: None, repo_path=repo)
    assert m.heads == [split]                      # the base the draft was built on, not main as it is now
    assert seen["baseline"] == {"tests_passed": {"value": 5, "direction": "higher"}}  # never None: the loop compares against it
    assert seen["feedback"]["fix_these"] == ["fix it"]
    assert out["branch_unavailable"] is False


def test_a_baseline_that_cannot_be_measured_stops_the_run_without_a_strike(repo_with_draft_branch, monkeypatch):
    repo, _ = repo_with_draft_branch
    monkeypatch.setattr(so, "_iterate", lambda *a, **kw: pytest.fail("never compare the branch against itself"))
    out = so.execute_review_findings_ticket("G-Eskayo/marvin#77", "ticket-77", _RecordingMeasure(fail=True), ["x"],
                                            executor=lambda *a: None, repo_path=repo)
    assert out["passing"] is False and out["branch_unavailable"] is True
    assert "baseline" in out["explanation"]


def test_the_baseline_tree_never_outlives_the_run(repo_with_draft_branch, monkeypatch):
    repo, _ = repo_with_draft_branch
    monkeypatch.setattr(so, "_iterate", lambda *a, **kw: {"passing": False, "iterations": 1, "final_comparison": None})
    for fail in (False, True):
        so.execute_review_findings_ticket("G-Eskayo/marvin#77", "ticket-77", _RecordingMeasure(fail=fail), ["x"],
                                          executor=lambda *a: None, repo_path=repo)
        leftovers = [p for p in so.WORKTREES_ROOT.iterdir() if p.name.endswith("-baseline")] if so.WORKTREES_ROOT.exists() else []
        assert leftovers == []
        assert "-baseline" not in _git(repo, "worktree", "list")


def test_a_baseline_tree_that_cannot_be_added_leaves_no_stray_folder(repo_with_draft_branch, monkeypatch):
    repo, _ = repo_with_draft_branch
    real_run = subprocess.run

    def refuse_add(cmd, *a, **kw):
        if cmd[:3] == ["git", "worktree", "add"] and "--detach" in cmd:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: refused")
        return real_run(cmd, *a, **kw)
    monkeypatch.setattr(so.subprocess, "run", refuse_add)
    monkeypatch.setattr(so, "_iterate", lambda *a, **kw: pytest.fail("no baseline, no run"))
    out = so.execute_review_findings_ticket("G-Eskayo/marvin#77", "ticket-77", _RecordingMeasure(), ["x"],
                                            executor=lambda *a: None, repo_path=repo)
    assert out["branch_unavailable"] is True
    assert [p for p in so.WORKTREES_ROOT.iterdir() if p.name.endswith("-baseline")] == []


def test_the_round_count_rides_on_the_final_comparison(repo_with_draft_branch, monkeypatch):
    repo, _ = repo_with_draft_branch
    monkeypatch.setattr(so, "_iterate", lambda *a, **kw: {"passing": False, "iterations": 3, "final_comparison": {"verdict": "v", "fix_these": ["y"]}})
    out = so.execute_review_findings_ticket("G-Eskayo/marvin#77", "ticket-77", _RecordingMeasure(), ["x"],
                                            executor=lambda *a: None, repo_path=repo, review_round=2)
    assert out["final_comparison"]["review_rounds"] == 2


def test_execute_ticket_still_measures_its_own_fresh_tree(monkeypatch, tmp_path):
    # Refactor guard: _iterate with no baseline given measures the worktree itself, as execute_ticket always did.
    calls = []
    monkeypatch.setattr(so, "_with_real_change", lambda c, *a: c)
    res = so._iterate(tmp_path, "G-Eskayo/marvin#5", "ticket-5", lambda wt: calls.append(wt) or {"tests_passed": {"value": 1, "direction": "higher"}},
                      lambda *a: None, 1)
    assert calls and calls[0] == tmp_path
    assert set(res) >= {"passing", "iterations", "final_comparison"}


# ── run_ticket.build / settle ──────────────────────────────────────────────────────────────────────────────────────

DRAFT_BODY = mr_raiser._format_open_findings(["the worktree leaks"])


@pytest.fixture
def findings_ticket(monkeypatch):
    """Ticket 77 labelled review-findings with an open draft on its branch; nothing reaches GitHub or a model."""
    state = {"ticket": {"state": "OPEN", "labels": {"review-findings", "ready-for-agent"}},
             "pr": ("ok", {"isDraft": True, "state": "OPEN", "body": DRAFT_BODY, "url": "https://x/pull/9"}),
             "executed": [], "raised": [], "parked": []}
    monkeypatch.setattr(rt, "_ticket_now", lambda n, repo: state["ticket"])
    monkeypatch.setattr(rt, "_findings_pr", lambda branch, repo: state["pr"])
    monkeypatch.setattr(rt, "PairedMeasure", lambda: (lambda wt: {}))

    def fake_exec(ref, subsystem, measure, findings, **kw):
        state["executed"].append({"findings": findings, **kw})
        return state.get("result") or {"passing": False, "worktree_path": None, "iterations": 0, "final_comparison": None,
                                       "explanation": "could not check out", "branch_unavailable": True}
    monkeypatch.setattr(rt, "execute_review_findings_ticket", fake_exec)
    monkeypatch.setattr(rt, "execute_ticket", lambda *a, **kw: pytest.fail("a review-findings ticket is never rebuilt"))
    monkeypatch.setattr(rt, "raise_mr", lambda *a, **kw: state["raised"].append(a) or {"raised": True, "pr_url": "u"})
    monkeypatch.setattr(rt, "_park_stuck_ticket", lambda *a, **kw: state["parked"].append((a, kw)))
    return state


def test_branch_unavailable_never_reaches_raise_mr_and_settles_without_a_strike(findings_ticket, monkeypatch):
    outcome, _ = rt.build(77)
    assert findings_ticket["raised"] == []
    assert outcome["branch_unavailable"] is True and outcome["raised"] is False
    released, struck = [], []
    monkeypatch.setattr(rt, "_release_claim", lambda n, **kw: released.append(n))
    monkeypatch.setattr(rt, "_trigger_redispatch", lambda: None)
    monkeypatch.setattr(rt, "_feed_breaker", lambda *a, **kw: struck.append(a))
    monkeypatch.setattr(rt.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(a, 0, "", ""))
    rt.settle(77, outcome, [])
    assert released == [77] and struck == []


def test_a_legacy_draft_is_finished_with_its_listed_findings(findings_ticket):
    findings_ticket["pr"] = ("ok", {"isDraft": True, "state": "OPEN", "url": "u",
                                    "body": "Fix these on this branch, then mark the PR ready:\n\n- one\n- two\n"})
    rt.build(77)
    assert findings_ticket["executed"][0]["findings"] == ["one", "two"]
    assert findings_ticket["parked"] == []


def test_each_finishing_run_is_one_more_round(findings_ticket):
    findings_ticket["pr"] = ("ok", {"isDraft": True, "state": "OPEN", "url": "u", "body": mr_raiser._format_open_findings(["z"], rounds=1)})
    rt.build(77)
    assert findings_ticket["executed"][0]["review_round"] == 2


def test_the_round_cap_parks_the_draft_with_its_findings_instead_of_looping(findings_ticket):
    findings_ticket["pr"] = ("ok", {"isDraft": True, "state": "OPEN", "url": "u",
                                    "body": mr_raiser._format_open_findings(["still wrong"], rounds=rt.REVIEW_ROUND_CAP)})
    outcome, findings = rt.build(77)
    assert findings_ticket["executed"] == []
    assert len(findings_ticket["parked"]) == 1
    assert "still wrong" in json.dumps(findings_ticket["parked"][0], default=str)
    assert outcome["raised"] is False and outcome.get("parked") is True


def test_a_project_with_no_profile_never_runs_against_marvins_repo(findings_ticket, monkeypatch):
    monkeypatch.setattr(rt.pp, "load_profile", lambda repo, directory=None: None)
    outcome, _ = rt.build(77, repo="someone/else")
    assert findings_ticket["executed"] == []
    assert "no execution profile" in outcome["reason"]


def test_a_github_hiccup_on_the_pr_lookup_is_try_again_not_clear_the_label(findings_ticket, monkeypatch):
    findings_ticket["pr"] = ("unreadable", "HTTP 502")
    edits = []
    monkeypatch.setattr(rt.subprocess, "run", lambda cmd, **kw: edits.append(cmd))
    outcome, _ = rt.build(77)
    assert outcome.get("dependency_failure") is True
    assert not any("--remove-label" in c for c in edits if isinstance(c, list))
    assert findings_ticket["executed"] == []


def test_a_closed_ticket_is_no_run(findings_ticket):
    findings_ticket["ticket"] = {"state": "CLOSED", "labels": {"review-findings"}}
    outcome, _ = rt.build(77)
    assert findings_ticket["executed"] == [] and outcome["raised"] is False and outcome.get("no_run") is True


# ── ticket_pipeline: lanes and the conflict scan ───────────────────────────────────────────────────────────────────

def _issue(n, *labels):
    return {"number": n, "title": f"t{n}", "labels": [{"name": l} for l in labels], "createdAt": "2026-12-01T00:00:00Z"}


def test_one_finishing_ticket_runs_ahead_of_new_builds_and_only_one_at_a_time():
    ready = [_issue(1, "ready-for-agent", "priority:p0"), _issue(2, "ready-for-agent", "review-findings"),
             _issue(3, "ready-for-agent", "review-findings")]
    order = [i["number"] for i in tp._lanes(ready, issues=ready)]
    assert order[0] in (2, 3) and order.count(2) + order.count(3) == 1 and 1 in order
    busy = ready + [_issue(4, "review-findings", "claimed:mac-mini-1")]
    assert [i["number"] for i in tp._lanes(ready, issues=busy)] == [1]


def _pr(number, ticket, *, labels=(), conflicting=False, red=False, sha="abc"):
    rollup = [{"__typename": "CheckRun", "name": "ci", "status": "COMPLETED", "conclusion": "FAILURE"}] if red else []
    return {"number": number, "title": "t", "url": f"https://github.com/G-Eskayo/marvin/pull/{number}", "body": f"Part of #{ticket}",
            "mergeable": "CONFLICTING" if conflicting else "MERGEABLE", "headRefName": f"pipeline/x#{ticket}",
            "headRefOid": sha, "statusCheckRollup": rollup, "labels": [{"name": l} for l in labels]}


@pytest.fixture
def scan(monkeypatch, tmp_path):
    state = {"prs": [], "calls": [], "repairs": 0, "repair_outcome": "rebuild"}

    def fake_run(cmd, **kw):
        state["calls"].append(cmd)
        if cmd[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps(state["prs"]), "")
        if cmd[:3] == ["gh", "issue", "list"]:
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"number": 77, "labels": [{"name": "review-findings"}]}]), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(tp.subprocess, "run", fake_run)

    def fake_repair(repo, pr):
        state["repairs"] += 1
        return {"outcome": state["repair_outcome"], "files": ["a.py"], "reason": "real conflict"}
    monkeypatch.setattr(tp, "_try_conflict_repair", fake_repair)
    # conftest stubs the flag record out for every test; this one needs it, so it gets one in memory.
    flagged = {}
    monkeypatch.setattr(tp, "_flagged_before", lambda url, sha: flagged.get(url) == sha)
    monkeypatch.setattr(tp, "_mark_flagged", lambda url, sha: flagged.__setitem__(url, sha))
    monkeypatch.setattr(tp.ts, "record_stage", lambda *a, **kw: None)
    return state


def _sent_back(state):
    return [c for c in state["calls"] if "--add-label" in c and "needs-reengagement" in c]


def _comments(state):
    return [c for c in state["calls"] if c[:3] == ["gh", "pr", "comment"]]


def test_a_review_findings_pr_with_red_checks_is_never_sent_back(scan):
    scan["prs"] = [_pr(9, 77, labels=["review-findings"], red=True)]
    tp._requeue_conflicted_prs("G-Eskayo/marvin")
    assert _sent_back(scan) == []


def test_a_failed_repair_on_a_review_findings_pr_is_tried_and_reported_once_per_head(scan):
    scan["prs"] = [_pr(9, 77, labels=["review-findings"], conflicting=True)]
    tp._requeue_conflicted_prs("G-Eskayo/marvin")
    tp._requeue_conflicted_prs("G-Eskayo/marvin")
    assert (scan["repairs"], len(_comments(scan)), _sent_back(scan)) == (1, 1, [])
    scan["prs"] = [_pr(9, 77, labels=["review-findings"], conflicting=True, sha="def")]   # a new push: try again
    tp._requeue_conflicted_prs("G-Eskayo/marvin")
    assert scan["repairs"] == 2 and len(_comments(scan)) == 2
