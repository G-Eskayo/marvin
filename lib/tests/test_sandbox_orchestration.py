"""Tests for sandbox_orchestration.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_sandbox_orchestration.py -v
"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import metrics_registry as mr  # noqa: E402
import sandbox_orchestration as so  # noqa: E402


@pytest.fixture
def metrics_dir(tmp_path, monkeypatch):
    d = tmp_path / "metrics"
    monkeypatch.setattr(mr, "METRICS_DIR", d)
    return d


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    # A bare "origin" the repo actually pushes to and fetches from, not
    # only a local-only checkout -- _create_worktree branches from
    # origin/main specifically (G-Eskayo/marvin#95), so the fixture needs
    # a real remote for that ref to resolve, matching how ~/.agents
    # actually works rather than a simplified local-only stand-in.
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=repo, check=True)
    subprocess.run(["git", "push", "-q", "origin", "main"], cwd=repo, check=True)

    worktrees_root = tmp_path / "worktrees-root"
    monkeypatch.setattr(so, "WORKTREES_ROOT", worktrees_root)
    return repo


def _metric(value, higher_is_better=True):
    return {"value": value, "higher_is_better": higher_is_better}


def _noop_executor(worktree_path, ticket_ref, feedback):
    return "did nothing"


def _fake_plan_response(task_list="1. Task 1\n2. Task 2"):
    """Standard fake response with plan + task list for use in mocked subprocess.run calls."""
    return f"## North-star fit\nA good plan\n## Tests\nTests here\n## Task List\n{task_list}"


# ── worktree isolation ──────────────────────────────────────────────────────

def test_creates_isolated_worktree_not_touching_live_repo(git_repo, metrics_dir):
    calls = []

    def measure(worktree_path):
        calls.append(worktree_path)
        return {"accuracy": _metric(0.9)}

    result = so.execute_ticket(
        "TICKET-1", "test-subsystem", measure=measure, executor=_noop_executor, repo_path=git_repo,
    )
    worktree_path = result["worktree_path"]
    assert worktree_path.exists()
    assert worktree_path != git_repo
    # live repo's working tree is untouched
    assert (git_repo / "README.md").read_text() == "hello\n"
    assert all(c == worktree_path for c in calls)


def test_worktree_created_outside_the_repo_tree(git_repo, metrics_dir):
    result = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    assert git_repo not in result["worktree_path"].parents or result["worktree_path"].parent != git_repo


def test_worktree_branches_from_origin_main_not_repo_paths_current_checkout(git_repo, metrics_dir):
    # G-Eskayo/marvin#95: repo_path is the same shared checkout an
    # interactive session might be using -- if it's sitting on some other
    # branch (mid-edit, stale) when a ticket dispatches, the new worktree
    # must still branch from origin/main, not whatever repo_path happens
    # to be checked out to right now.
    subprocess.run(["git", "checkout", "-q", "-b", "someone-elses-work-in-progress"], cwd=git_repo, check=True)
    (git_repo / "README.md").write_text("an interactive session's uncommitted edit\n")

    result = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )

    assert (result["worktree_path"] / "README.md").read_text() == "hello\n"
    # repo_path's own working tree (and its in-progress branch) are untouched
    assert (git_repo / "README.md").read_text() == "an interactive session's uncommitted edit\n"
    branch = subprocess.run(
        ["git", "branch", "--show-current"], cwd=git_repo, check=True, capture_output=True, text=True,
    ).stdout.strip()
    assert branch == "someone-elses-work-in-progress"


def test_redispatch_succeeds_when_the_ticket_branch_already_exists_locally(git_repo, metrics_dir):
    # A real re-dispatch of ticket #21 hit this: `git worktree remove`
    # (used to clean up a finished attempt) frees the directory but
    # leaves the branch behind, and `git worktree add -b` refuses to
    # recreate a branch that already exists -- the second attempt must
    # still succeed, starting fresh from origin/main.
    first = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    subprocess.run(["git", "worktree", "remove", "--force", str(first["worktree_path"])], cwd=git_repo, check=True)

    second = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    assert second["worktree_path"].exists()
    assert (second["worktree_path"] / "README.md").read_text() == "hello\n"


def test_redispatch_succeeds_when_a_stale_worktree_is_still_registered(git_repo, metrics_dir):
    # G-Eskayo/marvin#20 hit this live: a worktree from an earlier attempt
    # was never removed at all (not even via `git worktree remove`), so
    # `git branch -D` alone can't free the branch -- git refuses to delete
    # a branch checked out in an existing worktree -- and the subsequent
    # `git worktree add -b` then fails too, because the branch still
    # exists. Redispatch must still succeed by clearing the stale worktree
    # itself, not only the branch.
    first = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    assert first["worktree_path"].exists()  # left in place, untouched

    second = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    assert second["worktree_path"].exists()
    assert (second["worktree_path"] / "README.md").read_text() == "hello\n"


def test_worktree_left_in_place_for_downstream_mr_raiser(git_repo, metrics_dir):
    result = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    assert result["worktree_path"].exists()


# ── state_setup hook ─────────────────────────────────────────────────────────

def test_state_setup_called_with_worktree_path(git_repo, metrics_dir):
    seen = []
    so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor,
        state_setup=lambda wt: seen.append(wt),
        repo_path=git_repo,
    )
    assert len(seen) == 1
    assert seen[0].exists()


def test_state_setup_optional_defaults_to_noop(git_repo, metrics_dir):
    # should not raise when state_setup is omitted -- a static measure means
    # baseline == current ("unchanged"), so check completion, not passing.
    result = so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    assert result["worktree_path"].exists()
    assert result["final_comparison"]["verdict"] == "nothing changed"


# ── baseline measurement + recording ─────────────────────────────────────────

def test_baseline_measured_before_first_executor_call(git_repo, metrics_dir):
    order = []

    def measure(wt):
        order.append("measure")
        return {"accuracy": _metric(0.9)}

    def executor(wt, ticket_ref, feedback):
        order.append("executor")
        return "plan"

    so.execute_ticket("TICKET-1", "test-subsystem", measure=measure, executor=executor, repo_path=git_repo)
    assert order[0] == "measure"


def test_baseline_recorded_to_metrics_registry(git_repo, metrics_dir):
    so.execute_ticket(
        "TICKET-1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=_noop_executor, repo_path=git_repo,
    )
    snapshots = mr._load_snapshots("test-subsystem")
    assert len(snapshots) >= 1
    assert snapshots[0]["metrics"]["accuracy"]["value"] == 0.9


# ── tune-and-compare loop ────────────────────────────────────────────────────

def test_stops_after_first_passing_comparison(git_repo, metrics_dir):
    executor_calls = []

    def measure(wt):
        # first call = baseline, second call = post-executor measurement
        return {"accuracy": _metric(0.7 if not executor_calls else 0.95)}

    def executor(wt, ticket_ref, feedback):
        executor_calls.append(feedback)
        return "plan"

    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=measure, executor=executor, repo_path=git_repo)
    assert result["passing"] is True
    assert result["iterations"] == 1
    assert len(executor_calls) == 1


def test_iterates_and_passes_prior_feedback_into_next_executor_call(git_repo, metrics_dir):
    measurements = iter([
        {"accuracy": _metric(0.7)},   # baseline
        {"accuracy": _metric(0.7)},   # after iteration 1 (no improvement)
        {"accuracy": _metric(0.95)},  # after iteration 2 (improved)
    ])
    executor_calls = []

    def measure(wt):
        return next(measurements)

    def executor(wt, ticket_ref, feedback):
        executor_calls.append(feedback)
        return "plan"

    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=measure, executor=executor, repo_path=git_repo, max_iterations=5)
    assert result["passing"] is True
    assert result["iterations"] == 2
    assert executor_calls[0] is None  # first attempt, no prior feedback
    assert executor_calls[1] is not None  # second attempt informed by iteration 1's comparison
    assert executor_calls[1]["verdict"] == "nothing changed"


def test_stops_with_clear_report_after_max_iterations(git_repo, metrics_dir):
    def measure(wt):
        return {"accuracy": _metric(0.7)}  # never improves

    result = so.execute_ticket(
        "TICKET-1", "test-subsystem", measure=measure, executor=_noop_executor,
        repo_path=git_repo, max_iterations=3,
    )
    assert result["passing"] is False
    assert result["iterations"] == 3
    assert result["explanation"]
    assert "3" in result["explanation"] or "max" in result["explanation"].lower()


# ── default executor (mocked subprocess, no real API calls) ─────────────────

def test_default_executor_records_per_call_cost_against_the_ticket(monkeypatch, tmp_path):
    # Gil's 2026-10-01 ask: usage visibility alongside Health/Metrics.
    # claude -p's own --output-format json reports total_cost_usd; this
    # captures it per call rather than only ever having had the raw plan
    # text to work with.
    import json as _json
    import ticket_stages as ts

    stages_dir = tmp_path / "stages"
    monkeypatch.setattr(ts, "STAGES_DIR", stages_dir)
    monkeypatch.setattr(ts.machine_profile, "registry_id", lambda: "mac-mini-1")

    responses = iter([
        {"result": _fake_plan_response(), "total_cost_usd": 0.0098},
        {"result": "", "total_cost_usd": 0.0211},
    ])

    def fake_run(cmd, **kwargs):
        class R:
            stdout = _json.dumps(next(responses))
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    plan = so._default_executor(tmp_path, "G-Eskayo/marvin#42", None)

    assert plan is not None
    events = ts.read_stages(42)
    costs = [e["cost_usd"] for e in events]
    assert costs == [0.0098, 0.0211]


def test_default_executor_invokes_flagship_then_haiku(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    plan = so._default_executor(tmp_path, "TICKET-1", None)

    assert len(calls) == 2
    assert so.FLAGSHIP_MODEL in calls[0]
    assert so.HAIKU_MODEL in calls[1]
    assert plan is not None


def test_default_executor_planning_step_scoped_to_readonly_tools(monkeypatch, tmp_path):
    # Found via two real live-fire smoke tests: (1) without any permission
    # scoping, the planning step's `gh issue view` (a Bash call) sits blocked
    # waiting on approval that can never come headlessly; (2) `--permission-
    # mode plan` unblocks reads but writes the actual plan to a separate file
    # for interactive ExitPlanMode hand-off, which headless mode can never
    # complete -- stdout ends up as meta-commentary, not the plan. Precise
    # --allowedTools scoping avoids both: real read access, clean stdout.
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)

    plan_cmd = calls[0]
    assert "--allowedTools" in plan_cmd
    allowed = plan_cmd[plan_cmd.index("--allowedTools") + 1]
    assert "gh issue view" in allowed
    assert "Edit" not in allowed
    assert "Write" not in allowed


def test_default_executor_planning_and_execution_use_dontask_mode(monkeypatch, tmp_path):
    # ADR 0030: non-interactive `-p` calls have no TTY, so an unlisted tool
    # hard-denies instead of prompting -- `dontAsk` makes that explicit
    # rather than relying on --allowedTools scoping alone.
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)

    for cmd in calls:
        assert "--permission-mode" in cmd
        assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"


def test_default_executor_execution_step_scoped_to_build_and_test_tools(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)

    exec_cmd = calls[1]
    assert "--allowedTools" in exec_cmd
    allowed = exec_cmd[exec_cmd.index("--allowedTools") + 1]
    assert "Edit" in allowed and "Write" in allowed
    assert "pytest" in allowed
    assert "npm test" in allowed
    # git commit/push and `gh pr create` deliberately absent -- those run as
    # plain subprocess calls from mr_raiser.py, not from inside this session.
    assert "git commit" not in allowed
    assert "gh pr create" not in allowed


def test_default_executor_includes_feedback_in_planning_prompt(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    feedback = {"verdict": "regressed", "metrics": {}}
    so._default_executor(tmp_path, "TICKET-1", feedback)
    plan_prompt = calls[0][calls[0].index("-p") + 1]
    assert "regressed" in plan_prompt


def test_default_executor_tells_the_planner_its_headless_and_autonomous(monkeypatch, tmp_path):
    # G-Eskayo/marvin#21 hit this for real: without this, the planner
    # paused to ask for human confirmation nobody headless could answer.
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)
    plan_prompt = calls[0][calls[0].index("-p") + 1]
    assert "autonomously" in plan_prompt.lower()
    assert "no human present" in plan_prompt.lower() or "no one" in plan_prompt.lower()


def test_default_executor_tells_the_executor_not_to_commit_push_or_open_a_pr(monkeypatch, tmp_path):
    # G-Eskayo/marvin#21 hit this for real too: the executor got stuck
    # asking for Bash permission to commit/push/open a PR itself, not
    # knowing raise_mr does that automatically after it returns.
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)
    exec_prompt = calls[1][calls[1].index("-p") + 1]
    assert "do not" in exec_prompt.lower() or "do not commit" in exec_prompt.lower()
    assert "commit" in exec_prompt.lower()
    assert "pull request" in exec_prompt.lower() or " pr" in exec_prompt.lower()


# ── executor must not be able to write outside its worktree ─────────────────
# Found 2026-10-01 on #41: Edit/Write were allowlisted with no path scope, so
# the headless executor wrote a copy of lib/s2_client.py into the real
# ~/.agents checkout (to satisfy a Path.home()/.agents/lib import) as well as
# its worktree. Reproduced with a live probe (absolute-path write succeeded),
# then confirmed a deny rule blocks it while a cwd-relative write still works.

def _capture_executor_calls(monkeypatch, tmp_path):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)
    return calls


def test_default_executor_execution_step_denies_writes_to_the_real_checkout(monkeypatch, tmp_path):
    exec_cmd = _capture_executor_calls(monkeypatch, tmp_path)[1]

    assert "--disallowedTools" in exec_cmd
    denied = exec_cmd[exec_cmd.index("--disallowedTools") + 1]
    assert "Write(~/.agents/**)" in denied
    assert "Edit(~/.agents/**)" in denied


def test_default_executor_deny_rule_does_not_match_the_worktree_directory():
    # Worktrees live in ~/.agents-pipeline-worktrees, a sibling of ~/.agents,
    # not under it -- the deny glob must not catch them (the glob needs a path
    # separator after ".agents"), or the executor couldn't write at all.
    assert so.WORKTREES_DIR_NAME == ".agents-pipeline-worktrees"
    assert not so.WORKTREES_DIR_NAME.startswith(".agents/")


def test_default_executor_planning_step_has_no_write_tools_to_begin_with(monkeypatch, tmp_path):
    plan_cmd = _capture_executor_calls(monkeypatch, tmp_path)[0]
    allowed = plan_cmd[plan_cmd.index("--allowedTools") + 1]
    assert "Write" not in allowed and "Edit" not in allowed


def test_default_executor_prompt_tells_it_to_stay_in_its_worktree_and_import_relatively(monkeypatch, tmp_path):
    exec_prompt = _capture_executor_calls(monkeypatch, tmp_path)[1][2]

    assert "current working directory" in exec_prompt
    assert "Path.home()" in exec_prompt and "__file__" in exec_prompt


# ── a re-dispatch must never destroy a previous attempt's unique work ───────
# _create_worktree force-removed any existing worktree AND branch, its docstring
# calling that "safe to discard" because a re-dispatch only happens once the
# ticket "never got far enough to push anything". False: found 2026-10-01 with
# five worktrees holding real unmerged work (uncommitted skills/, a partial Files
# tab, committed bench tests...) and #41's own first attempt lost the same way.
# Anything the old attempt produced must survive under refs/rescue/*.

def _rescue_refs(repo):
    out = subprocess.run(["git", "for-each-ref", "--format=%(refname)", "refs/rescue/"],
                         cwd=repo, capture_output=True, text=True, check=True).stdout
    return [r for r in out.splitlines() if r]


def _show(repo, ref, path):
    return subprocess.run(["git", "show", f"{ref}:{path}"], cwd=repo, capture_output=True, text=True).stdout


def test_redispatch_preserves_uncommitted_work_under_a_rescue_ref(git_repo):
    wt = so._create_worktree(git_repo, "G-Eskayo/marvin#7")
    (wt / "new_feature.py").write_text("print('half done')\n")       # untracked
    (wt / "README.md").write_text("edited by the executor\n")          # tracked, modified

    wt2 = so._create_worktree(git_repo, "G-Eskayo/marvin#7")            # re-dispatch

    refs = _rescue_refs(git_repo)
    assert len(refs) == 1 and "pipeline/g-eskayo/marvin#7" in refs[0]
    assert _show(git_repo, refs[0], "new_feature.py") == "print('half done')\n"
    assert _show(git_repo, refs[0], "README.md") == "edited by the executor\n"
    # ...and the fresh attempt still starts clean from origin/main
    assert not (wt2 / "new_feature.py").exists()
    assert (wt2 / "README.md").read_text() == "hello\n"


def test_redispatch_preserves_committed_but_unpushed_work(git_repo):
    wt = so._create_worktree(git_repo, "G-Eskayo/marvin#8")
    (wt / "impl.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "."], cwd=wt, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "Implement #8"],
                   cwd=wt, check=True)

    so._create_worktree(git_repo, "G-Eskayo/marvin#8")

    [ref] = _rescue_refs(git_repo)
    assert _show(git_repo, ref, "impl.py") == "x = 1\n"


def test_redispatch_of_an_untouched_worktree_leaves_no_rescue_noise(git_repo):
    so._create_worktree(git_repo, "G-Eskayo/marvin#9")
    so._create_worktree(git_repo, "G-Eskayo/marvin#9")
    assert _rescue_refs(git_repo) == []


def test_rescue_ref_is_pushed_to_origin_so_it_survives_the_machine(git_repo):
    wt = so._create_worktree(git_repo, "G-Eskayo/marvin#10")
    (wt / "work.py").write_text("y = 2\n")

    so._create_worktree(git_repo, "G-Eskayo/marvin#10")

    remote = subprocess.run(["git", "ls-remote", "origin", "refs/rescue/*"], cwd=git_repo,
                            capture_output=True, text=True).stdout
    assert "refs/rescue/" in remote


# ── worktree directory names must not contain '#' ───────────────────────────
# Worktrees were named pipeline-g-eskayo-marvin#NN. Vite/vitest treat '#' in a
# filesystem path as a URL fragment (it surfaced as ".../pipeline-g-eskayo-marvin%2332/
# dashboard/node_modules/..."), so vitest crashed in every pipeline worktree and
# silently contributed 0 to every ticket's measure -- found 2026-10-01 when
# measure() started failing loudly (and it explained #41's 544-vs-684 baseline).

def test_worktree_directory_name_has_no_hash_character(git_repo):
    wt = so._create_worktree(git_repo, "G-Eskayo/marvin#32")
    assert "#" not in str(wt)
    assert wt.name == "pipeline-g-eskayo-marvin-32"


def test_branch_name_keeps_the_issue_number_so_cleanup_sweep_still_finds_it(git_repo):
    wt = so._create_worktree(git_repo, "G-Eskayo/marvin#32")
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=wt,
                            capture_output=True, text=True).stdout.strip()
    assert branch == "pipeline/g-eskayo/marvin#32"


def test_a_legacy_hash_named_worktree_is_preserved_then_replaced(git_repo):
    # Worktrees created before the rename sit at the old '#' path on the same branch.
    legacy = so.WORKTREES_ROOT / "pipeline-g-eskayo-marvin#33"
    so.WORKTREES_ROOT.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "worktree", "add", "-b", "pipeline/g-eskayo/marvin#33", str(legacy), "origin/main"],
                   cwd=git_repo, check=True, capture_output=True)
    (legacy / "unfinished.py").write_text("keep me\n")

    new = so._create_worktree(git_repo, "G-Eskayo/marvin#33")

    assert "#" not in str(new) and new.exists()
    assert not legacy.exists()
    [ref] = _rescue_refs(git_repo)
    assert _show(git_repo, ref, "unfinished.py") == "keep me\n"


def test_default_executor_tells_the_planner_to_read_the_ticket_comments(monkeypatch, tmp_path):
    # Denial feedback and earlier failure notes live in the ticket's comments, which a plain
    # `gh issue view` does not show. Without this a re-queued ticket repeats the same mistake.
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "G-Eskayo/marvin#9", None)
    plan_prompt = calls[0][calls[0].index("-p") + 1]
    assert "--comments" in plan_prompt
    assert "feedback" in plan_prompt.lower()


# ── per-project profiles ────────────────────────────────────────────────────

def _capture_claude(monkeypatch):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    return calls


PROFILE = {"repo": "G-Eskayo/proj", "env": {}, "executor": {"allowed_tools": ["Bash(swift test*)"], "notes": "Logic lives in the SwiftPM package."}}


def test_profile_executor_uses_the_profiles_tools_not_marvins_and_walls_off_the_real_clone(monkeypatch, tmp_path):
    calls = _capture_claude(monkeypatch)
    so._default_executor(tmp_path, "G-Eskayo/proj#9", None, profile=PROFILE, clone=Path("/Users/me/Developer/proj"))
    exec_cmd = calls[1][0]
    allowed = exec_cmd[exec_cmd.index("--allowedTools") + 1]
    denied = exec_cmd[exec_cmd.index("--disallowedTools") + 1]
    assert "Bash(swift test*)" in allowed and "pytest" not in allowed and "npm" not in allowed
    assert "Edit(/Users/me/Developer/proj/**)" in denied
    assert "~/.agents/**" not in denied  # marvin's rule, not this project's


def test_profile_executor_gives_both_calls_the_project_notes_and_drops_marvins_import_advice(monkeypatch, tmp_path):
    calls = _capture_claude(monkeypatch)
    so._default_executor(tmp_path, "G-Eskayo/proj#9", None, profile=PROFILE, clone=Path("/x"))
    plan_prompt = calls[0][0][calls[0][0].index("-p") + 1]
    exec_prompt = calls[1][0][calls[1][0].index("-p") + 1]
    assert "Logic lives in the SwiftPM package." in plan_prompt
    assert "Logic lives in the SwiftPM package." in exec_prompt
    assert "Path.home()" not in exec_prompt and "__file__" not in exec_prompt


def test_profile_executor_runs_the_model_in_the_projects_environment(monkeypatch, tmp_path):
    calls = _capture_claude(monkeypatch)
    so._default_executor(tmp_path, "G-Eskayo/proj#9", None, profile=PROFILE, clone=Path("/x"), env={"DEVELOPER_DIR": "/Applications/Xcode.app/Contents/Developer"})
    for cmd, kw in calls:
        assert kw["env"]["DEVELOPER_DIR"] == "/Applications/Xcode.app/Contents/Developer"


def test_worktree_branches_from_the_projects_base_branch_not_always_main(monkeypatch, tmp_path):
    cmds = []

    def fake_run(cmd, **kwargs):
        cmds.append(cmd)
        class R:
            stdout = "0"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    monkeypatch.setattr(so, "WORKTREES_ROOT", tmp_path / "wt")
    so._create_worktree(Path("/repo"), "G-Eskayo/proj#9", base_branch="trunk")
    flat = [" ".join(c) for c in cmds]
    assert any(c.startswith("git fetch origin trunk") for c in flat)
    assert any("worktree add" in c and c.endswith("origin/trunk") for c in flat)
    assert not any("origin/main" in c for c in flat)


def test_the_planner_is_given_an_issue_view_command_that_actually_works(monkeypatch, tmp_path):
    # `gh issue view owner/repo#17` is rejected by gh ("invalid issue format"); the working form is
    # `gh issue view 17 --repo owner/repo`. Do not make the model discover that from an error.
    calls = _capture_claude(monkeypatch)
    so._default_executor(tmp_path, "G-Eskayo/clarity-captions#17", None)
    prompt = calls[0][0][calls[0][0].index("-p") + 1]
    assert "gh issue view 17 --repo G-Eskayo/clarity-captions" in prompt
    assert "gh issue view 17 --repo G-Eskayo/clarity-captions --comments" in prompt
    assert "gh issue view G-Eskayo/clarity-captions#17" not in prompt


def test_a_ticket_ref_that_is_not_owner_repo_hash_number_is_passed_through_unchanged(monkeypatch, tmp_path):
    calls = _capture_claude(monkeypatch)
    so._default_executor(tmp_path, "TICKET-1", None)
    prompt = calls[0][0][calls[0][0].index("-p") + 1]
    assert "gh issue view TICKET-1" in prompt


def test_fetching_the_base_branch_retries_a_transient_failure(monkeypatch, tmp_path):
    import sandbox_orchestration as so
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        rc = 255 if len(calls) == 1 else 0
        return type("R", (), {"returncode": rc, "stdout": "", "stderr": "fatal: unable to access remote"})()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    monkeypatch.setattr(so.time, "sleep", lambda s: None)
    so._fetch_base(tmp_path, "main")
    assert len(calls) == 2


def test_a_persistent_fetch_failure_says_what_git_said(monkeypatch, tmp_path):
    import sandbox_orchestration as so
    monkeypatch.setattr(so.subprocess, "run", lambda cmd, **kw: type("R", (), {"returncode": 255, "stdout": "", "stderr": "fatal: index.lock exists"})())
    monkeypatch.setattr(so.time, "sleep", lambda s: None)
    import pytest
    with pytest.raises(RuntimeError, match="index.lock exists"):
        so._fetch_base(tmp_path, "main")


def test_the_planning_call_gets_longer_than_the_slowest_runs_that_were_seen_to_succeed():
    """Measured 2026-10-05 over 41 real planning calls: finished ones took 85-298s (many at 255-298s) and 8 hit the
    old 300s wall -- about 1 in 5 died for being slow, not for being wrong. The limit must clear the observed tail."""
    import sandbox_orchestration as so
    assert so.PLAN_TIMEOUT_S >= 600


def test_claude_is_resolved_even_when_the_inherited_path_lacks_it(monkeypatch, tmp_path):
    # 2026-10-06: a ticket run started from a shell whose PATH lacked ~/.local/bin (SSH from the laptop)
    # failed with "No such file or directory: 'claude'", and every re-dispatch inherited the same PATH until
    # the circuit breaker tripped. The call must resolve the binary itself, not trust the inherited PATH.
    import sandbox_orchestration as so
    import claude_bin
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    monkeypatch.setattr(claude_bin.shutil, "which", lambda name, *a, **k: None)
    monkeypatch.setattr(claude_bin, "_candidates", lambda: (fake,))
    seen = {}
    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout='{"result": "ok", "total_cost_usd": 0}', stderr="")
    monkeypatch.setattr(so.subprocess, "run", fake_run)
    text, _cost = so._launch("utility-call", "hi", ticket_ref="T-1", cwd=tmp_path, model="haiku", allowed_tools="",
                             timeout=5, env={"PATH": "/usr/bin:/bin"})
    assert text == "ok"
    assert seen["cmd"][0] == str(fake)


def test_planner_and_marvin_executor_share_the_read_only_inspection_rules():
    """#277: headless agents were refused graphify (which CLAUDE.md tells them to run) and read-only gh/git."""
    import project_profile as pp
    plan = so._PLAN_ALLOWED_TOOLS.split(",")
    exec_ = so._EXEC_ALLOWED_TOOLS.split(",")
    for rule in pp.READ_ONLY_INSPECTION_TOOLS:
        assert rule in plan and rule in exec_, rule


