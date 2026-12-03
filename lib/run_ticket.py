#!/usr/bin/env python3
"""Drives one ticket through execute_ticket -> raise_mr end to end
(G-Eskayo/marvin#95). This is the actual shell command ticket_pipeline.py
hands to task_dispatch -- split into its own script rather than inlined
into ticket_pipeline.py's dispatch command, since task_dispatch runs an
arbitrary shell command (potentially over SSH on a remote machine), not a
local Python function call.

Run standalone: ~/.agents/venv/bin/python run_ticket.py <issue_number>
"""
from __future__ import annotations
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import functools  # noqa: E402
import machine_profile  # noqa: E402
import owner_decisions  # noqa: E402
import project_profile as pp  # noqa: E402
from build_type_measure import PairedMeasure, _suite_label, suite_timeout, test_command_for  # noqa: E402
from evidence_capture import capture_dev_evidence, capture_test_results, ticket_touches_ui, TestTimedOut  # noqa: E402
from mr_raiser import raise_mr, review_blocked_findings  # noqa: E402
from sandbox_orchestration import execute_ticket, _default_executor, TaskListTooVague, ModelRunFailed  # noqa: E402
from cleanup_sweep import drop_build_output  # noqa: E402
from ticket_pipeline import _label_for_device, _release  # noqa: E402
import failure_breaker  # noqa: E402
import ticket_stages as ts  # noqa: E402
import redispatch_trigger  # noqa: E402
import ticket_policy  # noqa: E402
from datetime import datetime, timedelta, timezone  # noqa: E402

REPO = "G-Eskayo/marvin"
FAILURE_MARKER = "Automated implementation did not pass verification"
TIMEOUT_MARKER = "Automated verification timed out"
MODEL_MARKER = "The model service was unavailable"
OWNER_DECISIONS_REPLY_KEY = "owner_decisions_reply_text"
MAX_CONSECUTIVE_FAILURES = 3
MAX_CONSECUTIVE_RETRIES = 5   # failures and verify timeouts together: a timeout is no strike, but retries still end


def _machine_load() -> float | None:
    """This machine's 1-minute load average per core, or None when unreadable. A verify that timed out while the
    machine was loaded (#563: the M4 running a long engine test) should wait longer before trying again."""
    try:
        return os.getloadavg()[0] / (os.cpu_count() or 1)
    except (OSError, AttributeError):
        return None


def _retry_line(attempt: int) -> tuple[str, str]:
    """(when, hidden marker) for retry number `attempt`, stretched by this machine's load (ticket_policy)."""
    load = _machine_load()
    wait = ticket_policy.retry_backoff_s(attempt, load)
    at = datetime.now(timezone.utc) + timedelta(seconds=wait)
    when = f"{at.strftime('%H:%M UTC')} (in {round(wait / 60)} min" + (f", machine load {load:.1f}/core" if load and load > 1 else "") + ")"
    return when, ticket_policy.retry_marker(at)


def _comment_failure(issue_number: int, reason: str, repo: str = REPO, retry: tuple[str, str] | None = None) -> None:
    tail = f"\n\nIt goes back to the queue, not before {retry[0]}.\n{retry[1]}" if retry else ""
    subprocess.run(
        ["gh", "issue", "comment", str(issue_number), "--repo", repo, "--body",
         f"{FAILURE_MARKER}: {reason}{tail}"],
        check=False,
    )


