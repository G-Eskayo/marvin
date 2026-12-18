#!/usr/bin/env python3
"""Sandbox orchestration for the MR pipeline (G-Eskayo/marvin#3).

Given a ticket, enters an isolated git worktree and drives it through a
tune-and-compare loop against metrics_registry (G-Eskayo/marvin#2) until the
comparison is favorable or max_iterations is exhausted. Stops short of
raising an MR -- that's G-Eskayo/marvin#4's job, which is why this module
deliberately never removes the worktree itself on success: the MR raiser
needs the worktree's branch/commits to still be there.

Worktree management uses real `git worktree` subprocess calls rather than
Claude Code's own EnterWorktree/ExitWorktree tools -- those only exist
inside an interactive Claude Code session's own tool-use loop, but this
module is meant to run headlessly (cron-triggered, no live session), and
worktrees are created in a location outside both the repo tree and Claude
Code's own `.claude/worktrees/` convention so the two mechanisms never
collide or get cleaned up by each other.

`measure`, `executor`, and `state_setup` are all caller-supplied hooks --
this module has no way to know what a given ticket needs measured, how it
should get implemented, or what shared local state (if any) its checks
touch. The default executor shells out to headless `claude -p`: a flagship
model for planning, then Haiku for execution, matching route.py's own
model-tier launch commands and the NetworkChuck/Terry headless-claude
precedent already documented in marvin-roadmap.md.
"""
from __future__ import annotations
import json
import os
import re
import shutil
import subprocess
import time
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import dispatch_concurrency
import marvin_launcher
import metrics_registry as mr
import test_change_rule  # noqa: E402
import code_review_gate  # noqa: E402
import project_profile as pp
import ticket_stages as ts

WORKTREES_ROOT = Path.home() / ".agents-pipeline-worktrees"


class TaskListTooVague(RuntimeError):
    """Raised when the planning model cannot produce a concrete task list for a ticket.

    needs_person is True only when the planner itself said the ticket is too vague (the TOO_VAGUE sentinel): that is
    a question for a person. A plan that merely lacks its Task List section is a bad run, retried like any failure."""
    def __init__(self, message: str, needs_person: bool = False):
        super().__init__(message)
        self.needs_person = needs_person


class ModelRunFailed(RuntimeError):
    """A model run exited non-zero, so its text is an error, not a plan or an implementation.

    Found 2026-10-21: in the weekly usage-limit windows of 10-10 and 10-16 every launch on both Macs exited 1, most in
    under 2 s at zero cost. _launch dropped the exit code, the error text was searched for a Task List, and ten tickets
    were labelled "too vague" and kept their claims for up to 11 days. This is about the model service, not the
    ticket: run_ticket releases the claim with a backoff and no strike."""
    def __init__(self, kind: str, exit_code: int, detail: str):
        self.kind, self.exit_code, self.detail = kind, exit_code, (detail or "").strip()
        from marvin_launcher import is_usage_limit
        self.usage_limit = is_usage_limit(self.detail)
        super().__init__(f"the {kind} model run failed (exit {exit_code}"
                         f"{', usage limit' if self.usage_limit else ''}): {self.detail[:200] or 'no output'}")


FLAGSHIP_MODEL = "claude-sonnet-5"
HAIKU_MODEL = "claude-haiku-4-5-20251001"
# Measured 2026-10-05 over 41 real planning calls: finished ones took 85-298s, many at 255-298s, and 8 hit the
# old 300s wall (about 1 in 5 died for being slow, not wrong). Time costs nothing here; tokens do, so be generous.
# Re-measured 2026-11-09 (launches.jsonl, both Macs, since 10-25): planner p50 410 s, p90 625 s, slowest success 814 s;
# executor p50 229 s, p90 500 s, slowest 864 s; ~3% of each hit the old 900 s wall. A killed run wastes every token it
# spent, so the limit sits well clear of the slowest success; a round that still runs out is one failed round.
PLAN_TIMEOUT_S = 1500
EXEC_TIMEOUT_S = 1500
# A slower machine scales both (MARVIN_STEP_TIMEOUT_SCALE, 1 to 4): a box build VM on the 2012 Mac mini sets 2.5, since
# its planner ran past 900 s where the M4 Mini's median is 405 s and p90 606 s (found live, marvin #951).
STEP_SCALE_ENV = "MARVIN_STEP_TIMEOUT_SCALE"


def step_timeout(base: float) -> float:
    try:
        scale = float(os.environ.get(STEP_SCALE_ENV, "1"))
    except ValueError:
        scale = 1.0
    return base * (scale if 1.0 <= scale <= 4.0 else 1.0)


# ADR 0030: headless `-p` calls have no TTY, so anything not pre-authorized
# hard-denies instead of prompting -- `dontAsk` + an explicit allowlist keeps
# each phase on a tight, auditable leash (not `bypassPermissions`, which
# would also drop protection for file/network access that has nothing to do
# with this repo and would never show up in the eventual PR diff for
# review). git commit/push/`gh pr create` are deliberately absent from
# either list -- those run as plain `subprocess.run()` calls from
# `mr_raiser.py`, not from inside a nested Claude session, so they were
# never subject to this wall to begin with.
_PLAN_ALLOWED_TOOLS = ",".join(["Read", "Grep", "Glob", *pp.READ_ONLY_INSPECTION_TOOLS])
# Worktrees live in ~/.agents-pipeline-worktrees, a sibling of ~/.agents (not
# under it), so denying ~/.agents/** blocks writes to the real checkout without
# touching the executor's own worktree. Edit/Write were previously allowlisted
# with no path scope and a live probe showed an absolute-path write succeed
# (#41's executor copied lib/s2_client.py into the real checkout).
WORKTREES_DIR_NAME = ".agents-pipeline-worktrees"
_EXEC_DISALLOWED_TOOLS = "Write(~/.agents/**),Edit(~/.agents/**)"
_EXEC_ALLOWED_TOOLS = (
    "Read,Edit,Write,"
    + ",".join(pp.READ_ONLY_INSPECTION_TOOLS) + ","
    "Bash(~/.agents/venv/bin/python -m pytest*),"
    # A real live-fire dispatch (G-Eskayo/marvin#21) found the executor
    # naturally reaches for bare `pytest`/`python -m pytest` for its own
    # self-verification, not only the venv's fully-qualified form -- only
    # allowlisting one exact invocation left it stuck asking a question
    # nobody headless is present to answer.
    "Bash(pytest*),Bash(python -m pytest*),Bash(python3 -m pytest*),"
    "Bash(npm test*),Bash(npm install*),Bash(npx vitest run*)"
)


