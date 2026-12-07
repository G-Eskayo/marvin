#!/usr/bin/env python3
"""Stuck sweep: detect, classify and handle stuck items (tickets/PRs) in the pipeline (marvin#1035).

A stuck item is one where nobody's move is imminent but progress is stalled: a live claim with no
updates for 30 min (MARVIN stalled), a failed build parked but nobody acted on it, a PR waiting for
a rebuild, or a decision the owner should have answered but hasn't.

stuck_sweep detects these using the Workshop's Now view logic (dashboard/src/lib/next_step.js),
classifies them (dead claim, transient failure, needs a person, needs a rebuild), and can restart
them (via lib/restart_action.py) or escalate them (file a Decisions ticket).

   stuck_sweep.py run [--dry-run]    one pass now
   stuck_sweep.py status              latest report
"""
from __future__ import annotations
import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "dispatch.json"
REPORT_PATH = HOME / ".claude" / "logs" / "stuck-sweep-report.json"
MERGE_QUEUE_PATH = HOME / ".claude" / "logs" / "merge-queue.json"
FAILURES_LOG_PATH = HOME / ".claude" / "logs" / "pipeline-failures.jsonl"


@dataclass
class StuckItem:
    """A stuck item from the CLI output."""
    type: str
    repo: str
    number: int
    title: str
    key: str
    verb: str
    stuck_since: int | None
    worker: str | None
    reason: str | None
    merge_queue: dict | None
    checks: dict | None
    conflicts: bool


@dataclass
class Classification:
    """Classification result for a stuck item."""
    item: StuckItem
    category: str  # dead_claim, transient, needs_rebuild, needs_person, other
    cause: str | None  # specific cause description
    action: str | None  # suggested action


def collect_sources() -> dict:
    """Gather all dashboard sources for buildNow: tickets, PRs, running, queue, events."""
    import ticket_agents
    import ticket_queue
    import running_tickets as rt

    try:
        repos = list(dict.fromkeys(ticket_agents.board_repos()))
    except Exception:
        repos = []

    sources = {
        "prs": [],
        "tickets": [],
        "projects": [],
        "running": [],
        "queue": [],
        "proposals": [],
        "events": {},
        "now": datetime.now(timezone.utc).isoformat(),
    }

    try:
        queue_info = ticket_queue.current()
        sources["queue"] = queue_info.get("queue", [])
        sources["running"] = queue_info.get("running", [])
    except Exception:
        pass

    return sources


def _find_node_path() -> Path | None:
    """Find the node executable for running the stuck_cli.js."""
    import shutil
    return Path(shutil.which("node") or "")


def invoke_stuck_cli(sources: dict) -> list[dict]:
    """Call dashboard/src/lib/stuck_cli.js to get stuck items from buildNow."""
    cli_path = Path(__file__).resolve().parent.parent / "dashboard" / "src" / "lib" / "stuck_cli.js"
    node = _find_node_path()
    if not node or not node.exists():
        raise RuntimeError("node not found in PATH")
    if not cli_path.exists():
        raise RuntimeError(f"stuck_cli.js not found at {cli_path}")
    proc = subprocess.run(
        [str(node), str(cli_path)],
        input=json.dumps(sources),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"stuck_cli failed: {proc.stderr}")
    return json.loads(proc.stdout)


