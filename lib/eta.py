#!/usr/bin/env python3
"""ETA calculator: given a queued ticket, estimate when it will finish by summing the 80th-percentile
durations of every queued item ahead, spread over free lanes. Records actual elapsed time on completion
(for the accuracy backtest).

Usage: eta.py <number | #number | owner/repo#number | GitHub URL>
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
ACTUALS_PATH = HOME / ".claude" / "logs" / "eta-actuals.jsonl"


def queue_eta(repo: str, number: int, queue: list[dict] | None = None, model: dict | None = None) -> dict:
    """Estimate ETA for a queued or running ticket. If queue/model are provided, use them (avoid recursion).
    Otherwise, build them fresh (for CLI/direct use). Returns {confident: False, reason: "..."} when no data."""
    import eta_model

    try:
        # If not provided, fetch fresh (CLI mode) - avoid this in dashboard to prevent recursion.
        if queue is None:
            # Only build queue without ETA attachment to avoid circular call.
            import project_profile as pp
            import ticket_pipeline as tp
            import ticket_queue

            repos = list(dict.fromkeys([tp.REPO, *pp.dispatchable_repos()]))
            queue = ticket_queue.build_queue(
                repos,
                ready=lambda r: tp._unclaimed_ready_tickets(r),
                machines=lambda r: list(tp.MARVIN_MACHINES) if r == tp.REPO else pp.load_profile(r).get("machines", []),
                eta_fn=None  # NO ETA ATTACHMENT HERE
            )

        if model is None:
            model_path = eta_model.MODEL_PATH
            if not model_path.exists():
                return {"confident": False, "reason": "ETA model not ready yet"}
            try:
                model_data = json.loads(model_path.read_text())
                model = model_data.get("model", {})
            except (OSError, json.JSONDecodeError):
                return {"confident": False, "reason": "ETA model unreadable"}

        # Find the ticket in the queue (or running).
        position_in_queue = None
        for i, item in enumerate(queue):
            if item.get("repo") == repo and item.get("number") == number:
                position_in_queue = i
                break

        if position_in_queue is None:
            return {"confident": False, "reason": "ticket not in queue"}

        # Calculate ETA for this position.
        tickets_ahead = queue[:position_in_queue]
        my_duration = _duration_for(repo, number, model)

        if not tickets_ahead:
            # First in queue: just my own duration.
            if my_duration is None:
                return {"confident": False, "reason": "no ETA data for this ticket"}
            now = datetime.now(timezone.utc)
            eta_time = datetime.fromtimestamp(now.timestamp() + my_duration * 60, tz=timezone.utc)
            return {
                "confident": True,
                "eta_minutes": my_duration,
                "eta_time": eta_time.isoformat(),
                "queue_wait_minutes": 0,
                "build_minutes": my_duration,
            }

        # Sum durations of tickets ahead.
        total_ahead_minutes = 0
        has_data_for_all_ahead = True
        for item in tickets_ahead:
            dur = _duration_for(item["repo"], item["number"], model)
            if dur is None:
                has_data_for_all_ahead = False
                break
            total_ahead_minutes += dur

        if not has_data_for_all_ahead or my_duration is None:
            return {"confident": False, "reason": "incomplete ETA data"}

        # Spread across free lanes.
        free_lanes = max(1, _count_free_lanes())
        spread_minutes = total_ahead_minutes / free_lanes
        eta_minutes = spread_minutes + my_duration

        now = datetime.now(timezone.utc)
        eta_time = datetime.fromtimestamp(now.timestamp() + eta_minutes * 60, tz=timezone.utc)

        return {
            "confident": True,
            "eta_minutes": int(round(eta_minutes)),
            "eta_time": eta_time.isoformat(),
            "queue_wait_minutes": int(round(spread_minutes)),
            "build_minutes": my_duration,
        }
    except Exception:
        return {"confident": False, "reason": "error calculating ETA"}


def _eta_running(repo: str, number: int, model: dict | None = None) -> dict:
    """ETA when the ticket is currently running: estimate remaining time (conservative: use total duration)."""
    import eta_model

    if model is None:
        model_path = eta_model.MODEL_PATH
        if not model_path.exists():
            return {"confident": False, "reason": "ETA model not ready yet"}
        try:
            model_data = json.loads(model_path.read_text())
            model = model_data.get("model", {})
        except (OSError, json.JSONDecodeError):
            return {"confident": False, "reason": "ETA model unreadable"}

    dur = _duration_for(repo, number, model)
    if dur is None:
        return {"confident": False, "reason": "no ETA data for this ticket"}
    now = datetime.now(timezone.utc)
    eta_time = datetime.fromtimestamp(now.timestamp() + dur * 60, tz=timezone.utc)
    return {
        "confident": True,
        "eta_minutes": dur,
        "eta_time": eta_time.isoformat(),
        "queue_wait_minutes": 0,
        "build_minutes": dur,
    }


def _duration_for(repo: str, number: int, model: dict) -> int | None:
    """Total duration (build + review + merge) for a ticket, from the model (summed from buckets).
    Try both 'ticket' and 'pr' kinds since classification at model-write time may differ."""
    try:
        # Heuristic: assume no size for now.
        size = None

        total = 0
        # Try both 'ticket' and 'pr' kinds (model may have classified as either).
        for kind in ["ticket", "pr"]:
            partial = 0
            for bucket in ["build", "review", "merge"]:
                key = f"{repo}|{kind}|{size or 'none'}|{bucket}"
                if key in model:
                    partial += model[key].get("p80_minutes", 0)
            if partial > 0:
                total = max(total, partial)  # Use the best estimate found

        return total if total > 0 else None
    except Exception:
        return None


def _count_free_lanes() -> int:
    """Count free dispatch lanes (slot config - slots_in_use)."""
    import dispatch_concurrency as dc

    try:
        cfg = dc.load()
        total_slots = cfg.get("max_total", 2)
        in_use = len(dc.slots_in_use())
        return max(1, total_slots - in_use)
    except Exception:
        return 1  # assume 1 free lane if we can't tell


def record_actual(repo: str, number: int, estimated_minutes: int | None, actual_minutes: int) -> None:
    """Record the actual elapsed time for a ticket that just finished. Appends to eta-actuals.jsonl."""
    ACTUALS_PATH.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "repo": repo,
        "number": number,
        "estimated_minutes": estimated_minutes,
        "actual_minutes": actual_minutes,
    }
    with ACTUALS_PATH.open("a") as f:
        f.write(json.dumps(record) + "\n")


def accuracy_report(days: int = 30) -> dict:
    """Backtest accuracy over the last N days: compare estimated vs actual for completed tickets."""
    if not ACTUALS_PATH.exists():
        return {"days": days, "count": 0, "estimates": {}}

    cutoff = datetime.now(timezone.utc).timestamp() - days * 86400
    records = []
    try:
        for line in ACTUALS_PATH.read_text().strip().split("\n"):
            if line:
                r = json.loads(line)
                at = datetime.fromisoformat(r["at"].replace("Z", "+00:00")).timestamp()
                if at >= cutoff:
                    records.append(r)
    except (OSError, ValueError):
        pass

    if not records:
        return {"days": days, "count": 0, "estimates": {}}

    # Compute stats.
    errors = []
    for r in records:
        est = r.get("estimated_minutes")
        actual = r.get("actual_minutes")
        if est is not None and actual is not None:
            errors.append((actual - est) / max(est, 1))  # relative error

    if not errors:
        return {"days": days, "count": len(records), "estimates": {}, "note": "no completed estimates"}

    errors.sort()
    return {
        "days": days,
        "count": len(records),
        "estimates": {
            "mean_error_pct": int(round(sum(errors) * 100 / len(errors))),
            "median_error_pct": int(round(errors[len(errors) // 2] * 100)),
            "overshoot_pct": int(round(100 * sum(1 for e in errors if e > 0) / len(errors))),
        }
    }


def _resolve_ticket(arg: str) -> tuple[str, int] | None:
    """Parse a ticket identifier: <number>, #<number>, owner/repo#number, or GitHub URL.
    Returns (repo, number) or None."""
    # GitHub URL: https://github.com/owner/repo/issues/123
    m = re.search(r"github\.com/([^/]+/[^/]+)/issues/(\d+)", arg)
    if m:
        return m.group(1), int(m.group(2))

    # owner/repo#number
    m = re.match(r"^([^#]+)#(\d+)$", arg)
    if m:
        return m.group(1), int(m.group(2))

    # #number or plain number (assume MARVIN)
    m = re.match(r"^#?(\d+)$", arg)
    if m:
        import ticket_stages as ts
        return ts.MARVIN_REPO, int(m.group(1))

    return None


def _cli():
    if len(sys.argv) < 2:
        print("usage: eta.py <number | #number | owner/repo#number | GitHub URL>", file=sys.stderr)
        sys.exit(1)

    parsed = _resolve_ticket(sys.argv[1])
    if not parsed:
        print(f"error: could not parse ticket identifier: {sys.argv[1]}", file=sys.stderr)
        sys.exit(1)

    repo, number = parsed
    result = queue_eta(repo, number)
    print(json.dumps(result))


if __name__ == "__main__":
    _cli()