def test_both_prompts_steer_away_from_refused_shell_habits(monkeypatch, tmp_path):
    """#277: 17% of headless refusals were ls/find/cat instead of Read/Glob/Grep (and Read on a directory
    after ls was refused), 8% were allowed commands prefixed with `cd <dir> &&`."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)
    for call in calls[:2]:
        prompt = call[call.index("-p") + 1]
        assert "Glob" in prompt and "Grep" in prompt and "ls" in prompt
        assert "already" in prompt and "cd" in prompt


# ── the agent's working directory is checked, not merely claimed (Gil, 2026-10-08) ──
# The prompt tells the agent where its shell is. That claim must be TRUE by construction: a deterministic
# preflight proves the path is this ticket's own worktree before any tokens are spent, and the prompt
# names the exact path the process is launched in (same variable), so the two can never drift apart.

REAL_PREFLIGHT = so._preflight_worktree


@pytest.fixture(autouse=True)
def _skip_preflight_for_fake_paths(monkeypatch, request):
    # Older tests pass a bare tmp_path with a faked subprocess.run; they test prompt/flag wiring, not git.
    if "real_preflight" not in request.keywords:
        monkeypatch.setattr(so, "_preflight_worktree", lambda path, ticket_ref: None)


def _git(*args, cwd):
    import subprocess as sp
    sp.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _real_worktree(tmp_path, monkeypatch, ticket_ref="G-Eskayo/marvin#999"):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=repo)
    _git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "--allow-empty", "-m", "init", cwd=repo)
    root = tmp_path / "worktrees"
    root.mkdir()
    monkeypatch.setattr(so, "WORKTREES_ROOT", root)
    branch = so._branch_for(ticket_ref)
    path = root / branch.replace("/", "-").replace("#", "-")
    _git("worktree", "add", "-q", "-b", branch, str(path), "main", cwd=repo)
    return repo, path


@pytest.mark.real_preflight
def test_preflight_accepts_this_tickets_own_worktree(tmp_path, monkeypatch):
    _, wt = _real_worktree(tmp_path, monkeypatch)
    REAL_PREFLIGHT(wt, "G-Eskayo/marvin#999")  # no exception


@pytest.mark.real_preflight
def test_preflight_refuses_a_folder_that_is_not_a_git_worktree(tmp_path, monkeypatch):
    monkeypatch.setattr(so, "WORKTREES_ROOT", tmp_path)
    plain = tmp_path / "pipeline-g-eskayo-marvin-999"
    plain.mkdir()
    with pytest.raises(RuntimeError, match="not a git worktree"):
        REAL_PREFLIGHT(plain, "G-Eskayo/marvin#999")


@pytest.mark.real_preflight
def test_preflight_refuses_the_real_clone(tmp_path, monkeypatch):
    repo, _ = _real_worktree(tmp_path, monkeypatch)
    with pytest.raises(RuntimeError, match="outside"):
        REAL_PREFLIGHT(repo, "G-Eskayo/marvin#999")


@pytest.mark.real_preflight
def test_preflight_refuses_another_tickets_worktree(tmp_path, monkeypatch):
    _, wt = _real_worktree(tmp_path, monkeypatch, ticket_ref="G-Eskayo/marvin#999")
    with pytest.raises(RuntimeError, match="branch"):
        REAL_PREFLIGHT(wt, "G-Eskayo/marvin#123")


@pytest.mark.real_preflight
def test_a_failed_preflight_spends_no_tokens(tmp_path, monkeypatch):
    monkeypatch.setattr(so, "WORKTREES_ROOT", tmp_path)
    launched = []
    monkeypatch.setattr(so, "_launch", lambda *a, **k: launched.append(a) or ("", 0.0))
    with pytest.raises(RuntimeError):
        so._default_executor(tmp_path / "missing", "G-Eskayo/marvin#999", None)
    assert launched == []


@pytest.mark.real_preflight
def test_the_prompt_names_the_exact_directory_the_agent_is_launched_in(tmp_path, monkeypatch):
    _, wt = _real_worktree(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(so, "_launch", lambda kind, prompt, **k: calls.append((prompt, k.get("cwd"))) or (_fake_plan_response(), 0.0))
    so._default_executor(wt, "G-Eskayo/marvin#999", None)
    assert len(calls) == 2
    for prompt, cwd in calls:
        assert cwd == wt
        assert str(wt) in prompt


def test_the_planner_opens_its_plan_with_a_north_star_fit(monkeypatch, tmp_path):
    """marvin#276: the plan carries the fit, which is how the executor receives the north stars."""
    prompts = []
    monkeypatch.setattr(so, "_launch", lambda kind, prompt, **k: prompts.append((kind, prompt)) or (_fake_plan_response(), 0.0))
    so._default_executor(tmp_path, "TICKET-1", None)
    kinds = dict(prompts)
    assert "## North-star fit" in kinds["ticket-planner"]
    # The executor prompt should have the task list content, not the full plan
    assert "## Task List" not in kinds["ticket-executor"] or kinds["ticket-executor"].count("## Task List") == 0



