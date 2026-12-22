#!/usr/bin/env python3
"""Ticket pipeline: scans G-Eskayo/marvin for `ready-for-agent` issues with
no existing claim, and dispatches the oldest one to an available machine,
which runs it through run_ticket.py's execute_ticket -> raise_mr flow
(G-Eskayo/marvin#95). Each ticket gets a real isolated git worktree
(sandbox_orchestration._create_worktree), not the shared ~/.agents
checkout -- eliminates the collision risk between a dispatched ticket and
whatever an interactive session happens to be doing in that same checkout
at the same moment. git/gh work (commit, push, `gh pr create`) happens as
plain subprocess calls from mr_raiser.py, not from inside a nested Claude
session, so it was never subject to the headless permission wall ADR 0030
documents -- run_ticket.py only needs a flagship+Haiku pair of nested
`claude -p` calls (sandbox_orchestration._default_executor), both already
scoped with `dontAsk` + an explicit allowlist.

Supersedes the raw `claude -p --permission-mode acceptEdits` dispatch this
module used before #95 -- see dispatch_ticket.sh for that older, still-
valid manual-dispatch pattern (a different, non-worktree-isolated tool,
kept for ad hoc one-off use, not rewired here).

One ticket per run, by design: keeps blast radius small and lets
task_dispatch's per-machine busy-lock do the concurrency control -- a
still-running ticket keeps its machine "busy" (dispatch-state.json), so
the next scan naturally skips it or picks the other machine instead.

Concurrency safety (#255): _scan() holds an exclusive fcntl.flock on
SCAN_LOCK_PATH while running, blocking a second concurrent scan from
claiming the same ticket. Each dispatch generates a unique run_id
(uuid.uuid4().hex[:12]) that gets recorded in the claimed event and
passed to the worker via MARVIN_RUN_ID; on failure paths, run_ticket.py
only releases its claim if the current claim's run_id matches its own,
protecting against stale runs from releasing another machine's active claim.

Run standalone: ~/.agents/venv/bin/python ticket_pipeline.py [--dry-run]
"""
from __future__ import annotations
import fcntl
import functools
import json
import subprocess
import sys
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402  (mark_background under __main__, marvin#1463)
from task_dispatch import select_machine, dispatch  # noqa: E402
import failure_breaker  # noqa: E402
import ticket_stages as ts  # noqa: E402
import board_registry  # noqa: E402
import ticket_policy  # noqa: E402
import project_profile as pp  # noqa: E402
import ticket_agents  # noqa: E402
import project_catalog  # noqa: E402
import ticket_evidence  # noqa: E402
import project_onboard  # noqa: E402
import dispatch_concurrency  # noqa: E402
from mr_raiser import REVIEW_FINDINGS_LABEL, APPROVED_LOOK_LABEL  # noqa: E402
from sandbox_orchestration import _branch_for  # noqa: E402

VENV_PYTHON = str(Path.home() / ".agents" / "venv" / "bin" / "python")
RUN_TICKET_SCRIPT = str(Path.home() / ".agents" / "lib" / "run_ticket.py")

REPO = "G-Eskayo/marvin"
LOG_PREFIX = "[ticket-pipeline]"

SCAN_LOCK_PATH = Path.home() / ".claude" / "dispatch" / "scan.lock"
SCAN_LOCK_TIMEOUT_S = 120


@contextmanager
def _scan_lock(path: Path | None = None, timeout_s: float | None = None):
    """Exclusive lock around _scan to prevent concurrent scans from claiming
    the same ticket. Polls fcntl.flock until acquired or timeout elapses, and
    yields whether it got the lock. A scan that didn't get it must not run (#385):
    proceeding anyway let scans of up to ~28 min pile up five deep and act on each
    other's stale state (#358 was rebuilt 33 s after another scan repaired it).
    flock is released when its holder exits, so a dead scan can never block forever.

    Path and timeout are read at call time, not bound as defaults: bound at import, a test's patched
    SCAN_LOCK_PATH never applied, so tests took the real lock and waited out 120 s behind the live pipeline,
    stalling merge-gate runs (2026-10-09)."""
    path = SCAN_LOCK_PATH if path is None else path
    timeout_s = SCAN_LOCK_TIMEOUT_S if timeout_s is None else timeout_s
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = open(path, "w")
    acquired = False
    try:
        start = time.time()
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except IOError:
                if time.time() - start >= timeout_s:
                    print(f"{LOG_PREFIX} scan lock busy after {timeout_s}s: another scan is running", file=sys.stderr)
                    break
                time.sleep(0.1)
        yield acquired
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except Exception:  # noqa: BLE001
            pass
        fd.close()


def _label_for_device(device_id: str) -> str:
    if device_id == "mac-mini-2012":
        return "mac-mini-2012"   # box builds (lib/box_build.py): never mistaken for the M4 Mini's claim
    return "mac-mini" if device_id.startswith("mac-mini") else "macbook-pro"


HOLD_LABELS = ticket_policy.HOLD_LABELS  # single source of truth from ticket_policy.py
UNSCORED_RANK = 2  # a ticket the prioritizer hasn't scored yet counts as middle priority


def _wip_cap_exempt(ticket: dict) -> bool:
    """Is this ticket exempt from the WIP cap? Main-red, owner-decisions, bugs, and
    finishing tickets (those already invested in) are exempt and go before the queue stalls."""
    names = ticket_policy.label_names(ticket)
    return (
        "main-red" in names
        or "owner-decisions" in names
        or "bug" in names
        or ticket.get("_finishing") is not None
    )


# marvin#1458: a scan that couldn't read a repo's tickets must say so, never report an empty queue. The gh gate
# defers a background call (exit 75, "rate limit") while GitHub's short-window limit has every caller paused, usually
# for 60 s (bin/gh BURST_COOLDOWN); the list waits that out and tries again, within LIST_WAIT_CAP_S.
GH_DEFERRED_RC = 75
LIST_RETRIES = 2
LIST_WAIT_S = 65
LIST_WAIT_CAP_S = 200
_sleep = time.sleep
_UNREADABLE: dict[str, str] = {}   # repo -> why its tickets couldn't be read this scan
_SCAN_ISSUES_CACHE: dict[str, list[dict] | None] = {}  # repo -> cached issues for this scan (cleared per scan)


def _rate_deferred(proc) -> bool:
    return proc.returncode == GH_DEFERRED_RC or "rate limit" in (proc.stderr or "").lower()


def _open_issues(repo: str = REPO) -> list[dict] | None:
    """Every open ticket in `repo` (None when GitHub can't be read, with the reason in _UNREADABLE). The list is read
    with ETags (gh_etag_cache, marvin#1501): an unchanged page is a free 304. Any failure raises out of it, so a gate
    deferral waits and retries here and anything else is recorded as unreadable, never as an empty queue."""
    import gh_etag_cache
    waited = 0
    for attempt in range(LIST_RETRIES + 1):
        try:
            issues = gh_etag_cache.cached_issue_list(repo, state="open", limit=1000)
        except gh_etag_cache.GhListError as e:
            said = (e.stderr or str(e)).strip().splitlines()[-1:] or [f"exit {e.returncode}"]
            why = said[0]
            if not _rate_deferred(e):
                break
            pause = min(LIST_WAIT_S * (attempt + 1), LIST_WAIT_CAP_S - waited) if attempt < LIST_RETRIES else 0
            if pause <= 0:
                why = f"{why} (still paused after waiting {waited}s)"
                break
            print(f"{LOG_PREFIX} {repo}: GitHub paused (rate limit), waiting {pause}s to read its tickets", file=sys.stderr)
            _sleep(pause)
            waited += pause
        except Exception as e:  # noqa: BLE001 — whatever it is, the scan must say the queue is unknown, not empty
            why = f"{type(e).__name__}: {e}"
            break
        else:
            _UNREADABLE.pop(repo, None)
            return issues
    _UNREADABLE[repo] = why[:200]
    print(f"{LOG_PREFIX} {repo}: couldn't read its tickets: {why[:300]}", file=sys.stderr)
    return None


def queue_summary(pools: dict, unreadable: dict) -> str:
    """The scan's one-line verdict when nothing was dispatched: "queue unknown" if any repo couldn't be read."""
    if unreadable:
        names = ", ".join(r.split("/")[-1] for r in unreadable)
        return f"queue unknown: couldn't read {names} ({next(iter(unreadable.values()))[:120]})"
    return "no unclaimed ready-for-agent tickets"


def _unclaimed_ready_tickets(repo: str = REPO, issues: list[dict] | None = None, wip_cap: int | None = None) -> list[dict]:
    """What this machine may dispatch next, in order: ready-for-agent, unclaimed, not held, not with a person, not
    a parent PRD, and with no open blocker, highest priority first and oldest first among equals. One call fetches
    every open ticket because whether a blocker is still open depends on the others; a caller that already has that
    list passes it in (#324). wip_cap (default from dispatch_concurrency.load()) limits in-progress work;
    main-red, owner-decisions, bugs, and finishing tickets (review-findings, needs-reengagement, findings-pending)
    are exempt."""
    if issues is None:
        issues = _open_issues(repo)
        if issues is None:
            return []
    open_numbers = {i["number"] for i in issues}
    if wip_cap is None:
        wip_cap = dispatch_concurrency.load().get("wip_cap", 5)

    def eligible(i):
        names = set(ticket_policy.label_names(i))
        return ("ready-for-agent" in names and not names & HOLD_LABELS and not ticket_policy.needs_person(names)
                and not any(n.startswith("claimed:") for n in names) and not ticket_policy.is_parent_prd(i)
                and not ticket_policy.open_blockers(i, open_numbers))

    ready = [i for i in issues if eligible(i)]
    _score_ready(ready, issues, open_numbers, repo)
    # Stamp _finishing on ALL issues (not just ready) so WIP cap can count them. Defect fix: use facts to
    # determine has_open_branch for review-findings tickets, not just ready ones, so the finishing kind works.
    facts = _evidence_facts(repo)
    _LAST_FACTS[repo] = (facts, issues)    # the scan's _close_shipped reuses these: no second read (marvin#1702)
    if facts is not None:
        for i in issues:
            ev = ticket_evidence.evidence_for(i["number"], facts)
            has_open_branch = bool({e["kind"] for e in ev} & {"open-pr", "branch", "rescue-ref"})
            i["_finishing"] = ticket_policy.finishing_kind(i, has_open_branch)
    else:
        # facts is None: stamp _finishing with has_open_branch=True (fail open) for all issues
        for i in issues:
            i["_finishing"] = ticket_policy.finishing_kind(i, has_open_branch=True)
    # Now filter ready tickets: check for work already in progress
    if facts is not None:
        kept = []
        for i in ready:
            ev = ticket_evidence.evidence_for(i["number"], facts)
            is_review_findings = REVIEW_FINDINGS_LABEL in ticket_policy.label_names(i)
            sent_back = "needs-reengagement" in ticket_policy.label_names(i)
            if is_review_findings:
                # Strip the ticket's own-branch open-pr evidence: the draft PR is the work in progress
                # and doesn't block a re-dispatch the same way an open PR normally does.
                ticket_branch = _branch_for(f"{repo}#{i['number']}")
                ev = [e for e in ev if not (e["kind"] == "open-pr" and e.get("branch") == ticket_branch)]
            if sent_back:
                # Its open PR / branch / rescue ref ARE the first attempt, which is what a rework replaces
                # (mr_raiser force-with-lease, the old work kept under refs/rescue). Commits already on the
                # base branch still mean the work landed, and a ticket that keeps bouncing goes to a person.
                ev = [e for e in ev if e["kind"] in ("commit", "merged-pr")]
                if not ev and _attempts(repo, i["number"]) >= MAX_REENGAGE_ATTEMPTS:
                    print(f"{LOG_PREFIX} skip {repo}#{i['number']}: sent back after {MAX_REENGAGE_ATTEMPTS} reworked PRs, needs a person", file=sys.stderr)
                    continue
            if "regression" in ticket_policy.label_names(i):
                # The incident ladder's rung 3 (incident_ladder.py): the original fix's merged PRs and commits are
                # what regressed, not a sign the work is done. Work in flight still holds it back.
                ev = [e for e in ev if e["kind"] not in ("commit", "merged-pr")]
            if ticket_evidence.verdict(ev) == "clear":
                kept.append(i)
            else:
                print(f"{LOG_PREFIX} skip {repo}#{i['number']}: work already exists "
                      f"({ticket_evidence.verdict(ev)}: {ev[0]['ref']} {ev[0]['detail'][:60]})", file=sys.stderr)
        ready = kept

    # Validate review-findings tickets: PR must be open+draft, else clean up and drop
    review_findings_to_drop = []
    for i in ready:
        if REVIEW_FINDINGS_LABEL in ticket_policy.label_names(i):
            ticket_ref = f"{repo}#{i['number']}"
            branch = _branch_for(ticket_ref)
            try:
                pr_check = subprocess.run(
                    ["gh", "pr", "view", branch, "--repo", repo, "--json", "isDraft,mergeable,state"],
                    capture_output=True, text=True, timeout=15, check=False
                )
            except subprocess.TimeoutExpired:
                # GitHub is slow; this is not a reason to drop the ticket, try again next scan
                print(f"{LOG_PREFIX} skip {repo}#{i['number']}: github pr lookup timed out", file=sys.stderr)
                continue

            if pr_check.returncode != 0:
                stderr = pr_check.stderr or ""
                if "no pull requests found" in stderr.lower():   # gh's words for a branch with no PR
                    # PR truly doesn't exist; drop and clean up label
                    subprocess.run(["gh", "issue", "edit", str(i["number"]), "--repo", repo,
                                   "--remove-label", REVIEW_FINDINGS_LABEL],
                                  capture_output=True, text=True, timeout=15, check=False)
                    review_findings_to_drop.append(i["number"])
                    print(f"{LOG_PREFIX} drop {repo}#{i['number']}: review-findings PR on {branch} not found", file=sys.stderr)
                else:
                    # Dependency failure (network, rate limit, etc.); skip this ticket for now
                    print(f"{LOG_PREFIX} skip {repo}#{i['number']}: github pr lookup failed", file=sys.stderr)
                continue
            try:
                pr_data = json.loads(pr_check.stdout) if pr_check.stdout else {}
            except (json.JSONDecodeError, ValueError):
                continue

            is_draft = pr_data.get("isDraft", False)
            is_open = pr_data.get("state") == "OPEN"
            is_conflicting = pr_data.get("mergeable") == "CONFLICTING"

            if not (is_open and is_draft):
                # Drop if not open+draft
                subprocess.run(["gh", "issue", "edit", str(i["number"]), "--repo", repo,
                               "--remove-label", REVIEW_FINDINGS_LABEL],
                              capture_output=True, text=True, timeout=15, check=False)
                review_findings_to_drop.append(i["number"])
                print(f"{LOG_PREFIX} drop {repo}#{i['number']}: review-findings PR on {branch} not open+draft", file=sys.stderr)
            elif is_conflicting:
                # Conflicting review-findings PRs: attempt repair before giving up
                # Mark as conflicting but don't drop yet; _requeue_conflicted_prs will try to repair them
                print(f"{LOG_PREFIX} {repo}#{i['number']}: review-findings PR on {branch} conflicts with main, will attempt repair", file=sys.stderr)

    # Remove dropped tickets from ready list
    ready = [i for i in ready if i["number"] not in review_findings_to_drop]

    ready.sort(key=_order_key)
    # WIP cap (#1544, ADR 0086): while more finishing work is open than the cap, only exempt tickets (main-red, owner
    # answers, bugs, finishing work) may start; new features wait. Finishing tickets in progress count too.
    wip_count = sum(1 for i in issues if i.get("_finishing") is not None)
    if wip_count > wip_cap:
        ready = [i for i in ready if _wip_cap_exempt(i)]
    _SCAN_ISSUES_CACHE[repo] = issues   # the stamped list: the pre-dispatch spec recheck reads _finishing from it
    return _lanes(ready, issues)


# repo -> (evidence facts, open issues) from this process's last ready-list read. Selecting stays read-only (the
# dashboard's queue strip and rework_status call it); only the scan acts on what it found, in _close_shipped.
_LAST_FACTS: dict[str, tuple[dict | None, list[dict]]] = {}


def _close_shipped(repo: str, run=subprocess.run) -> list[int]:
    """Close open tickets that shipped from their own pipeline branch with "Part of" in the PR (marvin#1702).

    Uses the facts and issue list the scan's pickup just read, so it makes no read of its own. Without them (GitHub
    unreadable, or no ready tickets this scan) it does nothing and the next scan tries again. A refused close is not
    reported as closed. Claims and ready-for-agent go too, so the board stops showing the ticket as queued."""
    facts, issues = _LAST_FACTS.get(repo, (None, []))
    closed = []
    for n, pr in ticket_evidence.shipped_tickets(issues, facts):
        issue = next((i for i in issues if i.get("number") == n), {})
        stale = [l for l in ticket_policy.label_names(issue) if l.startswith("claimed:") or l == "ready-for-agent"]
        if stale:
            run(["gh", "issue", "edit", str(n), "--repo", repo, "--remove-label", ",".join(stale)],
                capture_output=True, text=True, timeout=30)
        done = run(["gh", "issue", "close", str(n), "--repo", repo, "--reason", "completed", "--comment",
                    f"Shipped in PR #{pr}: the pipeline's own build of this ticket (branch "
                    f"`{ticket_evidence._pipeline_branch(repo, n)}`), merged. Its description said \"Part of\", so GitHub "
                    f"didn't close the ticket. Closed by the ticket scan (marvin#1702)."],
                   capture_output=True, text=True, timeout=30)
        if done.returncode == 0:
            closed.append(n)
            print(f"{LOG_PREFIX} closed {repo}#{n}: shipped in PR #{pr}", file=sys.stderr)
        else:
            print(f"{LOG_PREFIX} {repo}#{n}: shipped in PR #{pr} but closing it failed, next scan tries again: "
                  f"{(done.stderr or '').strip()[:160]}", file=sys.stderr)
    return closed


def _lanes(ready: list[dict], issues: list[dict]) -> list[dict]:
    """The dispatch order across lanes, each lane one ticket at a time beside the builds:
      - finishing (label review-findings, #1542): a review-held draft goes first. Gil's rule, "finish old work before
        new" (2026-12-03: "if we are just doing new on top of new we aren't building the foundation"), answers the
        ticket's lane Decision with B. One at a time, so a pile of drafts can't take every slot;
      - research (label `research`, Gil 2026-12-01, #1470): until it had a lane, research waited for an empty build
        queue, which with hundreds of builds ready meant it never ran;
      - builds: everything else, in the order given (ticket_pipeline._order_key)."""
    def has(i, label):
        return label in ticket_policy.label_names(i)

    def running(label):
        return any(has(i, label) and any(n.startswith("claimed:") for n in ticket_policy.label_names(i)) for i in issues)
    finishing = [i for i in ready if has(i, REVIEW_FINDINGS_LABEL) or has(i, APPROVED_LOOK_LABEL)]
    research = [i for i in ready if has(i, "research") and not has(i, REVIEW_FINDINGS_LABEL) and not has(i, APPROVED_LOOK_LABEL)]
    builds = [i for i in ready if not has(i, REVIEW_FINDINGS_LABEL) and not has(i, APPROVED_LOOK_LABEL) and not has(i, "research")]
    return ([] if running(REVIEW_FINDINGS_LABEL) or running(APPROVED_LOOK_LABEL) else finishing[:1]) + ([] if running("research") else research[:1]) + builds


MAX_REENGAGE_ATTEMPTS = 3

# Where marvin's OWN tickets may run, in order of preference (other projects name theirs in config/projects/<repo>.json). The macbook
# joined on 2026-10-07 once its Python and dashboard suites were clean (the parity check, which needs playwright, now skips there);
# it was left out on 2026-10-06 when 18 environment-only failures could make a ticket verified there read as regressed.
MARVIN_MACHINES = ("mac-mini-1", "macbook-pro-1")


def _refresh_main_health() -> None:
    """Check the base branch on a clean checkout when it has moved (lib/main_health.py), in the background: a red main
    refuses every marvin merge, and should show in Health before anyone clicks Approve. Best effort, never blocks a scan."""
    try:
        subprocess.Popen([sys.executable, str(Path(__file__).with_name("main_health.py")), "refresh"],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception as e:  # noqa: BLE001
        print(f"{LOG_PREFIX} main health check not started: {e}", file=sys.stderr)


def _background_checks() -> None:
    pass


def _owner_decisions() -> str:
    """Owner decisions unanswered for N hours become a ready-for-agent follow-up ticket (marvin#607): one GraphQL
    call for every registered repo. Never breaks the scan."""
    try:
        import owner_decisions
        return owner_decisions.summary_line(owner_decisions.sync(owner_decisions._registered_repos()))
    except Exception as exc:  # noqa: BLE001 -- a failed side step must not stop dispatch
        return f"skipped ({str(exc)[:120]})"


def _parked() -> str:
    """Parked choices whose review-by passed or whose blocker closed go back to Needs you, once (marvin#1222).
    The hourly scan is the clock, as for owner decisions. Never breaks the scan."""
    try:
        import parked
        moved = parked.sweep(parked.report())
        return (", ".join(moved) + " back in Needs you") if moved else "none due"
    except Exception as exc:  # noqa: BLE001 -- a failed side step must not stop dispatch
        return f"skipped ({str(exc)[:120]})"


def _retry_box_settles() -> str:
    """Retry box-build settles GitHub refused earlier (#1486). Never breaks the scan."""
    try:
        import box_build
        results = box_build.retry_pending_settles()
    except Exception as exc:  # noqa: BLE001 -- a failed side step must not stop dispatch
        return f"skipped ({str(exc)[:120]})"
    if not results:
        return "none pending"
    counts: dict[str, int] = {}
    for r in results:
        counts[r.get("result", "?")] = counts.get(r.get("result", "?"), 0) + 1
    if counts.get("locked"):
        return "another scan is retrying them"
    return ", ".join(f"{n} {k.replace('_', ' ')}" for k, n in sorted(counts.items()))


def _requeue_all(repos) -> list[str]:
    return [f"{r.split('/')[-1]}#{n}" for r in repos for n in _requeue_conflicted_prs(r)]

_CLOSES = __import__("re").compile(r"Closes\s+(?:[\w.-]+/[\w.-]+)?#(\d+)")
_PART_OF = __import__("re").compile(r"Part of\s+(?:[\w.-]+/[\w.-]+)?#(\d+)")


def _failing_checks(rollup) -> list[str]:
    """Names of checks that genuinely FAILED. Cancelled / timed-out / still-running checks are the runner's
    business, not the code's, and must not trigger a rebuild."""
    out = []
    for c in rollup or []:
        if c.get("__typename") == "StatusContext":
            if c.get("state") in ("FAILURE", "ERROR"):
                out.append(c.get("context") or "status")
        elif c.get("status") == "COMPLETED" and c.get("conclusion") == "FAILURE":
            out.append(c.get("name") or "check")
    return out


_REPAIR_BUDGET = None
FLAGGED_PATH = Path.home() / ".claude" / "logs" / "conflict-flagged.json"
MERGE_QUEUE_PATH = Path.home() / ".claude" / "logs" / "merge-queue.json"   # written by the merge server on this machine


def _approved_urls(repo: str) -> set[str]:
    """The PRs the owner approved that are waiting in the merge queue. Unreadable = none: never act on a guess."""
    try:
        items = json.loads(MERGE_QUEUE_PATH.read_text())["repos"][repo]["items"]
        return {i["url"] for i in items if isinstance(i, dict) and isinstance(i.get("url"), str)}
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return set()


def _resolve_hunks_with_model(scratch_dir: str, prompt: str) -> dict:
    """Call marvin launcher to resolve conflict hunks. Returns LaunchResult as dict."""
    import marvin_launcher
    result = marvin_launcher.launch(
        kind="utility-call",
        prompt=prompt,
        cwd=Path(scratch_dir),
        tools="Read,Edit",
        allowed_tools="Read,Edit",  # dontAsk refuses any tool not allowed: without this every edit failed (#1670)
        permission_mode="dontAsk"
    )
    return {"cost_usd": result.cost_usd, "text": result.text, "exit_code": result.exit_code}


def _try_conflict_repair(repo: str, pr: dict, use_model: bool = True) -> dict:
    """The cheap fix before any rebuild (conflict_repair.py): rebase resolving only safe conflicts, test, push.
    use_model=False: only what code can resolve by keeping both sides."""
    global _REPAIR_BUDGET
    import conflict_repair
    if _REPAIR_BUDGET is None:
        _REPAIR_BUDGET = conflict_repair.Budget()
    try:
        def resolve_hunks(scratch_dir, prompt):
            return _resolve_hunks_with_model(scratch_dir, prompt)

        # attempt() calls do_repair(repo, head, clone, base, pr=pr). A lambda without `pr` crashed every repair
        # from 10-10 to 10-21 (523 times), so each conflict fell through to a full rebuild. The tests are looked
        # up at call time so a test can swap them; bound as repair()'s default they never could be.
        return conflict_repair.attempt(repo, pr, _REPAIR_BUDGET,
                                      do_repair=functools.partial(conflict_repair.repair, resolve_hunks=resolve_hunks if use_model else None,
                                                                  run_tests=conflict_repair.default_tests))
    except Exception as e:  # noqa: BLE001 -- a broken repair falls back to today's behaviour
        return {"outcome": "rebuild", "files": [], "reason": f"repair crashed: {e}", "cost_usd": 0.0}


def _flagged_before(url: str, sha: str) -> bool:
    try:
        return json.loads(FLAGGED_PATH.read_text()).get(url) == sha
    except (OSError, ValueError):
        return False


def _mark_flagged(url: str, sha: str) -> None:
    try:
        data = json.loads(FLAGGED_PATH.read_text()) if FLAGGED_PATH.exists() else {}
        data[url] = sha
        FLAGGED_PATH.write_text(json.dumps(data, indent=1))
    except (OSError, ValueError):
        pass


def _still_needs_sending_back(gh, repo: str, pr: dict, red: list) -> bool:
    """Re-read the PR from GitHub right before sending its ticket back (#386). The list this scan is working from can
    be minutes old, and another scan or a person may have repaired the PR since. Only an unchanged head commit that
    still conflicts (or still fails its checks) is sent back; any doubt means try again next scan."""
    now = gh("pr", "view", str(pr["number"]), "--repo", repo, "--json", "mergeable,headRefOid,statusCheckRollup")
    if now.returncode != 0:
        return False
    try:
        cur = json.loads(now.stdout)
    except (ValueError, TypeError):
        return False
    if not isinstance(cur, dict):
        return False
    if pr.get("headRefOid") and cur.get("headRefOid") != pr.get("headRefOid"):
        return False
    if red:
        return bool(_failing_checks(cur.get("statusCheckRollup")))
    return cur.get("mergeable") == "CONFLICTING"


def _repair_approved(gh, repo: str, pr: dict) -> None:
    """An approved PR that conflicts, whose ticket no other path here would touch: it is with a person, or the PR says
    "Part of" or names no ticket. The owner's part is done, so the conflict is MARVIN's. The ticket is never sent back,
    and no model rewrites code that would then merge without anyone looking at it. A failure is said once per commit."""
    url, sha, n = pr["url"], pr.get("headRefOid") or "", str(pr["number"])
    if _flagged_before(url, sha):
        return
    fix = _try_conflict_repair(repo, pr, use_model=False)
    if fix["outcome"] == "repaired":
        gh("pr", "comment", n, "--repo", repo, "--body",
           f"Conflict with main resolved automatically: {fix.get('detail', '')} Still approved, so it merges in its turn.")
        print(f"{LOG_PREFIX} {repo}: approved PR #{n} conflict repaired ({fix.get('detail', '')})", file=sys.stderr)
    elif fix["outcome"] != "later":
        files = fix.get("files") or []
        gh("pr", "comment", n, "--repo", repo, "--body",
           f"This approved PR conflicts with main{' in ' + ', '.join(files) if files else ''}, and it couldn't be resolved by "
           f"keeping both sides. It stays approved but can't merge until someone combines them: ask MARVIN to.")
        _mark_flagged(url, sha)
        print(f"{LOG_PREFIX} {repo}: approved PR #{n} still conflicts: {str(fix.get('reason', ''))[:200]}", file=sys.stderr)


def _requeue_conflicted_prs(repo: str) -> list[int]:
    """A PR that GitHub says CONFLICTS with its base can never be merged as it stands, and the first anyone
    learned was a human clicking Approve (finance-os #9, clarity #48). So the pipeline sends the ticket back
    by itself: label `needs-reengagement` + a comment saying why, and the existing sent-back loop rebuilds it
    on the current main. Tickets already sent back, protected by `pinned`/`held`, or with a person
    (ticket_policy.NEEDS_PERSON_LABELS) are left alone, except that an approved PR in the merge queue still gets its
    conflict repaired (_repair_approved), and before any other, since each scan has few repairs. Any
    gh failure just means 'try again next scan'. Review-findings PRs (draft PRs from code review rounds)
    are skipped and never sent back (they stay in draft until manually finished)."""
    def gh(*args):
        return subprocess.run(["gh", *args], capture_output=True, text=True, timeout=30)

    prs = gh("pr", "list", "--repo", repo, "--state", "open", "--limit", "100", "--json", "number,title,url,body,mergeable,headRefName,headRefOid,statusCheckRollup,labels")
    issues = gh("issue", "list", "--repo", repo, "--state", "open", "--limit", "1000", "--json", "number,labels")
    if prs.returncode != 0 or issues.returncode != 0:
        return []
    try:
        labels_of = {i["number"]: set(ticket_policy.label_names(i)) for i in json.loads(issues.stdout)}
        pr_list = json.loads(prs.stdout)
    except (ValueError, KeyError, TypeError):
        return []
    sent: list[int] = []
    approved = _approved_urls(repo)
    for pr in sorted(pr_list, key=lambda p: p.get("url") not in approved):   # stable: the approved ones first
        # Check for both "Closes" and "Part of" (review-findings PRs use "Part of")
        m_closes = _CLOSES.search(pr.get("body") or "")
        m_part_of = _PART_OF.search(pr.get("body") or "")

        # For review-findings PRs, only recognize "Part of", not "Closes"
        pr_labels = {l.get("name") for l in pr.get("labels", []) if isinstance(l, dict)}
        is_review_findings = REVIEW_FINDINGS_LABEL in pr_labels

        # A review-held draft says "Part of" (the ticket stays open until the finished PR merges); any other PR is
        # matched by "Closes" only, as before: a "Part of" PR is partial work, and sending its ticket back would rebuild
        # the whole ticket over it.
        m = m_part_of if is_review_findings else m_closes

        red = _failing_checks(pr.get("statusCheckRollup"))
        if pr.get("url") in approved and pr.get("mergeable") == "CONFLICTING" and not is_review_findings:
            ref = m_closes or m_part_of
            ticket = labels_of.get(int(ref.group(1)), set()) if ref else set()
            if (ticket | pr_labels) & HOLD_LABELS:
                continue
            if not m or ticket_policy.needs_person(ticket):
                _repair_approved(gh, repo, pr)
                continue
        if not m or not (pr.get("mergeable") == "CONFLICTING" or red):
            continue
        n = int(m.group(1))
        names = labels_of.get(n)
        if names is None or names & HOLD_LABELS or ticket_policy.needs_person(names):
            continue  # a person's: no send-back, no paid repair, no comment (#605: #81/#218 were re-sent every scan)

        if is_review_findings:
            # A review-held draft is never sent back for a rebuild (#1542): its finishing round fixes red checks along
            # with its findings. A conflict gets one cheap repair per pushed head, and a failure is reported once per
            # head (the #605 rule: never re-sent every scan), using the same record as hand-made PRs.
            if pr.get("mergeable") != "CONFLICTING":
                continue
            url, sha = pr.get("url") or f"{repo}#{pr['number']}", pr.get("headRefOid") or ""
            if _flagged_before(url, sha):
                continue
            fix = _try_conflict_repair(repo, pr)
            ts.record_stage(n, "gate", "passed" if fix["outcome"] == "repaired" else "failed",
                            detail=fix.get("detail", fix.get("reason", "")),
                            cost_usd=fix.get("cost_usd", 0.0), repo=repo)
            if fix["outcome"] == "repaired":
                gh("pr", "comment", str(pr["number"]), "--repo", repo, "--body",
                   f"Conflict with main resolved automatically: {fix.get('detail', '')} Rebased onto main and pushed.")
                print(f"{LOG_PREFIX} {repo}#{n}: review-findings PR #{pr['number']} conflict repaired", file=sys.stderr)
            elif fix["outcome"] != "later":   # "later": out of repair budget this scan, so try again next scan
                files = fix.get("files") or []
                gh("pr", "comment", str(pr["number"]), "--repo", repo, "--body",
                   f"This draft conflicts with main{' in ' + ', '.join(files) if files else ''}, and the conflict could not be "
                   f"resolved automatically. It is not rebuilt: rebase it onto main (or ask MARVIN to), and its next "
                   f"finishing round goes on from there.")
                _mark_flagged(url, sha)
            continue

        if "needs-reengagement" in names:
            # Already sent back, but its PR still conflicts: the rebuild hasn't happened (#257 sat 12 hours, still
            # claimed). A repair makes the rebuild unnecessary; anything else stays the sent-back loop's business.
            if not red and pr.get("mergeable") == "CONFLICTING":
                fix = _try_conflict_repair(repo, pr)
                ts.record_stage(n, "gate", "passed" if fix["outcome"] == "repaired" else "failed",
                               detail=fix.get("detail", fix.get("reason", "")),
                               cost_usd=fix.get("cost_usd", 0.0), repo=repo)
                if fix["outcome"] == "repaired":
                    gh("issue", "edit", str(n), "--repo", repo, "--remove-label", "needs-reengagement")
                    gh("issue", "comment", str(n), "--repo", repo, "--body",
                       f"PR #{pr['number']}'s {ticket_policy.REPAIRED_MARKER} and pushed, so no rebuild is needed: "
                       f"the sent-back flag is cleared and the PR is ready for review.")
                    print(f"{LOG_PREFIX} {repo}#{n}: sent-back PR #{pr['number']} repaired instead of rebuilt", file=sys.stderr)
            continue
        files: list[str] = []
        if not red:
            # A conflict: try the cheap fix first (2026-10-09, #314). Most are two PRs appending to the same file.
            fix = _try_conflict_repair(repo, pr)
            ts.record_stage(n, "gate", "passed" if fix["outcome"] == "repaired" else "failed",
                           detail=fix.get("detail", fix.get("reason", "")),
                           cost_usd=fix.get("cost_usd", 0.0), repo=repo)
            if fix["outcome"] == "repaired":
                gh("pr", "comment", str(pr["number"]), "--repo", repo, "--body",
                   f"Conflict with main resolved automatically: {fix.get('detail', '')} Rebased onto main and pushed; nothing was rebuilt.")
                print(f"{LOG_PREFIX} {repo}#{n}: PR #{pr['number']} conflict repaired ({fix.get('detail', '')})", file=sys.stderr)
                continue
            if fix["outcome"] == "later":
                continue  # out of repair budget this scan: try again next scan rather than rebuild
            files = fix.get("files") or []
            if not str(pr.get("headRefName", "")).startswith("pipeline/"):
                # Made by hand, not by the pipeline: an agent rebuild would replace someone's work. Flag it, once per commit.
                url, sha = pr.get("url") or f"{repo}#{pr['number']}", pr.get("headRefOid") or ""
                if not _flagged_before(url, sha):
                    gh("pr", "comment", str(pr["number"]), "--repo", repo, "--body",
                       f"This PR conflicts with main{' in ' + ', '.join(files) if files else ''}, and the conflict is a real one "
                       f"(the same existing lines changed on both sides), so it could not be resolved automatically. It was made "
                       f"by hand, so it is not sent for an agent rebuild: rebase it onto main, or ask MARVIN to.")
                    _mark_flagged(url, sha)
                continue
        if not _still_needs_sending_back(gh, repo, pr, red):
            print(f"{LOG_PREFIX} {repo}#{n}: PR #{pr['number']} changed since this scan listed it; not sent back", file=sys.stderr)
            continue
        # The claim from the run that raised this PR must go too: the dispatcher only takes tickets with no claim, so a
        # sent-back ticket that kept it would never be rebuilt (clarity-captions #51).
        edit_args = ["issue", "edit", str(n), "--repo", repo, "--add-label", "needs-reengagement"]
        for claim in sorted(l for l in names if l.startswith("claimed:")):
            edit_args += ["--remove-label", claim]
        add = gh(*edit_args)
        if add.returncode != 0:  # the label may not exist on this repo yet
            gh("label", "create", "needs-reengagement", "--repo", repo, "--color", "d93f0b", "--description", "Sent back: rebuild on the current base branch")
            add = gh(*edit_args)
        if add.returncode != 0:
            continue
        gh("issue", "comment", str(n), "--repo", repo, "--body",
           (f"PR #{pr['number']}'s GitHub checks failed: {', '.join(red)}. " if red else
            f"PR #{pr['number']} now conflicts with main{' in ' + ', '.join(files) if files else ''} (the same lines changed on both "
            f"sides, so it could not be resolved automatically). ") +
           f"{ticket_policy.SENT_BACK_MARKER} the pipeline will rebuild it on the current main and update the same PR.")
        print(f"{LOG_PREFIX} {repo}#{n}: PR #{pr['number']} {'failed its checks' if red else 'conflicts with main'}, sent back for rework", file=sys.stderr)
        sent.append(n)
    return sent


def _attempts(repo: str, number: int) -> int:
    """How many attempts at this ticket got as far as raising a PR. A claim that died earlier (a failed
    fetch, a missing tool) is not an attempt: those are the failure breaker's business, not this budget's."""
    stages = ts.read_stages(number, None if repo == REPO else repo)
    return sum(1 for e in stages if e.get("stage") == "done" and e.get("status") == "passed"
               and str(e.get("detail", "")).startswith("PR raised"))


def _evidence_facts(repo: str):
    """Git/PR facts for the pre-dispatch guard (ticket_evidence), or None if unreadable."""
    try:
        if repo == REPO:
            clone = str(Path.home() / ".agents")
        else:
            prof = pp.load_profile(repo)
            c = pp.resolve_clone(prof) if prof else None
            clone = str(c) if c else None
        return ticket_evidence.gather(repo, clone)
    except Exception as e:  # noqa: BLE001
        print(f"{LOG_PREFIX} evidence check failed for {repo}: {e}", file=sys.stderr)
        return None


CATALOG_REFRESH_TIMEOUT_S = 240


def _refresh_catalog(run=subprocess.run) -> None:
    # The hourly pipeline run also keeps the project catalog (and the master "Where things are"
    # doc built from it) current. Best effort: never let it block dispatch. It runs as a child process with a
    # time limit: in-process, on 2026-10-07 it blocked in opendir() on ~/Documents (a TCC prompt nobody can answer
    # on the headless mini) and hung the whole run for hours. A hang now costs one refresh; the last catalog stays.
    try:
        path = project_catalog.catalog_path()
        if not project_catalog.is_stale(path, 50 * 60):
            return
        out = run([sys.executable, str(Path(project_catalog.__file__)), "refresh"], capture_output=True, text=True,
                  timeout=CATALOG_REFRESH_TIMEOUT_S)
        tail = ((out.stdout or "") + (out.stderr or "")).strip().splitlines()[-1:] if out is not None else []
        print(f"{LOG_PREFIX} project catalog: " + (tail[0] if tail else "refreshed"), file=sys.stderr)
    except subprocess.TimeoutExpired:
        print(f"{LOG_PREFIX} project catalog: refresh timed out after {CATALOG_REFRESH_TIMEOUT_S}s, kept last good "
              "(on the mini usually a folder under ~/Documents waiting on macOS privacy permission)", file=sys.stderr)
    except Exception as e:  # noqa: BLE001
        print(f"{LOG_PREFIX} project catalog: {e}", file=sys.stderr)


def _budget_guard_pct() -> float:
    try:
        return float(json.loads((Path(__file__).resolve().parent.parent / "config" / "dispatch.json").read_text())
                     .get("guards", {}).get("min_github_budget_pct", 20))
    except (OSError, ValueError):
        return 20.0


def _refresh_onboarding_plans(budget=None, min_pct: float | None = None) -> str:
    """Every registered project, every hour (ADR 0058): re-plan it and apply the safe pieces (labels, board, a profile
    draft with dispatch off). Stands down when GitHub's budget is under the dispatch guard, since every repo costs calls.
    Best effort: never blocks dispatch. Returns what it did, for the run log."""
    budget = budget or _github_budget_pct
    min_pct = _budget_guard_pct() if min_pct is None else min_pct
    try:
        left = budget()
        if left is not None and left < min_pct:
            msg = f"skipped: GitHub budget {left:.0f}% < {min_pct:.0f}%"
        else:
            repos = [b["repo"] for b in board_registry.list_boards()]
            res = project_onboard.refresh_all_onboarding_plans(repos, apply_safe=True)
            msg = f"{len(res['ok'])} refreshed"
            if res.get("skipped"):
                msg += f", {len(res['skipped'])} skipped (unchanged since last plan)"
            if res["failed"]:
                msg += f", {len(res['failed'])} failed (kept last good, marked stale)"
            if res.get("applied"):
                msg += "; applied: " + ", ".join(f"{r.split('/')[-1]} ({', '.join(v)})" for r, v in res["applied"].items())
    except Exception as e:  # noqa: BLE001
        msg = f"error: {e}"
    print(f"{LOG_PREFIX} onboarding plans: {msg}", file=sys.stderr)
    return msg


def _run_ticket_agents(step, summary) -> None:
    """Prioritize / triage / stale-claim / refeed across every board repo (lib/ticket_agents.py), then
    note which projects have ready work this machine cannot execute yet. Best effort, and the agents
    only propose until their date (config/ticket_agents.json), so this never blocks dispatch."""
    try:
        cfg = ticket_agents.load_config()
        snap = ticket_agents.collect(ticket_agents.board_repos())
        executable = {REPO, *pp.runnable_repos()}
        live = _live_runs()
        res = ticket_agents.run(snap, ticket_agents._gh, cfg, datetime.now(timezone.utc),
                                in_flight=lambda repo: ticket_agents.in_flight_numbers(repo, snap),
                                due_for=ticket_agents.due_for_repo, executable=executable,
                                tags_state_path=ticket_agents.project_tagger.STATE_PATH,
                                report=lambda agent, detail: step(f"Ticket agents · {agent}", detail),
                                running=lambda repo: None if live is None else {n for r, n in live if r == repo})
        step("Ticket agents", f"{res['applied']} applied, {res['proposed']} proposed, {res['failed']} failed")
        _update_board_lifecycle(snap, step)
        _auto_merge_shadow(step)
        _auto_merge_execute(step)
        elsewhere = ticket_agents.ready_elsewhere(snap, executable)
        if elsewhere:
            def why(r):
                prof = None
                try:
                    prof = pp.load_profile(r)
                except ValueError:
                    pass
                if prof and prof.get("dispatch") == "on" and not prof.get("machines"):
                    return "not set up for agents: no machines listed"
                return "profile ready, dispatch is off" if prof else "no execution profile yet"
            step("Other projects", "ready for an agent but not dispatched: " + ", ".join(f"{r.split('/')[1]} {n} ({why(r)})" for r, n in elsewhere.items()))
    except Exception as e:  # noqa: BLE001
        print(f"{LOG_PREFIX} ticket agents: {e}", file=sys.stderr)
        step("Ticket agents", f"skipped: {e}")


def _live_runs() -> set[tuple[str, int]] | None:
    """(repo, number) of every ticket with a live run_ticket on any machine, or None when a machine couldn't be read:
    the dead-claim rule must never release a claim on a guess (#453)."""
    try:
        import running_tickets
        unreadable: list = []
        runs = running_tickets.current(unreadable)
        return None if unreadable else {(r["repo"], r["number"]) for r in runs}
    except Exception as e:  # noqa: BLE001
        print(f"{LOG_PREFIX} live runs unreadable: {e}", file=sys.stderr)
        return None


def _auto_merge_shadow(step) -> None:
    """ADR 0064 (#341): what auto-merge would do with each open PR, recorded until Gil switches it on. Only on the
    primary (marvin#1724): a standby's own copy went stale and made its session report nag after the switch-on."""
    try:
        import machine_profile
        if not machine_profile.is_primary():
            step("Auto-merge shadow", "skipped: only the primary Mac records it")
            return
        import auto_merge_shadow
        seen = auto_merge_shadow.run()
        would = sum(1 for s in seen if s["current"]["verdict"] == "auto")
        step("Auto-merge shadow", f"{len(seen)} open PR(s), {would} it would merge; {auto_merge_shadow.report()['line']}")
        import auto_merge_regression  # rung 3's own merge for known-incident regressions, shadow too (ADR 0064 amendment)
        auto_merge_regression.run()
    except Exception as e:  # noqa: BLE001 -- bookkeeping, never blocks dispatch
        print(f"{LOG_PREFIX} auto-merge shadow: {e}", file=sys.stderr)


def _auto_merge_execute(step, log_path: Path | None = None) -> None:
    """ADR 0064 (#343): queue the next fully eligible PR for auto-merge (lib/auto_merge_executor.py), in the background:
    a PR that is next in line answers only when its merge is done, and the scan never waits on a merge. The executor
    itself checks the switch, the primary, the queue and main. Best effort, never blocks dispatch."""
    log_path = log_path or Path.home() / ".claude" / "logs" / "auto-merge-executor.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "a") as log:
            subprocess.Popen([sys.executable, str(Path(__file__).with_name("auto_merge_executor.py")), "run"],
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        step("Auto-merge", f"executor started (log: {log_path})")
    except Exception as e:  # noqa: BLE001
        print(f"{LOG_PREFIX} auto-merge executor not started: {e}", file=sys.stderr)


def _update_board_lifecycle(snap, step) -> None:
    """ADR 0060: a board with nothing open, quiet 14 days, is finished (shown archived); new work reopens it."""
    try:
        out = board_registry.update_lifecycle(snap, lambda r: board_registry.last_activity_gh(r, ticket_agents._gh),
                                              datetime.now(timezone.utc))
        if out["finished"] or out["reopened"]:
            step("Board lifecycle", "; ".join(x for x in (
                "archived " + ", ".join(r.split("/")[1] for r in out["finished"]) if out["finished"] else "",
                "reopened " + ", ".join(r.split("/")[1] for r in out["reopened"]) if out["reopened"] else "") if x))
    except Exception as e:  # noqa: BLE001 -- bookkeeping, never blocks dispatch
        print(f"{LOG_PREFIX} board lifecycle: {e}", file=sys.stderr)


def _active_project_repos() -> list[str]:
    """Repos of the catalog's active and recent projects: each deserves a board even before its first ticket."""
    try:
        cat = project_catalog.read_catalog(project_catalog.catalog_path()) or {}
        return [p["repo"] for p in cat.get("projects", []) if p.get("repo") and p.get("status") in ("active", "recent")]
    except Exception:  # noqa: BLE001
        return []


def _discover_boards() -> list[str]:
    return board_registry.discover(REPO.split("/")[0], extra_repos=_active_project_repos())


def _ensure_board(repo: str = REPO) -> None:
    # MARVIN starting work on a project creates its dashboard board. Best
    # effort: a registry problem must never block or undo a claim.
    try:
        board_registry.ensure_board(repo)
    except Exception as e:  # noqa: BLE001
        print(f"{LOG_PREFIX} board registry: {e}", file=sys.stderr)


def _claim(issue_number: int, label: str, title: str = "", repo: str = REPO, run_id: str | None = None) -> bool:
    cmd = ["gh", "issue", "edit", str(issue_number), "--repo", repo, "--add-label", f"claimed:{label}"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if proc.returncode != 0 and "not found" in (proc.stderr or "").lower():
        # First claim in a project that has never had this machine's claim label: create it, then retry
        # (marvin's repo already has them, which is why this only shows up for other projects).
        subprocess.run(["gh", "label", "create", f"claimed:{label}", "--repo", repo, "--color", "5319E7",
                        "--description", "Being worked on by this machine's ticket pipeline"],
                       capture_output=True, text=True, timeout=15)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    if proc.returncode != 0:
        print(f"{LOG_PREFIX} failed to claim #{issue_number}: {proc.stderr[:300]}", file=sys.stderr)
        return False
    if not _claim_is_ours_alone(issue_number, label, repo):
        return False
    # title threaded through from main()'s own GitHub fetch -- the one
    # place in this flow that already has it, so the Activity tab never
    # has to show a bare number (feedback, 2026-10-01).
    ts.record_stage(issue_number, "claimed", "started", f"claimed:{label}", title=title or None, run_id=run_id,
                    **({"repo": repo} if repo != REPO else {}))
    _ensure_board(repo)
    return True


def _claim_is_ours_alone(issue_number: int, label: str, repo: str) -> bool:
    """Re-read the labels after adding ours. Another scanner's claim there means two scanners raced for this ticket
    (the standby taking over from a paused primary, or handing back, marvin#458): back off and remove ours. Each
    scanner adds before it reads, so whichever reads second always sees the first: at most one keeps the ticket, and
    when both see each other both back off and the next scan retries. A failed read keeps the claim (the behavior
    before this check): the check narrows the handover race, it must not stop dispatch on a GitHub hiccup."""
    view = subprocess.run(["gh", "issue", "view", str(issue_number), "--repo", repo, "--json", "labels"],
                          capture_output=True, text=True, timeout=15)
    try:
        if view.returncode != 0:
            raise ValueError(view.stderr[:200])
        names = {l["name"] for l in json.loads(view.stdout)["labels"]}
    except (ValueError, KeyError, TypeError) as exc:
        print(f"{LOG_PREFIX} could not verify the claim on #{issue_number} ({exc}); keeping it", file=sys.stderr)
        return True
    others = sorted(n for n in names if n.startswith("claimed:") and n != f"claimed:{label}")
    if not others:
        return True
    print(f"{LOG_PREFIX} #{issue_number} is also claimed by {', '.join(others)}: backing off", file=sys.stderr)
    subprocess.run(["gh", "issue", "edit", str(issue_number), "--repo", repo, "--remove-label", f"claimed:{label}"],
                   capture_output=True, text=True, timeout=15)
    return False


def _release(issue_number: int, label: str, repo: str = REPO, run_id: str | None = None) -> None:
    if run_id is not None:
        owner = ts.claim_owner(issue_number, None if repo == REPO else repo)
        if owner is not None and owner != run_id:
            print(f"{LOG_PREFIX} skipping release of #{issue_number}: claim owned by {owner[:8]}, this run is {run_id[:8]}", file=sys.stderr)
            return
    subprocess.run(
        ["gh", "issue", "edit", str(issue_number), "--repo", repo, "--remove-label", f"claimed:{label}"],
        capture_output=True, text=True, timeout=15,
    )


def _build_wrapper_command(issue_number: int, repo: str = REPO, run_id: str = "") -> str:
    """run_ticket.py handles worktree creation (from origin/main, not
    whatever ~/.agents happens to be checked out to) internally via
    execute_ticket -- no git checkout/branch dance needed here, unlike
    the pre-#95 raw-prompt dispatch this replaced. Another project's ticket is named
    `owner/repo#n` and gets its own log file. run_id is threaded through
    the environment so run_ticket.py can check it on release."""
    import host_os
    if repo == REPO:
        cmd = (
            f"MARVIN_RUN_ID={run_id} {VENV_PYTHON} {RUN_TICKET_SCRIPT} {issue_number} "
            f"> ~/dispatch_issue{issue_number}.log 2>&1"
        )
    else:
        slug = repo.split("/")[-1].lower()
        cmd = (
            f"MARVIN_RUN_ID={run_id} {VENV_PYTHON} {RUN_TICKET_SCRIPT} {repo}#{issue_number} "
            f"> ~/dispatch_{slug}_issue{issue_number}.log 2>&1"
        )
    return host_os.low_priority_shell_wrapper(cmd)


def _due_for(repo: str) -> dict | None:
    """The project's deadline, from the shared catalog overrides (the same source the ticket agents and the dashboard read)."""
    import ticket_agents
    return ticket_agents.due_for_repo(repo)


def _score_ready(ready: list[dict], issues: list[dict], open_numbers: set[int], repo: str) -> None:
    """Stamp each ready ticket with its urgency score (what it unblocks, its project's deadline, type, age), so ordering within
    a repo and across repos weighs deadlines (ADR 0047). An unreadable deadline must not stall dispatch: score without it."""
    try:
        due = _due_for(repo)
    except Exception:  # noqa: BLE001
        due = None
    blocks: dict[int, int] = {}
    for i in issues:
        for b in ticket_policy.open_blockers(i, open_numbers):
            blocks[b] = blocks.get(b, 0) + 1
    now = datetime.now(timezone.utc)
    for i in ready:
        i["_score"] = ticket_policy.score_ticket(i, blocks.get(i["number"], 0), due, now)[0]


def _order_key(ticket: dict) -> tuple:
    """A main-red ticket (lib/main_red.py) first of all, then the owner's answers to build (owner_decisions.py).
    Then finishing tickets (review-findings, needs-reengagement, findings-pending: already invested in).
    Then by priority tier; within a tier a labelled ticket first, then bugs (#237), then the urgency score, then age."""
    rank = ticket_policy.priority_rank(ticket)
    labelled = rank is not None  # a label someone set beats the same tier earned by score alone
    if rank is None:
        rank = ticket_policy.PRIORITY_LABELS.index(ticket_policy.priority_for(ticket["_score"])) if "_score" in ticket else UNSCORED_RANK
    names = ticket_policy.label_names(ticket)
    is_bug = "bug" in names
    is_finishing = ticket.get("_finishing") is not None
    answers = "owner-decisions" in names
    # Order: main-red, owner-decisions, finishing, priority rank, labelled, bugs (#237, ADR 0054), urgency, age, number
    return ("main-red" not in names, not answers, not is_finishing, rank, not labelled, not is_bug,
            -ticket.get("_score", 0.0), ticket["createdAt"], ticket["number"])


def _retry_not_before(repo: str, ticket: dict, now: datetime | None = None) -> datetime | None:
    """When a ticket whose last run failed may run again (the retry time its failure comment carries, ticket_policy),
    or None. Only a ticket updated within the longest possible wait can carry one, so older tickets cost no call.
    Unreadable comments never block a dispatch."""
    now = now or datetime.now(timezone.utc)
    updated = ticket_policy._parse(ticket.get("updatedAt"))
    if updated is not None and (now - updated).total_seconds() > ticket_policy.RETRY_HORIZON_S:
        return None
    try:
        proc = subprocess.run(["gh", "issue", "view", str(ticket["number"]), "--repo", repo, "--json", "comments"],
                              capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            return None
        nb = ticket_policy.retry_not_before(json.loads(proc.stdout).get("comments"), now)
    except Exception:  # noqa: BLE001
        return None
    return nb if nb is not None and nb > now else None


def _flag_busy() -> bool:
    try:
        from task_dispatch import _read_local_dispatch_state
        return bool(_read_local_dispatch_state().get("busy"))
    except Exception:  # noqa: BLE001
        return True


def _ticket_process_alive() -> bool:
    """Is a ticket actually being worked on right now? The dispatch-state flag is one shared boolean that the
    first of two overlapping runs to finish clears while the other is still going, so it alone can say
    "idle" mid-ticket. A live run_ticket process cannot lie."""
    try:
        return subprocess.run(["pgrep", "-f", "lib/run_ticket.py"], capture_output=True, text=True, timeout=10).returncode == 0
    except Exception:  # noqa: BLE001 -- cannot tell: assume busy (a missed scan is cheap, a double run is not)
        return True


def _local_busy() -> bool:
    return _flag_busy() or _ticket_process_alive()


def _local_slots_used() -> int:
    """How many tickets are running on THIS machine: live run_ticket processes (the shared busy flag cannot count, and the
    first of two overlapping runs to finish clears it). Unreadable means "as many as the flag says", never zero."""
    try:
        p = subprocess.run(["pgrep", "-f", "lib/run_ticket.py"], capture_output=True, text=True, timeout=10)
        n = len([l for l in p.stdout.splitlines() if l.strip()]) if p.returncode == 0 else 0
    except Exception:  # noqa: BLE001
        n = 0
    return max(n, 1 if _flag_busy() else 0)


def _remote_macs() -> list[str]:
    """The other Macs that run tickets on their host (the box builds inside VMs, so it is not one of them)."""
    import task_dispatch
    return [d for d in task_dispatch.remote_devices() if d != "mac-mini-2012"]


def _remote_reads() -> tuple[dict[str, int], dict[str, float]]:
    """Live tickets and free disk (GB) per other Mac, from ONE ssh each (its process table and `df`, #1474, #960). A
    Mac that can't be read is left out of both, so the selector refuses it instead of counting it as free."""
    unreadable: list[str] = []
    disk: dict[str, float] = {}
    try:
        import running_tickets
        runs = running_tickets.current(unreadable, disk=disk)
    except Exception:  # noqa: BLE001
        return {}, {}
    out = {m: 0 for m in _remote_macs() if m not in unreadable}
    for t in runs:
        if t["machine"] in out:
            out[t["machine"]] += 1
    return out, {m: gb for m, gb in disk.items() if m in out}


def _remote_slots_used() -> dict[str, int]:
    """Live tickets per other Mac (see _remote_reads)."""
    return _remote_reads()[0]


def _free_disk_gb() -> float | None:
    try:
        import shutil
        return shutil.disk_usage(Path.home()).free / 1e9
    except OSError:
        return None


def _github_budget_pct() -> float | None:
    """Percent of this hour's GitHub allowance left; None when it cannot be read (an unreadable guard never blocks)."""
    try:
        import health_checks
        b = health_checks._read_github_budget()
        return 100.0 * int(b["remaining"]) / int(b["limit"])
    except Exception:  # noqa: BLE001
        return None


def _inflight_by_repo(repos) -> dict[str, int]:
    """Tickets being worked on right now, per project, on every reachable machine (live run_ticket processes). A claim label
    is NOT this: it stays until the PR merges, so tickets waiting in review made the limit look full (found 2026-10-07)."""
    out = {r: 0 for r in repos}
    try:
        import running_tickets
        for t in running_tickets.current():
            out[t["repo"]] = out.get(t["repo"], 0) + 1
    except Exception:  # noqa: BLE001 -- unreadable: count nothing, the per-machine slot check still holds
        pass
    return out


def _machine_registry() -> dict:
    import task_dispatch
    return task_dispatch._candidates()


def _credit_readiness(settings: dict) -> dict[str, bool]:
    """{machine: its API credit can take a build}, asked only of machines with credit slots. Anything that can't be
    asked counts as not ready: the plan's slots only, never extra builds on a guess (#849)."""
    want = [m for m, n in settings.get("credit_slots", {}).items() if n]
    if not want:
        return {}
    try:
        registry = _machine_registry()
    except Exception:  # noqa: BLE001
        return {m: False for m in want}
    out = {}
    for m in want:
        info = registry.get(m) or {}
        try:
            if info.get("is_self"):
                out[m] = bool(dispatch_concurrency.credit_ready_local())
            else:
                host = info.get("tailscale_hostname")
                out[m] = bool(host and dispatch_concurrency.credit_ready_remote(host))
        except Exception:  # noqa: BLE001
            out[m] = False
    return out


def _select_for_profile(profile: dict, settings: dict | None = None, taken: dict | None = None,
                        local_base: int = 0, refusals: list | None = None, exclude: set[str] | None = None):
    """A machine the profile allows, that is free, and (if it is this one) has the tools its required
    checks need. Other machines are trusted to be what the profile says they are; a ticket that proves
    otherwise is released without blame (run_ticket's EnvMissing path).

    With parallel dispatch on (`settings["parallel"]`), "free" means a slot under the machine's effective limit, counting
    what this scan already started (`taken`) on top of `local_base` running here, and the guard rails must pass; a guard's
    reason goes into `refusals`, and of the machines that pass the one with the fewest tickets running wins (profile order on ties). The other machine counts as one slot until ticket #193 gives it per-task records."""
    parallel = bool(settings and settings.get("parallel"))
    taken = taken if taken is not None else {}
    exclude = exclude if exclude is not None else set()
    viable: list[tuple[int, tuple]] = []
    for device in profile.get("machines", []):
        if device in exclude:
            continue
        # Parallel: a remote Mac's live tickets are counted against its slots below, so its single busy flag is skipped (#1474).
        selected = select_machine(device, ignore_busy=True) if parallel else select_machine(device)
        if selected is None:
            if refusals is not None:
                refusals.append(f"{device} not available (select_machine returned None)")
            continue
        is_self = bool(selected[1].get("is_self"))
        if is_self:
            # An explicit target skips the busy check for THIS machine (select_machine only checks other
            # machines then), so check it here: never start a second ticket on top of a running one.
            if not parallel and _local_busy():
                if refusals is not None:
                    refusals.append(f"{device} is busy running a ticket")
                continue
            if pp.missing_here(profile):
                if refusals is not None:
                    refusals.append(f"{device} lacks tools the project needs: {'; '.join(pp.missing_here(profile))}")
                continue
        if parallel:
            live = local_base if is_self else 0
            remote = settings.get("remote_used")
            if not is_self and remote is not None:
                if device not in remote:   # its process table couldn't be read: never assume it is free
                    if refusals is not None:
                        refusals.append(f"{device}: couldn't read what it is running")
                    continue
                live = remote[device]
            used = live + taken.get(device, 0)
            ok, why = dispatch_concurrency.can_start_another(
                device, settings, slots_in_use=lambda m, used=used: used,
                credit_ready=lambda m: settings.get("credit_ready", {}).get(m, False),
                disk_free_gb=lambda m, s=is_self: _free_disk_gb() if s else settings.get("remote_disk_gb", {}).get(m),
                github_budget_pct=_github_budget_pct,
                breaker_tripped=lambda: [],   # a tripped breaker already removed that project from this scan
                missing_tools=lambda m: [])
            if not ok:
                if refusals is not None:
                    refusals.append(why)
                continue
            viable.append((used, selected))   # parallel: spread the load, the idlest machine first
            continue
        return selected
    return min(viable, key=lambda v: v[0])[1] if viable else None   # min keeps the profile's order on ties


def main() -> None:
    import failure_detail
    failure_detail.stamp_stderr()      # ticket-pipeline-error.log lines start with when (#240)
    dry_run = "--dry-run" in sys.argv
    if dry_run:  # a preview records nothing
        _scan(lambda *a, **k: None, dry_run=True)
        return
    import job_events
    import machine_profile
    import scanner_role
    go, why = scanner_role.should_scan()   # primary/standby: the standby only scans when the primary has gone quiet
    if not go:
        print(f"{LOG_PREFIX} not scanning ({why})", file=sys.stderr)
        return
    print(f"{LOG_PREFIX} scanning ({why})", file=sys.stderr)
    with job_events.job_run("ticket-pipeline", "Ticket pipeline (hourly scan)") as run:
        with _scan_lock() as acquired:
            if not acquired:
                print(f"{LOG_PREFIX} skipped: another scan is running, it covers this one", file=sys.stderr)
                run.step("Skipped", "another scan is still running; this one would act on the same tickets")
                return
            paused = _scan(run, dry_run=False)
    # A scan paused for stale code says so, so the standby takes over while this Mac is fixed (marvin#458).
    scanner_role.write_heartbeat(machine_profile.registry_id(), paused=paused)


def _code_pause(step, summary) -> str | None:
    """marvin#458: refuse to start anything while this Mac's own pipeline code is stale or its code sync is stuck
    (failure_breaker.code_freshness). Runs first, before anything that changes GitHub: stale code also decides which
    PRs to send back and what the ticket agents apply. Runs already in flight are left alone; the conflict is never
    touched. Health's pipeline:breaker card shows the same live reading red, and both clear once the checkout
    catches up. Unknown fails open with a warning (see code_freshness)."""
    fresh = failure_breaker.code_freshness()
    trip = failure_breaker.code_trip(freshness=fresh)
    if trip:
        print(f"{LOG_PREFIX} dispatch PAUSED on stale code: {trip['fix']}", file=sys.stderr)
        step("Code freshness", f"PAUSED: {trip['fix']}")
        summary("dispatch paused: stale code on this Mac (" + trip["fix"].split(": ", 1)[0].removeprefix("this Mac's ") + ")")
        return trip["fix"]
    if fresh["state"] == "unknown":
        print(f"{LOG_PREFIX} WARNING: can't tell whether this Mac's code is current ({fresh['detail']}); dispatching anyway",
              file=sys.stderr)
        step("Code freshness", f"unknown, dispatching anyway: {fresh['detail']}")
        return None
    step("Code freshness", f"current: {fresh['detail']}")
    return None


def _scan(run, dry_run: bool) -> str | None:
    """One scan. `run` is the job's run log (job_events): each phase is reported so the
    dashboard's Activity tab can show where this hourly job is and what it decided."""
    step = run.step if hasattr(run, "step") else run
    summary = run.summary if hasattr(run, "summary") else (lambda *a: None)
    fail = run.fail if hasattr(run, "fail") else (lambda *a: None)
    block = run.block if hasattr(run, "block") else (lambda *a: None)
    # Clear spec recheck verdict cache (cached per scan to avoid re-judging stale tickets)
    import spec_recheck
    spec_recheck.clear_cache()

    paused = _code_pause(step, summary)
    if paused:
        return paused   # main() puts it in the heartbeat: the standby scans while this Mac is fixed

    # Hourly run doubles as board discovery, before any early return below, so a
    # project set up anywhere gets its dashboard board without being asked for.
    if not dry_run:
        step("Board discovery")
        added = _discover_boards()
        for repo in added:
            print(f"{LOG_PREFIX} registered dashboard board for {repo}", file=sys.stderr)
        step("Board discovery", f"{len(added)} new" if added else "no new projects")
        step("Onboarding plans", _refresh_onboarding_plans())
        step("Project catalog", "refresh if older than 50 min")
        _refresh_catalog()
        _run_ticket_agents(step, summary)

    if not dry_run:
        _background_checks()
        step("Conflicted PRs", "sending back PRs that no longer merge")
        sent = _requeue_all([REPO, *pp.runnable_repos()])
        step("Conflicted PRs", ", ".join(sent) + " sent back" if sent else "none")
        step("Owner decisions", "PRs whose owner decisions went unanswered (#607)")
        step("Owner decisions", _owner_decisions())
        step("Parked choices", "choices parked on the owner whose review-by passed (#1222)")
        step("Parked choices", _parked())
        step("Box settle retry", "box-build settles GitHub refused earlier, retried until they land (#1486)")
        step("Box settle retry", _retry_box_settles())

    # Cross-ticket circuit breaker, per project: the same failure across different tickets of one
    # project means ITS environment is broken, not the tickets -- stop feeding that project more
    # (each would just burn its own strikes) until a success or a manual clear. The others carry on.
    step("Circuit breaker")
    trips = failure_breaker.tripped()
    if trips:
        for t in trips:
            print(f"{LOG_PREFIX} dispatch PAUSED by circuit breaker ({t.get('project', REPO)}): {t['signature']} failed across "
                  f"tickets {t['tickets']} (since {t['first_seen']}); e.g. {t['example'][:140]}. "
                  f"Fix the cause, then `failure_breaker.py clear`.", file=sys.stderr)
        step("Circuit breaker", "TRIPPED: " + "; ".join(f"{t.get('project', REPO).split('/')[-1]} {t['signature']}" for t in trips))
    else:
        step("Circuit breaker", "clear")
    paused = {t.get("project", REPO) for t in trips}
    # A profile with dispatch on but no machines can never run: Health says so once (profile:no-machines), instead of
    # this scan logging "no suitable machine" for each of its tickets every hour (132 times each by 10-21).
    repos = [r for r in [REPO, *pp.runnable_repos()] if r not in paused]
    breaker_tripped = bool(trips)

    settings = dispatch_concurrency.load()
    parallel = bool(settings["parallel"])
    if parallel:
        # Plan first (#849): each Mac's credit slots open on top of its plan slots only while its credit is ready, and
        # the scan-wide and per-project caps grow by the same number, or the extra slots could never fill.
        ready = _credit_readiness(settings)
        extra = sum(n for m, n in settings.get("credit_slots", {}).items() if ready.get(m))
        settings = {**settings, "credit_ready": ready, "max_total": settings["max_total"] + extra,
                    "max_per_project": settings["max_per_project"] + extra}
    step("Scanning tickets", ", ".join(r.split("/")[-1] for r in repos) + ": ready-for-agent, unclaimed, unblocked")
    pools: dict[str, list] = {}
    _UNREADABLE.clear()
    _SCAN_ISSUES_CACHE.clear()  # Fresh cache for this scan
    for r in repos:
        ready = _unclaimed_ready_tickets() if r == REPO else _unclaimed_ready_tickets(repo=r)
        if ready:
            pools[r] = list(ready)
    if not dry_run:
        shipped = [f"{r.split('/')[-1]}#{n}" for r in repos for n in _close_shipped(r)]
        if shipped:
            step("Shipped tickets", "closed (merged from their pipeline branch): " + ", ".join(shipped))

    if not repos:
        summary("dispatch paused by the circuit breaker")
        return

    if _UNREADABLE and pools:
        print(f"{LOG_PREFIX} couldn't read {', '.join(_UNREADABLE)}; dispatching from the rest", file=sys.stderr)
    if not pools:
        verdict = queue_summary(pools, _UNREADABLE)
        print(f"{LOG_PREFIX} {verdict}", file=sys.stderr)
        step("Scanning tickets", "unknown: GitHub unreadable" if _UNREADABLE else "none ready")
        # If the breaker is tripped, report that even if there are no ready tickets in dispatchable repos.
        if breaker_tripped:
            summary("Pipeline stopped by circuit breaker; no ready tickets elsewhere")
        else:
            summary("no ready tickets")
        return

    inflight = _inflight_by_repo(repos) if parallel else {}
    local_base = _local_slots_used() if parallel else 0
    if parallel:
        remote_used, remote_disk = _remote_reads()   # one ssh per remote Mac gives both (#960 review)
        settings = {**settings, "remote_used": remote_used, "remote_disk_gb": remote_disk}
    taken: dict[str, int] = {}
    started_by_repo: dict[str, int] = {}
    skipped: set[str] = set()
    started = 0
    refusals: list[str] = []
    ready_total = sum(len(p) for p in pools.values())
    while True:
        running = sum(inflight.values()) + started
        if parallel and running >= settings["max_total"]:
            if started == 0:
                step("Choosing a machine", f"{running} running, the limit is {settings['max_total']} at once")
            break
        candidates = [(r, pool[0]) for r, pool in pools.items()
                      if pool and r not in skipped
                      and (not parallel or inflight.get(r, 0) + started_by_repo.get(r, 0) < settings["max_per_project"])]
        if not candidates:
            break
        repo, ticket = min(candidates, key=lambda c: _order_key(c[1]))
        outcome = _dispatch_one(repo, ticket, ready_total, step, summary, fail, dry_run, settings, taken, local_base, refusals)
        if outcome in ("backoff", "superseded"):
            pools[repo].pop(0)          # waiting/held: the next ticket may still run, in any mode
            continue
        if outcome in ("no-machine", "memory"):
            # No Mac can take this project's first ticket, but the box may take a later Linux-safe one: without this the
            # box was only ever asked about queue heads, and built nothing while the Macs were busy (2026-11-12).
            later = _box_fallback(repo, pools[repo][1:], settings, step, summary, fail, dry_run)
            if later is not None:
                started += 1
                started_by_repo[repo] = started_by_repo.get(repo, 0) + 1
                pools[repo].remove(later)
                if not parallel or dry_run:
                    break
                continue
        if outcome == "started":
            started += 1
            started_by_repo[repo] = started_by_repo.get(repo, 0) + 1
            pools[repo].pop(0)
        else:
            skipped.add(repo)           # no machine, or the claim/dispatch failed: another project may still fit
        if not parallel or dry_run:
            break                        # off: one ticket per scan, exactly as before
    if parallel and refusals and not started:
        step("Choosing a machine", "; ".join(dict.fromkeys(refusals)))
    if not started and not dry_run:
        why = _stall_reason(ready_total, refusals, repos, inflight if parallel else None, local_base, parallel)
        if why:
            block(why)


def _stall_reason(ready_total: int, refusals: list[str], repos, inflight: dict | None, local_base: int,
                  parallel: bool) -> str | None:
    """Why this scan is blocked, or None (marvin#1421). Blocked = tickets were ready, none started, and nothing is being
    built anywhere: a busy machine is progress, not a stall. Can't tell whether anything runs: None, never a false alarm.
    The health check pipeline:stalled turns two blocked scans in a row into one alert."""
    if ready_total <= 0:
        return None
    try:
        counts = inflight if inflight is not None else _inflight_by_repo(repos)
        if sum(counts.values()) or local_base or (not parallel and _local_busy()):
            return None
        import box_build
        if box_build.running():
            return None
    except Exception:  # noqa: BLE001
        return None
    why = "; ".join(dict.fromkeys(refusals)) or "every ready ticket is waiting out a retry or has no machine listed"
    return f"{ready_total} ready, none started: {why}"


def _dispatch_one(repo, ticket, ready_total, step, summary, fail, dry_run, settings, taken, local_base, refusals) -> str:
    """Claim one ticket and dispatch it. Returns "started", "backoff", "no-machine", "memory", "superseded" or "failed"."""
    other = repo != REPO
    issue_number = ticket["number"]
    where = f"{repo.split('/')[-1]} " if other else ""
    not_before = _retry_not_before(repo, ticket)
    if not_before is not None:
        step("Scanning tickets", f"{where}#{issue_number} waits until {not_before.strftime('%H:%M UTC')} after a failed run")
        return "backoff"
    # Pre-dispatch spec recheck: if ticket is stale, check if it's superseded (ADR 0086)
    if not dry_run:
        import spec_recheck
        now = datetime.now(timezone.utc)
        if spec_recheck.is_stale(ticket, now):
            # The list _unclaimed_ready_tickets stamped with _finishing this scan: never a fresh call, whose unstamped
            # dicts made the filter below always empty, so the recheck never ran (#1544 review)
            candidates = _SCAN_ISSUES_CACHE.get(repo)
            if candidates:
                # Candidates: any finishing ticket that's not this one (more likely to supersede than owner-decisions only)
                high_priority = [c for c in candidates if c["number"] != issue_number and
                                c.get("_finishing") is not None][:10]
                if high_priority:
                    result = spec_recheck.check(ticket, high_priority)
                    if result and result.get("verdict") == "supersede":
                        # Hand to a person instead of dispatching (mirror _park_stuck_ticket)
                        repo_part = repo if repo != REPO else ""
                        add_labels = ["needs-info"]
                        for lbl in add_labels:
                            subprocess.run(["gh", "issue", "edit", str(issue_number), *(["--repo", repo_part] if repo_part else []),
                                           "--add-label", lbl],
                                          capture_output=True, text=True, timeout=15, check=False)
                        subprocess.run(["gh", "issue", "edit", str(issue_number), *(["--repo", repo_part] if repo_part else []),
                                       "--remove-label", "ready-for-agent"],
                                      capture_output=True, text=True, timeout=15, check=False)
                        body = (f"Spec recheck: This ticket appears to be superseded. {result.get('reason', '')} "
                               f"To proceed with this ticket anyway, remove `needs-info` and add `ready-for-agent`. "
                               f"{ticket_policy.HANDOFF_MARKER}")
                        subprocess.run(["gh", "issue", "comment", str(issue_number),
                                       *(["--repo", repo_part] if repo_part else []), "--body", body],
                                      capture_output=True, text=True, timeout=15, check=False)
                        step("Scanning tickets", f"{where}#{issue_number} held for review: spec may be superseded")
                        return "superseded"
    step("Scanning tickets", f"{ready_total} ready; next is {where}#{issue_number} {ticket['title']}")

    box_ok, box_why = _box_route(repo, ticket, settings)
    if box_ok:
        return _dispatch_to_box(repo, ticket, step, summary, fail, dry_run)
    if box_why and box_why.startswith(f"#{issue_number} "):
        print(f"{LOG_PREFIX} {where}#{issue_number}: not a box build: {box_why}", file=sys.stderr)

    profile = pp.load_profile(repo) if other else None
    step("Choosing a machine")
    mine = len(refusals)

    tried: set[str] = set()
    max_iterations = len(profile.get("machines", [])) + 1 if other else len(MARVIN_MACHINES) + 1
    device_id = None
    any_memory_held = False

    for _iteration in range(max_iterations):
        selected = _select_for_profile(profile if other else {"machines": list(MARVIN_MACHINES)}, settings, taken, local_base, refusals, exclude=tried)
        if selected is None:
            break

        device_id, _info = selected

        if _info.get("is_self"):
            # marvin#845: before the claim, so a ticket that waits for memory stays unclaimed and ready. The queued item is
            # this scan, run again when macOS reports pressure back at normal; nothing running is stopped.
            import memory_guard
            held = memory_guard.guard(f"{where}#{issue_number}", None if dry_run else [sys.executable, str(Path(__file__).resolve())],
                                      str(Path(__file__).resolve().parents[1]), key="ticket-pipeline")
            if not held["ok"]:
                # Memory guard rejected this machine, add to tried and retry
                any_memory_held = True
                if refusals is not None:
                    refusals.append(held["message"])
                tried.add(device_id)
                device_id = None
                continue

        # Success: we have a valid device_id that passed memory guard if needed
        break

    if device_id is None:
        print(f"{LOG_PREFIX} {where}#{issue_number} ready but no {'suitable ' if other else ''}machine currently available", file=sys.stderr)
        why_parts = dict.fromkeys(refusals[mine:])
        why = "; ".join(why_parts)
        step("Choosing a machine", why or ("none available" if not other else f"none free that can run {repo.split('/')[-1]} ({', '.join(profile.get('machines', [])) or 'no machines listed'})"))
        summary(f"{where}#{issue_number} {ticket['title']} is ready but no suitable machine is available")

        # Determine if the failure was due to memory guard
        if any_memory_held:
            return "memory"
        return "no-machine"

    claim_label = _label_for_device(device_id)
    step("Choosing a machine", device_id)

    if dry_run:
        print(f"{LOG_PREFIX} [dry-run] would claim {where}#{issue_number} ({ticket['title']}) "
              f"and dispatch to {device_id} as claimed:{claim_label}", file=sys.stderr)
        return "started"

    run_id = uuid.uuid4().hex[:12]
    step("Claiming ticket", f"{where}#{issue_number} {ticket['title']}")
    claimed = _claim(issue_number, claim_label, title=ticket["title"], run_id=run_id, **({"repo": repo} if other else {}))
    if not claimed:
        fail(f"could not claim {where}#{issue_number}")
        return "failed"

    command = _build_wrapper_command(issue_number, repo, run_id) if other else _build_wrapper_command(issue_number, repo=REPO, run_id=run_id)

    step("Dispatching", f"to {device_id}")
    label = f"ticket {repo}#{issue_number}: {ticket['title'][:40]}" if other else f"ticket #{issue_number}: {ticket['title'][:40]}"
    # Parallel: the selector already counted this Mac's live tickets against its slots, so the dispatch must not be
    # refused by the Mac's single busy flag (#1474).
    result = dispatch(command, target=device_id, mode="async", task_label=label,
                     ticket=str(issue_number), repo=repo if other else REPO,
                     **({"ignore_busy": True} if settings and settings.get("parallel") else {}))
    if result.ok:
        taken[device_id] = taken.get(device_id, 0) + 1
        print(f"{LOG_PREFIX} dispatched {where}#{issue_number} to {device_id}", file=sys.stderr)
        summary(f"dispatched {where}#{issue_number} {ticket['title']} to {device_id}")
        return "started"
    print(f"{LOG_PREFIX} dispatch failed for {where}#{issue_number}: {result.error} -- releasing claim", file=sys.stderr)
    _release(issue_number, claim_label, repo, run_id) if other else _release(issue_number, claim_label, REPO, run_id)
    fail(f"dispatch of {where}#{issue_number} to {device_id} failed: {result.error}")
    return "failed"


def _box_route(repo: str, ticket: dict, settings: dict) -> tuple[bool, str | None]:
    """Should this ticket be built in a VM on mac-mini-2012 (lib/box_build.py, marvin #951)? Any error means no."""
    try:
        import box_build
        return box_build.routes(repo, ticket, settings or {})
    except Exception as exc:  # noqa: BLE001 -- the box lane is extra: it must never stop the Macs' dispatch
        return False, f"box routing failed: {exc}"


def _box_fallback(repo, rest, settings, step, summary, fail, dry_run) -> dict | None:
    """The first ticket in `rest` (queue order) the box builds now, dispatched; None when there is none. Tickets are
    asked about in order (via _box_route), which now auto-decides linux-safety from text when no label is present.
    A refusal that isn't about the ticket itself (box offline, slot taken, lane resting) ends the search: no later
    ticket fits either. O(len(rest)) routes calls until the first box-wide refusal."""
    try:
        import box_build
    except Exception:  # noqa: BLE001 -- the box lane is extra: it must never stop the Macs' dispatch
        return None
    for ticket in rest:
        ok, why = _box_route(repo, ticket, settings)
        if ok:
            return ticket if _dispatch_to_box(repo, ticket, step, summary, fail, dry_run) == "started" else None
        if not (why or "").startswith(f"#{ticket['number']} "):
            return None
    return None


def _dispatch_to_box(repo, ticket, step, summary, fail, dry_run) -> str:
    """Claim the ticket as claimed:mac-mini-2012 and start the Mac-side box runner, which settles it when it ends."""
    import box_build
    issue_number = ticket["number"]
    other = repo != REPO
    where = f"{repo.split('/')[-1]} " if other else ""
    step("Choosing a machine", f"{box_build.BOX} (a disposable VM)")
    if dry_run:
        print(f"{LOG_PREFIX} [dry-run] would claim {where}#{issue_number} ({ticket['title']}) and build it in a VM on "
              f"{box_build.BOX} as claimed:{box_build.CLAIM_LABEL}", file=sys.stderr)
        return "started"
    run_id = uuid.uuid4().hex[:12]
    step("Claiming ticket", f"{where}#{issue_number} {ticket['title']}")
    if not _claim(issue_number, box_build.CLAIM_LABEL, title=ticket["title"], run_id=run_id, repo=repo):
        fail(f"could not claim {where}#{issue_number}")
        return "failed"
    step("Dispatching", f"to {box_build.BOX} (VM)")
    if not box_build.start(f"{repo}#{issue_number}", run_id):
        _release(issue_number, box_build.CLAIM_LABEL, repo, run_id)
        fail(f"box build of {where}#{issue_number} could not start")
        return "failed"
    print(f"{LOG_PREFIX} dispatched {where}#{issue_number} to a VM on {box_build.BOX}", file=sys.stderr)
    summary(f"dispatched {where}#{issue_number} {ticket['title']} to a VM on {box_build.BOX}")
    return "started"


if __name__ == "__main__":
    gh_env.mark_background()  # this run's gh calls are background for the gate unless the caller chose (marvin#1463)
    main()