def _launch(kind: str, prompt: str, *, ticket_ref: str, **kwargs) -> tuple[str, float]:
    """Every model run this module makes goes through the MARVIN launcher (ADR 0059, marvin#302), which
    adds the kind's layers of MARVIN context, resolves the claude binary, and records the run with its
    real cost and tokens. Returns (result_text, cost_usd) for ticket_stages' per-stage cost field.

    Plan first, the monthly API credit only once the plan runs out (Gil, 2026-10-30): a run that hits the plan's
    usage limit is retried at once on the credit, and dispatch_concurrency remembers the limit for an hour so later
    runs on this Mac start on the credit. A run already on the credit (builder_auth.sh put the build there) is never
    retried: its limit is the credit's."""
    base = kwargs.pop("env", None)
    base = dict(base if base is not None else os.environ)
    on_credit, switched = bool(base.get("ANTHROPIC_API_KEY")), False
    if not on_credit and dispatch_concurrency.plan_limited():
        credit = dispatch_concurrency.credit_env(base=base)
        if credit is not None:
            base, on_credit, switched = credit, True, True
    result = marvin_launcher.launch(kind, prompt, ticket=ticket_ref, env=base, **kwargs)
    if result.exit_code == 0:
        if switched:
            dispatch_concurrency.log_billing(ticket_ref, "api", "plan-limit")
        return result.text, result.cost_usd
    failure = ModelRunFailed(kind, result.exit_code, result.text or result.stderr)
    if on_credit or not failure.usage_limit:
        raise failure
    dispatch_concurrency.mark_plan_limited()
    credit = dispatch_concurrency.credit_env(base=base)
    if credit is None:
        raise failure
    retry = marvin_launcher.launch(kind, prompt, ticket=ticket_ref, env=credit, **kwargs)
    if retry.exit_code == 0:
        dispatch_concurrency.log_billing(ticket_ref, "api", "plan-limit")
        return retry.text, retry.cost_usd
    detail = retry.text or retry.stderr or ""
    if "credit balance is too low" in detail:
        dispatch_concurrency.record_credit_check(False, "credit-exhausted")
        dispatch_concurrency.log_billing(ticket_ref, "plan", "credit-exhausted")
    raise failure


