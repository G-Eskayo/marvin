#!/usr/bin/env python3
"""Value metrics: quality signals for the system itself (marvin#1241).

A value metric measures something about MARVIN's own fitness: first-pass-rate,
cycle time, test reliability, token efficiency. Unlike purpose metrics (tied to
tickets' promised effects), value metrics track system health continuously, used
to decide what's worth shipping publicly and to flag regressions.

Catalogue schema: name → {meaning, unit, direction, source, trigger, evidence_scope,
[target_range]}. Pure functions: window_direction (windowed trend), is_public_eligible
(evidence bar check). Measure functions reuse ticket_stages, main_health, session_usage,
bench/validate_holdout. Delegating wrappers forward to purpose_metrics for GitHub calls
and similar. measure_and_record runs one metric and records to metrics_registry. after_merge
(merge hook) and run_nightly are the entry points.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

import inbox  # noqa: E402
import metrics_registry  # noqa: E402


# ── Catalogue: schema definition ──────────────────────────────────────────────────────

CATALOGUE: dict[str, dict[str, Any]] = {
    "first-pass-rate": {
        "meaning": "Fraction of PRs merged on first attempt (no rebuild)",
        "unit": "ratio",
        "direction": "up",
        "source": "ticket_stages: claimed→done without rebuilding",
        "trigger": "nightly",
        "evidence_scope": "Last 30 merged tickets",
    },
    "send-back-rate": {
        "meaning": "Fraction of PRs that required a rebuild (failed verification)",
        "unit": "ratio",
        "direction": "down",
        "source": "ticket_stages: rebuilding events",
        "trigger": "nightly",
        "evidence_scope": "Last 30 merged tickets",
    },
    "cycle-time-days": {
        "meaning": "Median days from claimed to done",
        "unit": "days",
        "direction": "down",
        "source": "ticket_stages: claimed timestamp to done timestamp",
        "trigger": "nightly",
        "evidence_scope": "Last 30 merged tickets",
    },
    "tests-on-main-pass-rate": {
        "meaning": "Fraction of main health checks that passed (no code failures)",
        "unit": "ratio",
        "direction": "up",
        "source": "main_health.STATE: ok flag",
        "trigger": "nightly",
        "evidence_scope": "Last 7 days of main-health refreshes",
    },
    "tokens-per-merged-pr": {
        "meaning": "Average tokens consumed per merged PR",
        "unit": "tokens",
        "direction": "down",
        "source": "session_usage: by_ticket output tokens",
        "trigger": "on-merge",
        "evidence_scope": "Top 20 recent merged PRs",
    },
    "cost-usd-per-merged-pr": {
        "meaning": "Average USD cost per merged PR",
        "unit": "USD",
        "direction": "down",
        "source": "session_usage + ticket_stages cost_usd",
        "trigger": "on-merge",
        "evidence_scope": "Top 20 recent merged PRs",
    },
    "route-holdout-accuracy": {
        "meaning": "Classifier accuracy on held-out test set",
        "unit": "ratio",
        "direction": "up",
        "source": "bench/validate_holdout.py: keyword + embed classifier",
        "trigger": "nightly",
        "evidence_scope": "Current holdout fixture",
    },
    "github-calls-per-day": {
        "meaning": "GitHub API calls made via the gate per day",
        "unit": "calls",
        "direction": "down",
        "source": "purpose_metrics.MEASURES (delegated)",
        "trigger": "nightly",
        "evidence_scope": "Last 7 days (from bin/gh logs)",
    },
    "local-model-tokens-per-s": {
        "meaning": "Tokens per second from local model inference",
        "unit": "tokens/s",
        "direction": "up",
        "source": "not shipped yet (#1212)",
        "trigger": "nightly",
        "evidence_scope": "pending: local model logging setup",
    },
    "machine-utilisation-within-ceiling": {
        "meaning": "Fraction of time machine is under utilization ceiling",
        "unit": "ratio",
        "direction": "up",
        "source": "not shipped yet (#1198, #1227)",
        "trigger": "nightly",
        "evidence_scope": "pending: resource monitoring",
    },
}


def validate_catalogue() -> None:
    """Validate that the catalogue has all required fields."""
    for name, entry in CATALOGUE.items():
        assert isinstance(name, str), f"name {name!r} not a string"
        assert "meaning" in entry and isinstance(entry["meaning"], str)
        assert "unit" in entry and isinstance(entry["unit"], str)
        assert entry["direction"] in ("up", "down", "band")
        assert "source" in entry and isinstance(entry["source"], str)
        assert entry["trigger"] in ("on-merge", "nightly")
        assert "evidence_scope" in entry and isinstance(entry["evidence_scope"], str)
        if entry["direction"] == "band":
            assert "target_range" in entry and len(entry["target_range"]) == 2


# ── Pure functions: windowing and eligibility ─────────────────────────────────────────

def window_direction(
    points: list[dict],
    k: int = 5,
    higher_is_better: bool = True,
) -> dict | None:
    """Compare last K vs previous K values to judge trend direction.

    Args:
        points: list of dicts with "value" key, chronologically ordered (oldest first)
        k: window size
        higher_is_better: True → up means improvement, False → down means improvement

    Returns:
        {"direction": "up"/"down"/"stable", "last_window_avg", "prev_window_avg"}
        or None if insufficient data.
    """
    if len(points) < 2 * k:
        return None

    last_window = [p["value"] for p in points[-k:]]
    prev_window = [p["value"] for p in points[-2 * k : -k]]

    last_avg = sum(last_window) / len(last_window)
    prev_avg = sum(prev_window) / len(prev_window)

    # Small change tolerance: if change < 1% and prev_avg > 0, call it stable
    if prev_avg > 0:
        rel_change = abs(last_avg - prev_avg) / prev_avg
        if rel_change < 0.01:
            direction = "stable"
        elif (last_avg > prev_avg) == higher_is_better:
            direction = "up"
        else:
            direction = "down"
    else:
        # Can't compare percentages to 0; use absolute change
        if abs(last_avg - prev_avg) < 0.001:
            direction = "stable"
        elif (last_avg > prev_avg) == higher_is_better:
            direction = "up"
        else:
            direction = "down"

    return {
        "direction": direction,
        "last_window_avg": last_avg,
        "prev_window_avg": prev_avg,
    }


def is_public_eligible(
    history: list[dict],
    evidence_bar: str = "conservative",
    now: datetime | None = None,
) -> bool:
    """Check if a metric's history is old and stable enough to publish.

    Conservative: > 7 days, stable trend.
    Moderate: > 3 days.

    Args:
        history: list of snapshot dicts from metrics_registry, each with "timestamp"
        evidence_bar: "conservative", "moderate", or "liberal"
        now: reference time (defaults to current UTC)

    Returns:
        True if eligible for public display.
    """
    if not history:
        return False

    now = now or datetime.now(timezone.utc)
    oldest_snapshot = history[0]

    try:
        oldest_time = datetime.fromisoformat(oldest_snapshot["timestamp"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return False

    age_days = (now - oldest_time).total_seconds() / 86400

    min_age = {"conservative": 7, "moderate": 3, "liberal": 1}.get(evidence_bar, 7)
    if age_days < min_age:
        return False

    # Check for stable trend if we have enough points
    if len(history) >= 4:
        points = [{"value": s.get("metrics", {}).get("value", 0)} for s in history]
        trend = window_direction(points, k=min(3, len(history) // 2), higher_is_better=True)
        if trend and trend["direction"] != "stable":
            return False  # Unstable trend: not ready to publish

    return True


# ── Measure functions: data extraction ────────────────────────────────────────────────

def _read_ticket_stages(ticket_number: int) -> list[dict]:
    """Read one ticket's stage history."""
    import ticket_stages as ts
    return ts.read_stages(ticket_number)