# ── ADR 0063 gate 2 (#336): verify needs a test change when code changed ──────

def _improving():
    calls = {"n": 0}

    def measure(wt):
        calls["n"] += 1
        return {"accuracy": _metric(0.8 if calls["n"] == 1 else 0.9)}   # baseline, then better
    return measure


def _writes(files):
    def executor(worktree_path, ticket_ref, feedback):
        for rel, text in files.items():
            p = worktree_path / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        return "wrote"
    return executor


def test_code_without_a_test_change_does_not_pass_verify_and_tells_the_agent_why(git_repo, metrics_dir):
    seen = []

    def executor(worktree_path, ticket_ref, feedback):
        seen.append(feedback)
        (worktree_path / "lib").mkdir(exist_ok=True)
        (worktree_path / "lib" / "feature.py").write_text("def f():\n    return 1\n")
        return "code only"

    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(),
                               executor=executor, repo_path=git_repo, max_iterations=2)
    assert result["passing"] is False
    assert seen[1] and "How we'll try to break it" in str(seen[1])


def test_code_with_a_test_passes_verify(git_repo, metrics_dir):
    ex = _writes({"lib/feature.py": "def f():\n    return 1\n",
                  "lib/tests/test_feature.py": "def test_f():\n    assert True\n"})
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(),
                               executor=ex, repo_path=git_repo)
    assert result["passing"] is True