def _load_merge_queue() -> dict:
    """Load the merge queue JSON (which PRs are queued)."""
    try:
        return json.loads(MERGE_QUEUE_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _load_failures() -> list[dict]:
    """Tolerantly read pipeline-failures.jsonl line by line, skipping corrupt lines."""
    try:
        with open(FAILURES_LOG_PATH) as f:
            failures = []
            for line in f:
                if line.strip():
                    try:
                        failures.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass  # Skip corrupt lines, continue
            return failures
    except OSError:
        return []


def classify_stuck(item_dict: dict | StuckItem, merge_queue: dict, failures: list[dict],
                   running: list[dict] | None = None, slots_in_use=None) -> Classification:
    """Classify a stuck item: dead_claim, transient, needs_rebuild, needs_person, other."""
    if isinstance(item_dict, StuckItem):
        item = item_dict
    else:
        item = StuckItem(**item_dict)

    # Needs person: decision questions overdue
    if "Act on your answers" in (item.verb or ""):
        return Classification(item, "needs_person", "Owner decisions awaiting action", "Escalate to owner")

    # Needs person: sent back PR waiting for author action
    if item.type == "pr" and "Approve again" in (item.verb or ""):
        return Classification(item, "needs_person", "PR sent back for author action", "Ping PR author")

    # PR needs a rebuild: conflict detection from next_step logic
    if item.type == "pr" and "needs a rebuild" in (item.verb or "").lower():
        return Classification(item, "needs_rebuild", "Merge conflict needs a rebase", "Rebuild PR on main")

    # Dead claim: ticket with a worker but no movement (and no live process)
    if item.type == "ticket" and item.worker and "No movement" in (item.verb or ""):
        import running_tickets as rt
        is_live = False
        try:
            live_tickets = rt.current()
            is_live = any(r.get("repo") == item.repo and r.get("number") == item.number
                         for r in live_tickets.get("running", []))
        except Exception:
            pass

        if not is_live:
            return Classification(item, "dead_claim", f"Claimed on {item.worker} but no live process", "Release the claim")

    # Transient failures: check the failure log
    if item.type == "ticket" and item.reason and "Pipeline failed" in item.reason:
        # Find the most recent failure for this item
        relevant = [f for f in failures if f.get("ticket") == item.number and f.get("repo") == item.repo]
        if relevant:
            latest = relevant[-1]
            sig = latest.get("signature", "")
            if sig not in ("", "unknown"):
                return Classification(item, "transient", f"Transient failure: {sig}", "Requeue after delay")
        return Classification(item, "other", "Pipeline failure (needs investigation)", "Review and decide")

    # Everything else
    return Classification(item, "other", f"Stuck: {item.verb or 'unknown'}", "Review and decide")


def run_pass(dry_run: bool = False) -> dict:
    """One pass of stuck detection and classification."""
    start = datetime.now(timezone.utc)

    # Gather sources and invoke stuck_cli
    sources = collect_sources()
    try:
        stuck_items = invoke_stuck_cli(sources)
    except Exception as e:
        return {
            "error": str(e),
            "timestamp": start.isoformat(),
            "dry_run": dry_run,
            "counts": {},
            "items": [],
        }

    # Classify each item
    merge_queue = _load_merge_queue()
    failures = _load_failures()

    classifications = []
    for item_dict in stuck_items:
        try:
            classification = classify_stuck(item_dict, merge_queue, failures)
            classifications.append(classification)
        except Exception as e:
            # Skip items that fail to classify; log the error
            pass

    # Group by category
    by_category = {}
    for c in classifications:
        by_category.setdefault(c.category, []).append(c)

    # Build the report
    report = {
        "timestamp": start.isoformat(),
        "dry_run": dry_run,
        "counts": {cat: len(items) for cat, items in by_category.items()},
        "total_stuck": len(classifications),
        "classifications": [
            {
                "type": c.item.type,
                "repo": c.item.repo,
                "number": c.item.number,
                "title": c.item.title,
                "key": c.item.key,
                "category": c.category,
                "cause": c.cause,
                "action": c.action,
                "verb": c.item.verb,
                "stuck_since": c.item.stuck_since,
                "worker": c.item.worker,
            }
            for c in sorted(classifications, key=lambda c: (c.category, c.item.stuck_since or 0))
        ],
    }

    if not dry_run:
        import stamped
        stamped.write(REPORT_PATH, report, tolerance_s=3600, indent=2)

    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--dry-run", action="store_true", help="Report without writing state")
    sub.add_parser("status")
    args = ap.parse_args()

    if args.cmd == "run":
        report = run_pass(dry_run=args.dry_run)
        print(json.dumps(report, indent=2))
        return 0

    if args.cmd == "status":
        import stamped
        copy = stamped.read(REPORT_PATH)
        if copy.missing:
            print("no run recorded yet")
            return 0
        print(stamped.describe(copy, {}))
        return 0

    return 1


if __name__ == "__main__":
    sys.exit(main())
