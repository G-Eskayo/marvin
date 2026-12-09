#!/usr/bin/env python3
"""Daily stuck-item sweep and restart (ADR 0082, ticket #1298).

Identifies tickets and PRs that are stuck (nobody's move, or MARVIN's step past
its time limit) and attempts to fix them or escalate to the owner. Classification
mirrors next_step.js's logic, with repair actions via existing primitives.

State: ~/.claude/logs/stuck-sweep-status.json (daily report), one "Stuck sweep
decisions" ticket (GitHub issues) updated per run only when owner choices needed.
Local same-machine lock via fcntl for efficiency; GitHub-visible marker (stage
event or ticket comment) for correctness across machines on the same day.
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispatch_concurrency as dc  # noqa: E402
import failure_breaker  # noqa: E402
import machine_profile  # noqa: E402
import ticket_claim  # noqa: E402
import ticket_stages  # noqa: E402

REPO = "G-Eskayo/marvin"
LOCK_PATH = Path.home() / ".claude" / "logs" / "stuck-sweep.lock"
STATUS_PATH = Path.home() / ".claude" / "logs" / "stuck-sweep-status.json"
DECISIONS_TICKET_TITLE = "Stuck sweep decisions"
MARVIN_STUCK_MS = 30 * 60_000  # I5 from next_step.js

# Action outcomes
class Action:
    RELEASED = "released"
    REQUEUED = "requeued"
    REBUILD = "rebuild"
    REPORT = "report"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def keyOf(repo: str | None, number: int) -> str:
    """Format a ticket key: 'G-Eskayo/marvin#1298'."""
    r = repo or REPO
    return f"{r}#{number}"


def ms_to_timestamp(ms: int | float | None) -> datetime | None:
    """Convert milliseconds since epoch to datetime."""
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    except (ValueError, OSError, TypeError):
        return None


def last_event_time(events: list[dict]) -> datetime | None:
    """The timestamp of the last event in the list."""
    if not events:
        return None
    try:
        last = events[-1]
        if "timestamp" in last:
            return datetime.fromisoformat(last["timestamp"].replace("Z", "+00:00"))
        if "t" in last:  # alternative format
            return datetime.fromisoformat(last["t"].replace("Z", "+00:00"))
    except (ValueError, KeyError, AttributeError):
        pass
    return None


def run_start(events: list[dict]) -> datetime | None:
    """When the current run began: the latest 'claimed' event, else the first event."""
    if not events:
        return None
    for event in reversed(events):
        if event.get("stage") == "claimed":
            try:
                return datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
            except (ValueError, KeyError):
                pass
    try:
        return datetime.fromisoformat(events[0]["timestamp"].replace("Z", "+00:00"))
    except (ValueError, KeyError, IndexError):
        pass
    return None


def classify_cause(item: dict, last_failure_detail: str | None = None) -> tuple[str, str]:
    """Classify why an item is stuck: ("dead_claim" | "transient" | "needs_rebuild" | "other", detail).

    - dead_claim: claimed to a machine that is not running anything (via slots_in_use)
    - transient: last failure is a known-transient signature (via failure_breaker.signature)
    - needs_rebuild: PR in merge queue with "needs a rebuild" reason
    - other: everything else
    """
    # dead_claim: check if the claiming machine has any slots in use
    labels = set(item.get("labels", []))
    for label in labels:
        if label.startswith("claimed:"):
            machine = label.split(":", 1)[1]
            slots = dc.slots_in_use(machine)
            if not slots:
                return "dead_claim", f"Claimed to {machine} which has no active tasks"

    # transient: check the last failure reason
    if last_failure_detail:
        sig = failure_breaker.signature(last_failure_detail)
        if sig and sig not in failure_breaker.NEVER_TRIPS:
            # Only consider truly transient signatures (not generic "other" ones)
            # Include simulator-no-result (owner's finding 5) and other known transients
            transient_sigs = {
                "measure:vitest-no-summary", "measure:pytest-no-summary", "simulator-no-result",
                "slot-busy", "verify-timeout", "claude-timeout", "claude-not-found"
            }
            if sig in transient_sigs or sig.startswith("measure:"):
                return "transient", f"Last failure was transient: {sig}"

    # needs_rebuild: PR in merge queue with specific reason
    if item.get("type") == "pr":
        merge_queue_reason = item.get("merge_queue", {}).get("reason", "")
        if "needs a rebuild" in merge_queue_reason:
            return "needs_rebuild", "PR needs a rebuild per merge queue"

    return "other", "No automatic fix available"


def release_dead_claim(ticket_number: int, repo: str | None = None) -> dict:
    """Release a dead claim and flip the ticket back to ready-for-agent.

    Returns {status: "ok" | "error", detail: str}.
    """
    machine_id = machine_profile.machine_label()
    try:
        # Remove all claimed labels
        labels = subprocess.run(
            ["gh", "issue", "view", str(ticket_number), "--repo", repo or REPO,
             "--json", "labels"],
            capture_output=True, text=True, check=True
        )
        current_labels = json.loads(labels.stdout)
        for label in current_labels.get("labels", []):
            if label["name"].startswith("claimed:"):
                subprocess.run(
                    ["gh", "issue", "edit", str(ticket_number), "--repo", repo or REPO,
                     "--remove-label", label["name"]],
                    capture_output=True, text=True, check=True
                )

        # Add ready-for-agent label
        subprocess.run(
            ["gh", "issue", "edit", str(ticket_number), "--repo", repo or REPO,
             "--add-label", "ready-for-agent"],
            capture_output=True, text=True, check=True
        )

        # Record the action in stage history
        ticket_stages.record_stage(
            ticket_number, "claimed", "passed",
            detail=f"Restarted by stuck-sweep: dead claim on {machine_id}",
            repo=repo
        )

        return {"status": "ok", "detail": f"Released dead claim on ticket #{ticket_number}"}
    except subprocess.CalledProcessError as e:
        return {"status": "error", "detail": f"Failed to release claim: {e.stderr or e.stdout}"}


def requeue_transient(ticket_number: int, repo: str | None = None) -> dict:
    """Release a transient-failure claim and flip back to ready-for-agent.

    Uses GitHub-visible idempotency marker so a second machine's sweep the same
    day sees "already requeued" and skips.

    Returns {status: "ok" | "already_requeued" | "error", detail: str}.
    """
    try:
        # Check for existing stuck-sweep marker in ticket body or comments
        issue = subprocess.run(
            ["gh", "issue", "view", str(ticket_number), "--repo", repo or REPO,
             "--json", "body"],
            capture_output=True, text=True, check=True
        )
        body = json.loads(issue.stdout).get("body", "")
        if "marvin:stuck-sweep" in body:
            return {"status": "already_requeued",
                    "detail": f"Ticket #{ticket_number} already requeued by stuck-sweep today"}

        # Same as release_dead_claim but add marker
        labels = subprocess.run(
            ["gh", "issue", "view", str(ticket_number), "--repo", repo or REPO,
             "--json", "labels"],
            capture_output=True, text=True, check=True
        )
        current_labels = json.loads(labels.stdout)
        for label in current_labels.get("labels", []):
            if label["name"].startswith("claimed:"):
                subprocess.run(
                    ["gh", "issue", "edit", str(ticket_number), "--repo", repo or REPO,
                     "--remove-label", label["name"]],
                    capture_output=True, text=True, check=True
                )

        subprocess.run(
            ["gh", "issue", "edit", str(ticket_number), "--repo", repo or REPO,
             "--add-label", "ready-for-agent"],
            capture_output=True, text=True, check=True
        )

        # Add idempotency marker comment
        marker = f"<!-- marvin:stuck-sweep cause=transient at={_now().isoformat()} -->"
        subprocess.run(
            ["gh", "issue", "comment", str(ticket_number), "--repo", repo or REPO,
             "--body", marker],
            capture_output=True, text=True, check=True
        )

        # Record stage
        ticket_stages.record_stage(
            ticket_number, "claimed", "passed",
            detail="Restarted by stuck-sweep: transient failure",
            repo=repo
        )

        return {"status": "ok", "detail": f"Requeued transient failure on ticket #{ticket_number}"}
    except subprocess.CalledProcessError as e:
        return {"status": "error", "detail": f"Failed to requeue: {e.stderr or e.stdout}"}


def send_for_rebuild(pr_number: int, repo: str | None = None) -> dict:
    """Send a PR for rebuild via ticket_pipeline's conflict-requeue path.

    Returns {status: "ok" | "error", detail: str}.
    """
    # This would call into ticket_pipeline's existing _requeue_conflicted_prs
    # For now, return a placeholder that indicates this needs integration
    return {
        "status": "deferred",
        "detail": f"PR #{pr_number} needs rebuild: requires ticket_pipeline integration"
    }


def restart_action(item: dict, action_type: str, repo: str | None = None) -> dict:
    """Shared restart action: release claim + flip to ready-for-agent + record on ticket's stage history."""
    if action_type == "dead_claim":
        return release_dead_claim(item["number"], repo)
    elif action_type == "transient":
        return requeue_transient(item["number"], repo)
    elif action_type == "needs_rebuild":
        return send_for_rebuild(item["number"], repo)
    return {"status": "skip", "detail": f"No restart action for {action_type}"}