def test_docs_only_work_passes_verify(git_repo, metrics_dir):
    ex = _writes({"docs/notes.md": "# notes\n"})
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(),
                               executor=ex, repo_path=git_repo)
    assert result["passing"] is True


# ── code review before the PR opens (2026-10-09) ────────────────────────────
# Approve only checks the PR merges cleanly; the review runs here so must-fix findings go back to the builder in
# the same run. Written to break it: must-fix on the last try, notes only, a review that can't run, a review
# that's skipped because verify already failed, a reviewer that raises.

_TESTED = {"lib/feature.py": "def f():\n    return 1\n", "lib/tests/test_feature.py": "def test_f():\n    assert True\n"}


def test_must_fix_findings_go_back_to_the_builder_and_a_clean_retry_passes(git_repo, metrics_dir):
    seen, reviews = [], iter([{"clean": False, "findings": ["lib/feature.py:2 — crashes on None"], "notes": []},
                              {"clean": True, "findings": [], "notes": []}])

    def executor(worktree_path, ticket_ref, feedback):
        seen.append(feedback)
        return _writes(_TESTED)(worktree_path, ticket_ref, feedback)

    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(), executor=executor,
                               repo_path=git_repo, reviewer=lambda wt, base: next(reviews))
    assert result["passing"] is True and result["iterations"] == 2
    assert "crashes on None" in str(seen[1])


def test_must_fix_findings_on_every_try_never_pass(git_repo, metrics_dir):
    bad = {"clean": False, "findings": ["x.py:1 — wrong"], "notes": []}
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(), executor=_writes(_TESTED),
                               repo_path=git_repo, max_iterations=2, reviewer=lambda wt, base: bad)
    assert result["passing"] is False and "code review" in result["final_comparison"]["verdict"]


def test_notes_only_pass_and_are_kept_for_the_pr(git_repo, metrics_dir):
    r = {"clean": True, "findings": [], "notes": ["x.py:1 — could cache this"]}
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(), executor=_writes(_TESTED),
                               repo_path=git_repo, reviewer=lambda wt, base: r)
    assert result["passing"] is True and result["final_comparison"]["code_review"]["notes"] == ["x.py:1 — could cache this"]


def test_a_review_that_cannot_run_does_not_block_the_build_but_is_recorded(git_repo, metrics_dir):
    def broken(wt, base):
        raise RuntimeError("judge timed out")
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(), executor=_writes(_TESTED),
                               repo_path=git_repo, reviewer=broken)
    assert result["passing"] is True
    assert result["final_comparison"]["code_review"]["clean"] is None
    assert "judge timed out" in result["final_comparison"]["code_review"]["error"]


def test_no_review_is_spent_on_work_that_already_failed_verify(git_repo, metrics_dir):
    calls = []
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(),
                               executor=_writes({"lib/feature.py": "x = 1\n"}),       # code without a test
                               repo_path=git_repo, max_iterations=1, reviewer=lambda wt, base: calls.append(wt))
    assert result["passing"] is False and calls == []


def test_the_reviewer_is_given_the_worktree_and_the_base(git_repo, metrics_dir):
    got = []
    so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(), executor=_writes(_TESTED),
                      repo_path=git_repo, base_branch="main",
                      reviewer=lambda wt, base: got.append((wt, base)) or {"clean": True, "findings": [], "notes": []})
    assert got and got[0][1] == "main" and (got[0][0] / "lib" / "feature.py").exists()


_REAL_DEFAULT_REVIEWER = so._default_reviewer      # captured before conftest's autouse stub replaces it


def test_the_default_reviewer_is_the_real_worktree_review(monkeypatch, tmp_path):
    got = []
    monkeypatch.setattr(so.code_review_gate, "review_worktree",
                        lambda wt, base: got.append((wt, base)) or {"clean": True, "findings": [], "notes": ["n"]})
    assert _REAL_DEFAULT_REVIEWER(tmp_path, "dev") == {"clean": True, "findings": [], "notes": ["n"]}
    assert got == [(tmp_path, "dev")]


def test_a_reviewer_returning_garbage_is_treated_as_not_run(git_repo, metrics_dir):
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=_improving(), executor=_writes(_TESTED),
                               repo_path=git_repo, reviewer=lambda wt, base: None)
    assert result["passing"] is True and result["final_comparison"]["code_review"]["clean"] is None


def test_a_huge_reviewer_error_is_capped_so_it_cannot_flood_the_pr():
    def boom(wt, base):
        raise RuntimeError("x" * 5000)
    err = so._review(boom, Path("/tmp"), "main")["error"]
    assert err.count("x") == 200


# ── design doc persistence (marvin#93) ──────────────────────────────────────

def test_doc_slug_sanitizes_like_branch_naming():
    """Helper function test: slug reuses branch naming sanitization."""
    assert so._doc_slug("G-Eskayo/marvin#42") == "pipeline-g-eskayo-marvin-42"
    assert so._doc_slug("TICKET-1") == "pipeline-ticket-1"