def _default_executor(worktree_path: Path, ticket_ref: str, feedback: dict | None, profile: dict | None = None,
                      clone: Path | None = None, env: dict | None = None) -> str:
    """Real default: a flagship-tier planning call, then a Haiku-tier
    execution call inside the worktree. Mocked in tests -- never invoked
    without an explicit live-fire decision, since it spends real API cost
    and autonomously edits files."""
    # A real live-fire dispatch (G-Eskayo/marvin#21) found this the hard
    # way, twice: (1) without an explicit "you're headless" statement,
    # the planning model reasonably-but-wrongly paused to ask for human
    # confirmation before declaring existing work sufficient -- nobody
    # headless was there to answer, and the "plan" that got passed to the
    # executor was that unanswered question. (2) the executor got
    # stuck trying to commit/push/open a PR itself and asking for Bash
    # permission to do so, not knowing that's raise_mr's job, done
    # automatically after this function returns -- its own job stops at
    # implementing and locally verifying.
    _preflight_worktree(worktree_path, ticket_ref)

    # Set up build_tmpdir for the executor's TMPDIR
    import build_cache_root
    import shutil
    build_tmpdir = None
    try:
        build_tmpdir = build_cache_root.temp_root("build_tmpdir", drive=None, catalog=None)
    except (ValueError, OSError, ImportError) as exc:
        # Only log once per process per name (cached in TEMP_ROOTS check at start of temp_root)
        if exc.__class__.__name__ not in getattr(_default_executor, '_logged_exc_types', set()):
            if not hasattr(_default_executor, '_logged_exc_types'):
                _default_executor._logged_exc_types = set()
            _default_executor._logged_exc_types.add(exc.__class__.__name__)
            print(f"[sandbox_orchestration] could not set up build_tmpdir: {exc}", file=sys.stderr)
        # Fall back to whatever TMPDIR is already set

    if env is None:
        env = dict(os.environ)
    else:
        env = dict(env)
    if build_tmpdir:
        env.setdefault("TMPDIR", str(build_tmpdir))

    autonomy_note = (
        f"Your shell starts in {worktree_path}, this ticket's own git worktree (checked before you were launched). "
        "You are operating fully autonomously and headlessly -- there is no "
        "human present to answer questions, grant additional permissions, or "
        "confirm judgment calls. If existing code already satisfies this "
        "ticket, say so plainly in your plan and act on that rather than "
        "pausing to ask for confirmation; if something is genuinely "
        "ambiguous, make the most reasonable call yourself and note it. "
        # #277: refused shell habits were 25% of all headless refusals.
        "Since you are already there, never prefix commands with `cd <dir> &&` "
        "(it makes allowed commands get refused). Use the Read, Glob and Grep tools to look at files "
        "and folders, not ls/find/cat/grep in Bash; Glob lists a directory, Read can't open one. "
        "Read-only `graphify query`, `gh` (view/list/diff) and `git` (log/diff/show/blame) are allowed."
    )
    # A project profile (project_profile.py) replaces marvin's assumptions: its own notes, its own leash.
    project_notes = ""
    if profile is not None:
        import project_profile as pp
        notes = pp.executor_notes(profile)
        project_notes = f"\n\nProject notes:\n{notes}" if notes else ""
    # `gh issue view owner/repo#17` is rejected by gh; the working form names the repo with --repo.
    m = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", ticket_ref)
    view = f"gh issue view {m.group(2)} --repo {m.group(1)}" if m else f"gh issue view {ticket_ref}"
    import north_stars  # marvin#556: required reading + the reused pattern, from one source
    plan_prompt = (
        f"{autonomy_note}{project_notes}\n\n"
        f"{north_stars.delegation_preamble(m.group(1) if m else None)}\n\n"
        f"Read GitHub issue {ticket_ref} ({view}) and produce a "
        f"concise, concrete implementation plan covering its 'What to build' section "
        f"and every acceptance criterion. Also read its comments ({view} --comments): "
        f"any denial feedback or earlier failure notes there are requirements for this attempt. "
        f"Plan only -- do not edit any files yet. "
        f"Before writing the design doc, read the current contents of every file your 'What to build' section and acceptance criteria say you will touch. "
        # marvin#276: the executor sees the north stars only through this section of the plan.
        f"Open the plan with a short '## North-star fit' section, against the north stars above: which existing pattern it "
        f"reuses (file and function) before adding anything, why it is the simplest sufficient approach, where it saves or spends tokens, and "
        f"whether it leaves the user more capable. If the ticket states a fit, check it against the code and correct it."
        # ADR 0063: tests try to break it, and come first.
        f" Then list the tests you will write FIRST: one for each case in the ticket's 'How we'll try to break it' "
        f"section (and its Attacks list, if any), plus any misuse the section missed (bad, empty, huge or malformed "
        f"input; each dependency failing; repeats and concurrency; wrong permissions; stale state; a person's "
        f"mistakes). Test against the real collaborator wherever a mock could hide its rules. Verify fails when code "
        f"changes without a test changing."
        # Owner rule 2026-10-09: choices for the owner are never asked in prose (docs/agents/decisions-format.md).
        f" If anything needs the owner to choose (a design option, an open question), do not guess silently and do "
        f"not ask in prose: list it in the plan as a Decisions section in the format of docs/agents/decisions-format.md "
        f"(\"<!-- marvin:decisions -->\", \"### id: question\", \"- [ ]\" options), so the PR can carry it and he answers "
        f"with buttons; a PR that asks in prose can't be approved."
        f"\n\nEnd your response with a '## Task List' section: a concrete, numbered/checkbox breakdown of the implementation "
        f"steps (one per discrete unit of work, consistent with the tests-first list above). "
        f"If the ticket is too vague to commit to a concrete task list, do not invent one — instead write '## Task List' "
        f"followed by a single line starting with 'TOO_VAGUE:' and your reason."
    )

    # #605: rounds 2-3 of one execute_ticket reuse round 1's plan and send the executor only what went wrong. Every
    # round used to re-plan from scratch (~30k output tokens, ~$1.20 a plan on the flagship model), and on 2026-10-22
    # most failed runs ended on "code review found must-fix issues" three times: the findings are a fix-up list for the
    # executor, not a reason for a new design. Round 1 always plans (feedback is None), so a design doc that came in
    # with origin/main is never mistaken for this run's; a round whose plan or task list is gone or empty plans again.
    design_doc_path = _design_doc_path(worktree_path, ticket_ref)
    task_list_path = _task_list_path(worktree_path, ticket_ref)
    reuse = feedback is not None and _saved_plan(design_doc_path, task_list_path) is not None
    if reuse:
        plan = design_doc_path.read_text()
        _stage(ticket_ref, "executing", "started", "planning reused from round 1")
    else:
        plan = _plan(worktree_path, ticket_ref, plan_prompt, feedback, design_doc_path, task_list_path, env)

    if profile is None:
        import_advice = (
            f"If a new module must import a sibling lib "
            f"module, resolve it relative to __file__ (e.g. Path(__file__).resolve()"
            f".parents[N] / \"lib\"), never via Path.home() / \".agents\" -- that "
            f"points at the real checkout, which does not contain your changes."
        )
        allowed_tools, disallowed_tools = _EXEC_ALLOWED_TOOLS, _EXEC_DISALLOWED_TOOLS
    else:
        import_advice = "Keep every change inside this working tree; the project's real checkout must not be touched."
        allowed_tools, disallowed_tools = pp.executor_tools(profile, clone)

    # Read task list from disk to drive execution (not the in-memory plan string)
    task_list_content = task_list_path.read_text()
    exec_prompt = (
        f"{autonomy_note}{project_notes} Your job here stops at implementing the plan and "
        f"verifying it locally (edit files, run the relevant tests) -- do NOT "
        f"commit, push, or open a pull request; a separate process handles "
        f"that automatically after you finish, and asking for permission to "
        f"do it yourself will just leave you stuck with no one to grant it. "
        f"Write files only inside your current working directory, never to an "
        f"absolute path elsewhere. {import_advice}\n\n"
        f"Implement this plan in the current working tree:\n\n{task_list_content}"
    )
    if reuse:
        exec_prompt += _round_feedback(feedback)
    try:
        _, exec_cost = _launch(
            "ticket-executor", exec_prompt, ticket_ref=ticket_ref, model=HAIKU_MODEL, allowed_tools=allowed_tools,
            disallowed_tools=disallowed_tools or None, cwd=worktree_path, timeout=step_timeout(EXEC_TIMEOUT_S), env=env,
        )
        _stage(ticket_ref, "executing", "passed", "execution call", cost_usd=exec_cost)
        return plan
    finally:
        # Clean up the build_tmpdir
        if build_tmpdir and build_tmpdir.exists():
            try:
                shutil.rmtree(build_tmpdir)
            except Exception:
                pass  # Best effort cleanup



def _saved_plan(design_doc_path: Path, task_list_path: Path) -> str | None:
    """The task list an earlier round of this run wrote, or None when there is nothing usable to reuse."""
    try:
        if not design_doc_path.is_file():
            return None
        body = task_list_path.read_text().strip()
    except (OSError, UnicodeDecodeError):
        return None
    return body if body and not body.startswith("TOO_VAGUE:") else None