def _first_pass_rate(limit_tickets: int = 30) -> float:
    """Fraction of recent PRs merged without rebuild."""
    import ticket_stages as ts

    tickets = ts.list_tracked_tickets()[-limit_tickets:]
    if not tickets:
        return 0.0

    passed_first_time = 0
    for ticket_num in tickets:
        stages = _read_ticket_stages(ticket_num)
        if not stages:
            continue

        # If we see "rebuilding", it's not first-pass
        has_rebuild = any(s.get("stage") == "rebuilding" for s in stages)
        if not has_rebuild and any(s.get("stage") == "done" and s.get("status") == "passed" for s in stages):
            passed_first_time += 1

    return passed_first_time / len(tickets) if tickets else 0.0


def _send_back_rate(limit_tickets: int = 30) -> float:
    """Fraction of recent PRs that went into rebuilding."""
    import ticket_stages as ts

    tickets = ts.list_tracked_tickets()[-limit_tickets:]
    if not tickets:
        return 0.0

    sent_back = 0
    for ticket_num in tickets:
        stages = _read_ticket_stages(ticket_num)
        if any(s.get("stage") == "rebuilding" for s in stages):
            sent_back += 1

    return sent_back / len(tickets) if tickets else 0.0


def _cycle_time_days(limit_tickets: int = 30) -> float:
    """Median days from claimed to done for recent tickets."""
    import ticket_stages as ts

    tickets = ts.list_tracked_tickets()[-limit_tickets:]
    if not tickets:
        return 0.0

    cycle_times = []
    for ticket_num in tickets:
        stages = _read_ticket_stages(ticket_num)
        if not stages:
            continue

        claimed_time = None
        done_time = None
        for s in stages:
            if s.get("stage") == "claimed" and s.get("status") == "started":
                claimed_time = s.get("timestamp")
            if s.get("stage") == "done" and s.get("status") == "passed":
                done_time = s.get("timestamp")

        if claimed_time and done_time:
            try:
                start = datetime.fromisoformat(claimed_time.replace("Z", "+00:00"))
                end = datetime.fromisoformat(done_time.replace("Z", "+00:00"))
                cycle_times.append((end - start).total_seconds() / 86400)
            except (ValueError, AttributeError):
                pass

    if not cycle_times:
        return 0.0

    cycle_times.sort()
    mid = len(cycle_times) // 2
    return cycle_times[mid] if len(cycle_times) % 2 else (cycle_times[mid - 1] + cycle_times[mid]) / 2