def test_design_doc_path_in_worktree():
    """Helper function test: path is under docs/design/ in the worktree."""
    tmp = Path("/tmp/test-wt")
    path = so._design_doc_path(tmp, "G-Eskayo/marvin#42")
    assert path.parent.name == "design"
    assert path.parent.parent.name == "docs"
    assert path.name == "pipeline-g-eskayo-marvin-42.md"


def test_default_executor_writes_design_doc_to_disk(monkeypatch, tmp_path):
    """AC2: executor writes the plan to docs/design/<slug>.md in the worktree."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = "## North-star fit\nRobust plan here\n## Tests\nTest all edge cases\n## Task List\n1. Task one"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "G-Eskayo/marvin#42", None)

    design_doc = tmp_path / "docs" / "design" / "pipeline-g-eskayo-marvin-42.md"
    assert design_doc.exists(), f"Expected file at {design_doc}, but it doesn't exist"
    assert "Robust plan here" in design_doc.read_text()


def test_design_doc_slug_sanitizes_ticket_ref_like_branch_naming(monkeypatch, tmp_path):
    """Slug reuses _branch_for's sanitization: /→-, #→-, lowercase."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "G-Eskayo/clarity-captions#17", None)

    design_doc = tmp_path / "docs" / "design" / "pipeline-g-eskayo-clarity-captions-17.md"
    assert design_doc.exists()


def test_planning_prompt_instructs_to_read_current_file_state_before_writing_doc(monkeypatch, tmp_path):
    """AC1: prompt explicitly grounds in file state."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)

    plan_prompt = calls[0][calls[0].index("-p") + 1]
    assert "current contents of every file" in plan_prompt.lower()
    assert "before writing" in plan_prompt.lower() or "read" in plan_prompt.lower()


def test_second_iteration_reuses_the_saved_plan_and_sends_the_executor_the_feedback(monkeypatch, tmp_path):
    """#605 replaced AC4's re-plan with a prior doc: round 2 reuses round 1's plan, so there is no second planning call."""
    prompts_seen = []

    def fake_run(cmd, **kwargs):
        prompts_seen.append(cmd)
        class R:
            stdout = _fake_plan_response("1. Revised task")
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)

    so._default_executor(tmp_path, "TICKET-1", feedback=None)
    assert len(prompts_seen) == 2  # plan + exec
    first_plan_prompt = prompts_seen[0][prompts_seen[0].index("-p") + 1]
    assert "read the current contents" in first_plan_prompt.lower()

    so._default_executor(tmp_path, "TICKET-1", feedback={"verdict": "regressed", "metrics": {}})
    assert len(prompts_seen) == 3  # plan1, exec1, exec2: no second plan
    second_exec_prompt = prompts_seen[2][prompts_seen[2].index("-p") + 1]
    assert "1. Revised task" in second_exec_prompt and "regressed" in second_exec_prompt


def test_first_iteration_does_not_fail_when_no_prior_design_doc_exists(monkeypatch, tmp_path):
    """Misuse case: feedback is None, no file on disk yet, should not crash."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    result = so._default_executor(tmp_path, "TICKET-1", None)
    # Should not raise
    assert result is not None


def test_empty_plan_still_gets_written_to_disk_but_raises_task_list_too_vague(monkeypatch, tmp_path):
    """Misuse case: model returns empty string -> design doc written, but TaskListTooVague raised (no task list section)."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = ""
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)

    with pytest.raises(so.TaskListTooVague):
        so._default_executor(tmp_path, "TICKET-1", None)

    # Design doc was still written even though TaskListTooVague was raised
    design_doc = tmp_path / "docs" / "design" / "pipeline-ticket-1.md"
    assert design_doc.exists()
    assert design_doc.read_text() == ""


def test_design_doc_written_by_default_executor_when_passed_through_execute_ticket(monkeypatch, tmp_path):
    """AC3: design doc is written by _default_executor and would be picked up by mr_raiser's git add -A."""
    prompts = []

    def fake_run(cmd, **kwargs):
        prompts.append(cmd)
        class R:
            stdout = "## North-star fit\nPlan here\n## Tests\nTests here\n## Task List\n1. Task"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    # Manually call _default_executor to verify it writes the design doc
    so._default_executor(tmp_path, "TICKET-1", feedback=None)

    # Design doc was written
    design_doc = tmp_path / "docs" / "design" / "pipeline-ticket-1.md"
    assert design_doc.exists()
    assert "Plan here" in design_doc.read_text()
    # The file is on disk and would be picked up by `git add -A` from mr_raiser


def test_profile_ticket_design_doc_written_in_its_own_worktree(monkeypatch, tmp_path):
    """Profile-driven tickets: design doc in profile's own worktree, not affected by profile settings."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    profile = {"repo": "G-Eskayo/proj", "env": {}, "executor": {"allowed_tools": [], "notes": ""}}
    so._default_executor(tmp_path, "G-Eskayo/proj#99", None, profile=profile, clone=tmp_path)

    design_doc = tmp_path / "docs" / "design" / "pipeline-g-eskayo-proj-99.md"
    assert design_doc.exists()


def test_unusual_ticket_ref_produces_valid_collision_free_slug(monkeypatch, tmp_path):
    """Ticket ref without owner/repo still produces valid slug."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = _fake_plan_response()
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)

    design_doc = tmp_path / "docs" / "design" / "pipeline-ticket-1.md"
    assert design_doc.exists()
    # Should be unique even if called again with similar ref
    other_path = tmp_path / ".." / "other"
    so._default_executor(other_path, "TICKET-2", None)
    design_doc2 = other_path / "docs" / "design" / "pipeline-ticket-2.md"
    assert design_doc2.exists()
    assert design_doc != design_doc2


# ── task list persistence (marvin#94) ──────────────────────────────────────

def test_task_list_path_in_worktree():
    """Helper function test: path is under docs/design/ in the worktree, with -tasks suffix."""
    tmp = Path("/tmp/test-wt")
    path = so._task_list_path(tmp, "G-Eskayo/marvin#42")
    assert path.parent.name == "design"
    assert path.parent.parent.name == "docs"
    assert path.name == "pipeline-g-eskayo-marvin-42-tasks.md"


def test_planning_prompt_requests_task_list_section(monkeypatch, tmp_path):
    """AC1: prompt explicitly requests a ## Task List section."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = "## North-star fit\nPlan\n## Task List\n1. Do X"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "TICKET-1", None)

    plan_prompt = calls[0][calls[0].index("-p") + 1]
    assert "## Task List" in plan_prompt
    assert "concrete, numbered" in plan_prompt or "numbered/checkbox breakdown" in plan_prompt
    assert "TOO_VAGUE:" in plan_prompt


def test_default_executor_splits_plan_and_writes_task_list_to_disk(monkeypatch, tmp_path):
    """AC1+AC3: executor splits the plan response and writes task list to docs/design/<slug>-tasks.md."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = "## North-star fit\nRobust plan here\n## Task List\n1. Implement feature X\n2. Add tests\n3. Verify"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)
    so._default_executor(tmp_path, "G-Eskayo/marvin#42", None)

    # Design doc contains full response
    design_doc = tmp_path / "docs" / "design" / "pipeline-g-eskayo-marvin-42.md"
    assert design_doc.exists()
    assert "Robust plan here" in design_doc.read_text()
    assert "## Task List" in design_doc.read_text()

    # Task list file contains only the task list body
    task_list = tmp_path / "docs" / "design" / "pipeline-g-eskayo-marvin-42-tasks.md"
    assert task_list.exists()
    task_list_content = task_list.read_text()
    assert "1. Implement feature X" in task_list_content
    assert "2. Add tests" in task_list_content
    assert "3. Verify" in task_list_content
    # Task list should NOT contain the design doc's preamble
    assert "Robust plan here" not in task_list_content
    assert "## North-star fit" not in task_list_content


def test_task_list_too_vague_raises_exception(monkeypatch, tmp_path):
    """AC4: model returns TOO_VAGUE sentinel -> TaskListTooVague is raised, design doc still written."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = "## North-star fit\nSome plan\n## Task List\nTOO_VAGUE: Not enough detail to break into concrete steps"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)

    with pytest.raises(so.TaskListTooVague) as exc_info:
        so._default_executor(tmp_path, "TICKET-1", None)

    # Exception message includes the reason
    assert "Not enough detail" in str(exc_info.value)

    # Design doc was still written
    design_doc = tmp_path / "docs" / "design" / "pipeline-ticket-1.md"
    assert design_doc.exists()

    # Task list file should NOT exist (exception raised before writing)
    task_list = tmp_path / "docs" / "design" / "pipeline-ticket-1-tasks.md"
    assert not task_list.exists()


def test_missing_task_list_section_raises_exception(monkeypatch, tmp_path):
    """Misuse case: model doesn't produce ## Task List section at all -> TaskListTooVague."""
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        class R:
            stdout = "## North-star fit\nPlan without task list section"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)

    with pytest.raises(so.TaskListTooVague) as exc_info:
        so._default_executor(tmp_path, "TICKET-1", None)

    assert "no task list section" in str(exc_info.value)


def test_exec_prompt_reads_task_list_from_disk_not_plan_variable(monkeypatch, tmp_path):
    """AC3: execution prompt is built from task list file's content, not the plan string."""
    prompts = []

    def fake_run(cmd, **kwargs):
        prompts.append(cmd)
        # On first call (planning), return a response with a task list
        if len(prompts) == 1:
            class R:
                stdout = "## North-star fit\nPlan\n## Task List\n1. Original task"
                returncode = 0
        else:
            # On second call (execution), return a stub result
            class R:
                stdout = "Executed"
                returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)

    # Call executor
    so._default_executor(tmp_path, "TICKET-1", None)

    # Find the execution call (second call, index 1)
    assert len(prompts) >= 2
    exec_call = prompts[1]
    # The exec prompt should contain the task list content from the file
    exec_prompt = exec_call[exec_call.index("-p") + 1]
    assert "1. Original task" in exec_prompt
    # But it should NOT contain the design doc preamble
    assert "## North-star fit" not in exec_prompt