def _plan(worktree_path: Path, ticket_ref: str, plan_prompt: str, feedback, design_doc_path: Path,
          task_list_path: Path, env: dict | None) -> str:
    """One planning call: writes the design doc and its task list into the worktree, or raises."""
    if isinstance(feedback, dict) and feedback.get("timed_out"):
        plan_prompt += (
            f" A previous attempt ran out of time ({feedback.get('seconds', '?')} s) before it finished. Plan the "
            f"smallest change that does the job, with tests that run in seconds; the merge gate runs the whole suite."
        )
    elif feedback is not None:
        plan_prompt += (
            f" A previous attempt's metrics comparison came back as: {feedback}. "
            f"Adjust the plan to address this before trying again."
        )
        if isinstance(feedback, dict) and feedback.get("fix_these"):
            plan_prompt += (
                " Code review found these must-fix defects in the previous attempt; fix every one and add a test "
                "that would have caught it:\n" + "\n".join(f"- {f}" for f in feedback["fix_these"])
            )
    plan, plan_cost = _launch(
        "ticket-planner", plan_prompt, ticket_ref=ticket_ref, model=FLAGSHIP_MODEL,
        allowed_tools=_PLAN_ALLOWED_TOOLS, cwd=worktree_path, timeout=step_timeout(PLAN_TIMEOUT_S), env=env,
    )
    _stage(ticket_ref, "executing", "started", "planning call", cost_usd=plan_cost)

    # Write design doc to disk for persistence across iterations and inclusion in PR diff
    design_doc_path.parent.mkdir(parents=True, exist_ok=True)
    design_doc_path.write_text(plan)

    # Split plan into design doc + task list, extracting the task list body
    task_list_match = re.search(r"##\s*Task List\s*\n(.*)", plan, re.DOTALL)
    task_list_body = task_list_match.group(1).strip() if task_list_match else ""

    # Check for the "too vague" sentinel
    if task_list_body.startswith("TOO_VAGUE:"):
        reason = task_list_body[len("TOO_VAGUE:"):].strip() or "(no reason given)"
        raise TaskListTooVague(f"Planning model could not produce a concrete task list: {reason}", needs_person=True)
    if not task_list_body:
        raise TaskListTooVague("The planning run's output had no task list section (a bad run, retried)")

    task_list_path.write_text(task_list_body)
    return plan


def _round_feedback(feedback) -> str:
    """What the last round got wrong, for an executor working on a reused plan (#605). O(findings + metrics)."""
    fb = feedback if isinstance(feedback, dict) else {"verdict": str(feedback)}
    lines = [f"\n\nThis plan was already implemented once in this tree and the result was not accepted "
             f"(verdict: {fb.get('verdict', 'unknown')}). Work from the tree as it is now; do not start over."]
    if fb.get("timed_out"):
        lines.append(f"The last round ran out of time ({fb.get('seconds', '?')} s) before it finished. Finish the "
                     "plan with the smallest change that does it, and run only the affected test files, never the whole "
                     "suite (the merge gate runs that).")
    if fb.get("tests"):
        lines.append(f"Tests: {fb['tests']}")
    moved = [f"- {k}: {m.get('baseline')} -> {m.get('current')} ({m.get('direction')})"
             for k, m in sorted((fb.get("metrics") or {}).items()) if isinstance(m, dict) and m.get("direction") != "improved"]
    if moved:
        lines += ["Metrics that did not improve:", *moved]
    if fb.get("fix_these"):
        lines += ["Code review found these must-fix defects; fix every one and add a test that would have caught it:",
                  *[f"- {f}" for f in fb["fix_these"]]]
    return "\n".join(lines)


def _preserve_prior_attempt(repo_path: Path, worktree_path: "Path | list[Path]", branch: str, base_branch: str = "main") -> str | None:
    """Before a re-dispatch discards a ticket's old worktree and branch, keep
    anything unique they hold: commit uncommitted changes onto the branch, then,
    if the branch has commits beyond origin/main, pin them under
    refs/rescue/<branch>/<utc-timestamp> (local ref, best-effort push to origin
    so it also survives the machine). Returns the rescue ref, or None when there
    was nothing worth keeping -- an untouched worktree leaves no noise."""
    def git(*args, cwd=repo_path):
        return subprocess.run(
            ["git", "-c", "user.name=marvin-pipeline", "-c", "user.email=pipeline@marvin.local", *args],
            cwd=cwd, capture_output=True, text=True,
        )

    paths = worktree_path if isinstance(worktree_path, (list, tuple)) else [worktree_path]
    for path in paths:
        if path.exists() and git("status", "--porcelain", cwd=path).stdout.strip():
            git("add", "-A", cwd=path)
            git("commit", "-qm", "WIP preserved before redispatch", cwd=path)

    ahead = git("rev-list", "--count", f"origin/{base_branch}..{branch}")
    if ahead.returncode != 0 or not ahead.stdout.strip().isdigit() or int(ahead.stdout.strip()) == 0:
        return None  # no such branch, or nothing beyond origin/main
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    ref = f"refs/rescue/{branch}/{stamp}"
    git("update-ref", ref, branch)
    git("push", "origin", f"{ref}:{ref}")  # best-effort: the local ref is the guarantee
    print(f"[sandbox] preserved prior attempt of {branch} as {ref}", file=sys.stderr)
    return ref


def _branch_for(ticket_ref: str) -> str:
    return f"pipeline/{ticket_ref.lower().replace(' ', '-')}"


def _doc_slug(ticket_ref: str) -> str:
    """Generate a filesystem-safe slug for the design doc, reusing _branch_for's sanitization."""
    return _branch_for(ticket_ref).replace("/", "-").replace("#", "-")


def _design_doc_path(worktree_path: Path, ticket_ref: str) -> Path:
    """Return the path to the design doc for this ticket in the worktree."""
    slug = _doc_slug(ticket_ref)
    return worktree_path / "docs" / "design" / f"{slug}.md"


def _task_list_path(worktree_path: Path, ticket_ref: str) -> Path:
    """Return the path to the task list file for this ticket in the worktree, mirroring _design_doc_path."""
    slug = _doc_slug(ticket_ref)
    return worktree_path / "docs" / "design" / f"{slug}-tasks.md"