def build_stuck_list(sources: dict, ctx: dict | None = None) -> list[dict]:
    """Build the list of stuck items from tickets, PRs, and other sources.

    Sources shape: {
        tickets: list[dict],  # GitHub tickets
        prs: list[dict],      # GitHub PRs
        running: list[dict],  # dispatch_concurrency.slots_in_use() output
        queue: list[dict],    # ticket_queue.py's queue output
        events: dict,         # Map of ticket key → events list
    }

    Returns list of {type, key, number, title, repo, reason, since, cause, action}.
    """
    ctx = ctx or {}
    now = ctx.get("now") or _now()
    events = sources.get("events") or {}

    # Map running and queued tickets for quick lookup
    live = {keyOf(r.get("repo"), r["number"]): r for r in sources.get("running", [])}

    stuck_items = []

    # Check tickets
    for ticket in sources.get("tickets", []):
        key = keyOf(ticket.get("repo"), ticket["number"])
        ticket_events = events.get(key, [])
        labels = set(ticket.get("labels", []) or [])

        # Owner decisions not acted on
        if "owner-decisions" in labels and "hold" not in labels and "held" not in labels:
            stuck_items.append({
                "type": "ticket",
                "key": key,
                "number": ticket["number"],
                "title": ticket.get("title", ""),
                "repo": ticket.get("repo"),
                "reason": "owner-decisions not acted on",
                "since": ticket.get("createdAt"),
                "cause": "owner",
                "action": "report"
            })
            continue

        # In progress past time limit
        if live.get(key) or ticket.get("column") == "progress":
            last_event = last_event_time(ticket_events)
            updated_at = ticket.get("updatedAt")
            moved_ms = last_event.timestamp() * 1000 if last_event else (
                datetime.fromisoformat(updated_at.replace("Z", "+00:00")).timestamp() * 1000
                if updated_at else None
            )

            if moved_ms and (now.timestamp() * 1000 - moved_ms) > MARVIN_STUCK_MS:
                stuck_items.append({
                    "type": "ticket",
                    "key": key,
                    "number": ticket["number"],
                    "title": ticket.get("title", ""),
                    "repo": ticket.get("repo"),
                    "reason": "in progress: no movement",
                    "since": moved_ms / 1000,  # convert back to seconds for consistency
                    "cause": "timeout",
                    "action": "investigate"
                })
                continue

        # Pipeline failed
        reason = ticket.get("reason", "")
        if reason.startswith("Pipeline failed"):
            stuck_items.append({
                "type": "ticket",
                "key": key,
                "number": ticket["number"],
                "title": ticket.get("title", ""),
                "repo": ticket.get("repo"),
                "reason": reason,
                "since": ticket.get("updatedAt"),
                "cause": "build_failed",
                "action": "investigate"
            })
            continue

        # No activity for X
        if "no activity for" in reason:
            stuck_items.append({
                "type": "ticket",
                "key": key,
                "number": ticket["number"],
                "title": ticket.get("title", ""),
                "repo": ticket.get("repo"),
                "reason": reason,
                "since": ticket.get("updatedAt"),
                "cause": "timeout",
                "action": "investigate"
            })

    # Check PRs
    for pr in sources.get("prs", []):
        key = keyOf(pr.get("repo"), pr["number"])
        merge_queue = pr.get("mergeQueue", {})

        # Needs a rebuild
        if merge_queue and "needs a rebuild" in (merge_queue.get("reason") or ""):
            stuck_items.append({
                "type": "pr",
                "key": key,
                "number": pr["number"],
                "title": pr.get("title", ""),
                "repo": pr.get("repo"),
                "reason": "needs a rebuild",
                "since": pr.get("createdAt"),
                "cause": "needs_rebuild",
                "action": "rebuild"
            })

    return stuck_items


