"""marvin#826 step 4: every merge to main runs the full suite; when main goes red, a fix-forward ticket opens at once,
labelled priority:p0 and dispatched before anything else. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_main_red.py -v

The owner's answer on #826: "when main is red, the tickets that make it green are always top priority". CI's
`main-red` job calls lib/main_red.py after the checks on every push to main. GitHub is a recorded fake here (tests
never reach real GitHub); the ticket body goes through the real triage and the real dispatch order.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import main_red as mr  # noqa: E402
import ticket_pipeline as tp  # noqa: E402
import ticket_policy as pol  # noqa: E402

RUN = "https://github.com/o/marvin/actions/runs/1"


class FakeGh:
    """Records every gh call; answers `issue list` with the open main-red tickets it holds."""

    def __init__(self, open_tickets=()):
        self.calls: list[list[str]] = []
        self.open = list(open_tickets)

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[:2] == ["issue", "list"]:
            return json.dumps([{"number": n, "title": f"Main is red ({n})"} for n in self.open])
        if args[:2] == ["issue", "create"]:
            return "https://github.com/o/marvin/issues/901\n"
        return ""

    def made(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.calls if c[:len(prefix)] == list(prefix)]


def _flag(call: list[str], flag: str) -> list[str]:
    return [call[i + 1] for i, a in enumerate(call) if a == flag]


RED = {"Rules": "success", "Python tests": "failure", "Dashboard unit tests": "success"}
GREEN = {"Rules": "success", "Python tests": "success", "Dashboard unit tests": "success"}


def test_a_red_main_opens_one_p0_fix_forward_ticket_that_names_what_failed():
    gh = FakeGh()
    r = mr.report(RED, sha="abc1234def", run_url=RUN, repo="o/marvin", gh=gh)
    assert r == {"state": "red", "ticket": 901, "action": "opened"}
    (create,) = gh.made("issue", "create")
    labels = _flag(create, "--label")
    assert {"priority:p0", "ready-for-agent", "bug", mr.LABEL, "project:marvin"} <= set(labels)
    body = _flag(create, "--body")[0]
    assert "Python tests" in body and "abc1234" in body and RUN in body
    assert "Dashboard unit tests" not in body.split("## What to build")[0]  # only what failed is named as failing


def test_the_ticket_passes_triage_as_ready_for_an_agent():
    body = mr.ticket_body(["Python tests"], "abc1234def", RUN)
    issue = {"title": mr.title("abc1234def"), "body": body, "labels": []}
    assert pol.triage_verdict(issue)["state"] == "ready-for-agent"


def test_a_second_red_push_adds_to_the_open_ticket_instead_of_opening_another():
    gh = FakeGh(open_tickets=[777])
    r = mr.report(RED, sha="fff0000", run_url=RUN, repo="o/marvin", gh=gh)
    assert r == {"state": "red", "ticket": 777, "action": "attached"}
    assert gh.made("issue", "create") == []
    (comment,) = gh.made("issue", "comment")
    assert comment[2] == "777" and "fff0000" in _flag(comment, "--body")[0]


def test_green_again_closes_the_open_ticket_and_says_at_which_commit():
    gh = FakeGh(open_tickets=[777])
    assert mr.report(GREEN, sha="9999999", run_url=RUN, repo="o/marvin", gh=gh) == \
        {"state": "green", "ticket": 777, "action": "closed"}
    (close,) = gh.made("issue", "close")
    assert close[2] == "777" and "9999999" in _flag(close, "--comment")[0]


def test_green_with_nothing_open_does_nothing():
    gh = FakeGh()
    assert mr.report(GREEN, sha="1", run_url=RUN, repo="o/marvin", gh=gh)["action"] == "none"
    assert [c[:2] for c in gh.calls] == [["issue", "list"]]


@pytest.mark.parametrize("results", [
    {"Rules": "success", "Python tests": "cancelled"},  # a newer push cancelled this run: says nothing about main
    {"Rules": "success", "Python tests": "skipped"},  # on main nothing should skip: not proof of green
    {},
])
def test_a_cancelled_or_empty_run_is_neither_red_nor_green(results):
    gh = FakeGh(open_tickets=[777])
    assert mr.report(results, sha="1", run_url=RUN, repo="o/marvin", gh=gh)["state"] == "unknown"
    assert gh.made("issue", "close") == [] and gh.made("issue", "create") == []


def test_the_label_is_made_if_missing_and_an_existing_one_is_left_alone():
    gh = FakeGh()
    mr.report(RED, sha="1", run_url=RUN, repo="o/marvin", gh=gh)
    made = gh.made("label", "create")
    assert {c[2] for c in made} == {mr.LABEL, "project:marvin"}
    assert all("--force" not in c for c in made)  # never rewrites a label someone already set up


def test_the_cli_reads_the_results_ci_hands_it(monkeypatch, capsys):
    gh = FakeGh()
    monkeypatch.setattr(mr, "_gh", gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/marvin")
    code = mr.main(["report", "--sha", "abc", "--run", RUN, "--results", json.dumps(RED)])
    assert code == 0 and json.loads(capsys.readouterr().out)["ticket"] == 901


def test_unreadable_results_fail_loudly():
    with pytest.raises(SystemExit):
        mr.main(["report", "--sha", "abc", "--run", RUN, "--results", "{nope"])


# ── dispatched first ────────────────────────────────────────────────────────

def _ticket(n, labels, created="2026-10-01T00:00:00Z"):
    return {"number": n, "labels": [{"name": l} for l in labels], "createdAt": created, "_score": 30.0}


def test_the_main_red_ticket_is_dispatched_before_older_p0_bugs():
    older = _ticket(1, ["priority:p0", "bug", "ready-for-agent"], "2026-09-01T00:00:00Z")
    red = _ticket(2, ["priority:p0", "bug", "ready-for-agent", mr.LABEL], "2026-10-30T00:00:00Z")
    assert min([older, red], key=tp._order_key)["number"] == 2



def test_answers_to_build_go_right_after_main_red_ahead_of_p0s():
    # Seen 2026-11-03: nine "Act on owner decisions" tickets sat behind 117 ready ones while the merge queue held their PRs.
    p0 = _ticket(1, ["priority:p0", "bug", "ready-for-agent"], "2026-09-01T00:00:00Z")
    answers = _ticket(2, ["ready-for-agent", "owner-decisions"], "2026-11-03T00:00:00Z")
    red = _ticket(3, ["priority:p2", "ready-for-agent", mr.LABEL], "2026-11-03T01:00:00Z")
    assert [t["number"] for t in sorted([p0, answers, red], key=tp._order_key)] == [3, 2, 1]


def test_answer_tickets_keep_their_own_priority_order_among_themselves():
    low = _ticket(1, ["priority:p3", "ready-for-agent", "owner-decisions"], "2026-09-01T00:00:00Z")
    high = _ticket(2, ["priority:p1", "ready-for-agent", "owner-decisions"], "2026-11-03T00:00:00Z")
    assert min([low, high], key=tp._order_key)["number"] == 2

# ── CI wiring ───────────────────────────────────────────────────────────────

def test_ci_reports_main_after_every_push_to_it_with_every_checks_result():
    jobs = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]
    job = jobs["main-red"]
    assert "github.event_name == 'push'" in job["if"] and "always()" in job["if"]
    import required_checks
    test_jobs = {k for k, j in jobs.items() if j.get("name") in required_checks.names(ROOT) and k != "secret-scan"}
    assert test_jobs <= set(job["needs"])
    assert job["permissions"] == {"issues": "write", "contents": "read", "actions": "read"}
    run = " ".join(s.get("run", "") for s in job["steps"])
    assert "lib/main_red.py report" in run and "toJSON(needs)" in json.dumps(job)


# ── one re-run before red (marvin#1658) ─────────────────────────────────────
# A failed check on main is re-run once (.github/workflows/main-rerun.yml) before main counts as red. On 2026-12-10 an
# apt mirror hiccup on GitHub's runner failed "Python tests" before any test ran; main stayed red ~22 h and every PR
# waited. Attempt 1 red waits for the re-run; attempt 2 decides: red again is red, green is a flaky check (its own
# ticket, never main-red), a re-run cancelled while its commit is still main's head counts as red, never as green.

HEAD = "abc1234def5678"
NEWER = "fedcba9876543"


class RunGh(FakeGh):
    """FakeGh plus the Actions API: main's head, each attempt's failed jobs, and `run rerun` (which may refuse)."""

    def __init__(self, open_tickets=(), head=HEAD, failed_by_attempt=None, rerun_fails=False, head_fails=False,
                 open_flaky=()):
        super().__init__(open_tickets)
        self.open_flaky = list(open_flaky)
        self.head, self.failed_by_attempt = head, failed_by_attempt or {}
        self.rerun_fails, self.head_fails = rerun_fails, head_fails

    def __call__(self, args):
        import subprocess
        self.calls.append(args)
        if args[:2] == ["api", "repos/o/marvin/commits/main"]:
            if self.head_fails:
                raise subprocess.CalledProcessError(1, "gh")
            return self.head + "\n"
        if args[0] == "api" and "/attempts/" in args[1]:
            n = int(args[1].split("/attempts/")[1].split("/")[0])
            return "".join(f"{name}\n" for name in self.failed_by_attempt.get(n, []))
        if args[:2] == ["issue", "list"] and _flag(args, "--label")[0].startswith("flaky"):
            return json.dumps([{"number": n, "title": f"Flaky ({n})"} for n in self.open_flaky])
        if args[:2] == ["run", "rerun"]:
            if self.rerun_fails:
                raise subprocess.CalledProcessError(1, "gh", stderr="HTTP 403: Resource not accessible by integration")
            return ""
        self.calls.pop()
        return super().__call__(args)


def _judge(results, gh, attempt, sha=HEAD):
    return mr.judge(results, sha=sha, run_url=RUN, repo="o/marvin", attempt=attempt, run_id="1", gh=gh)


def test_first_attempt_red_waits_for_the_rerun_and_files_nothing():
    gh = RunGh()
    assert _judge(RED, gh, attempt=1) == {"state": "red", "ticket": None, "action": "rerun"}
    assert gh.made("issue", "create") == [] and gh.made("issue", "comment") == []


def test_first_attempt_green_and_cancelled_behave_as_today():
    gh = RunGh(open_tickets=[777])
    assert _judge(GREEN, gh, attempt=1)["action"] == "closed"
    assert _judge({"Python tests": "cancelled"}, RunGh(), attempt=1)["state"] == "unknown"


def test_red_on_the_rerun_too_is_red_exactly_as_today():
    gh = RunGh(failed_by_attempt={1: ["Python tests"]})
    r = _judge(RED, gh, attempt=2)
    assert r["action"] == "opened" and r["state"] == "red"
    (create,) = gh.made("issue", "create")
    assert mr.LABEL in _flag(create, "--label")


def test_green_on_the_rerun_is_a_flaky_check_never_red_main():
    gh = RunGh(open_tickets=[], failed_by_attempt={1: ["Python tests"]})
    r = _judge(GREEN, gh, attempt=2)
    assert r["state"] == "green" and r["flaky"] == ["Python tests"]
    (create,) = gh.made("issue", "create")
    labels = _flag(create, "--label")
    assert "flaky" in labels and "flaky:python-tests" in labels
    assert mr.LABEL not in labels and "priority:p0" not in labels  # the gate's isRedTicket reads main-red: never hold
    body = _flag(create, "--body")[0]
    assert "Python tests" in body and f"{RUN}/attempts/1" in body and f"{RUN}/attempts/2" in body


def test_a_flake_closes_a_main_red_ticket_left_open_for_this_commit():
    gh = RunGh(open_tickets=[777], failed_by_attempt={1: ["Python tests"]})
    _judge(GREEN, gh, attempt=2)
    assert [c[2] for c in gh.made("issue", "close")] == ["777"]


def test_the_same_check_flaking_again_comments_on_its_open_ticket():
    gh = RunGh(open_flaky=[555], failed_by_attempt={1: ["Python tests"]})
    _judge(GREEN, gh, attempt=2, sha=NEWER)
    assert gh.made("issue", "create") == []
    flaky_comments = [c for c in gh.made("issue", "comment") if c[2] == "555"]
    assert flaky_comments and NEWER[:7] in _flag(flaky_comments[0], "--body")[0]


def test_two_checks_flaking_get_one_ticket_each():
    gh = RunGh(failed_by_attempt={1: ["Python tests", "Rules"]})
    assert _judge(GREEN, gh, attempt=2)["flaky"] == ["Python tests", "Rules"]
    assert len(gh.made("issue", "create")) == 2


def test_a_job_outside_the_checks_main_red_judges_is_never_called_flaky():
    # The secret scan is not in main-red's needs: it is re-run with the rest but this ticket never speaks for it.
    gh = RunGh(failed_by_attempt={1: ["Secret and transcript scan"]})
    r = _judge(GREEN, gh, attempt=2)
    assert r["flaky"] == [] and gh.made("issue", "create") == []


def test_a_different_check_failing_on_the_rerun_is_red_not_flaky():
    gh = RunGh(failed_by_attempt={1: ["Rules"]})
    red_other = {"Rules": "success", "Python tests": "failure", "Dashboard unit tests": "success"}
    r = _judge(red_other, gh, attempt=2)
    assert r["state"] == "red" and "flaky" not in r
    assert all("flaky" not in _flag(c, "--label") for c in gh.made("issue", "create"))


def test_a_rerun_cancelled_while_its_commit_is_still_main_counts_as_red():
    gh = RunGh(head=HEAD, failed_by_attempt={1: ["Python tests"]})
    r = _judge({"Rules": "success", "Python tests": "cancelled"}, gh, attempt=2)
    assert r["state"] == "red" and r["action"] == "opened"
    assert "Python tests" in _flag(gh.made("issue", "create")[0], "--body")[0]


def test_a_rerun_cancelled_by_a_newer_merge_says_nothing_about_main():
    gh = RunGh(head=NEWER, failed_by_attempt={1: ["Python tests"]})
    r = _judge({"Python tests": "cancelled"}, gh, attempt=2)
    assert r["state"] == "unknown" and gh.made("issue", "create") == []


def test_a_cancelled_rerun_with_github_unreadable_counts_as_red_not_green():
    gh = RunGh(head_fails=True, failed_by_attempt={1: ["Python tests"]})
    assert _judge({"Python tests": "cancelled"}, gh, attempt=2)["state"] == "red"


def test_failed_jobs_unreadable_still_closes_and_never_guesses_flaky():
    class Broken(RunGh):
        def __call__(self, args):
            import subprocess
            if args[0] == "api" and "/attempts/" in args[1]:
                self.calls.append(args)
                raise subprocess.CalledProcessError(1, "gh")
            return super().__call__(args)
    gh = Broken(open_tickets=[777])
    r = _judge(GREEN, gh, attempt=2)
    assert r["action"] == "closed" and r["flaky"] == []


# ── the re-run itself (main-rerun.yml calls `main_red.py rerun`) ────────────

def _rerun(gh, sha=HEAD):
    return mr.rerun(run_id="1", sha=sha, run_url=RUN, repo="o/marvin", gh=gh)


def test_a_failed_run_on_mains_head_reruns_only_its_failed_jobs():
    gh = RunGh()
    assert _rerun(gh)["action"] == "rerun"
    (call,) = gh.made("run", "rerun")
    assert call[2] == "1" and "--failed" in call and _flag(call, "--repo") == ["o/marvin"]


def test_no_rerun_when_main_has_moved_on():
    # A re-run of an older commit would join CI's concurrency group and cancel the newer commit's run.
    gh = RunGh(head=NEWER)
    assert _rerun(gh)["action"] == "superseded"
    assert gh.made("run", "rerun") == [] and gh.made("issue", "create") == []


def test_a_rerun_github_refuses_opens_the_red_ticket_at_once():
    gh = RunGh(rerun_fails=True, failed_by_attempt={1: ["Python tests"]})
    r = _rerun(gh)
    assert r["action"] == "opened" and r["state"] == "red"
    assert "Python tests" in _flag(gh.made("issue", "create")[0], "--body")[0]


def test_mains_head_unreadable_opens_the_ticket_rather_than_risk_cancelling_a_newer_run():
    gh = RunGh(head_fails=True, failed_by_attempt={1: ["Python tests"]})
    r = _rerun(gh)
    assert gh.made("run", "rerun") == [] and r["state"] == "red"


def test_the_cli_passes_the_attempt_through(monkeypatch, capsys):
    gh = RunGh()
    monkeypatch.setattr(mr, "_gh", gh)
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/marvin")
    assert mr.main(["report", "--sha", HEAD, "--run", RUN, "--results", json.dumps(RED), "--attempt", "1", "--run-id", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["action"] == "rerun"
    assert mr.main(["rerun", "--sha", HEAD, "--run", RUN, "--run-id", "1"]) == 0
    assert json.loads(capsys.readouterr().out)["action"] == "rerun"


@pytest.mark.parametrize("argv", [
    ["report", "--sha", HEAD, "--run", RUN, "--results", "{}", "--attempt", "zero", "--run-id", "1"],
    ["report", "--sha", HEAD, "--run", RUN, "--results", "{}", "--attempt", "0", "--run-id", "1"],
    ["report", "--sha", HEAD, "--run", RUN, "--results", "{}", "--attempt", "2"],  # attempt 2 needs the run id
    ["rerun", "--sha", HEAD, "--run", RUN],
])
def test_bad_attempt_arguments_fail_loudly(monkeypatch, argv):
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/marvin")
    monkeypatch.setattr(mr, "_gh", RunGh())
    with pytest.raises(SystemExit):
        mr.main(argv)


def test_ci_passes_the_attempt_and_may_read_earlier_attempts():
    job = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["main-red"]
    run = " ".join(s.get("run", "") for s in job["steps"])
    assert "--attempt" in run and "GITHUB_RUN_ATTEMPT" in run and "--run-id" in run


def test_the_rerun_workflow_reruns_once_per_commit_and_only_for_pushes_to_main():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "main-rerun.yml").read_text())
    on = wf[True] if True in wf else wf["on"]  # PyYAML reads a bare `on:` key as True
    assert on["workflow_run"]["workflows"] == ["CI"] and on["workflow_run"]["types"] == ["completed"]
    assert on["workflow_run"]["branches"] == ["main"]
    (job,) = wf["jobs"].values()
    cond = job["if"]
    assert "run_attempt == 1" in cond and "'failure'" in cond and "'push'" in cond
    assert job["permissions"] == {"actions": "write", "issues": "write", "contents": "read"}
    assert "lib/main_red.py rerun" in " ".join(s.get("run", "") for s in job["steps"])


def test_ci_installs_its_tools_with_retries_and_never_hides_why_apt_failed():
    # 2026-12-10: `apt-get update -qq` failed quietly, then "Unable to locate package ripgrep" failed the job.
    steps = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())["jobs"]["python-tests"]["steps"]
    (tools,) = [s for s in steps if "ripgrep" in s.get("run", "")]
    assert "apt-get update -qq" not in tools["run"]
    assert ".github/apt-install.sh" in tools["run"]
    script = (ROOT / ".github" / "apt-install.sh").read_text()
    assert "for attempt in" in script and "apt-get update" in script
