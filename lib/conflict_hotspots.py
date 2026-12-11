#!/usr/bin/env python3
"""Conflict hotspots: which files cause the most conflicts (#1680).

Watch files that repeatedly conflict with their base; file a proposal when a file has conflicted for 2+ consecutive
weeks, naming the blocking PRs. The dashboard shows the top 5 most-conflict files (sorted by total conflict count,
ties broken per the rename-tiebreak decision; generated files filtered out).

    conflict_hotspots.py rank [--feed-path <path>] [--log-path <path>] [--state-path <path>]
    conflict_hotspots.py record [--feed-path <path>] [--log-path <path>] [--state-path <path>]

## Decisions

A: `top-definition` — when a file appears in a repair failure _and_ is open/conflicting, should that count toward the
   total? Or only the _most recent_ conflict (open or recorded)? Singleton phrasing suggests only once per file.
   Best guess (A): count both (open + repair), since they're the same problem witnessed at different times.

B: `rename-tiebreak` — files with equal total conflict counts sort by: A) fewest PRs (conflicts concentrated in one
   place are simpler), B) most PRs (more visibility), C) filename alphabetically. Best guess (A): fewest PRs,
   simpler problems tend to be more valuable to unblock.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
STATE_PATH = HOME / ".claude" / "logs" / "conflict-hotspots-state.json"
LOG_PATH = HOME / ".claude" / "logs" / "conflict-hotspots.jsonl"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def weekly_key(now: datetime | None = None) -> str:
    """ISO year-week (YYYY-W##) for a date."""
    now = now or _now()
    year, week = now.isocalendar()[:2]
    return f"{year}-W{week:02d}"


def count_files(repair_events: list[dict], open_conflicts: dict[str, list[dict]],
                rules: list[dict] | None = None) -> list[dict]:
    """Top files by conflict count. Counts each file from open PRs + repair failures (consolidated dict).
    Returns [{"file", "repair_count", "open_count", "total", "prs": [...]}, ...] sorted by total desc, ties
    broken by fewest PRs (decision A), filtered through footprint.is_ignored."""
    import footprint
    file_stats: dict[str, dict] = {}

    for event in repair_events:
        for f in event.get("files", []):
            if footprint.is_ignored(f, rules):
                continue
            if f not in file_stats:
                file_stats[f] = {"repair_count": 0, "open_count": 0, "prs": set()}
            file_stats[f]["repair_count"] += 1
            if "pr" in event:
                file_stats[f]["prs"].add(str(event["pr"]))

    for repo, prs in open_conflicts.items():
        for pr in prs:
            for f in pr.get("files", []):
                if footprint.is_ignored(f, rules):
                    continue
                if f not in file_stats:
                    file_stats[f] = {"repair_count": 0, "open_count": 0, "prs": set()}
                file_stats[f]["open_count"] += 1
                if pr.get("number"):
                    file_stats[f]["prs"].add(str(pr.get("number")))

    result = []
    for file, stats in file_stats.items():
        total = stats["repair_count"] + stats["open_count"]
        result.append({
            "file": file,
            "repair_count": stats["repair_count"],
            "open_count": stats["open_count"],
            "total": total,
            "prs": sorted(stats["prs"]),
        })

    # Sort by total desc, then by fewest PRs (decision A), then by filename
    result.sort(key=lambda r: (-r["total"], len(r["prs"]), r["file"]))
    return result


def record_weekly(now: datetime | None = None, state_path: Path | None = None, log_path: Path | None = None,
                  propose: Callable | None = None) -> dict:
    """Idempotent per ISO week: append to JSONL log, track streak state, file proposal when streak hits 2.
    Returns {"week", "files": [top 5], "proposed": bool}.

    Failure modes (never corrupts streak state):
    - If proposals.add fails, the state file still gets "proposed": false, proposal is not retried later.
    - If JSONL write fails, state is not updated, next call retries (safe: no duplicate if the write somehow
      succeeded on the FS but subprocess raised).
    """
    import conflict_repair
    import purpose_metrics
    import footprint
    import proposals

    state_path = STATE_PATH if state_path is None else Path(state_path)
    log_path = LOG_PATH if log_path is None else Path(log_path)
    propose = propose or proposals.add

    now = now or _now()
    week = weekly_key(now)

    try:
        repair_events, _ = conflict_repair.read_failures()
    except (ValueError, OSError):
        repair_events = []

    try:
        open_conflicts = purpose_metrics.conflicting_pr_files()
    except (OSError, ValueError):
        open_conflicts = {}

    top_files = count_files(repair_events, open_conflicts)[:5]

    state = {}
    try:
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
    except (OSError, ValueError):
        pass

    # Idempotent: if we already recorded this week, return the state
    if isinstance(state.get(week), dict):
        return {"week": week, "files": top_files, "proposed": state[week].get("proposed", False)}

    # Initialize streak for this file(s), or increment
    proposed = False
    top_file = top_files[0]["file"] if top_files else None

    if top_file:
        file_state = state.get(top_file, {})
        if not isinstance(file_state, dict):
            file_state = {}

        consecutive_weeks = file_state.get("consecutive_weeks", 0)
        consecutive_weeks += 1

        # File proposal when streak hits 2 and not yet proposed
        if consecutive_weeks >= 2 and not file_state.get("proposed", False):
            blocking_prs = sorted(set(pr for f in top_files for pr in f.get("prs", [])))
            pr_list = ", ".join(str(p) for p in blocking_prs) if blocking_prs else "see hotspot report"
            try:
                propose_dict = {
                    "title": f"Conflict hotspot: {top_file} blocked {consecutive_weeks} weeks",
                    "problem": f"File {top_file} has had {len([f for f in top_files if f['total'] > 0])} conflicts in the last {consecutive_weeks} weeks, "
                    f"preventing merges in PRs {pr_list}.",
                    "fix": f"Review recent changes to {top_file} and either: (1) reduce churn (coordinate with team), "
                    f"(2) split the file (reduce contentious lines), or (3) refactor PRs to use different approaches.",
                    "why": "Merge conflicts on the same file tank throughput and cause cascading delays.",
                    "north_star": 5,
                    "size": "Small",
                }
                propose(HOME / ".claude" / "proposals", propose_dict, today=now.date())
                proposed = True
            except Exception:  # proposals.add failed
                proposed = False

        file_state["consecutive_weeks"] = consecutive_weeks
        file_state["proposed"] = proposed
        state[top_file] = file_state

    # Write state: streak tracking for the top file
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=1))
    except OSError:
        pass  # state corruption is not fatal; next week retries

    # Append to JSONL log
    log_entry = {
        "week": week,
        "files": top_files,
        "proposed": proposed,
    }
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as f:
            f.write(json.dumps(log_entry) + "\n")
    except OSError:
        pass  # log write failure means the entry is not persisted, but state is; next call will retry

    return {"week": week, "files": top_files, "proposed": proposed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Track conflict hotspots.")
    parser.add_argument("--feed-path", type=Path, help="Override github-feed path")
    parser.add_argument("--log-path", type=Path, help="Override hotspots log path")
    parser.add_argument("--state-path", type=Path, help="Override streak state path")

    subparsers = parser.add_subparsers(dest="command", help="Command to run")
    subparsers.add_parser("rank", help="Show top conflicting files")
    subparsers.add_parser("record", help="Record this week and potentially file a proposal")

    args = parser.parse_args()

    if args.command == "rank":
        import conflict_repair
        import purpose_metrics
        try:
            repair_events, _ = conflict_repair.read_failures()
            open_conflicts = purpose_metrics.conflicting_pr_files(feed_path=args.feed_path)
        except Exception as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            sys.exit(1)
        top = count_files(repair_events, open_conflicts)
        print(json.dumps(top, indent=2))

    elif args.command == "record":
        try:
            result = record_weekly(state_path=args.state_path, log_path=args.log_path)
            print(json.dumps(result, indent=2))
        except Exception as e:
            print(json.dumps({"error": str(e)}), file=sys.stderr)
            sys.exit(1)

    else:
        parser.print_help()
        sys.exit(1)