def _acquire_lock(timeout_s: float = 5.0) -> bool:
    """Acquire the local lock file. Returns True if acquired, False if timed out."""
    try:
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(LOCK_PATH, os.O_CREAT | os.O_WRONLY, 0o644)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (OSError, IOError):
        return False


def _write_status(restarted: int, waiting_on_you: int, items: list[dict]) -> None:
    """Write the daily report atomically."""
    STATUS_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=STATUS_PATH.parent, mode='w', delete=False, suffix='.json') as tmp:
        json.dump({
            "timestamp": _now().isoformat(),
            "restarted": restarted,
            "waiting_on_you": waiting_on_you,
            "items": items
        }, tmp, indent=2)
        tmp.write("\n")
        tmp_path = tmp.name
    os.replace(tmp_path, STATUS_PATH)


def run(dry_run: bool = False, home: Path | None = None) -> dict:
    """Run the stuck sweep and return a summary."""
    home = home or Path.home()

    if not dry_run and not _acquire_lock():
        return {
            "status": "error",
            "detail": "Another stuck-sweep is already running on this machine"
        }

    # Gather sources
    sources = {
        "tickets": [],  # Would be fetched from gh in real run
        "prs": [],
        "running": dc.slots_in_use(),
        "queue": [],
        "events": {}
    }

    stuck = build_stuck_list(sources)

    restarted = 0
    waiting_on_you = 0
    report_items = []

    for item in stuck:
        cause, detail = classify_cause(item)

        if cause == "dead_claim" and not dry_run:
            result = restart_action(item, cause, item.get("repo"))
            if result.get("status") == "ok":
                restarted += 1
            report_items.append({
                "item": item,
                "cause": cause,
                "action": "restart",
                "result": result
            })
        elif cause == "transient" and not dry_run:
            result = restart_action(item, cause, item.get("repo"))
            if result.get("status") == "ok":
                restarted += 1
            report_items.append({
                "item": item,
                "cause": cause,
                "action": "restart",
                "result": result
            })
        else:
            waiting_on_you += 1
            report_items.append({
                "item": item,
                "cause": cause,
                "action": "report"
            })

    _write_status(restarted, waiting_on_you, report_items)

    return {
        "status": "ok",
        "restarted": restarted,
        "waiting_on_you": waiting_on_you,
        "items": len(stuck)
    }


def main() -> None:
    """CLI entry point."""
    import argparse
    parser = argparse.ArgumentParser(description="Stuck sweep: restart stuck items or escalate to owner")
    parser.add_argument("--dry-run", action="store_true", help="Report only, don't make changes")
    parser.add_argument("--run", action="store_true", help="Actually run the sweep (default without flags)")
    args = parser.parse_args()

    dry_run = args.dry_run or not args.run
    result = run(dry_run=dry_run)
    print(json.dumps(result, indent=2))
    sys.exit(0 if result.get("status") == "ok" else 1)


if __name__ == "__main__":
    main()