def test_exec_reads_task_list_file_not_plan_string_directly(monkeypatch, tmp_path):
    """Verify: exec reads from the file on disk, not from the plan string variable in memory."""
    prompts = []

    def fake_run(cmd, **kwargs):
        prompts.append(cmd)
        class R:
            stdout = "## North-star fit\nPlan\n## Task List\n1. From planner"
            returncode = 0
        return R()

    monkeypatch.setattr(so.subprocess, "run", fake_run)

    # Call executor
    so._default_executor(tmp_path, "TICKET-1", None)

    # Verify both design doc and task list file exist
    design_doc = tmp_path / "docs" / "design" / "pipeline-ticket-1.md"
    task_list = tmp_path / "docs" / "design" / "pipeline-ticket-1-tasks.md"
    assert design_doc.exists()
    assert task_list.exists()

    # Verify exec prompt came from the file (not any other version of the plan)
    exec_call = prompts[1]  # second call is executor
    exec_prompt = exec_call[exec_call.index("-p") + 1]
    assert "1. From planner" in exec_prompt
    # And the prompt doesn't accidentally include the full design doc
    assert "## North-star fit" not in exec_prompt


def test_the_planner_gets_the_delegation_preamble(monkeypatch, tmp_path):
    """marvin#556: required reading (north stars, the repo's CONTEXT.md decisions) and the reused pattern stated."""
    import north_stars
    prompts = []
    monkeypatch.setattr(so, "_launch", lambda kind, prompt, **k: prompts.append((kind, prompt)) or (_fake_plan_response(), 0.0))
    so._default_executor(tmp_path, "G-Eskayo/marvin#9", None)
    plan = dict(prompts)["ticket-planner"]
    assert north_stars.delegation_preamble("G-Eskayo/marvin") in plan


# ── a failed model run is not a plan (P6, 2026-10-21) ──────────────────────
# Ten tickets were labelled "too vague" and kept their claims for up to 11 days because, in the weekly usage-limit
# windows, every planner run exited 1 (most in under 2 s, $0) and _launch handed its error text on as the plan.
import json as _json  # noqa: E402

USAGE_LIMIT_STDOUT = _json.dumps({"type": "result", "subtype": "success", "is_error": True,
                                  "result": "Claude AI usage limit reached|1760590800", "total_cost_usd": 0})


def _cli(monkeypatch, returncode, stdout, stderr=""):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr=stderr)
    monkeypatch.setattr(so.subprocess, "run", fake_run)
    return calls


@pytest.mark.parametrize("returncode,stdout,stderr", [
    (1, USAGE_LIMIT_STDOUT, ""),                      # the real shape of the 10-16 failures
    (0, USAGE_LIMIT_STDOUT, ""),                      # exit 0 but is_error: still a failure
    (1, "", "Error: Invalid API key"),                # nothing on stdout at all
    (1, "not json at all", ""),                       # garbage on stdout
    (137, _json.dumps({"result": "## Task List\n1. looks like a plan"}), ""),   # killed mid-run, plausible text
])
def test_a_failed_model_run_raises_instead_of_returning_its_text(monkeypatch, tmp_path, returncode, stdout, stderr):
    _cli(monkeypatch, returncode, stdout, stderr)
    with pytest.raises(so.ModelRunFailed) as e:
        so._launch("ticket-planner", "plan it", ticket_ref="G-Eskayo/marvin#454", cwd=tmp_path)
    assert e.value.kind == "ticket-planner" and e.value.exit_code != 0


def test_a_usage_limit_is_named_as_one():
    assert so.ModelRunFailed("ticket-planner", 1, "Claude AI usage limit reached|1760590800").usage_limit
    assert not so.ModelRunFailed("ticket-planner", 1, "Invalid API key").usage_limit
    assert "no output" in str(so.ModelRunFailed("ticket-planner", 1, ""))
    assert len(str(so.ModelRunFailed("ticket-planner", 1, "x" * 100_000))) < 400   # a huge error stays readable


def test_a_good_run_still_returns_its_text_and_cost(monkeypatch, tmp_path):
    _cli(monkeypatch, 0, _json.dumps({"result": "fine", "total_cost_usd": 0.5}))
    assert so._launch("ticket-planner", "x", ticket_ref="T-1", cwd=tmp_path) == ("fine", 0.5)


def test_planning_through_a_usage_limit_stops_before_the_executor_and_says_why(monkeypatch, tmp_path):
    calls = _cli(monkeypatch, 1, USAGE_LIMIT_STDOUT)
    monkeypatch.setattr(so, "_preflight_worktree", lambda *a, **k: None)
    with pytest.raises(so.ModelRunFailed) as e:
        so._default_executor(tmp_path, "G-Eskayo/marvin#454", None)
    assert e.value.usage_limit
    assert len(calls) == 1                       # the executor never ran on an error message
    assert not isinstance(e.value, so.TaskListTooVague)


def test_only_the_planners_own_too_vague_verdict_asks_a_person(monkeypatch, tmp_path):
    monkeypatch.setattr(so, "_preflight_worktree", lambda *a, **k: None)
    _cli(monkeypatch, 0, _json.dumps({"result": "## Plan\nx\n## Task List\nTOO_VAGUE: which endpoint?", "total_cost_usd": 0}))
    with pytest.raises(so.TaskListTooVague) as e:
        so._default_executor(tmp_path, "T-1", None)
    assert e.value.needs_person and "which endpoint?" in str(e.value)
    _cli(monkeypatch, 0, _json.dumps({"result": "## Plan\nx\n## Task List\nTOO_VAGUE:", "total_cost_usd": 0}))
    with pytest.raises(so.TaskListTooVague) as e:
        so._default_executor(tmp_path, "T-1", None)
    assert e.value.needs_person and "no reason given" in str(e.value)
    _cli(monkeypatch, 0, _json.dumps({"result": "I looked around and here are my thoughts.", "total_cost_usd": 0}))
    with pytest.raises(so.TaskListTooVague) as e:
        so._default_executor(tmp_path, "T-1", None)
    assert not e.value.needs_person


# ── rounds 2-3 reuse round 1's plan (#605) ──────────────────────────────────
# 2026-10-22: every review round re-planned from scratch (~$1.20 a plan), and most failed runs ended on "code review
# found must-fix issues" three times. Written to break it: a whole 3-round run through the real execute_ticket and the
# real _default_executor, a planner that fails in round 1, a plan file the executor deleted, a stale doc from main.

def _launches(monkeypatch, plan="## Plan\nreal plan\n## Task List\n1. Do the thing", fail_plan=None):
    seen = []

    def fake(kind, prompt, *, ticket_ref, **kw):
        seen.append((kind, prompt))
        if kind == "ticket-planner" and fail_plan is not None:
            raise fail_plan
        return (plan if kind == "ticket-planner" else "done"), 0.0
    monkeypatch.setattr(so, "_launch", fake)
    return seen


def _always_must_fix(worktree, base):
    return {"clean": False, "findings": ["lib/a.py:3 crashes on None", "lib/b.py:9 wrong week"]}


def test_a_three_round_run_plans_once_and_hands_the_findings_to_the_executor(git_repo, metrics_dir, monkeypatch):
    seen = _launches(monkeypatch)
    monkeypatch.setattr(so.test_change_rule, "check_worktree", lambda *a, **k: (True, ""))
    values = iter([1, 2, 3, 4])
    result = so.execute_ticket("G-Eskayo/marvin#605", "ticket-605", lambda wt: {"m": _metric(next(values))},
                               repo_path=git_repo, reviewer=_always_must_fix)
    assert result["passing"] is False and result["iterations"] == 3
    kinds = [k for k, _ in seen]
    assert kinds == ["ticket-planner", "ticket-executor", "ticket-executor", "ticket-executor"]
    execs = [p for k, p in seen if k == "ticket-executor"]
    assert "lib/a.py:3 crashes on None" not in execs[0]           # round 1 has no feedback to send
    for p in execs[1:]:
        assert "1. Do the thing" in p                                # the same task list, from disk
        assert "lib/a.py:3 crashes on None" in p and "lib/b.py:9 wrong week" in p
        assert "code review found must-fix issues" in p


def test_a_planner_failure_in_round_one_still_fails_the_run_cleanly(git_repo, metrics_dir, monkeypatch):
    stages = []
    monkeypatch.setattr(so, "_stage", lambda ref, stage, status, detail="", **k: stages.append((stage, status, detail)))
    for err in (so.ModelRunFailed("ticket-planner", 1, "You've hit your session limit"), RuntimeError("planner timed out")):
        seen = _launches(monkeypatch, fail_plan=err)
        with pytest.raises(type(err)):
            so.execute_ticket("G-Eskayo/marvin#605", "ticket-605", lambda wt: {"m": _metric(1)},
                              repo_path=git_repo, reviewer=_always_must_fix)
        assert [k for k, _ in seen] == ["ticket-planner"]            # never an executor run on no plan
        assert stages[-1][:2] == ("executing", "failed")


def test_a_too_vague_plan_in_round_one_is_not_reused_later(git_repo, metrics_dir, monkeypatch):
    seen = _launches(monkeypatch, plan="## Plan\nx\n## Task List\nTOO_VAGUE: which endpoint?")
    with pytest.raises(so.TaskListTooVague):
        so.execute_ticket("G-Eskayo/marvin#605", "ticket-605", lambda wt: {"m": _metric(1)}, repo_path=git_repo)
    assert [k for k, _ in seen] == ["ticket-planner"]