def _preflight_worktree(worktree_path: Path, ticket_ref: str) -> None:
    """Prove, without any model, that the agent is about to start in this ticket's own worktree. The prompt
    tells the agent where its shell is (Gil, 2026-10-08: "does that mean that they are?"), so the claim must
    be checked, not assumed. Raises before any tokens are spent; the reason travels with the failure."""
    path = Path(worktree_path)
    root = WORKTREES_ROOT.resolve()
    if not path.is_dir():
        raise RuntimeError(f"preflight: {path} does not exist, refusing to launch the agent")
    resolved = path.resolve()
    if root not in resolved.parents:
        raise RuntimeError(f"preflight: {resolved} is outside {root}, refusing to launch the agent in a real clone")
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=path, capture_output=True, text=True)
    if top.returncode != 0 or Path(top.stdout.strip()).resolve() != resolved:
        raise RuntimeError(f"preflight: {resolved} is not a git worktree root ({(top.stderr or top.stdout).strip()[:200]})")
    head = subprocess.run(["git", "symbolic-ref", "--short", "HEAD"], cwd=path, capture_output=True, text=True)
    want = _branch_for(ticket_ref)
    if head.stdout.strip() != want:
        raise RuntimeError(f"preflight: {resolved} is on branch {head.stdout.strip() or '(detached)'}, expected {want}")


def _create_worktree(repo_path: Path, ticket_ref: str, base_branch: str = "main", branch: str | None = None) -> Path:
    """`branch` overrides the ticket's pipeline/<ref> branch for a non-ticket job that wants the same isolation (the
    daily auto-fix batch, auto-fix/<date>); everything below applies to it unchanged.

    Branches explicitly from `origin/main` (fetched fresh first), not
    repo_path's current HEAD -- repo_path is the same shared checkout an
    interactive session might be using at the same moment, possibly on a
    different branch mid-edit. Branching from whatever happens to be
    checked out there would silently start a ticket's work from the wrong
    base and reintroduce exactly the collision risk worktree isolation
    exists to remove (G-Eskayo/marvin#95).

    Force-removes any pre-existing worktree AND branch of the same name
    first. Two different stale states hit this live, both from separate
    real re-dispatches:
    - Ticket #21: `git worktree remove` (used to clean up a finished
      attempt) frees the directory but doesn't delete the branch, and
      `git worktree add -b` refuses to recreate a branch that already
      exists.
    - Ticket #20: the worktree itself was never removed at all -- `git
      branch -D` alone can't free it (git refuses to delete a branch
      checked out in an existing worktree), so `git worktree add -b`
      then fails on the still-existing branch too.
    NOT safe to discard blindly, despite what this docstring used to claim
    ("a re-dispatch only happens once it never got far enough to push
    anything"): a failed attempt routinely leaves real work behind --
    uncommitted files, committed-but-unpushed commits. Found 2026-10-01 with
    five worktrees across both machines holding unmerged work (a whole new
    skill directory, a partial Files tab, committed bench tests), and #41's own
    first attempt was lost this way. So anything unique the prior attempt
    produced is first preserved under refs/rescue/<branch>/<timestamp> (kept
    locally and pushed to origin), and only then is the old state discarded."""
    WORKTREES_ROOT.mkdir(parents=True, exist_ok=True)
    branch = branch or _branch_for(ticket_ref)
    # No '#' in the DIRECTORY name (the branch keeps it, cleanup_sweep reads the
    # branch): vite/vitest read '#' in a path as a URL fragment and crash, which
    # silently zeroed every pipeline ticket's vitest count. Worktrees created
    # before the rename sit at the old '#' path, so that one is cleaned up too.
    worktree_path = WORKTREES_ROOT / branch.replace("/", "-").replace("#", "-")
    legacy_path = WORKTREES_ROOT / branch.replace("/", "-")
    _fetch_base(repo_path, base_branch)
    _preserve_prior_attempt(repo_path, [worktree_path, legacy_path], branch, base_branch)
    for stale in (worktree_path, legacy_path):
        subprocess.run(["git", "worktree", "remove", "--force", str(stale)], cwd=repo_path, capture_output=True)
    subprocess.run(["git", "branch", "-D", branch], cwd=repo_path, capture_output=True)
    proc = subprocess.run(
        ["git", "worktree", "add", "-b", branch, str(worktree_path), f"origin/{base_branch}"],
        cwd=repo_path, capture_output=True, text=True,
    )
    if proc.returncode != 0:
        # check=True used to hide git's own message behind "exit status 128" (a ticket on the macbook failed that way and
        # nothing said why); the reason has to travel with the failure.
        raise RuntimeError(f"git worktree add failed in {repo_path} (exit {proc.returncode}): {(proc.stderr or '').strip()[-400:]}")
    # #687: node_modules as a copy-on-write clone of a cached install, so the agent's own `npm install` has nothing to
    # write (it used to be ~0.8 GB per attempt on the Mac mini). A miss leaves the worktree exactly as before.
    import node_modules_seed
    node_modules_seed.seed_tree(worktree_path)
    return worktree_path


def _fetch_base(repo_path: Path, base_branch: str, attempts: int = 2) -> None:
    """Fetch the base branch, retrying once: a transient failure (a lock held by another git process, a
    network blip) used to kill a whole run with no explanation, because check=True hid git's own message."""
    for n in range(1, attempts + 1):
        proc = subprocess.run(["git", "fetch", "origin", base_branch], cwd=repo_path, capture_output=True, text=True)
        if proc.returncode == 0:
            return
        if n < attempts:
            time.sleep(3)
    raise RuntimeError(f"git fetch origin {base_branch} failed after {attempts} tries (exit {proc.returncode}): {(proc.stderr or '').strip()[-300:]}")


_MEASURE_HERE = object()


