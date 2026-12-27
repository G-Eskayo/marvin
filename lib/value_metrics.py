#!/usr/bin/env python3
"""Value metrics: automate MARVIN's value measurements (tokens, cost, merge rate, speed…) as
trends with direction-of-good arrows, feeding the portfolio (marvin#1241).

Each metric:
- measures on a schedule (on-merge or nightly) or manually
- records a snapshot with direction-of-good
- becomes public-eligible when enough evidence holds across a task set
- emits to the publishing loop (#1146) when it changes and is eligible
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

import metrics_registry
import ticket_stages
import session_usage
import purpose_metrics
import inbox
import test_slot

try:
    from main_health import STATE as MAIN_HEALTH_STATE
except ImportError:
    MAIN_HEALTH_STATE = None


EVIDENCE_BAR_DAYS = 7
EVIDENCE_BAR_SNAPSHOTS = 5
EVIDENCE_BAR_TRIGGERS = 3

CATALOGUE = [
    {
        "name": "first-pass-merge-rate",
        "meaning": "% of tickets that merge on first attempt (no send-back)",
        "unit": "%",
        "direction": "up",
        "source": "ticket_stages",
        "trigger": "on-merge",
        "evidence_scope": "30 days, all tickets reaching done",
    },
    {
        "name": "send-back-rate",
        "meaning": "% of tickets sent back for revision before merge",
        "unit": "%",
        "direction": "down",
        "source": "ticket_stages",
        "trigger": "on-merge",
        "evidence_scope": "30 days, all tickets reaching done",
    },
    {
        "name": "ticket-to-merge-cycle-time",
        "meaning": "median days from claimed to done",
        "unit": "days",
        "direction": "down",
        "source": "ticket_stages",
        "trigger": "on-merge",
        "evidence_scope": "30 days, all tickets reaching done",
    },
    {
        "name": "tests-on-main-pass-rate",
        "meaning": "% of test runs that pass on main",
        "unit": "%",
        "direction": "up",
        "source": "main_health",
        "trigger": "nightly",
        "evidence_scope": "30 days, all recorded runs",
    },
    {
        "name": "tokens-per-merged-pr",
        "meaning": "mean tokens (input + output) per PR",
        "unit": "tokens",
        "direction": "down",
        "source": "session_usage",
        "trigger": "nightly",
        "evidence_scope": "30 days, marvin PRs with known usage",
    },
    {
        "name": "cost-usd-per-merged-pr",
        "meaning": "mean cost in USD per PR",
        "unit": "$",
        "direction": "down",
        "source": "ticket_stages",
        "trigger": "nightly",
        "evidence_scope": "30 days, marvin PRs with recorded cost",
    },
    {
        "name": "github-calls-per-day",
        "meaning": "GitHub API calls made per day",
        "unit": "calls",
        "direction": "down",
        "source": "purpose_metrics",
        "trigger": "on-merge",
        "evidence_scope": "1 day",
    },
    {
        "name": "stale-claims-leaked",
        "meaning": "stale claims seen in a day",
        "unit": "count",
        "direction": "down",
        "source": "purpose_metrics",
        "trigger": "nightly",
        "evidence_scope": "1 day",
    },
    {
        "name": "route-holdout-accuracy",
        "meaning": "accuracy of route classifier on holdout fixture",
        "unit": "%",
        "direction": "up",
        "source": "bench/holdout_fixture",
        "trigger": "nightly",
        "evidence_scope": "30 days, all runs",
    },
    {
        "name": "local-model-tokens-per-s",
        "meaning": "tokens/second of local model inference (Deepseek)",
        "unit": "tokens/s",
        "direction": "up",
        "source": "ticket #1212 (not shipped yet)",
        "trigger": "nightly",
        "evidence_scope": "30 days, all runs",
    },
    {
        "name": "machine-utilisation-within-ceiling",
        "meaning": "% of time within the CPU/RAM ceiling",
        "unit": "%",
        "direction": "up",
        "target_range": [80, 95],
        "source": "tickets #1198/#1227 (not shipped yet)",
        "trigger": "nightly",
        "evidence_scope": "30 days, all recorded intervals",
    },
]


MEASURES: dict[str, Callable[[], float]] = {}


def validate_catalogue() -> None:
    """Ensure every catalogue entry has required fields with valid values."""
    required = {"name", "meaning", "unit", "direction", "source", "trigger", "evidence_scope"}
    valid_directions = {"up", "down", "band"}
    valid_triggers = {"on-merge", "nightly"}

    for entry in CATALOGUE:
        missing = required - set(entry.keys())
        if missing:
            raise ValueError(f"Catalogue entry {entry.get('name', '?')!r} missing: {missing}")

        if entry["direction"] not in valid_directions:
            raise ValueError(
                f"Entry {entry['name']!r}: direction {entry['direction']!r} not in {valid_directions}"
            )

        if entry["trigger"] not in valid_triggers:
            raise ValueError(
                f"Entry {entry['name']!r}: trigger {entry['trigger']!r} not in {valid_triggers}"
            )


def window_direction(points: list[float], k: int = 5, higher_is_better: bool = True) -> str:
    """Compare last-K vs previous-K points to detect trend direction.

    Returns 'up' (rising), 'down' (falling), or 'stable' (no clear trend).
    Handles fewer than 2*k points gracefully.
    """
    if len(points) < 2:
        return "stable"

    k = min(k, len(points) // 2) or 1

    if len(points) < 2 * k:
        last_k = points[-k:]
        prev_k = points[: len(points) - k]
    else:
        last_k = points[-k:]
        prev_k = points[-2 * k : -k]

    if not prev_k or not last_k:
        return "stable"

    last_avg = sum(last_k) / len(last_k)
    prev_avg = sum(prev_k) / len(prev_k)
    delta = last_avg - prev_avg

    tol = max(1e-9, abs(prev_avg) * 1e-3)
    if abs(delta) <= tol:
        return "stable"

    return "up" if delta > 0 else "down"


def is_public_eligible(
    metric_name: str, history: list[dict], evidence_bar: tuple[int, int, int] | None = None
) -> bool:
    """Check if a metric's history qualifies for public display.

    Evidence bar: (snapshots, days, triggers) — all three must be met.
    """
    if evidence_bar is None:
        evidence_bar = (EVIDENCE_BAR_SNAPSHOTS, EVIDENCE_BAR_DAYS, EVIDENCE_BAR_TRIGGERS)

    min_snapshots, min_days, min_triggers = evidence_bar

    if not history or len(history) < min_snapshots:
        return False

    dates = set()
    for snap in history:
        try:
            ts = datetime.fromisoformat(snap["timestamp"].replace("Z", "+00:00"))
            dates.add(ts.date())
        except (ValueError, KeyError, AttributeError):
            pass

    span_days = (max(dates) - min(dates)).days if dates else 0
    if span_days < min_days:
        return False

    trigger_count = {}
    for snap in history:
        ts_str = snap.get("timestamp", "")
        date_part = ts_str.split("T")[0] if ts_str else ""

        entry = next((e for e in CATALOGUE if e["name"] == metric_name), None)
        trigger = entry["trigger"] if entry else "unknown"
        trigger_count[f"{date_part}:{trigger}"] = 1

    if len(trigger_count) < min_triggers:
        return False

    return True


def _first_pass_rate() -> float:
    """% of tickets that merged on first attempt (no send-back)."""
    tickets = ticket_stages.list_tracked_tickets()
    if not tickets:
        raise ValueError("no tracked tickets")

    done_tickets = []
    for t in tickets:
        stages = ticket_stages.read_stages(t)
        done_event = next((e for e in reversed(stages) if e["stage"] == "done"), None)
        if done_event:
            done_tickets.append((t, stages))

    if not done_tickets:
        raise ValueError("no tickets reached done stage")

    first_pass = 0
    for t, stages in done_tickets:
        has_send_back = any(e["stage"] == "verifying" and e["status"] == "failed" for e in stages)
        if not has_send_back:
            first_pass += 1

    return 100.0 * first_pass / len(done_tickets)


def _send_back_rate() -> float:
    """% of tickets sent back for revision."""
    tickets = ticket_stages.list_tracked_tickets()
    if not tickets:
        raise ValueError("no tracked tickets")

    done_tickets = []
    for t in tickets:
        stages = ticket_stages.read_stages(t)
        done_event = next((e for e in reversed(stages) if e["stage"] == "done"), None)
        if done_event:
            done_tickets.append((t, stages))

    if not done_tickets:
        raise ValueError("no tickets reached done stage")

    sent_back = 0
    for t, stages in done_tickets:
        has_send_back = any(e["stage"] == "verifying" and e["status"] == "failed" for e in stages)
        if has_send_back:
            sent_back += 1

    return 100.0 * sent_back / len(done_tickets)


def _cycle_time_days() -> float:
    """Median days from claimed to done."""
    tickets = ticket_stages.list_tracked_tickets()
    if not tickets:
        raise ValueError("no tracked tickets")

    cycle_times = []
    for t in tickets:
        stages = ticket_stages.read_stages(t)
        claimed = next((e for e in stages if e["stage"] == "claimed"), None)
        done = next((e for e in reversed(stages) if e["stage"] == "done"), None)

        if not claimed or not done:
            continue

        try:
            claimed_dt = datetime.fromisoformat(claimed["timestamp"].replace("Z", "+00:00"))
            done_dt = datetime.fromisoformat(done["timestamp"].replace("Z", "+00:00"))
            delta = (done_dt - claimed_dt).total_seconds() / 86400
            if delta >= 0:
                cycle_times.append(delta)
        except (ValueError, KeyError):
            continue

    if not cycle_times:
        raise ValueError("no completed ticket cycles")

    cycle_times.sort()
    mid = len(cycle_times) // 2
    return float(cycle_times[mid] if len(cycle_times) % 2 else (cycle_times[mid - 1] + cycle_times[mid]) / 2)


def _tests_on_main_pass_rate() -> float:
    """% of test runs on main that pass."""
    if MAIN_HEALTH_STATE is None or not MAIN_HEALTH_STATE.exists():
        raise OSError("main-health.json not found")

    try:
        state = json.loads(MAIN_HEALTH_STATE.read_text())
    except (json.JSONDecodeError, OSError) as e:
        raise OSError(f"main-health.json unreadable: {e}")

    if "ok" not in state:
        raise ValueError("main-health.json missing 'ok' field")

    return 100.0 if state.get("ok") else 0.0


def _tokens_per_merged_pr() -> float:
    """Mean tokens per merged PR (marvin project only)."""
    out_path = session_usage.OUT_PATH
    if not out_path.exists():
        raise OSError(f"token-usage.json not found at {out_path}")

    try:
        data = json.loads(out_path.read_text())
    except (json.JSONDecodeError, OSError) as e:
        raise OSError(f"token-usage.json unreadable: {e}")

    by_ticket = data.get("by_ticket", [])
    marvin_prs = [t for t in by_ticket if t.get("project") == "marvin"]

    if not marvin_prs:
        raise ValueError("no marvin PRs with token data")

    total_tokens = sum(t.get("output", 0) for t in marvin_prs)
    return total_tokens / len(marvin_prs)


def _cost_usd_per_merged_pr() -> float:
    """Mean cost in USD per PR (marvin project only)."""
    tickets = ticket_stages.list_tracked_tickets()
    if not tickets:
        raise ValueError("no tracked tickets")

    costs = []
    for t in tickets:
        stages = ticket_stages.read_stages(t)
        for e in stages:
            if e.get("cost_usd") is not None:
                costs.append(e["cost_usd"])

    if not costs:
        raise ValueError("no tickets with cost data")

    return sum(costs) / len(costs)


def _route_holdout_accuracy() -> float:
    """Accuracy of route classifier on holdout fixture."""
    try:
        from bench.compare_route_classifiers import _classify_row
        from bench.holdout_fixture import HOLDOUT_FIXTURE
    except ImportError as e:
        raise ImportError(f"holdout fixtures not available: {e}")

    if not HOLDOUT_FIXTURE:
        raise ValueError("holdout fixture is empty")

    correct = 0
    for row in HOLDOUT_FIXTURE:
        try:
            predicted = _classify_row(row)
            actual = row.get("route")
            if predicted == actual:
                correct += 1
        except Exception:
            continue

    if not correct:
        raise ValueError("holdout accuracy could not be computed")

    return 100.0 * correct / len(HOLDOUT_FIXTURE)


def _stub_local_model_tokens_per_s() -> float:
    """Stub: local model tokens/s (source not shipped yet, ticket #1212)."""
    raise OSError("source not shipped yet (#1212)")


def _stub_machine_utilisation_within_ceiling() -> float:
    """Stub: machine utilisation within ceiling (sources not shipped yet, tickets #1198/#1227)."""
    raise OSError("source not shipped yet (#1198, #1227)")


MEASURES = {
    "first-pass-merge-rate": _first_pass_rate,
    "send-back-rate": _send_back_rate,
    "ticket-to-merge-cycle-time": _cycle_time_days,
    "tests-on-main-pass-rate": _tests_on_main_pass_rate,
    "tokens-per-merged-pr": _tokens_per_merged_pr,
    "cost-usd-per-merged-pr": _cost_usd_per_merged_pr,
    "github-calls-per-day": lambda: purpose_metrics.MEASURES["github-calls-per-day"](),
    "stale-claims-leaked": lambda: purpose_metrics._stale_relay("leaked"),
    "route-holdout-accuracy": _route_holdout_accuracy,
    "local-model-tokens-per-s": _stub_local_model_tokens_per_s,
    "machine-utilisation-within-ceiling": _stub_machine_utilisation_within_ceiling,
}


def measure_and_record(name: str, now: datetime | None = None, catalogue_entry: dict | None = None) -> None:
    """Measure one metric and record the snapshot. Rejects bad values, logs gaps, never crashes."""
    if catalogue_entry is None:
        catalogue_entry = next((e for e in CATALOGUE if e["name"] == name), None)
        if not catalogue_entry:
            raise ValueError(f"unknown metric: {name}")

    measure_fn = MEASURES.get(name)
    if not measure_fn:
        raise ValueError(f"no measure function for {name}")

    gap_reason = None
    value = None

    try:
        value = measure_fn()
    except Exception as e:
        gap_reason = str(e)
        value = None

    if value is not None and not isinstance(value, (int, float)):
        gap_reason = f"invalid type: {type(value)}"
        value = None
    elif value is not None:
        import math

        if math.isnan(value):
            gap_reason = "NaN"
            value = None
        elif value < 0 and catalogue_entry["direction"] == "up":
            gap_reason = f"impossible negative value for 'up' direction: {value}"
            value = None

    record_dict = {
        name: {
            "value": value,
            "higher_is_better": catalogue_entry["direction"] in ("up", "band"),
        }
    }
    if gap_reason:
        record_dict[name]["gap"] = gap_reason

    metrics_registry.record("value-metrics", record_dict, machine=None)


_WATERMARK_FILE = Path.home() / ".claude" / "logs" / "value-metrics-watermark.json"


def _read_watermark() -> str | None:
    """Read the last recorded timestamp watermark."""
    if not _WATERMARK_FILE.exists():
        return None
    try:
        data = json.loads(_WATERMARK_FILE.read_text())
        return data.get("last_done_timestamp")
    except (json.JSONDecodeError, OSError):
        return None


def _write_watermark(timestamp: str) -> None:
    """Write a new watermark."""
    _WATERMARK_FILE.parent.mkdir(parents=True, exist_ok=True)
    _WATERMARK_FILE.write_text(json.dumps({"last_done_timestamp": timestamp}))


def after_merge(now: datetime | None = None) -> None:
    """Run every on-merge metric and emit public-eligible changes."""
    on_merge_metrics = [e for e in CATALOGUE if e["trigger"] == "on-merge"]

    tickets = ticket_stages.list_tracked_tickets()
    newest_done_ts = None
    for t in tickets:
        stages = ticket_stages.read_stages(t)
        for e in stages:
            if e["stage"] == "done" and "timestamp" in e:
                try:
                    ts = datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00"))
                    if newest_done_ts is None or ts > newest_done_ts:
                        newest_done_ts = ts
                except ValueError:
                    pass

    last_watermark = _read_watermark()
    if newest_done_ts and last_watermark:
        last_ts = datetime.fromisoformat(last_watermark.replace("Z", "+00:00"))
        if newest_done_ts <= last_ts:
            return

    for entry in on_merge_metrics:
        try:
            measure_and_record(entry["name"], now=now, catalogue_entry=entry)
        except Exception:
            pass

    if newest_done_ts:
        _write_watermark(newest_done_ts.isoformat())

    for entry in on_merge_metrics:
        history = metrics_registry._load_snapshots("value-metrics")
        if is_public_eligible(entry["name"], history):
            latest_snap = history[-1]["metrics"].get(entry["name"]) if history else None
            if latest_snap and latest_snap.get("value") is not None:
                snapshots_before_last = history[:-1] if len(history) > 1 else []
                baseline_snap = snapshots_before_last[-1]["metrics"].get(entry["name"]) if snapshots_before_last else None

                if baseline_snap and baseline_snap.get("value") is not None:
                    comparison = metrics_registry.compare(
                        "value-metrics",
                        {entry["name"]: baseline_snap},
                        {entry["name"]: latest_snap},
                    )
                    if comparison.get("verdict") != "unchanged":
                        inbox.add(
                            "public-metrics",
                            {
                                "title": f"Value metric updated: {entry['name']}",
                                "body": f"{entry['meaning']}: {latest_snap.get('value')}",
                                "metric_name": entry["name"],
                                "source": entry["source"],
                            },
                        )
                elif baseline_snap is None:
                    inbox.add(
                        "public-metrics",
                        {
                            "title": f"Value metric first measurement: {entry['name']}",
                            "body": f"{entry['meaning']}: {latest_snap.get('value')}",
                            "metric_name": entry["name"],
                            "source": entry["source"],
                        },
                    )


def run_nightly(now: datetime | None = None) -> None:
    """Run every nightly metric, gated to one machine."""
    nightly_metrics = [e for e in CATALOGUE if e["trigger"] == "nightly"]

    with test_slot.slot("value-metrics (nightly)"):
        for entry in nightly_metrics:
            try:
                measure_and_record(entry["name"], now=now, catalogue_entry=entry)
            except Exception:
                pass


def main():
    parser = argparse.ArgumentParser(description="Value metrics measurement and recording")
    subparsers = parser.add_subparsers(dest="command")

    subparsers.add_parser("catalogue", help="Print the catalogue")
    subparsers.add_parser("validate", help="Validate the catalogue")

    measure_parser = subparsers.add_parser("measure", help="Measure a single metric")
    measure_parser.add_argument("name", help="metric name")

    subparsers.add_parser("after-merge", help="Run on-merge metrics")
    subparsers.add_parser("nightly", help="Run nightly metrics")

    args = parser.parse_args()

    if args.command == "catalogue":
        for entry in CATALOGUE:
            print(f"{entry['name']}: {entry['meaning']}")
    elif args.command == "validate":
        validate_catalogue()
        print("Catalogue valid")
    elif args.command == "measure":
        try:
            entry = next((e for e in CATALOGUE if e["name"] == args.name), None)
            if not entry:
                print(f"Unknown metric: {args.name}", file=sys.stderr)
                sys.exit(1)
            measure_and_record(args.name, catalogue_entry=entry)
            print(f"Recorded: {args.name}")
        except Exception as e:
            print(f"Error measuring {args.name}: {e}", file=sys.stderr)
            sys.exit(1)
    elif args.command == "after-merge":
        after_merge()
        print("After-merge metrics recorded")
    elif args.command == "nightly":
        run_nightly()
        print("Nightly metrics recorded")
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
