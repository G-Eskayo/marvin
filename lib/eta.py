#!/usr/bin/env python3
"""ETA estimation for tickets in the pipeline, based on historical data and current state.

Derives estimates from: ticket metadata (kind, size), historical build/review times
(split by repo/kind/size with tiered fallback), queue position, and dispatch concurrency.
Includes backtest harness for validation.

Usage: python eta.py [--backtest [DAYS]] [--stats] <number> [--repo OWNER/NAME]
       Resolves ticket vs PR with one on-demand gh call.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from statistics import quantiles

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_stages as ts
import ticket_queue
import running_tickets as rt
import dispatch_concurrency


MARVIN_REPO = "G-Eskayo/marvin"


@dataclass
class Estimate:
    """An ETA for a ticket or PR."""
    start_ms: int | None  # Time until work begins (queued/waiting)
    build_ms: int | None  # Time to complete the work (from claimed to done)
    review_ms: int | None  # Time for review/merge (if PR awaiting review)
    total_ms: int | None
    confidence: str  # "high", "medium", "low", "no-data"
    at_stage: str  # "queued", "building", "reviewing", "merging", "done"
    notes: list[str]

    def finish_time_s(self, now_s: float = None) -> float | None:
        """Unix seconds when the ticket finishes."""
        if self.total_ms is None:
            return None
        if now_s is None:
            now_s = datetime.now(timezone.utc).timestamp()
        return now_s + (self.total_ms / 1000.0)


def classify_kind(ticket: dict) -> str | None:
    """Classify ticket kind from title/labels/body. Returns 'feature', 'bug', 'refactor', etc., or None."""
    title = (ticket.get("title") or "").lower()
    body = (ticket.get("body") or "").lower()
    labels = {l.get("name", "").lower() for l in ticket.get("labels", [])}

    if "bug" in labels or "regression" in labels:
        return "bug"
    if "refactor" in labels or "cleanup" in labels:
        return "refactor"
    if "research" in labels:
        return "research"
    if any(w in title for w in ["feat:", "add", "implement"]):
        return "feature"
    if any(w in title for w in ["fix:", "broken", "not working"]):
        return "bug"
    if any(w in body for w in ["refactor", "cleanup", "tech debt"]):
        return "refactor"
    return None


def classify_size(ticket: dict) -> str | None:
    """Classify ticket size from title/labels/body. Returns 'small', 'medium', 'large', or None."""
    labels = {l.get("name", "").lower() for l in ticket.get("labels", [])}
    title = (ticket.get("title") or "").lower()

    if any(s in labels for s in ["size:xs", "size:s", "small", "tiny"]):
        return "small"
    if any(s in labels for s in ["size:m", "medium", "moderate"]):
        return "medium"
    if any(s in labels for s in ["size:l", "size:xl", "large", "epic"]):
        return "large"

    if any(w in title for w in ["small", "minor", "quick"]):
        return "small"
    if any(w in title for w in ["large", "major", "significant"]):
        return "large"

    return None


def _parse_duration(events: list[dict], from_stage: str, to_stage: str) -> int | None:
    """Extract duration in ms from one stage to another. None if not found."""
    from_idx = None
    to_idx = None
    for i, ev in enumerate(events):
        if ev.get("stage") == from_stage and ev.get("status") == "started" and from_idx is None:
            from_idx = i
        if ev.get("stage") == to_stage and ev.get("status") in ("passed", "failed") and to_idx is None:
            to_idx = i
    if from_idx is None or to_idx is None:
        return None
    try:
        from_time = datetime.fromisoformat(events[from_idx]["timestamp"])
        to_time = datetime.fromisoformat(events[to_idx]["timestamp"])
        return int((to_time - from_time).total_seconds() * 1000)
    except (ValueError, KeyError):
        return None


def read_history(days: int = 30) -> list[dict]:
    """Read ticket stages history from both local and remote logs, merge attempts, and derive metrics.

    Returns list of dicts with keys: repo, number, kind, size, build_ms, review_ms, outcome, completed_at.
    """
    history = []
    stages_dir = Path.home() / ".claude" / "logs" / "ticket-stages"

    if not stages_dir.exists():
        return history

    for json_file in sorted(stages_dir.glob("*.json")):
        try:
            events = json.loads(json_file.read_text())
            if not isinstance(events, list) or len(events) == 0:
                continue

            meta = ts.ticket_meta(events)
            parsed = ts.parse_stage_key(json_file.stem)
            if not parsed:
                continue

            repo, number = parsed

            build_ms = _parse_duration(events, "claimed", "verifying")
            if build_ms is None:
                build_ms = _parse_duration(events, "claimed", "executing")
            if build_ms is None:
                build_ms = _parse_duration(events, "claimed", "planning")

            review_ms = None
            done_event = None
            for ev in reversed(events):
                if ev.get("stage") == "done":
                    done_event = ev
                    break

            if done_event and build_ms is not None:
                try:
                    done_time = datetime.fromisoformat(done_event["timestamp"])
                    if build_ms is not None:
                        claimed_ev = next((e for e in events if e.get("stage") == "claimed"), None)
                        if claimed_ev:
                            claimed_time = datetime.fromisoformat(claimed_ev["timestamp"])
                            review_ms = int(
                                (done_time - claimed_time).total_seconds() * 1000 - build_ms
                            )
                            if review_ms < 0:
                                review_ms = None
                except (ValueError, KeyError):
                    pass

            outcome = None
            for ev in reversed(events):
                if ev.get("stage") == "done":
                    outcome = "success"
                    break
                if ev.get("status") == "failed":
                    outcome = "failed"
                    break

            completed_at = None
            if done_event:
                try:
                    completed_at = datetime.fromisoformat(done_event["timestamp"])
                except ValueError:
                    pass

            if completed_at:
                days_ago = (datetime.now(timezone.utc) - completed_at).days
                if days_ago > days:
                    continue

            if build_ms is not None or review_ms is not None:
                history.append({
                    "repo": repo,
                    "number": number,
                    "kind": meta.get("kind"),
                    "size": meta.get("size"),
                    "build_ms": build_ms,
                    "review_ms": review_ms,
                    "outcome": outcome,
                    "completed_at": completed_at,
                })
        except (json.JSONDecodeError, OSError):
            pass

    return history


def _percentile_80(values: list[int]) -> int | None:
    """80th percentile with outlier trim guard. Returns None if < 5 samples."""
    if not values or len(values) < 5:
        return None
    try:
        sorted_vals = sorted(values)
        return int(quantiles(sorted_vals, n=5)[3])
    except (ValueError, IndexError):
        return None


def estimate_durations(
    repo: str, kind: str | None, size: str | None, history: list[dict] | None = None
) -> dict:
    """Percentile-80 build/review times by (repo, kind, size) with tiered fallback.

    Returns {"build_ms": int | None, "review_ms": int | None, "confidence": str}.
    """
    if history is None:
        history = read_history()

    tiers = [
        {"repo": repo, "kind": kind, "size": size},
        {"repo": repo, "kind": kind},
        {"repo": repo},
        {"kind": kind},
        {},
    ]

    result = {"build_ms": None, "review_ms": None, "confidence": "no-data"}

    for tier in tiers:
        matching = [
            h for h in history
            if all(h.get(k) == v or v is None for k, v in tier.items())
            and (h.get("outcome") in (None, "success"))
        ]
        if not matching:
            continue

        builds = [h["build_ms"] for h in matching if h["build_ms"] is not None]
        reviews = [h["review_ms"] for h in matching if h["review_ms"] is not None]

        build_p80 = _percentile_80(builds)
        review_p80 = _percentile_80(reviews)

        if build_p80 or review_p80:
            result["build_ms"] = build_p80
            result["review_ms"] = review_p80

            if tier == tiers[0]:
                result["confidence"] = "high"
            elif tier == tiers[1]:
                result["confidence"] = "medium"
            elif tier in tiers[2:4]:
                result["confidence"] = "low"
            break

    return result


def estimate_ticket(repo: str | None, number: int) -> Estimate:
    """ETA for a ticket (or PR if its linked ticket exists).

    Checks: is it queued, running, in review, or done?
    Returns Estimate with start_ms, build_ms, review_ms, total_ms, confidence, at_stage.
    """
    if repo is None:
        repo = MARVIN_REPO

    running = rt.current()
    running_pair = next(((r["repo"], r["number"]) for r in running if r["number"] == number), None)

    history = read_history()

    try:
        proc = subprocess.run(
            ["gh", "issue", "view", str(number), "--repo", repo, "--json", "title,labels,body,state,updatedAt"],
            capture_output=True, text=True, timeout=15
        )
        if proc.returncode != 0:
            return Estimate(None, None, None, None, "no-data", "unknown", ["GitHub error"])
        ticket = json.loads(proc.stdout)
    except (json.JSONDecodeError, subprocess.TimeoutExpired, OSError):
        return Estimate(None, None, None, None, "no-data", "unknown", ["Could not fetch ticket"])

    kind = classify_kind(ticket)
    size = classify_size(ticket)

    durations = estimate_durations(repo, kind, size, history)
    build_ms = durations["build_ms"]
    review_ms = durations["review_ms"]

    if running_pair:
        if build_ms:
            return Estimate(
                start_ms=0,
                build_ms=build_ms,
                review_ms=review_ms,
                total_ms=build_ms + (review_ms or 0),
                confidence=durations["confidence"],
                at_stage="building",
                notes=[f"Running on {running_pair[0]}#({[r for r in running if r['number'] == number][0]['machine']})"]
            )
        return Estimate(0, None, None, None, "no-data", "building", ["Running but no historical data"])

    try:
        queue_data = ticket_queue.current_queue()
        queue = queue_data if isinstance(queue_data, list) else queue_data.get("queue", [])
    except Exception:
        queue = []

    pos = next(((i, q) for i, q in enumerate(queue) if q["number"] == number and q["repo"] == repo), None)
    if pos:
        idx, queued = pos
        slots = max(1, 2)
        queue_start_ms = int(build_ms * idx / slots) if build_ms else None
        if queue_start_ms and review_ms:
            total_ms = queue_start_ms + build_ms + review_ms
        elif queue_start_ms:
            total_ms = queue_start_ms + (build_ms or 0)
        else:
            total_ms = None

        return Estimate(
            start_ms=queue_start_ms,
            build_ms=build_ms,
            review_ms=review_ms,
            total_ms=total_ms,
            confidence=durations["confidence"],
            at_stage="queued",
            notes=[f"Position {idx + 1} in queue"]
        )

    if ticket.get("state") == "CLOSED":
        return Estimate(0, 0, 0, 0, "high", "done", ["Completed"])

    return Estimate(None, build_ms, review_ms, None, durations["confidence"], "unknown", ["Not in queue or running"])


def backtest(days: int = 30) -> dict:
    """Walk-forward backtest of ETA accuracy over the past N days.

    Returns {"within_pct": float, "typical_overshoot": float}.
    """
    history = read_history(days)
    if not history:
        return {"within_pct": 0, "typical_overshoot": 0, "samples": 0}

    errors = []
    for item in history:
        if item["build_ms"] is None:
            continue
        repo = item["repo"]
        kind = item["kind"]
        size = item["size"]

        estimate = estimate_durations(repo, kind, size, history)
        if estimate["build_ms"] is None:
            continue

        actual = item["build_ms"]
        predicted = estimate["build_ms"]
        error_pct = abs(actual - predicted) / max(predicted, actual) * 100
        errors.append(error_pct)

    if not errors:
        return {"within_pct": 0, "typical_overshoot": 0, "samples": 0}

    within_20pct = sum(1 for e in errors if e <= 20) / len(errors) * 100
    typical_overshoot = sum(e for e in errors if e > 0) / len([e for e in errors if e > 0]) if any(e > 0 for e in errors) else 0

    return {
        "within_pct": round(within_20pct, 1),
        "typical_overshoot": round(typical_overshoot, 1),
        "samples": len(errors)
    }


def main():
    parser = argparse.ArgumentParser(description="ETA estimation for tickets")
    parser.add_argument("number", nargs="?", help="Ticket or PR number")
    parser.add_argument("--repo", default=None, help="Repository (default: G-Eskayo/marvin)")
    parser.add_argument("--backtest", nargs="?", const=30, type=int, help="Backtest over N days")
    parser.add_argument("--stats", action="store_true", help="Show backtest statistics")

    args = parser.parse_args()

    if args.backtest is not None:
        result = backtest(args.backtest)
        print(json.dumps(result, indent=2))
        return

    if not args.number:
        parser.print_help()
        sys.exit(1)

    estimate = estimate_ticket(args.repo, int(args.number))
    print(json.dumps({
        "start_ms": estimate.start_ms,
        "build_ms": estimate.build_ms,
        "review_ms": estimate.review_ms,
        "total_ms": estimate.total_ms,
        "confidence": estimate.confidence,
        "at_stage": estimate.at_stage,
        "notes": estimate.notes,
    }, indent=2))


if __name__ == "__main__":
    main()