def _iterate(worktree_path: Path, ticket_ref: str, subsystem: str, measure: Callable[[Path], dict],
              executor: Callable[[Path, str, dict | None], str], max_iterations: int,
              base_branch: str = "main", reviewer: Callable[[Path, str], dict] | None = None,
              feedback: dict | None = None, baseline=_MEASURE_HERE) -> dict:
    """The iteration loop for a ticket: feedback-driven rounds until passing or max_iterations exhausted.
    Returns {"passing", "iterations", "final_comparison"}.

    baseline: by default the untouched worktree is measured here (execute_ticket's fresh tree IS the base). A caller
    whose tree already holds the change (a review-held draft) measures the base itself and passes the reading in; it
    is never None, so a comparison never runs against nothing."""
    # A paired measure (build_type_measure.PairedMeasure, marvin#1152) measures the base on the same tests as each
    # reading, since which tests a change can affect isn't known until the change exists; its first call only pins
    # the base. Any other measure keeps this one up-front baseline.
    if baseline is _MEASURE_HERE:
        baseline = measure(worktree_path)
    if getattr(measure, "paired_baseline", None) is None:
        mr.record(subsystem, baseline)

    paired = getattr(measure, "paired_baseline", None)
    recorded = None

    comparison = None
    for iteration in range(1, max_iterations + 1):
        # One event per phase, not per iteration sub-step -- `executor()`
        # covers plan+exec as a single opaque call (see _default_executor's
        # own two nested claude -p calls), so "executing" is the finest
        # grain available without changing that call shape too. Iteration
        # number lives in `detail` so a 3-retry ticket's timeline is still
        # legible, not three indistinguishable "executing" rows. The default executor plans only in round 1;
        # later rounds reuse that plan and get this round's feedback (#605).
        _stage(ticket_ref, "executing", "started", f"iteration {iteration}/{max_iterations}")
        try:
            executor(worktree_path, ticket_ref, feedback)
        except subprocess.TimeoutExpired as exc:
            # One slow model call costs this round, never the run (2026-11-09: ~3% of planner and executor calls hit
            # the limit on both Macs, and each one used to end the run as "Unhandled exception", so tickets like #1156
            # were parked after 3 runs that never got their 2nd round). The tree keeps what the round got done.
            secs = int(exc.timeout or 0)
            _stage(ticket_ref, "executing", "failed", f"ran out of time after {secs} s (iteration {iteration}/{max_iterations})")
            feedback = comparison = {"verdict": "ran out of time", "timed_out": True, "seconds": secs, "passing": False}
            continue
        except Exception as exc:
            _stage(ticket_ref, "executing", "failed", str(exc)[:300])
            raise
        _stage(ticket_ref, "executing", "passed", f"iteration {iteration}/{max_iterations}")
        _stage(ticket_ref, "verifying", "started", f"iteration {iteration}/{max_iterations}")

        current = measure(worktree_path)
        if paired is not None:
            baseline = paired() or {}
            if baseline and baseline != recorded:
                mr.record(subsystem, baseline)
                recorded = baseline
        comparison = _with_real_change(mr.compare(subsystem, baseline, current), worktree_path, base_branch, ticket_ref)

        if comparison["passing"]:
            # ADR 0063 gate 2 (#336): code that changed without a test changing doesn't pass, whatever the metrics say
            tests_ok, why = test_change_rule.check_worktree(worktree_path, base_branch, _test_rules(ticket_ref))
            if not tests_ok:
                comparison = {**comparison, "passing": False, "verdict": "no tests changed", "tests": why}
        if comparison["passing"]:
            # Code review happens here, before a PR exists, so must-fix findings go back to the builder in this
            # run; Approve only checks the PR merges cleanly. A review that can't run doesn't block the build:
            # the PR says it wasn't reviewed.
            review = _review(reviewer or _default_reviewer, worktree_path, base_branch)
            comparison = {**comparison, "code_review": review}
            if review.get("clean") is False:
                comparison = {**comparison, "passing": False, "verdict": "code review found must-fix issues",
                              "fix_these": review.get("findings", [])}
        if comparison["passing"]:
            _stage(ticket_ref, "verifying", "passed", comparison.get("verdict", ""))
            return {
                "passing": True,
                "iterations": iteration,
                "final_comparison": comparison,
            }
        _stage(ticket_ref, "verifying", "failed", comparison.get("verdict", "unchanged"))
        feedback = comparison

    return {
        "passing": False,
        "iterations": max_iterations,
        "final_comparison": comparison,
    }


def execute_ticket(
    ticket_ref: str,
    subsystem: str,
    measure: Callable[[Path], dict],
    executor: Callable[[Path, str, dict | None], str] | None = None,
    state_setup: Callable[[Path], None] | None = None,
    repo_path: Path | None = None,
    max_iterations: int = 3,
    base_branch: str = "main",
    reviewer: Callable[[Path, str], dict] | None = None,
) -> dict:
    """Drive `ticket_ref` through an isolated worktree and a tune-and-compare
    loop. Returns {"passing", "worktree_path", "iterations", "final_comparison",
    "explanation"}."""
    executor = executor or _default_executor
    repo_path = repo_path or (Path.home() / ".agents")
    ticket_number = _parse_ticket_number(ticket_ref)

    worktree_path = _create_worktree(repo_path, ticket_ref, base_branch)

    if state_setup is not None:
        state_setup(worktree_path)

    result = _iterate(worktree_path, ticket_ref, subsystem, measure, executor, max_iterations, base_branch, reviewer, feedback=None)

    return {
        "passing": result["passing"],
        "worktree_path": worktree_path,
        "iterations": result["iterations"],
        "final_comparison": result["final_comparison"],
        "explanation": None if result["passing"] else (
            f"Did not reach a passing comparison after {max_iterations} iterations "
            f"(max_iterations). Final verdict: {result['final_comparison']['verdict'] if result['final_comparison'] else 'none'}."
        ),
    }


def _with_real_change(comparison: dict, worktree: Path, base: str, ticket_ref: str) -> dict:
    """An "unchanged" reading moves on to the test rule and review when the build really changed something, and says
    "nothing changed" when it didn't (#1157, ADR 0084). compare() also reads "unchanged" with no metric on both sides,
    and for a build broken before and after: neither is a reading to pass on. A tree git can't read fails closed."""
    metrics = comparison["metrics"]
    broken = any(k.endswith("build_ok") and not m["current"] for k, m in metrics.items())
    if comparison["verdict"] != "unchanged" or not metrics or broken:
        return comparison
    plan_files = {str(p.relative_to(worktree)) for p in (_design_doc_path(worktree, ticket_ref),
                                                         _task_list_path(worktree, ticket_ref))}
    try:
        changes = test_change_rule.changes_in(worktree, base)
    except (subprocess.SubprocessError, OSError):
        return comparison
    if test_change_rule.real_changes([c for c in changes if c["path"] not in plan_files], _test_rules(ticket_ref)):
        return {**comparison, "passing": True, "verdict": "changed, tests steady"}
    return {**comparison, "verdict": "nothing changed",
            "tests": "No real change in this tree: no file differs from the base apart from the plan. Make the change "
                     "the ticket asks for here; if it belongs on another branch, say so in a comment on the ticket."}