def test_a_round_whose_saved_task_list_is_gone_or_empty_plans_again(monkeypatch, tmp_path):
    seen = _launches(monkeypatch)
    so._default_executor(tmp_path, "T-1", None)
    tasks = so._task_list_path(tmp_path, "T-1")
    for spoil in (lambda: tasks.unlink(), lambda: tasks.write_text("   \n"), lambda: tasks.write_text("TOO_VAGUE: hm")):
        spoil()
        before = len(seen)
        so._default_executor(tmp_path, "T-1", {"verdict": "unchanged", "fix_these": ["x"]})
        assert [k for k, _ in seen[before:]] == ["ticket-planner", "ticket-executor"]


def test_round_one_never_reuses_a_design_doc_that_came_in_with_main(monkeypatch, tmp_path):
    seen = _launches(monkeypatch)
    doc, tasks = so._design_doc_path(tmp_path, "T-1"), so._task_list_path(tmp_path, "T-1")
    doc.parent.mkdir(parents=True)
    doc.write_text("## Plan\nold merged plan\n## Task List\n1. Old task")
    tasks.write_text("1. Old task")
    so._default_executor(tmp_path, "T-1", None)
    assert [k for k, _ in seen] == ["ticket-planner", "ticket-executor"]
    assert "Old task" not in seen[1][1] and "1. Do the thing" in seen[1][1]


def test_round_feedback_survives_odd_feedback_shapes():
    assert "unknown" in so._round_feedback({})
    assert "weird" in so._round_feedback("weird")
    text = so._round_feedback({"verdict": "regressed", "tests": "no tests changed",
                               "metrics": {"pass": {"baseline": 5, "current": 3, "direction": "regressed"},
                                           "ok": {"baseline": 1, "current": 2, "direction": "improved"},
                                           "junk": "not a dict"}})
    assert "pass: 5 -> 3" in text and "ok:" not in text and "no tests changed" in text


def test_a_named_branch_gets_the_same_isolated_worktree_from_origin_main(git_repo):
    """The daily auto-fix batch reuses this helper on auto-fix/<date> instead of a ticket's pipeline/<ref>."""
    wt = so._create_worktree(git_repo, "unused", branch="auto-fix/2026-10-26")
    assert wt == so.WORKTREES_ROOT / "auto-fix-2026-10-26"
    assert subprocess.run(["git", "branch", "--show-current"], cwd=wt, capture_output=True, text=True).stdout.strip() == "auto-fix/2026-10-26"
    (wt / "README.md").write_text("leftover\n")
    wt2 = so._create_worktree(git_repo, "unused", branch="auto-fix/2026-10-26")   # same day again
    assert (wt2 / "README.md").read_text() == "hello\n"
    assert any("auto-fix/2026-10-26" in r for r in _rescue_refs(git_repo))


@pytest.mark.parametrize("value,expected", [(None, 900), ("2.5", 2250), ("1", 900), ("0.1", 900), ("9", 900),
                                            ("nan", 900), ("abc", 900), ("", 900)])
def test_step_timeouts_scale_only_within_one_to_four(monkeypatch, value, expected):
    import sandbox_orchestration as so
    if value is None:
        monkeypatch.delenv(so.STEP_SCALE_ENV, raising=False)
    else:
        monkeypatch.setenv(so.STEP_SCALE_ENV, value)
    assert so.step_timeout(900) == expected


# ── a paired measure: the baseline comes from the same tests as each reading (marvin#1152) ─

class _PairedFake:
    """Like build_type_measure.PairedMeasure: the first call (the untouched worktree) only pins the base, and each
    later reading names the baseline measured on the same tests."""

    def __init__(self, readings):
        self.readings = list(readings)   # [(baseline, current), ...]
        self.calls = 0
        self._paired = None

    def __call__(self, wt):
        self.calls += 1
        if self.calls == 1:
            return {}
        self._paired, current = self.readings.pop(0)
        return current

    def paired_baseline(self):
        return self._paired


def test_a_paired_measure_is_compared_with_its_own_baseline_not_the_first_call(git_repo, metrics_dir):
    pm = _PairedFake([({"tests_passed": _metric(2)}, {"tests_passed": _metric(3)})])
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=pm, executor=_noop_executor, repo_path=git_repo,
                               reviewer=lambda wt, base: {"clean": True})
    assert result["final_comparison"]["metrics"]["tests_passed"] == {"baseline": 2, "current": 3, "delta": 1,
                                                                    "direction": "improved"}
    assert mr.latest("test-subsystem")["tests_passed"]["value"] == 2   # the empty pin is never recorded


def test_a_paired_measure_whose_baseline_matches_reads_unchanged_not_improved(git_repo, metrics_dir):
    # The trap this design exists for: an empty "before" against some tests "after" must never read as improved.
    pm = _PairedFake([({"tests_passed": _metric(5)}, {"tests_passed": _metric(5)})] * 3)
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=pm, executor=_noop_executor, repo_path=git_repo)
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "nothing changed"


# ── an unchanged reading with a real change (#1157) ──────────────────────────

def _writes(files: dict):
    """An executor that writes these files into the worktree (path relative to it -> content)."""
    def executor(wt, ticket_ref, feedback):
        for path, text in files.items():
            target = Path(wt) / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        return "plan"
    return executor


def _steady(wt):
    return {"tests_passed": _metric(5), "tests_failed": _metric(0, higher_is_better=False)}


def _clean_review(wt, base):
    return {"clean": True, "findings": []}


def _run(git_repo, executor, measure=_steady, reviewer=_clean_review, ticket="TICKET-1"):
    return so.execute_ticket(ticket, "test-subsystem", measure=measure, executor=executor, repo_path=git_repo,
                             reviewer=reviewer, max_iterations=1)


def test_a_docs_change_on_an_unchanged_reading_moves_on(git_repo, metrics_dir):
    result = _run(git_repo, _writes({"docs/guide.md": "# Setup\n\nHow to set it up.\n"}))
    assert result["passing"] is True


def test_an_empty_build_fails_and_says_nothing_changed(git_repo, metrics_dir):
    result = _run(git_repo, _noop_executor)
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "nothing changed"
    assert "nothing changed" in result["explanation"]


def test_an_empty_build_tells_the_builder_why(git_repo, metrics_dir):
    seen = []

    def executor(wt, ticket_ref, feedback):
        seen.append(feedback)
        return "plan"
    so.execute_ticket("TICKET-1", "test-subsystem", measure=_steady, executor=executor, repo_path=git_repo,
                      reviewer=_clean_review, max_iterations=2)
    assert "No real change" in so._round_feedback(seen[1])


def test_only_the_tickets_own_plan_files_is_an_empty_build(git_repo, metrics_dir):
    # Seal Speak #243, #266, #270: the plan and task list were all the builder left behind.
    def executor(wt, ticket_ref, feedback):
        so._design_doc_path(wt, ticket_ref).parent.mkdir(parents=True, exist_ok=True)
        so._design_doc_path(wt, ticket_ref).write_text("# Plan\n\nDo the thing.\n")
        so._task_list_path(wt, ticket_ref).write_text("1. Do it\n")
        return "plan"
    result = _run(git_repo, executor, ticket="G-Eskayo/x#243")
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "nothing changed"


def test_a_real_change_next_to_the_plan_files_still_counts(git_repo, metrics_dir):
    def executor(wt, ticket_ref, feedback):
        so._design_doc_path(wt, ticket_ref).parent.mkdir(parents=True, exist_ok=True)
        so._design_doc_path(wt, ticket_ref).write_text("# Plan\n")
        (Path(wt) / "docs" / "design" / "another-ticket.md").write_text("# Someone else's design\n")
        return "plan"
    assert _run(git_repo, executor)["passing"] is True


@pytest.mark.parametrize("files", [
    {"bench/metrics/run.json": "{}\n"},
    {"yarn.lock": "x\n"},
    {"docs/blank.md": "\n\n"},
    {"lib/app.py": "# only a comment\n"},
])
def test_noise_is_not_a_real_change(git_repo, metrics_dir, files):
    result = _run(git_repo, _writes(files))
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "nothing changed"


def test_a_pure_rename_is_not_a_real_change(git_repo, metrics_dir):
    def executor(wt, ticket_ref, feedback):
        subprocess.run(["git", "mv", "README.md", "READ.md"], cwd=wt, check=True)
        return "plan"
    assert _run(git_repo, executor)["final_comparison"]["verdict"] == "nothing changed"


def test_a_markdown_heading_is_content_not_a_comment(git_repo, metrics_dir):
    assert _run(git_repo, _writes({"README.md": "hello\n\n# A new heading\n"}))["passing"] is True


def test_code_without_a_test_change_is_still_refused_on_an_unchanged_reading(git_repo, metrics_dir):
    result = _run(git_repo, _writes({"lib/app.py": "x = 1\n"}))
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "no tests changed"


def test_code_with_an_edited_test_and_the_same_count_moves_on(git_repo, metrics_dir):
    result = _run(git_repo, _writes({"lib/app.py": "x = 1\n", "lib/tests/test_app.py": "def test_x():\n    assert 1\n"}))
    assert result["passing"] is True


def test_must_fix_findings_still_block_an_unchanged_reading(git_repo, metrics_dir):
    result = _run(git_repo, _writes({"docs/guide.md": "Text\n"}),
                  reviewer=lambda wt, base: {"clean": False, "findings": ["wrong"]})
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "code review found must-fix issues"


def test_nothing_measured_is_not_a_pass_even_with_a_real_change(git_repo, metrics_dir):
    # compare() says "unchanged" when no metric is on both sides: that is no reading at all.
    readings = iter([{"tests_passed": _metric(5)}, {"other": _metric(1)}])
    result = _run(git_repo, _writes({"docs/guide.md": "Text\n"}), measure=lambda wt: next(readings))
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "unchanged"


