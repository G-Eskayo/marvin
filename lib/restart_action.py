#!/usr/bin/env python3
"""Restart actions for stuck items: release dead claims, requeue after transient, escalate to owner.

This module is called by stuck_sweep.py's restart paths and later by the dashboard button (#1035).
All actions are idempotent: calling twice on the same item produces the same result.
"""
from __future__ import annotations
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
DEDUP_PATH = HOME / ".claude" / "logs" / "restart-actions.json"
DEDUP_MAX_AGE_DAYS = 30


class ActionResult(NamedTuple):
    """Result of a restart action."""
    action: str
    repo: str
    number: int
    success: bool
    detail: str


def _load_dedup() -> dict:
    """Load the dedup state (what actions were already applied), pruning old entries."""
    try:
        state = json.loads(DEDUP_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {}

    now = datetime.now(timezone.utc)
    cutoff = now.timestamp() - (DEDUP_MAX_AGE_DAYS * 86400)

    pruned = {}
    for key, entry in state.items():
        if isinstance(entry, dict) and "timestamp" in entry:
            try:
                ts = datetime.fromisoformat(entry["timestamp"]).timestamp()
                if ts > cutoff:
                    pruned[key] = entry
            except (ValueError, TypeError):
                pass
        elif isinstance(entry, str):
            try:
                ts = datetime.fromisoformat(entry).timestamp()
                if ts > cutoff:
                    pruned[key] = entry
            except ValueError:
                pass
    return pruned


def _save_dedup(state: dict) -> None:
    """Save dedup state atomically."""
    import tempfile
    import os
    DEDUP_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=DEDUP_PATH.parent, suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(state, f, indent=2)
        f.write("\n")
    os.replace(tmp, DEDUP_PATH)


def release_dead_claim(repo: str, number: int, claim: str) -> ActionResult:
    """Release a dead claim from a machine that's no longer processing it.

    Uses lib/ticket_claim.release() to remove the claim label and log the action.
    Idempotent: if the claim is already gone or never existed, returns success.
    """
    action_key = f"release-{repo}#{number}-{claim}"
    dedup = _load_dedup()

    if action_key in dedup:
        # Already done
        return ActionResult("release_dead_claim", repo, number, True, f"Already released")

    try:
        import ticket_claim
        ticket_claim.release(number, claim, remove_claim_label=None)
        dedup[action_key] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cause": "dead_claim"
        }
        _save_dedup(dedup)
        return ActionResult("release_dead_claim", repo, number, True, f"Released {claim}")
    except Exception as e:
        return ActionResult("release_dead_claim", repo, number, False, f"Error: {str(e)}")


def requeue_after_transient(repo: str, number: int, delay_min: int = 10, cause: str = "unknown") -> ActionResult:
    """Requeue a ticket after a transient failure, with a backoff delay.

    Uses lib/ticket_queue.mark_for_retry() to put it back in the queue with a delay.

    Args:
        cause: Specific cause signature (e.g., "timeout", "connection_reset") to allow separate tracking per cause type.
    """
    action_key = f"requeue-{repo}#{number}-{cause}"
    dedup = _load_dedup()

    if action_key in dedup:
        return ActionResult("requeue_after_transient", repo, number, True, f"Already requeued for {cause}")

    try:
        import ticket_queue
        ticket_queue.mark_for_retry(repo, number, delay_until=datetime.now(timezone.utc) + timedelta(minutes=delay_min))
        dedup[action_key] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cause": cause
        }
        _save_dedup(dedup)
        return ActionResult("requeue_after_transient", repo, number, True, f"Requeued with {delay_min}min delay")
    except Exception as e:
        return ActionResult("requeue_after_transient", repo, number, False, f"Error: {str(e)}")