def _default_reviewer(worktree: Path, base: str) -> dict:
    return code_review_gate.review_worktree(worktree, base)


def _review(reviewer, worktree: Path, base: str) -> dict:
    try:
        review = reviewer(worktree, base)
    except Exception as exc:
        return {"clean": None, "error": f"code review failed to run: {str(exc)[:200]}"}
    if not isinstance(review, dict):
        return {"clean": None, "error": f"code review returned no result ({type(review).__name__})"}
    return review


def _test_rules(ticket_ref: str) -> dict:
    """What counts as code and as tests for this ticket's project (test_change_rule.py)."""
    repo = _ticket_repo(ticket_ref)
    if repo is None:
        return test_change_rule.MARVIN_RULES
    try:
        import project_profile as pp
        return test_change_rule.rules_for_profile(pp.load_profile(repo))
    except Exception:  # noqa: BLE001 -- unreadable profile: the generic rules still apply
        return test_change_rule.rules_for_profile(None)


def _ticket_repo(ticket_ref: str) -> str | None:
    """'G-Eskayo/clarity-captions#7' -> the repo, but None for marvin's (their records keep the plain number)."""
    repo = ticket_ref.rsplit("#", 1)[0] if "/" in ticket_ref and "#" in ticket_ref else None
    return None if repo in (None, "G-Eskayo/marvin") else repo


def _stage(ticket_ref: str, stage: str, status: str, detail: str = "", **kw) -> None:
    number = _parse_ticket_number(ticket_ref)
    if number is None:
        return
    repo = _ticket_repo(ticket_ref)
    ts.record_stage(number, stage, status, detail, **kw, **({"repo": repo} if repo else {}))


def _parse_ticket_number(ticket_ref: str) -> int | None:
    match = re.search(r"#(\d+)$", ticket_ref)
    return int(match.group(1)) if match else None


def _create_worktree_from_branch(repo_path: Path, ticket_ref: str, base_branch: str) -> tuple[Path | None, str | None]:
    """Create a worktree from an existing branch (e.g., from a PR review-findings round).
    Returns (worktree_path, error_reason) where error_reason is None on success."""
    branch = _branch_for(ticket_ref)
    _fetch_base(repo_path, base_branch)

    # Check if a worktree already exists for this branch
    worktree_path = WORKTREES_ROOT / branch.replace("/", "-").replace("#", "-")

    # Guard against a dirty/ahead-of-remote existing worktree
    if worktree_path.exists():
        try:
            status = subprocess.run(["git", "status", "--porcelain"], cwd=worktree_path, capture_output=True, text=True, timeout=10, check=False)
            if status.returncode != 0:
                # Can't read status; refuse to delete, this worktree may have important work
                return None, f"could not check existing worktree status (exit {status.returncode})"
            if status.stdout.strip():
                return None, f"existing worktree at {worktree_path} has uncommitted changes"

            # Check if it's ahead of remote, but only after fetching the remote ref
            fetch = subprocess.run(["git", "fetch", "origin", branch], cwd=worktree_path, capture_output=True, text=True, timeout=10, check=False)
            if fetch.returncode != 0:
                return None, f"could not fetch origin/{branch} to check worktree status: {(fetch.stderr or '').strip()[:200]}"

            ahead = subprocess.run(["git", "rev-list", "--count", f"origin/{branch}..HEAD"], cwd=worktree_path,
                                 capture_output=True, text=True, timeout=10, check=False)
            if ahead.returncode != 0:
                return None, f"could not compare worktree HEAD to origin/{branch}: {(ahead.stderr or '').strip()[:200]}"
            if ahead.stdout.strip().isdigit() and int(ahead.stdout.strip()) > 0:
                return None, f"existing worktree at {worktree_path} is ahead of origin/{branch}"
        except subprocess.TimeoutExpired as e:
            return None, f"could not check existing worktree: timeout checking git status"

    # Try to fetch the branch from origin (re-fetch if we already checked an existing worktree)
    fetch = subprocess.run(["git", "fetch", "origin", branch], cwd=repo_path, capture_output=True, text=True, timeout=30, check=False)
    if fetch.returncode != 0:
        return None, f"could not fetch origin/{branch}: {(fetch.stderr or '').strip()[:200]}"

    # Create the worktree
    WORKTREES_ROOT.mkdir(parents=True, exist_ok=True)

    # Only remove if we confirmed it was safe above, or if it doesn't exist yet
    if not worktree_path.exists():
        # Fresh creation, all good
        pass
    else:
        # We already checked it above and found it safe (passed the guard), so remove the stale one
        subprocess.run(["git", "worktree", "remove", "--force", str(worktree_path)], cwd=repo_path, capture_output=True, check=False)
        subprocess.run(["git", "branch", "-D", branch], cwd=repo_path, capture_output=True, check=False)

    proc = subprocess.run(
        ["git", "worktree", "add", "-B", branch, str(worktree_path), f"origin/{branch}"],
        cwd=repo_path, capture_output=True, text=True, check=False,
    )
    if proc.returncode != 0:
        return None, f"git worktree add failed: {(proc.stderr or '').strip()[-200:]}"

    # Seed node_modules
    try:
        import node_modules_seed
        node_modules_seed.seed_tree(worktree_path)
    except Exception as e:
        print(f"[sandbox] node_modules seed skipped: {e}", file=sys.stderr)

    return worktree_path, None