def test_a_build_broken_before_and_after_is_not_a_pass(git_repo, metrics_dir):
    result = _run(git_repo, _writes({"docs/guide.md": "Text\n"}), measure=lambda wt: {"app_build_ok": _metric(0)})
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "unchanged"


def test_a_tree_git_cannot_read_fails_closed(git_repo, metrics_dir, monkeypatch):
    def broken(*a, **k):
        raise subprocess.CalledProcessError(128, "git")
    monkeypatch.setattr(so.test_change_rule, "changes_in", broken)
    result = _run(git_repo, _writes({"docs/guide.md": "Text\n"}))
    assert result["passing"] is False
    assert result["final_comparison"]["verdict"] == "unchanged"


def test_compare_itself_still_refuses_unchanged(metrics_dir):
    same = {"tests_passed": _metric(5)}
    assert mr.compare("x", same, same)["passing"] is False


# ── a model run timing out costs one iteration, never the whole run (#1156, #989: parked after 3 runs) ─────────────

def _timeout_executor(times_out_on):
    """An executor that times out on the given iteration numbers, like a claude -p hitting EXEC_TIMEOUT_S."""
    import subprocess as _sp
    calls = {"n": 0, "feedback": []}

    def executor(wt, ref, feedback):
        calls["n"] += 1
        calls["feedback"].append(feedback)
        if calls["n"] in times_out_on:
            raise _sp.TimeoutExpired(cmd=["claude", "-p", "…"], timeout=so.EXEC_TIMEOUT_S)
        return "ok"
    return executor, calls


def test_a_timed_out_iteration_is_one_failed_round_and_the_run_goes_on(git_repo, metrics_dir):
    # Measured 2026-11-09: about 3% of planner and executor calls hit the limit on both Macs. One of them used to end
    # the run as "Unhandled exception", so a ticket that needed 2 rounds never got its 2nd.
    executor, calls = _timeout_executor({1})
    seen = iter([{"accuracy": _metric(0.7)}, {"accuracy": _metric(0.9)}])
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=lambda wt: next(seen, {"accuracy": _metric(0.9)}),
                               executor=executor, repo_path=git_repo, max_iterations=3,
                               reviewer=lambda wt, base: {"clean": True})
    assert calls["n"] == 2                                   # round 2 ran
    fb = calls["feedback"][1]
    assert fb["verdict"] == "ran out of time" and fb["timed_out"] is True
    assert result["iterations"] == 2


def test_every_round_timing_out_ends_as_a_normal_failure_that_says_why(git_repo, metrics_dir):
    executor, calls = _timeout_executor({1, 2, 3})
    result = so.execute_ticket("TICKET-1", "test-subsystem", measure=lambda wt: {"accuracy": _metric(0.7)},
                               executor=executor, repo_path=git_repo, max_iterations=3)
    assert calls["n"] == 3
    assert result["passing"] is False and result["iterations"] == 3
    assert "ran out of time" in result["explanation"]


def test_the_round_after_a_timeout_is_told_to_keep_it_small():
    text = so._round_feedback({"verdict": "ran out of time", "timed_out": True, "seconds": 1500})
    assert "ran out of time" in text and "affected test files" in text and "whole suite" in text


def test_other_executor_errors_still_end_the_run(git_repo, metrics_dir):
    # A failed model run (usage limit, crash) is about the service, not the ticket: run_ticket handles it with a
    # backoff and no strike, so it must still propagate.
    def executor(wt, ref, feedback):
        raise so.ModelRunFailed("ticket-executor", 1, "You've hit your limit")
    with pytest.raises(so.ModelRunFailed):
        so.execute_ticket("TICKET-1", "test-subsystem", measure=lambda wt: {"accuracy": _metric(0.7)},
                          executor=executor, repo_path=git_repo, max_iterations=3)


def test_the_limits_clear_the_slowest_runs_measured():
    # 2026-11-09, launches.jsonl on both Macs since 10-25: slowest successful planner 814 s, executor 864 s.
    assert so.PLAN_TIMEOUT_S >= 1.5 * 814 and so.EXEC_TIMEOUT_S >= 1.5 * 864


# ── _checkout_existing_branch: resume work on an existing branch ───────────

def test_checkout_existing_branch_fetches_and_creates_worktree(git_repo, metrics_dir):
    """_checkout_existing_branch should fetch the branch and create a worktree at the deterministic path."""
    # Create a branch on origin first
    subprocess.run(["git", "checkout", "-q", "-b", "pipeline/test-123"], cwd=git_repo, check=True)
    (git_repo / "feature.txt").write_text("feature\n")
    subprocess.run(["git", "add", "."], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "feature"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "pipeline/test-123"], cwd=git_repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=git_repo, check=True)

    # Now checkout via the new function
    worktree_path = so._checkout_existing_branch(git_repo, "pipeline/test-123", "main")
    assert worktree_path.exists()
    assert (worktree_path / "feature.txt").read_text() == "feature\n"
    assert (worktree_path / "README.md").read_text() == "hello\n"


def test_checkout_existing_branch_uses_deterministic_path(git_repo, metrics_dir):
    """The worktree path should be predictable (not random)."""
    subprocess.run(["git", "checkout", "-q", "-b", "pipeline/ticket-99"], cwd=git_repo, check=True)
    (git_repo / "work.txt").write_text("work\n")
    subprocess.run(["git", "add", "."], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "work"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "pipeline/ticket-99"], cwd=git_repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=git_repo, check=True)

    path1 = so._checkout_existing_branch(git_repo, "pipeline/ticket-99", "main")
    # Clean up the worktree
    subprocess.run(["git", "worktree", "remove", str(path1)], cwd=git_repo, check=True)
    path2 = so._checkout_existing_branch(git_repo, "pipeline/ticket-99", "main")
    # Both calls should use the same deterministic path
    assert path1 == path2


def test_checkout_existing_branch_seeds_node_modules(git_repo, metrics_dir, monkeypatch):
    """The worktree should have node_modules seeded if it exists."""
    subprocess.run(["git", "checkout", "-q", "-b", "pipeline/test-seed"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "pipeline/test-seed"], cwd=git_repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=git_repo, check=True)

    seeded = []
    def mock_seed(path):
        seeded.append(path)

    # Import node_modules_seed to properly patch it
    import node_modules_seed
    monkeypatch.setattr(node_modules_seed, "seed_tree", mock_seed)

    # Clean up any existing branch
    subprocess.run(["git", "branch", "-D", "pipeline/test-seed"], cwd=git_repo, capture_output=True)

    # Create the branch first by pushing to origin
    subprocess.run(["git", "checkout", "-b", "pipeline/test-seed"], cwd=git_repo, check=True)
    (git_repo / "test-file.txt").write_text("test\n")
    subprocess.run(["git", "add", "."], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-m", "test commit"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-u", "origin", "pipeline/test-seed"], cwd=git_repo, check=True)

    # Switch back to main before calling _checkout_existing_branch
    subprocess.run(["git", "checkout", "main"], cwd=git_repo, check=True)

    worktree_path = so._checkout_existing_branch(git_repo, "pipeline/test-seed", "main")
    # Seeding should have been attempted on the new worktree
    assert len(seeded) > 0, "node_modules_seed.seed_tree should be called with the worktree path"
    assert any(str(worktree_path) in str(p) for p in seeded), f"Expected {worktree_path} in seeded paths, got {seeded}"


# ── execute_ticket with resume_branch: re-dispatch a draft PR ───────────────

def test_execute_ticket_accepts_resume_branch_param(git_repo, metrics_dir):
    """execute_ticket should accept resume_branch parameter to reuse existing branch."""
    # Create initial branch
    subprocess.run(["git", "checkout", "-q", "-b", "pipeline/ticket-10"], cwd=git_repo, check=True)
    (git_repo / "initial.txt").write_text("initial\n")
    subprocess.run(["git", "add", "."], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial work"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "pipeline/ticket-10"], cwd=git_repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=git_repo, check=True)

    calls = []
    def measure(worktree_path):
        calls.append(("measure", worktree_path))
        return {"accuracy": _metric(0.9)}

    # Resume with feedback about previous findings
    result = so.execute_ticket(
        "G-Eskayo/marvin#10", "test-subsystem", measure=measure, executor=_noop_executor,
        repo_path=git_repo, resume_branch="pipeline/ticket-10",
        seed_feedback={"fix_these": ["Finding 1", "Finding 2"]}
    )
    # Should have used the existing branch, not created a new one
    assert result["worktree_path"].exists()
    assert (result["worktree_path"] / "initial.txt").exists()


def test_execute_ticket_uses_seed_feedback_on_resume(git_repo, metrics_dir, monkeypatch):
    """When resume_branch is used, seed_feedback should be passed to executor feedback."""
    subprocess.run(["git", "checkout", "-q", "-b", "pipeline/ticket-11"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "pipeline/ticket-11"], cwd=git_repo, check=True)
    subprocess.run(["git", "checkout", "-q", "main"], cwd=git_repo, check=True)

    executor_calls = []
    def capture_executor(wt, ref, feedback):
        executor_calls.append(feedback)

    monkeypatch.setattr(so, "_launch", lambda *args, **kw: ("plan", 0.01))
    result = so.execute_ticket(
        "G-Eskayo/marvin#11", "test-subsystem", measure=lambda wt: {"accuracy": _metric(0.9)},
        executor=capture_executor, repo_path=git_repo,
        resume_branch="pipeline/ticket-11",
        seed_feedback={"fix_these": ["Finding 1"], "verdict": "code review found issues"}
    )
    # Executor should have been called with the seed feedback (after reuse check)
    # The first call might be None (for plan), second should have the feedback
    assert any(fb and fb.get("fix_these") for fb in executor_calls)