def _read_main_health() -> dict:
    """Read the latest main health state."""
    import main_health

    state_path = main_health.STATE
    if state_path.exists():
        try:
            return json.loads(state_path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"ok": False}


def _tests_on_main_pass_rate() -> float:
    """Check if the last main health test passed."""
    state = _read_main_health()
    # Return 1.0 if ok, 0.0 if not
    return 1.0 if state.get("ok") else 0.0


def _read_session_usage() -> dict:
    """Read the latest session usage snapshot."""
    import session_usage

    out_path = session_usage.OUT_PATH
    if out_path.exists():
        try:
            return json.loads(out_path.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {"by_ticket": []}


def _tokens_and_cost_per_merged_pr(merged_prs_count: int = 20) -> dict:
    """Average tokens and cost per merged PR from recent usage."""
    usage = _read_session_usage()
    by_ticket = usage.get("by_ticket", [])[:merged_prs_count]

    if not by_ticket:
        return {"avg_tokens_per_pr": 0.0, "avg_cost_per_pr": 0.0}

    total_tokens = sum(t.get("output", 0) for t in by_ticket)
    total_cost = sum(t.get("cost_usd", 0) for t in by_ticket if t.get("cost_usd"))

    n = len(by_ticket)
    return {
        "avg_tokens_per_pr": total_tokens / n if n else 0.0,
        "avg_cost_per_pr": total_cost / n if n else 0.0,
    }


def _run_holdout_validation() -> dict:
    """Run bench/validate_holdout and capture results."""
    import subprocess

    bench_path = Path(__file__).resolve().parent.parent / "bench" / "validate_holdout.py"
    if not bench_path.exists():
        raise OSError(f"validate_holdout.py not found at {bench_path}")

    # Run the validation script and parse output
    p = subprocess.run(
        [sys.executable, str(bench_path)],
        capture_output=True,
        text=True,
        timeout=120,
    )

    # Parse stdout for accuracy numbers
    output = p.stdout
    kw_acc = None
    embed_acc = None

    for line in output.splitlines():
        if "keyword accuracy:" in line:
            # "keyword accuracy: 123/456 (95%)"
            parts = line.split()
            if parts:
                try:
                    fraction = parts[-2]  # "95%"
                    kw_acc = float(fraction.rstrip("%")) / 100
                except (ValueError, IndexError):
                    pass
        if "embed accuracy:" in line:
            parts = line.split()
            if parts:
                try:
                    fraction = parts[-2]
                    embed_acc = float(fraction.rstrip("%")) / 100
                except (ValueError, IndexError):
                    pass

    return {"keyword_accuracy": kw_acc, "embed_accuracy": embed_acc}


def _route_holdout_accuracy() -> float:
    """Route classifier accuracy on held-out test set (average of keyword and embed)."""
    try:
        result = _run_holdout_validation()
        # Average keyword and embed accuracies; if either is None, raise so the gap is recorded
        kw = result.get("keyword_accuracy")
        embed = result.get("embed_accuracy")
        if kw is None or embed is None:
            raise ValueError(f"holdout validation missing accuracies: {result}")
        return (kw + embed) / 2
    except Exception as e:
        raise OSError(f"holdout validation failed: {e}")


# ── Delegating wrappers: forward to purpose_metrics ──────────────────────────────────

DELEGATING_MEASURES: dict[str, str] = {
    "github-calls-per-day": "github-calls-per-day",
}


def _github_calls_per_day() -> float:
    """Delegate to purpose_metrics.MEASURES."""
    try:
        import purpose_metrics as pm
        return pm.MEASURES["github-calls-per-day"]()
    except Exception as e:
        raise OSError(f"github-calls-per-day measure failed: {e}")


# ── Stub entries for future metrics ──────────────────────────────────────────────────

def _local_model_tokens_per_s() -> float:
    """Stub: local model inference speed."""
    raise OSError("local-model-tokens-per-s: source not shipped yet (#1212)")


def _machine_utilisation_within_ceiling() -> float:
    """Stub: machine utilization monitoring."""
    raise OSError("machine-utilisation-within-ceiling: source not shipped yet (#1198, #1227)")


# ── Measure registry: maps name → function ───────────────────────────────────────────

MEASURES: dict[str, Callable] = {
    "first-pass-rate": _first_pass_rate,
    "send-back-rate": _send_back_rate,
    "cycle-time-days": _cycle_time_days,
    "tests-on-main-pass-rate": _tests_on_main_pass_rate,
    "tokens-per-merged-pr": lambda **kw: _tokens_and_cost_per_merged_pr().get("avg_tokens_per_pr", 0.0),
    "cost-usd-per-merged-pr": lambda **kw: _tokens_and_cost_per_merged_pr().get("avg_cost_per_pr", 0.0),
    "route-holdout-accuracy": _route_holdout_accuracy,
    "github-calls-per-day": _github_calls_per_day,
    "local-model-tokens-per-s": _local_model_tokens_per_s,
    "machine-utilisation-within-ceiling": _machine_utilisation_within_ceiling,
}


# ── Main recording logic ──────────────────────────────────────────────────────────────

def _flagged_before(pr_url: str) -> bool:
    """Check if we've already processed this PR."""
    # Simple implementation: check a marker file
    marker_dir = Path.home() / ".claude" / "logs" / "value-metrics-processed"
    marker_dir.mkdir(parents=True, exist_ok=True)

    import hashlib
    marker_name = hashlib.sha256(pr_url.encode()).hexdigest()[:16]
    return (marker_dir / marker_name).exists()


def _mark_flagged(pr_url: str) -> None:
    """Mark this PR as processed."""
    marker_dir = Path.home() / ".claude" / "logs" / "value-metrics-processed"
    marker_dir.mkdir(parents=True, exist_ok=True)

    import hashlib
    marker_name = hashlib.sha256(pr_url.encode()).hexdigest()[:16]
    (marker_dir / marker_name).touch()


def _run_on_merge_metrics() -> dict:
    """Run all on-merge metrics."""
    results = {}
    for name, entry in CATALOGUE.items():
        if entry["trigger"] != "on-merge":
            continue

        if name not in MEASURES:
            continue

        try:
            value = MEASURES[name]()
            results[name] = value
        except Exception as e:
            results[name] = {"gap": str(e)}

    return results


def _is_eligible_for_public(metrics: dict) -> bool:
    """Check if metrics are ready for public display."""
    # Simple heuristic: at least one metric measured, no gaps
    has_value = any(isinstance(v, (int, float)) for v in metrics.values())
    has_gap = any(isinstance(v, dict) and "gap" in v for v in metrics.values())
    return has_value and not has_gap


def measure_and_record(
    name: str,
    now: datetime | None = None,
) -> None:
    """Measure one metric and record it.

    Logs gaps (source not ready) but never crashes.
    """
    now = now or datetime.now(timezone.utc)

    if name not in CATALOGUE:
        print(f"[value-metrics] unknown metric: {name}", file=sys.stderr)
        return

    if name not in MEASURES:
        print(f"[value-metrics] no measure function for {name}", file=sys.stderr)
        return

    try:
        value = MEASURES[name]()
        metrics = {
            name: {
                "value": value,
                "higher_is_better": CATALOGUE[name]["direction"] == "up",
            }
        }
    except OSError as e:
        # Source not ready (expected for stubs); include null value so dashboard doesn't crash
        metrics = {
            name: {
                "value": None,
                "gap": str(e),
                "higher_is_better": CATALOGUE[name]["direction"] == "up",
            }
        }
        print(f"[value-metrics] gap in {name}: {e}", file=sys.stderr)
    except Exception as e:
        # Unexpected failure; include null value so dashboard doesn't crash
        metrics = {
            name: {
                "value": None,
                "gap": f"measure failed: {e}",
                "higher_is_better": CATALOGUE[name]["direction"] == "up",
            }
        }
        print(f"[value-metrics] error measuring {name}: {e}", file=sys.stderr)

    metrics_registry.record("value-metrics", metrics)


def after_merge(pr_url: str) -> None:
    """Process a merged PR: measure on-merge metrics, check eligibility, add to inbox."""
    if _flagged_before(pr_url):
        return

    _mark_flagged(pr_url)

    metrics = _run_on_merge_metrics()

    if _is_eligible_for_public(metrics):
        # Add entry to public-metrics inbox
        try:
            item = {
                "title": f"PR {pr_url.split('/')[-1]}: value metrics",
                "body": json.dumps(metrics, indent=2),
                "source": "value-metrics.after_merge",
            }
            inbox.add("public-metrics", item, root=inbox.default_root())
        except Exception as e:
            print(f"[value-metrics] failed to add to inbox: {e}", file=sys.stderr)


def run_nightly() -> None:
    """Run all nightly metrics."""
    for name, entry in CATALOGUE.items():
        if entry["trigger"] == "nightly":
            measure_and_record(name)


# ── CLI ───────────────────────────────────────────────────────────────────────────────

def cli() -> None:
    """Command-line interface."""
    parser = argparse.ArgumentParser(description="Value metrics: system health signals")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("catalogue", help="List all metrics in the catalogue")

    measure_parser = subparsers.add_parser("measure", help="Measure one metric")
    measure_parser.add_argument("name", help="Metric name")

    merge_parser = subparsers.add_parser("after-merge", help="Process a merged PR")
    merge_parser.add_argument("--pr-url", required=True, help="PR URL")

    subparsers.add_parser("nightly", help="Run all nightly metrics")

    args = parser.parse_args()

    if args.command == "catalogue":
        validate_catalogue()
        for name, entry in sorted(CATALOGUE.items()):
            print(f"{name}:")
            print(f"  meaning: {entry['meaning']}")
            print(f"  unit: {entry['unit']}")
            print(f"  direction: {entry['direction']}")
            print(f"  trigger: {entry['trigger']}")

    elif args.command == "measure":
        try:
            measure_and_record(args.name)
            print(f"measured {args.name}")
        except KeyError:
            print(f"unknown metric: {args.name}", file=sys.stderr)
            sys.exit(1)

    elif args.command == "after-merge":
        after_merge(args.pr_url)
        print(f"processed merge for {args.pr_url}")

    elif args.command == "nightly":
        run_nightly()
        print("ran nightly metrics")

    else:
        parser.print_help()


if __name__ == "__main__":
    cli()