def execute_review_findings_ticket(ticket_ref: str, subsystem: str, measure: Callable[[Path], dict],
                                   findings: list[str], executor: Callable[[Path, str, dict | None], str] | None = None,
                                   repo_path: Path | None = None, max_iterations: int = 3,
                                   base_branch: str = "main", reviewer: Callable[[Path, str], dict] | None = None,
                                   review_round: int = 1) -> dict:
    """Execute a review-findings ticket: create a worktree from the existing branch and iterate on the findings.
    Returns {"passing", "worktree_path", "iterations", "final_comparison", "explanation", "branch_unavailable"}."""
    executor = executor or _default_executor
    repo_path = repo_path or (Path.home() / ".agents")

    # Create worktree from the existing branch
    worktree_path, error = _create_worktree_from_branch(repo_path, ticket_ref, base_branch)
    if error:
        return {
            "passing": False,
            "worktree_path": None,
            "iterations": 0,
            "final_comparison": None,
            "explanation": error,
            "branch_unavailable": True,
        }

    # The tree already holds the draft's change, so the base is measured on a throwaway tree at the commit the draft
    # was built on (its merge-base with the base branch: main may have moved since). A base that can't be measured
    # stops the run, no strike: measuring the branch as its own baseline would make every delta zero.
    baseline, why = _measure_base(repo_path, ticket_ref, base_branch, measure)
    if why:
        return {"passing": False, "worktree_path": worktree_path, "iterations": 0, "final_comparison": None,
                "explanation": f"could not measure the baseline: {why}", "branch_unavailable": True}

    # Start with feedback about the review findings
    initial_feedback = {
        "verdict": "code review found must-fix issues",
        "fix_these": findings,
        "passing": False,
    }

    # Run the iteration loop with optional pre-recorded baseline
    result = _iterate(worktree_path, ticket_ref, subsystem, measure, executor, max_iterations, base_branch, reviewer,
                      feedback=initial_feedback, baseline=baseline)
    if isinstance(result.get("final_comparison"), dict):
        # Carried to the draft PR's findings block (mr_raiser), which run_ticket reads to cap finishing rounds.
        result["final_comparison"] = {**result["final_comparison"], "review_rounds": review_round}

    return {
        "passing": result["passing"],
        "worktree_path": worktree_path,
        "iterations": result["iterations"],
        "final_comparison": result["final_comparison"],
        "explanation": None if result["passing"] else (
            f"Could not resolve review findings after {max_iterations} iterations. "
            f"Final verdict: {result['final_comparison']['verdict'] if result['final_comparison'] else 'none'}."
        ),
        "branch_unavailable": False,
    }


def execute_approved_look_ticket(ticket_ref: str, subsystem: str, measure: Callable[[Path], dict],
                                 round_num: int, executor: Callable[[Path, str, dict | None], str] | None = None,
                                 repo_path: Path | None = None, max_iterations: int = 3,
                                 base_branch: str = "main", reviewer: Callable[[Path, str], dict] | None = None) -> dict:
    """Execute an approved-look ticket: create a worktree from the existing branch and build the real implementation
    behind the approved mock-up. Returns {"passing", "worktree_path", "iterations", "final_comparison", "explanation", "branch_unavailable"}."""
    executor = executor or _default_executor
    repo_path = repo_path or (Path.home() / ".agents")

    # Create worktree from the existing branch (the draft with mockups)
    worktree_path, error = _create_worktree_from_branch(repo_path, ticket_ref, base_branch)
    if error:
        return {
            "passing": False,
            "worktree_path": None,
            "iterations": 0,
            "final_comparison": None,
            "explanation": error,
            "branch_unavailable": True,
        }

    # Measure the base (branch's merge-base with main)
    baseline, why = _measure_base(repo_path, ticket_ref, base_branch, measure)
    if why:
        return {"passing": False, "worktree_path": worktree_path, "iterations": 0, "final_comparison": None,
                "explanation": f"could not measure the baseline: {why}", "branch_unavailable": True}

    # Start with feedback about building the approved design
    initial_feedback = {
        "verdict": "build the real implementation from the approved design",
        "fix_these": [],
        "passing": False,
    }

    # Run the iteration loop with optional pre-recorded baseline
    result = _iterate(worktree_path, ticket_ref, subsystem, measure, executor, max_iterations, base_branch, reviewer,
                      feedback=initial_feedback, baseline=baseline)
    if isinstance(result.get("final_comparison"), dict):
        # Carried to the draft PR's findings block (mr_raiser)
        result["final_comparison"] = {**result["final_comparison"], "approved_look_round": round_num}

    return {
        "passing": result["passing"],
        "worktree_path": worktree_path,
        "iterations": result["iterations"],
        "final_comparison": result["final_comparison"],
        "explanation": None if result["passing"] else (
            f"Could not complete approved-look build after {max_iterations} iterations. "
            f"Final verdict: {result['final_comparison']['verdict'] if result['final_comparison'] else 'none'}."
        ),
        "branch_unavailable": False,
    }


def _measure_base(repo_path: Path, ticket_ref: str, base_branch: str, measure: Callable[[Path], dict]) -> tuple[dict | None, str | None]:
    """Measure the commit a draft was built on, in a throwaway detached tree that is always removed (ADR 0065: it is
    disposable). Returns (reading, None) or (None, why). Never `git worktree prune`: the repo is shared, and worktrees
    moved to the cold drive would lose their records."""
    branch = _branch_for(ticket_ref)
    path = WORKTREES_ROOT / (branch.replace("/", "-").replace("#", "-") + "-baseline")

    def drop():
        subprocess.run(["git", "worktree", "remove", "--force", str(path)], cwd=repo_path, capture_output=True, check=False)
        shutil.rmtree(path, ignore_errors=True)

    split = subprocess.run(["git", "merge-base", f"origin/{base_branch}", f"origin/{branch}"], cwd=repo_path,
                           capture_output=True, text=True, check=False)
    sha = (split.stdout or "").strip()
    if split.returncode != 0 or not sha:
        return None, f"no merge-base of origin/{base_branch} and origin/{branch}: {(split.stderr or '').strip()[:200]}"
    drop()   # a leftover from a crashed run
    WORKTREES_ROOT.mkdir(parents=True, exist_ok=True)
    try:
        added = subprocess.run(["git", "worktree", "add", "--detach", str(path), sha], cwd=repo_path,
                               capture_output=True, text=True, check=False)
        if added.returncode != 0:
            return None, f"git worktree add failed: {(added.stderr or '').strip()[-200:]}"
        try:
            return measure(path), None
        except Exception as exc:  # noqa: BLE001 -- any failure to read the base is "no baseline", reported, not raised
            return None, f"{type(exc).__name__}: {str(exc)[:200]}"
    finally:
        drop()