def escalate_needs_person(repo: str, number: int, escalation_type: str) -> ActionResult:
    """Escalate a stuck item to the owner via a Decisions ticket or notification.

    For tickets needing action: file/update a Decisions ticket.
    For PRs: notify the author.
    """
    action_key = f"escalate-{repo}#{number}-{escalation_type}"
    dedup = _load_dedup()

    if action_key in dedup:
        return ActionResult("escalate_needs_person", repo, number, True, f"Already escalated")

    try:
        escalation_result = None
        if escalation_type == "needs_decision":
            import owner_decisions
            escalation_result = owner_decisions.file_escalation(repo, number, "Stuck item needs your action")
        elif escalation_type == "needs_pr_author":
            import mr_notification
            mr_notification.notify_needs_you(f"{repo}#{number}", "PR is stuck; please review/update")
            escalation_result = "notified"
        else:
            # Generic escalation: add a flag for a person to look at
            escalation_result = "skipped"

        # Check if escalation failed (file_escalation returns a failure string instead of raising)
        if escalation_result and isinstance(escalation_result, str) and escalation_result.startswith("failed"):
            return ActionResult("escalate_needs_person", repo, number, False, f"Escalation failed: {escalation_result}")

        if escalation_result and isinstance(escalation_result, str) and escalation_result.startswith("error"):
            return ActionResult("escalate_needs_person", repo, number, False, f"Escalation error: {escalation_result}")

        dedup[action_key] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cause": escalation_type
        }
        _save_dedup(dedup)
        return ActionResult("escalate_needs_person", repo, number, True, f"Escalated as {escalation_type}")
    except Exception as e:
        return ActionResult("escalate_needs_person", repo, number, False, f"Error: {str(e)}")


def rebuild_path(repo: str, pr_number: int, head_ref: str | None = None) -> ActionResult:
    """Rebuild a PR after a merge conflict (only for pipeline-branch PRs).

    This is a thin wrapper for the specific case of a PR stuck on a conflict that needs rebuild.
    Guards against rebuilding hand-made PRs (design misuse case 15).
    """
    if head_ref and not head_ref.startswith("pipeline/"):
        return ActionResult("rebuild_path", repo, pr_number, False,
                           f"Cannot rebuild non-pipeline branch {head_ref}")

    action_key = f"rebuild-{repo}#{pr_number}-conflict"
    dedup = _load_dedup()

    if action_key in dedup:
        return ActionResult("rebuild_path", repo, pr_number, True, f"Already queued for rebuild")

    try:
        import ticket_pipeline
        ticket_pipeline.requeue_conflicted_pr(repo, pr_number, is_self=True, reason="Stuck on merge conflict")
        dedup[action_key] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "cause": "merge_conflict"
        }
        _save_dedup(dedup)
        return ActionResult("rebuild_path", repo, pr_number, True, "Requeued for rebuild on main")
    except Exception as e:
        return ActionResult("rebuild_path", repo, pr_number, False, f"Error: {str(e)}")


if __name__ == "__main__":
    # CLI for testing
    import argparse
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")

    r = sub.add_parser("release")
    r.add_argument("repo")
    r.add_argument("number", type=int)
    r.add_argument("claim")

    r = sub.add_parser("requeue")
    r.add_argument("repo")
    r.add_argument("number", type=int)
    r.add_argument("--delay-min", type=int, default=10)

    r = sub.add_parser("escalate")
    r.add_argument("repo")
    r.add_argument("number", type=int)
    r.add_argument("type", choices=["needs_decision", "needs_pr_author"])

    r = sub.add_parser("rebuild")
    r.add_argument("repo")
    r.add_argument("number", type=int)

    args = ap.parse_args()

    if args.cmd == "release":
        result = release_dead_claim(args.repo, args.number, args.claim)
        print(json.dumps(result._asdict()))
    elif args.cmd == "requeue":
        result = requeue_after_transient(args.repo, args.number, delay_min=args.delay_min)
        print(json.dumps(result._asdict()))
    elif args.cmd == "escalate":
        result = escalate_needs_person(args.repo, args.number, args.type)
        print(json.dumps(result._asdict()))
    elif args.cmd == "rebuild":
        result = rebuild_path(args.repo, args.number)
        print(json.dumps(result._asdict()))