def _issue_comments(issue_number: int, repo: str = REPO) -> list | None:
    """The ticket's comments, or None when they can't be read (no gh, offline, garbage): callers then count nothing."""
    try:
        proc = subprocess.run(
            ["gh", "issue", "view", str(issue_number), "--repo", repo, "--json", "comments"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if proc.returncode != 0:
            return None
        comments = json.loads(proc.stdout)["comments"]
    except Exception:  # noqa: BLE001 -- unreadable history must never crash the cleanup that follows
        return None
    return comments if isinstance(comments, list) else None


def _trailing_model_failures(issue_number: int, repo: str = REPO) -> int:
    """How many model-unavailable releases in a row this ticket has had (most recent first), for its backoff."""
    n = 0
    for c in reversed(_issue_comments(issue_number, repo) or []):
        if isinstance(c, dict) and MODEL_MARKER in str(c.get("body", "")):
            n += 1
        else:
            break
    return n


def _consecutive_failure_streak(issue_number: int, repo: str = REPO) -> int:
    """Count trailing automated-failure comments on this issue, most-recent
    first, stopping at the first non-matching comment (a human reply, a
    passing run, anything else). This is the cross-dispatch retry counter --
    deliberately not a local state file, so both machines agree on it for
    free via the shared issue thread, and a human commenting on the ticket
    (to redirect it, add context, anything) naturally resets the streak.

    Found live 2026-09-04..06: with no cap across separate run_ticket.py
    invocations, a release-claim-then-immediate-redispatch cycle on a
    genuinely-too-ambiguous ticket (#28) spun ~6,900 back-to-back headless
    sessions over 3 days with every attempt reaching an identical
    'unchanged' verdict -- max_iterations=3 only bounds iterations *inside*
    one execute_ticket call, nothing bounded the outer release/redispatch
    loop across calls.

    Timeouts are not strikes, but no longer reset the count either (P6, 2026-10-21); see _trailing_streaks."""
    return _trailing_streaks(issue_number, repo)[0]


def _trailing_streaks(issue_number: int, repo: str = REPO) -> tuple[int, int]:
    """(failures, verify timeouts) in the trailing run of automated comments, most recent first, up to the first
    comment from a person. Timeouts used to be free and to reset the failure count, so a ticket whose verify
    always times out was retried for ever (#563: three runs in 46 minutes on a loaded M4); now they have their own
    cap (MAX_CONSECUTIVE_RETRIES, with failures). A model-unavailable release is about the service: it is skipped,
    neither counted nor a reset.

    Every other MARVIN comment is skipped the same way (#605): the conflict send-back's and the ticket agents' own
    comments used to end the run, so #81 failed 5 times before parking. What ends it (ticket_policy.automated_comment):
    a person's comment, a passing run, or a hand-off to a person (a park or a loop guard: only a person can send it
    back, and that is a fresh start). O(comments x body length) over the one thread the caller already fetches."""
    failures = timeouts = 0
    for c in reversed(_issue_comments(issue_number, repo) or []):
        body = c.get("body") if isinstance(c, dict) else None
        body = body if isinstance(body, str) else ""
        if MODEL_MARKER in body:
            continue
        if FAILURE_MARKER in body:
            failures += 1
        elif TIMEOUT_MARKER in body:
            timeouts += 1
        elif ticket_policy.automated_comment(body) != "bot":
            break
    return failures, timeouts


PARKED_MARKER = "Parked after repeated failed builds"
MAX_PARK_FINDINGS = 15


def _park_stuck_ticket(issue_number: int, streak: int, repo: str = REPO, reason: str = "",
                       findings: list[str] | tuple = (), headline: str | None = None, label: str | None = None) -> None:
    """Stop re-dispatching a ticket that keeps failing, and hand it to a person WITH the cause.

    needs-info is added before ready-for-agent comes off, so the ticket is never stateless: the triage agent treats
    a ticket with no state label as new, and would put a well-written one straight back to ready-for-agent (another
    round of builds; this comment, a hand-off, ends the failure streak) or bury the cause under a template complaint (#133,
    2026-10-09). Triage only re-checks needs-info it set itself, so this one stays until a person acts."""
    label = label or _label_for_device(machine_profile.registry_id())
    subprocess.run(
        ["gh", "issue", "edit", str(issue_number), "--repo", repo, "--add-label", "needs-info"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    subprocess.run(
        ["gh", "issue", "edit", str(issue_number), "--repo", repo,
         "--remove-label", "ready-for-agent",
         "--remove-label", f"claimed:{label}"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    # The claim is dropped too, not only ready-for-agent: ticket_pipeline only
    # dispatches ready-for-agent tickets with no claimed:* label, so a parked
    # ticket that kept its claim could never be revived by re-adding the label.
    shown = list(findings)[:MAX_PARK_FINDINGS]
    more = len(findings) - len(shown)
    lines = [headline or f"**{PARKED_MARKER}** ({streak} in a row), so it stops being re-dispatched.", "",
             f"**Why it's stuck:** {(reason or 'no reason was recorded')[:500]}"]
    if shown:
        lines += ["", "**Must-fix findings the builder could not clear:**", *[f"- {f}" for f in shown]]
        if more:
            lines.append(f"- ... and {more} more")
    lines += ["", "**What it needs:** re-scope or split it, answer what's unclear, or build it by hand. "
              "To send it back to the pipeline, remove `needs-info` and add `ready-for-agent`.", ticket_policy.HANDOFF_MARKER]
    subprocess.run(
        ["gh", "issue", "comment", str(issue_number), "--repo", repo, "--body", "\n".join(lines)],
        capture_output=True, text=True, timeout=15, check=False,
    )
    # It is in the dashboard's Needs you now (needs-info); say so where Gil will see it, not only on the ticket.
    try:
        import mr_notification
        mr_notification.notify_needs_you(f"{repo.split('/')[-1]}#{issue_number}", reason or "parked",
                                         f"https://github.com/{repo}/issues/{issue_number}")
    except Exception as exc:  # noqa: BLE001 -- a notification must never break the run's cleanup
        print(f"[run_ticket] needs-you notification failed: {exc}", file=sys.stderr)


def _release_claim(issue_number: int, repo: str = REPO, run_id: str | None = None, label: str | None = None) -> None:
    """A ticket that didn't raise a PR -- rate-limited, a worktree-creation
    failure, or genuinely never reached a passing comparison -- leaves this
    machine free again, but ticket_pipeline.py's claim happens before
    dispatch, with no way to know in advance whether the dispatch will
    actually produce anything. Without this, the claimed:<machine> label
    sticks around forever and the ticket is silently starved from ever
    being retried. Found live 2026-08-29: a redispatch cascade during a
    Claude usage-limit window left 28 tickets claimed with zero real work
    done, none of them ever eligible for retry again."""
    label = label or _label_for_device(machine_profile.registry_id())
    _release(issue_number, label, run_id=run_id) if repo == REPO else _release(issue_number, label, repo, run_id=run_id)


def _trigger_redispatch() -> None:
    """This machine has been free since execute_ticket returned above --
    win or lose, rather than sit idle until the next hourly
    ticket_pipeline.py cron tick, check for more unclaimed work right
    now. Uses redispatch_trigger's debounce so N simultaneous exits
    don't spawn N separate full scans, just one after a short delay.
    Fire-and-forget: ticket_pipeline.py already no-ops safely if
    nothing's unclaimed or no machine is free."""
    redispatch_trigger.request_scan()


def _read_owner_decisions_reply(worktree_path) -> str | None:
    """Best-effort read of the reply file from the worktree. Never raises; returns None on failure."""
    if worktree_path is None:
        return None
    try:
        reply_path = Path(worktree_path) / owner_decisions.REPLY_FILENAME
        if reply_path.is_file():
            return reply_path.read_text(encoding="utf-8")
    except Exception:
        pass
    return None


def _issue_body(issue_number: int, repo: str = REPO) -> str | None:
    """The ticket's body, or None when unreadable. Mirrors _issue_comments()."""
    try:
        proc = subprocess.run(
            ["gh", "issue", "view", str(issue_number), "--repo", repo, "--json", "body"],
            capture_output=True, text=True, timeout=30, check=False,
        )
        if proc.returncode != 0:
            return None
        body = json.loads(proc.stdout).get("body")
    except Exception:
        return None
    return body if isinstance(body, str) else None


def _owner_decisions_status(issue_number: int, repo: str, reply_text: str | None) -> dict:
    """Validate and optionally post an owner-decisions reply. Returns {status, detail, pr, comment_id?}."""
    if reply_text is None:
        return {"status": "not-applicable", "detail": "no reply file"}
    if owner_decisions.ADDRESSED_MARKER not in reply_text:
        return {"status": "not-applicable", "detail": "reply has no addressed marker"}

    # Read ticket body to extract the marker details
    ticket_body = _issue_body(issue_number, repo)
    if ticket_body is None:
        return {"status": "unknown", "detail": "could not read ticket body"}

    marker_m = re.search(r"<!-- marvin:owner-decisions pr=(\d+) comment=(\d+)", ticket_body or "")
    if not marker_m:
        return {"status": "not-applicable", "detail": "ticket has no owner-decisions marker"}

    pr_number = int(marker_m.group(1))
    expected_comment_id = int(marker_m.group(2))

    # Fetch the PR to validate
    try:
        pr = owner_decisions.fetch_pr(repo, pr_number)
    except owner_decisions.GitHubError:
        return {"status": "unknown", "detail": "could not fetch PR"}

    if pr is None:
        return {"status": "pr_gone", "detail": f"PR #{pr_number} no longer exists"}

    # Check if PR has decisions comment
    fresh_status = owner_decisions._fresh_status(pr, datetime.now(timezone.utc), frozenset())
    if fresh_status is None:
        return {"status": "no_decisions", "detail": f"PR #{pr_number} has no owner-decisions comment"}

    # Check if already addressed
    if fresh_status["addressed_by"] in ("reply", "as-built", "follow-up"):
        return {"status": "already", "detail": f"PR already addressed ({fresh_status['addressed_by']})"}

    # Check if stale (comment ID changed)
    if fresh_status["comment_id"] != expected_comment_id:
        return {"status": "stale", "detail": f"decisions comment was updated after this ticket was filed"}

    # Validate reply format
    if len(reply_text) > owner_decisions.MAX_REPLY_CHARS:
        return {"status": "invalid", "detail": f"reply exceeds {owner_decisions.MAX_REPLY_CHARS} characters"}

    # Check for earlier-answers mismatch
    mismatch_msg = owner_decisions.reply_mismatch(ticket_body, reply_text)
    if mismatch_msg:
        return {"status": "mismatch", "detail": mismatch_msg}

    # Post the reply
    result = subprocess.run(
        ["gh", "pr", "comment", str(pr_number), "--repo", repo, "--body", reply_text],
        capture_output=True, text=True, timeout=30, check=False,
    )
    if result.returncode != 0:
        if "refused" in result.stderr.lower() or result.returncode == 1:
            return {"status": "refused", "detail": f"gh pr comment failed: {result.stderr[:200]}"}
        return {"status": "refused", "detail": f"gh pr comment failed with code {result.returncode}"}

    return {"status": "posted", "detail": f"reply posted to PR #{pr_number}"}


def _load_catalog() -> dict:
    try:
        import project_catalog
        return project_catalog.read_catalog(project_catalog.catalog_path()) or {"projects": []}
    except Exception:  # noqa: BLE001 -- the profile's clone_hints still work without a catalog
        return {"projects": []}


def parse_ticket_arg(arg: str) -> tuple[str, int]:
    """'123' (marvin's, as before) or 'owner/repo#123'."""
    m = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", arg.strip())
    if m:
        return m.group(1), int(m.group(2))
    if arg.strip().isdigit():
        return REPO, int(arg)
    raise ValueError(f"expected a ticket number or owner/repo#number, got {arg!r}")


# marvin has no profile (project_profile.py), so its regenerable build output is listed here; another
# project lists its own under "build_output" in config/projects/<name>.json.
MARVIN_BUILD_OUTPUT = ["dashboard/node_modules"]


def _drop_build_output(worktree_path, profile: dict | None) -> None:
    """A finished run's worktree stays until its PR merges (cleanup_sweep), so drop the build output now:
    found 2026-10-06, 2.1 GiB of SwiftPM .build per clarity worktree. Best effort: never fails the run."""
    if worktree_path is None:
        return
    try:
        drop_build_output(Path(worktree_path), profile.get("build_output", []) if profile else MARVIN_BUILD_OUTPUT)
    except Exception as exc:
        print(f"[run_ticket] could not drop build output in {worktree_path}: {exc}", file=sys.stderr)


def _retire_worktree(worktree_path) -> None:
    """Gil, 2026-12-01: a finished run's worktree leaves the machine at once instead of waiting for its PR to merge.
    Leftover edits are backed up to GitHub, ignored output goes onto MARVIN-Cold (restorable with
    `marvin-cold drive restore`), and the worktree is removed; Approve and rework already fetch from GitHub. Where the
    drive isn't connected (the laptop, a box VM) nothing moves and the worktree stays. Best effort: never fails the run."""
    if worktree_path is None:
        return
    try:
        import cleanup_sweep
        import cold_store
        out = cleanup_sweep.move_worktrees_to_cold(cold_store.default_drive(), policy="finished",
                                                   only={str(worktree_path)}, running=lambda: set())
        for m in out.get("moved", []):
            print(f"[run_ticket] worktree retired: {m['path']} ({m['bytes'] / 1e9:.2f} GB to the cold drive)", file=sys.stderr)
        for k in out.get("kept", []):
            print(f"[run_ticket] worktree kept: {k['path']}: {k['reason']}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        print(f"[run_ticket] worktree not retired ({worktree_path}): {exc}", file=sys.stderr)


# #881: every outcome that isn't a success feeds the cross-ticket breaker (failure_breaker.py). How an outcome is
# classified decides whose strike it is and how it's retried, never whether it is counted: 20 timed-out builds in a row
# on 11 tickets (2026-10-29/30) went uncounted because the timed_out branch skipped it. An exception must be named here
# with its reason; lib/tests/test_run_ticket.py walks every outcome kind against this list.
BREAKER_EXEMPT = {
    "env_missing": "a machine lacking a tool hands the ticket to a capable machine, whose success proves the environment",
    "too_vague": "the planner judged this ticket's text (P6, 2026-10-21): it goes to a person, it is the ticket, not the system",
    "owner_decisions_reply_failed": "a failed reply validation is retried with the reason given, not a system-wide strike",
}


def _feed_breaker(issue_number: int, reason: str, repo: str = REPO) -> None:
    """Record a non-success for the cross-ticket breaker. Never raises: a full disk or unwritable log must not stop the
    run from releasing its claim (the breaker then reads as before, and Health shows its own state)."""
    try:
        failure_breaker.record_failure(issue_number, reason, **({"project": repo} if repo != REPO else {}))
    except Exception as exc:
        print(f"[run_ticket] could not record #{issue_number} for the breaker: {exc}", file=sys.stderr)


def run(issue_number: int, repo: str = REPO) -> dict:
    """Build the ticket here, then settle the outcome here: the whole run on a Mac."""
    outcome, findings = build(issue_number, repo) if repo != REPO else build(issue_number)
    return settle(issue_number, outcome, findings, repo=repo, run_id=os.environ.get("MARVIN_RUN_ID"))


def build(issue_number: int, repo: str = REPO) -> tuple[dict, list[str]]:
    """execute_ticket -> raise_mr, never raising: (outcome, the last must-fix findings). The outcome is
    {raised, pr_url, reason} plus at most one kind flag (env_missing, timed_out, model_unavailable, too_vague) that
    settle() reads. A box build (lib/box_build.py, marvin #951) runs only this half, inside its VM."""
    ticket_ref = f"{repo}#{issue_number}"
    other = repo != REPO
    profile = pp.load_profile(repo) if other else None
    subsystem = f"ticket-{issue_number}" if not other else f"{repo.split('/')[-1].lower()}-ticket-{issue_number}"
    measurer = None
    marvin_measure = None
    worktree_path = None
    findings: list[str] = []  # the last must-fix review findings, for the park comment

    try:
        if other and profile is None:
            outcome = {"raised": False, "pr_url": None, "reason": f"{repo} has no execution profile (config/projects/), so the pipeline cannot run its tickets"}
        else:
            if profile is None:
                # marvin#1152: the tests the change can affect, the same set on the base and on the change
                marvin_measure = PairedMeasure()
                result = execute_ticket(ticket_ref, subsystem, marvin_measure)
            else:
                clone = pp.resolve_clone(profile, _load_catalog(), ensure=True)
                if clone is None:
                    raise RuntimeError(f"no local clone of {repo} found on this machine (catalog and clone_hints)")
                measurer = pp.Measurer(profile)
                result = execute_ticket(
                    ticket_ref, subsystem, measurer,
                    executor=functools.partial(_default_executor, profile=profile, clone=clone, env=measurer.env),
                    repo_path=clone, base_branch=profile["base_branch"],
                )

            worktree_path = result.get("worktree_path")
            findings = list((result.get("final_comparison") or {}).get("fix_these") or [])
            test_results = None
            dev_evidence = None
            if result["passing"] or review_blocked_findings(result):  # a review-blocked build becomes a draft PR
                if measurer is None:
                    # The verify reading already ran the affected tests; running them again (or the whole suite, as
                    # test_command_for does while the change is uncommitted) is the timeout #1152 removed.
                    test_results = marvin_measure.test_results() if marvin_measure is not None else None
                    if test_results is None:
                        command = test_command_for(worktree_path)
                        test_results = capture_test_results(worktree_path, command,
                                                            timeout_s=suite_timeout(worktree_path, _suite_label(command)))
                    dev_evidence = capture_dev_evidence(worktree_path, ticket_touches_ui(worktree_path))
                else:
                    test_results, dev_evidence = measurer.evidence(worktree_path)
                    if test_results is not None:
                        test_results["notes"] = measurer.pr_note()

            outcome = raise_mr(ticket_ref, result, test_results=test_results, dev_evidence=dev_evidence)

        # Read owner-decisions reply if present
        reply_text = _read_owner_decisions_reply(worktree_path)
        if reply_text is not None:
            outcome[OWNER_DECISIONS_REPLY_KEY] = reply_text
    except pp.EnvMissing as exc:
        # This machine lacks a tool the project's required check needs. That is about the machine, not the
        # ticket: no comment, no strike, no breaker entry; the claim goes back so a capable machine can take it.
        outcome = {"raised": False, "pr_url": None, "reason": str(exc), "env_missing": True}
    except TestTimedOut as exc:
        # A test or setup step exceeded its timeout: the BUILD MACHINE ran out of time, not the PR's code.
        # Like env_missing, this is not a ticket failure: release the claim, post a timeout comment (for
        # visibility), and redispatch so another machine can try.
        reason = str(exc)
        outcome = {"raised": False, "pr_url": None, "reason": reason, "timed_out": True}
    except ModelRunFailed as exc:
        # The model service failed (a usage limit, an outage): not the ticket's fault, so no strike. Release the
        # claim with a backoff; the breaker still counts it, so a window that fails every ticket pauses dispatch.
        outcome = {"raised": False, "pr_url": None, "reason": str(exc), "model_unavailable": True}
    except TaskListTooVague as exc:
        # The planner said the ticket is too vague: a person must answer, so it is parked in Needs you. It used to
        # keep its claim "so it isn't re-dispatched", which hid it from everyone: ten tickets sat 5-11 days (P6).
        # A plan that merely lacks its Task List is a bad run, handled like any failure below.
        outcome = {"raised": False, "pr_url": None, "reason": str(exc), "too_vague": exc.needs_person}
    except Exception as exc:
        # A crash anywhere in execute_ticket/raise_mr (a planner timeout, a
        # worktree-creation failure, anything) must never skip the cleanup
        # below -- found live 2026-08-31: two tickets in a row hit the
        # planner's 300s subprocess timeout, an uncaught exception that
        # crashed the whole process before it ever reached
        # raise_mr/_comment_failure/_release_claim/_trigger_redispatch,
        # leaving both permanently claimed with no way to retry.
        outcome = {"raised": False, "pr_url": None, "reason": f"Unhandled exception: {exc}"}

    _drop_build_output(worktree_path, profile)
    _retire_worktree(worktree_path)
    return outcome, findings


def settle(issue_number: int, outcome: dict, findings: list[str] | tuple = (), repo: str = REPO,
           run_id: str | None = None, claim_label: str | None = None) -> dict:
    """Everything after the build, wherever the build ran: the comment, the claim (released, kept or parked), the
    stage record, the breaker, the redispatch. `claim_label` is the claim's machine when it isn't this one (a box
    build settles on the Mac that dispatched it)."""
    other = repo != REPO
    kw = {"repo": repo} if other else {}
    lab = {"label": claim_label} if claim_label else {}
    findings = list(findings or [])

    # Handle owner-decisions reply if present
    reply_text = outcome.get(OWNER_DECISIONS_REPLY_KEY)
    # Check if this is an owner-decisions ticket (has the marker)
    ticket_body = None
    if reply_text or not outcome.get("raised"):  # Only read body if reply exists OR on failure (might be OD ticket)
        ticket_body = _issue_body(issue_number, repo)
        has_od_marker = ticket_body and owner_decisions._MARKER_RE.search(ticket_body)
        if has_od_marker and not reply_text:
            # Owner-decisions ticket but no reply file - this is an error
            outcome = {**outcome, "raised": False, "reason": "Owner-decisions reply file was not created by the agent", "owner_decisions_reply_failed": True}
            # fall through to failure handling below

    if reply_text:
        status_info = _owner_decisions_status(issue_number, repo, reply_text)
        if status_info["status"] in ("already", "posted", "pr_gone", "no_decisions"):
            _release_claim(issue_number, **kw, **lab, run_id=run_id)
            if outcome.get("raised"):
                failure_breaker.record_success(issue_number, **({"project": repo} if other else {}))
            ts.record_stage(issue_number, "done", "passed", f"owner-decisions handled: {status_info['status']}", **kw)
            _trigger_redispatch()
            return outcome
        elif status_info["status"] in ("missing", "invalid", "mismatch", "stale", "unknown", "refused", "not-applicable"):
            outcome = {**outcome, "raised": False, "reason": status_info["detail"], "owner_decisions_reply_failed": True}
            # fall through to failure handling below

    if not outcome["raised"]:
        if outcome.get("env_missing"):
            _release_claim(issue_number, **kw, **lab, run_id=run_id)
            ts.record_stage(issue_number, "done", "failed", outcome["reason"][:300], **kw)
            _trigger_redispatch()
            return outcome
        if outcome.get("model_unavailable"):
            when, marker = _retry_line(_trailing_model_failures(issue_number, **kw) + 1)
            _release_claim(issue_number, **kw, **lab, run_id=run_id)
            subprocess.run(
                ["gh", "issue", "comment", str(issue_number), "--repo", repo, "--body",
                 f"{MODEL_MARKER}: {outcome['reason'][:300]}\n\nNothing is wrong with this ticket: the claim is released "
                 f"and it goes back to the queue, not before {when}.\n{marker}"],
                check=False,
            )
            _feed_breaker(issue_number, outcome["reason"], repo)
            ts.record_stage(issue_number, "done", "failed", outcome["reason"][:300], **kw)
            _trigger_redispatch()
            return outcome
        if outcome.get("timed_out"):
            tries = sum(_trailing_streaks(issue_number, **kw)) + 1
            ts.record_stage(issue_number, "verifying", "failed", outcome["reason"][:300], **kw)
            _feed_breaker(issue_number, outcome["reason"], repo)   # no strike for the ticket, but counted (#881)
            if tries >= MAX_CONSECUTIVE_RETRIES:
                _park_stuck_ticket(issue_number, tries, **kw, **lab, reason=outcome["reason"])
                ts.record_stage(issue_number, "done", "failed", f"parked after {tries} consecutive failed or timed-out runs", **kw)
                _trigger_redispatch()
                return outcome
            when, marker = _retry_line(tries)
            _release_claim(issue_number, **kw, **lab, run_id=run_id)
            subprocess.run(
                ["gh", "issue", "comment", str(issue_number), "--repo", repo, "--body",
                 f"{TIMEOUT_MARKER}: {outcome['reason']}\n\nIt goes back to the queue, not before {when}.\n{marker}"],
                check=False,
            )
            ts.record_stage(issue_number, "done", "failed", outcome["reason"][:300], **kw)
            _trigger_redispatch()
            return outcome
        if outcome.get("too_vague"):
            _park_stuck_ticket(issue_number, 1, **kw, **lab, reason=outcome["reason"],
                               headline="**The planner says this ticket is too vague to build**, so it is handed to a person "
                                        "instead of being retried.")
            ts.record_stage(issue_number, "done", "failed", outcome["reason"][:300], **kw)
            _trigger_redispatch()
            return outcome
        prior_streak = _consecutive_failure_streak(issue_number, **kw)
        parking = prior_streak + 1 >= MAX_CONSECUTIVE_FAILURES
        _comment_failure(issue_number, outcome["reason"], **kw, **({} if parking else {"retry": _retry_line(prior_streak + 1)}))
        # Feed the cross-ticket breaker (failure_breaker.py): the SAME failure across
        # different tickets means the system is broken, not the tickets.
        if not outcome.get("owner_decisions_reply_failed"):
            _feed_breaker(issue_number, outcome["reason"], repo)
        if prior_streak + 1 >= MAX_CONSECUTIVE_FAILURES:
            _park_stuck_ticket(issue_number, prior_streak + 1, **kw, **lab, reason=outcome["reason"], findings=findings)
            ts.record_stage(issue_number, "done", "failed", f"parked after {prior_streak + 1} consecutive failures", **kw)
        else:
            _release_claim(issue_number, **kw, **lab, run_id=run_id)
            ts.record_stage(issue_number, "done", "failed", outcome["reason"][:300], **kw)
    elif outcome.get("draft"):
        # Review-blocked: the work is kept as a draft PR with its findings (Gil, 2026-12-02). Not a strike (the
        # ticket isn't retried while its PR is open) and not a success for the breaker (it isn't finished). The claim
        # stays, as for any raised PR.
        ts.record_stage(issue_number, "done", "failed", f"draft PR raised, review findings open: {outcome['pr_url']}", **kw)
    else:
        ts.record_stage(issue_number, "done", "passed", f"PR raised: {outcome['pr_url']}", **kw)
        failure_breaker.record_success(issue_number, **({"project": repo} if other else {}))  # proves this project's environment works

    _trigger_redispatch()

    return outcome


BUILD_OUTCOME_PREFIX = "MARVIN_BUILD_OUTCOME "


def build_only_line(outcome: dict, findings: list[str]) -> str:
    """The one line `--build-only` prints for box_build to read: the outcome's own keys, JSON-safe."""
    keep = {k: outcome.get(k) for k in ("raised", "pr_url", "reason", "env_missing", "timed_out", "model_unavailable",
                                       "too_vague", "draft", "owner_decisions_reply_text") if k in outcome}
    reason = None if keep.get("reason") is None else str(keep["reason"])
    # Head and tail: an exception's cause is at its end (a 900 s prompt in a command line hid it, marvin #951).
    keep["reason"] = reason if reason is None or len(reason) <= 2000 else f"{reason[:600]} [...] {reason[-1390:]}"
    return BUILD_OUTCOME_PREFIX + json.dumps({**keep, "findings": [str(f)[:500] for f in findings][:50]})


def main() -> None:
    build_only = sys.argv[1:2] == ["--build-only"]
    args = sys.argv[2:] if build_only else sys.argv[1:]
    if len(args) != 1:
        print("usage: run_ticket.py [--build-only] <issue_number | owner/repo#issue_number>", file=sys.stderr)
        sys.exit(1)
    try:
        repo, number = parse_ticket_arg(args[0])
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    if build_only:
        # The build half only (a box VM): no claim, comment, breaker or stage bookkeeping, which the dispatching Mac
        # does with settle(). The outcome is the last line; the exit code is 0 whenever that line was printed.
        outcome, findings = build(number, repo) if repo != REPO else build(number)
        print(build_only_line(outcome, findings), flush=True)
        sys.exit(0)
    outcome = run(number, repo) if repo != REPO else run(number)
    print(outcome)
    sys.exit(0 if outcome["raised"] else 1)


if __name__ == "__main__":
    main()
