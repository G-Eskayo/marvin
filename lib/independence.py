#!/usr/bin/env python3
"""Independence measure per kind of work (marvin#875): can MARVIN run without the paid plan?

Tracks quality and latency for different work kinds (coding, research, review, etc.) by comparing
local runs against paid baseline metrics. Ledger stores daily per-device summaries; the report
merges 30 days across Macs and computes whether local runs meet the bar (quality ≥ 95%, latency ≤ 1.5×).

    independence.py daily                                    collect and record today's coding runs
    independence.py report --kind <k> [--days 30] [--text]  30-day trend for a kind
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import math
import socket
import sys
import tempfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

HOME = Path.home()
LEDGER_PATH = HOME / ".claude" / "logs" / "independence-ledger.jsonl"

KINDS = ("coding", "research", "review", "embeddings_search", "transcription", "voice")
QUALITY_FLOOR_RATIO = 0.95        # local quality must be ≥ 95% of paid median to pass
LATENCY_CEILING_RATIO = 1.5       # local latency must be ≤ 1.5× paid median to pass


def meets_bar(run_quality: float | None, run_latency_s: float | None,
              baseline_quality: float | None, baseline_latency_s: float | None) -> bool | None:
    """Pure function: does this run meet the bar against a baseline?

    Returns True if the run passes both quality and latency floors, False if it fails either,
    None if either input is unmeasured. Unmeasured baseline (None) is not a failure condition.
    """
    if run_quality is None or run_latency_s is None:
        return None
    if baseline_quality is None and baseline_latency_s is None:
        return None

    passes = True
    if baseline_quality is not None and run_quality < baseline_quality * QUALITY_FLOOR_RATIO:
        passes = False
    if baseline_latency_s is not None and run_latency_s > baseline_latency_s * LATENCY_CEILING_RATIO:
        passes = False
    return passes


def _hash_run(device: str, source: str, raw_line: str) -> str:
    """Stable content hash for dedup: same run from two Macs shares the same id.

    Hash includes source and line content but NOT device, so the same underlying run
    from two Macs produces the same id for dedup in the merged report.
    """
    h = hashlib.sha256(f"{source}\0{raw_line}".encode()).digest()[:16]
    return h.hex()


class Run:
    """Normalized run record: device, source, kind, origin, quality, latency, and stable id."""

    def __init__(self, device: str, source: str, kind: str, origin: str, raw_line: str = "",
                 quality: float | None = None, latency_s: float | None = None, at: datetime | None = None):
        self.at = at  # when the run happened (aware); daily() files the run under this date
        self.device = device
        self.source = source
        self.kind = kind
        self.origin = origin  # "local" or "paid"
        self.quality = quality
        self.latency_s = latency_s
        self.id = _hash_run(device, source, raw_line)


def collect_coding_runs(path: Path | None = None, since: datetime | None = None) -> list[Run]:
    """Read builder-billing.jsonl: every line is a paid coding run, presence-only.

    Malformed lines are skipped; the file may not exist (returns empty list).
    Runs are filtered by their `at` timestamp: a run is included only if its `at` >= since.
    Runs with unparseable or naive timestamps are skipped (not included in every window).
    """
    path = path or HOME / ".claude" / "logs" / "builder-billing.jsonl"
    if not path.exists():
        return []

    runs = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        try:
            data = json.loads(line)
            ts = None
            try:
                ts = datetime.fromisoformat(str(data.get("at") or "").replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = None
            except (ValueError, AttributeError, TypeError):
                ts = None
            if since and (ts is None or ts < since):
                continue  # missing, naive or unparseable timestamps never land in every window
            run = Run(
                device=socket.gethostname(),
                source="builder-billing",
                kind="coding",
                origin="paid",
                raw_line=line,
                quality=None,
                latency_s=None,
                at=ts,
            )
            runs.append(run)
        except (json.JSONDecodeError, ValueError):
            pass

    return runs


def record_day(device: str, date: str, kind: str, paid_runs: int, local_runs: int,
               paid_quality: float | None, paid_latency_s: float | None,
               local_quality: float | None = None, local_latency_s: float | None = None,
               paid_run_ids: list[str] | None = None, local_run_ids: list[str] | None = None,
               path: Path = LEDGER_PATH, prune_days: int | None = 90) -> None:
    """Write a ledger row for today's runs: same-device-per-day overwrites, different-day appends.

    Keyed by device and ISO date so reruns on the same day replace the row idempotently.
    Prunes rows older than `prune_days` (default 90) on write to prevent unbounded growth.
    Uses atomic write-to-temp-then-replace to avoid data loss on crash.

    paid_run_ids and local_run_ids are optional lists of unique run ids for deduplication.
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    entry = {
        "device": device,
        "date": date,
        "kind": kind,
        "paid_runs": paid_runs,
        "local_runs": local_runs,
    }
    if paid_quality is not None:
        entry["paid_quality"] = round(paid_quality, 4)
    if paid_latency_s is not None:
        entry["paid_latency_s"] = round(paid_latency_s, 4)
    if local_quality is not None:
        entry["local_quality"] = round(local_quality, 4)
    if local_latency_s is not None:
        entry["local_latency_s"] = round(local_latency_s, 4)
    if paid_run_ids:
        entry["paid_run_ids"] = paid_run_ids
    if local_run_ids:
        entry["local_run_ids"] = local_run_ids

    lock_path = path.with_suffix(".lock")
    with lock_path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            existing = []
            cutoff = (datetime.now(timezone.utc) - timedelta(days=prune_days)).date() if prune_days else None

            if path.exists():
                for line in path.read_text().strip().split("\n"):
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                        # Skip rows matching the new entry (overwrite)
                        if row.get("device") == device and row.get("date") == date and row.get("kind") == kind:
                            continue
                        # Optionally prune rows older than prune window
                        if cutoff:
                            row_date = datetime.fromisoformat(row.get("date", "")).date()
                            if row_date < cutoff:
                                continue
                        existing.append(row)
                    except (json.JSONDecodeError, ValueError):
                        pass

            existing.append(entry)
            lines = [json.dumps(e) for e in existing]

            # Atomic write: write to temp file first, then replace
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False, suffix=".tmp") as tmp:
                tmp.write("\n".join(lines) + "\n" if lines else "")
                tmp_path = Path(tmp.name)
            tmp_path.replace(path)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _load_rows(path: Path, days: int = 30, now: datetime | None = None) -> list[dict]:
    """Load ledger rows from the last `days` days, handling missing/corrupt file gracefully.

    Uses lock to prevent reading a truncated file mid-write.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).date()

    if not path.exists():
        return []

    rows = []
    lock_path = path.with_suffix(".lock")
    try:
        with lock_path.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                for line in path.read_text().strip().split("\n"):
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                        date_str = row.get("date")
                        if date_str:
                            row_date = datetime.fromisoformat(date_str).date()
                            if row_date > cutoff:
                                rows.append(row)
                    except (json.JSONDecodeError, ValueError):
                        pass
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
    except (OSError, ValueError):
        pass

    return rows


def report(kind: str, days: int = 30, devices: list[str] | None = None,
           now: datetime | None = None, path: Path = LEDGER_PATH, ssh: callable | None = None) -> dict:
    """30-day independence report for a kind: baseline, share of local runs meeting the bar, and trend.

    Returns:
        {
            "kind": "coding",
            "baseline": "ok" (when both quality and latency samples exist) or "no_baseline",
            "share": "no_runs", "no_baseline", or numeric (0-100, % of local runs meeting bar),
            "quality": {"p50": 95.0, "meets_bar": True/False/None},
            "latency_s": {"p50": 2.1, "meets_bar": True/False/None},
            "trend": [
                {"date": "2026-11-01", "paid_runs": 5, "local_runs": 2, "bar_pass": 1}
            ]
        }

    devices and ssh parameters are reserved for future multi-machine merging; currently unused.
    """
    now = now or datetime.now(timezone.utc)

    rows = _load_rows(path, days=days, now=now)
    rows = [r for r in rows if r.get("kind") == kind]

    if not rows:
        return {
            "kind": kind,
            "baseline": "no_baseline",
            "share": "no_runs",
            "quality": {"p50": None, "meets_bar": None},
            "latency_s": {"p50": None, "meets_bar": None},
            "trend": []
        }

    baseline_qualities = [r["paid_quality"] for r in rows if "paid_quality" in r]
    baseline_latencies = [r["paid_latency_s"] for r in rows if "paid_latency_s" in r]

    baseline_ok = bool(baseline_qualities and baseline_latencies)
    baseline_quality_p50 = _percentile(baseline_qualities, 50) if baseline_qualities else None
    baseline_latency_p50 = _percentile(baseline_latencies, 50) if baseline_latencies else None

    # Each local run counts once across Macs and days (#1649 review): a row's new runs are its ids not yet seen; a row
    # with no ids (older format) counts its local_runs as before. The share and the trend now agree.
    seen_local: set = set()

    def _new_local(row: dict) -> int:
        ids = row.get("local_run_ids") or []
        if not ids:
            return row.get("local_runs", 0) or 0
        fresh = set(ids) - seen_local
        seen_local.update(fresh)
        return len(fresh)

    new_local = [_new_local(r) for r in rows]
    local_total = sum(new_local)
    local_qualities = [r["local_quality"] for r in rows if "local_quality" in r]
    local_latencies = [r["local_latency_s"] for r in rows if "local_latency_s" in r]

    if not baseline_ok:
        share = "no_baseline"
    elif local_total == 0:
        share = "no_runs"
    else:
        bar_pass_count = 0
        for r, fresh in zip(rows, new_local):
            local_q = r.get("local_quality")
            local_lat = r.get("local_latency_s")
            if meets_bar(local_q, local_lat, baseline_quality_p50, baseline_latency_p50):
                bar_pass_count += fresh
        share = round(100 * bar_pass_count / local_total) if local_total > 0 else 0

    local_quality_p50 = _percentile(local_qualities, 50) if local_qualities else None
    local_latency_p50 = _percentile(local_latencies, 50) if local_latencies else None

    quality_meets = meets_bar(local_quality_p50, 1.0, baseline_quality_p50, None)
    latency_meets = meets_bar(1.0, local_latency_p50, None, baseline_latency_p50)

    return {
        "kind": kind,
        "baseline": "ok" if baseline_ok else "no_baseline",
        "share": share,
        "quality": {"p50": local_quality_p50, "meets_bar": quality_meets},
        "latency_s": {"p50": local_latency_p50, "meets_bar": latency_meets},
        "trend": _build_trend(rows, baseline_quality_p50, baseline_latency_p50)
    }


def _percentile(values: list[float], p: int) -> float | None:
    """Compute p-th percentile of values; return None if empty."""
    if not values:
        return None
    sorted_vals = sorted(values)
    idx = int(math.ceil(p / 100.0 * len(sorted_vals))) - 1
    return sorted_vals[max(0, min(idx, len(sorted_vals) - 1))]


def _build_trend(rows: list[dict], baseline_quality: float | None, baseline_latency_s: float | None) -> list[dict]:
    """Build day-by-day trend rows, deduplicating by run_id across devices and summing by date.

    When rows have run_ids, dedup by id (count each unique run once).
    When rows don't have run_ids (backward compat), sum runs directly.
    """
    by_date = {}
    for row in rows:
        date = row.get("date")
        if not date:
            continue
        if date not in by_date:
            by_date[date] = {
                "paid_runs": 0, "local_runs": 0, "bar_pass": 0,
                "paid_run_ids": set(), "local_run_ids": set()
            }

        # Check if this row has run_ids (new format with dedup support)
        paid_run_ids_list = row.get("paid_run_ids", [])
        local_run_ids_list = row.get("local_run_ids", [])

        if paid_run_ids_list or local_run_ids_list:
            # Deduplicate by run_id: only count each unique run once
            paid_run_ids = set(paid_run_ids_list)
            local_run_ids = set(local_run_ids_list)

            new_paid_ids = paid_run_ids - by_date[date]["paid_run_ids"]
            new_local_ids = local_run_ids - by_date[date]["local_run_ids"]

            by_date[date]["paid_runs"] += len(new_paid_ids)
            by_date[date]["local_runs"] += len(new_local_ids)
            by_date[date]["paid_run_ids"].update(paid_run_ids)
            by_date[date]["local_run_ids"].update(local_run_ids)
            bar_pass_increment = len(new_local_ids)
        else:
            # Backward compat: sum runs directly (no dedup)
            by_date[date]["paid_runs"] += row.get("paid_runs", 0)
            by_date[date]["local_runs"] += row.get("local_runs", 0)
            bar_pass_increment = row.get("local_runs", 0)

        local_q = row.get("local_quality")
        local_lat = row.get("local_latency_s")
        if meets_bar(local_q, local_lat, baseline_quality, baseline_latency_s):
            by_date[date]["bar_pass"] += bar_pass_increment

    trend = []
    for date, data in sorted(by_date.items()):
        trend_entry = {
            "date": date,
            "paid_runs": data["paid_runs"],
            "local_runs": data["local_runs"],
            "bar_pass": data["bar_pass"]
        }
        trend.append(trend_entry)
    return trend


def daily(device: str | None = None, kind: str = "coding", since: datetime | None = None,
          path: Path = LEDGER_PATH, collector=None, now: datetime | None = None) -> None:
    """Collect and record today's runs for a kind (default: coding).

    If `since` is not provided, defaults to the start of the previous complete day in UTC
    (to avoid undercounting when job runs after midnight but before next UTC midnight).

    Only coding runs are supported currently; other kinds will raise ValueError.
    """
    if kind not in KINDS:
        raise ValueError(f"Unknown kind: {kind}. Must be one of {KINDS}")
    if kind != "coding":
        raise ValueError(f"Only 'coding' kind is supported; adapter for '{kind}' not yet implemented")

    device = device or socket.gethostname()
    now = now or datetime.now(timezone.utc)
    today = now.date().isoformat()

    if since is None:
        # Start of yesterday in UTC, to include all runs up to now on today's date
        since = datetime.combine(now.date() - timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)

    collector = collector or collect_coding_runs
    runs = collector(since=since)

    # File each run under the date it happened (#1649 review): the window still starts at yesterday 00:00 so a run just
    # before midnight isn't missed, but it lands on yesterday's row, which is rewritten with yesterday's complete set
    # (record_day replaces a device's row for a date). A run with no time falls on today.
    by_date: dict[str, list] = {}
    for r in runs:
        at = getattr(r, "at", None)
        by_date.setdefault(at.astimezone(timezone.utc).date().isoformat() if at else today, []).append(r)
    by_date.setdefault(today, [])
    for date, day_runs in sorted(by_date.items()):
        paid = [r for r in day_runs if r.origin == "paid"]
        local = [r for r in day_runs if r.origin == "local"]
        record_day(device, date, kind, paid_runs=len(paid), local_runs=len(local),
                   paid_quality=None, paid_latency_s=None,
                   paid_run_ids=[r.id for r in paid] or None, local_run_ids=[r.id for r in local] or None, path=path)

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Independence measure: local run quality vs. paid baseline.")
    subparsers = parser.add_subparsers(dest="command", help="Subcommand")

    daily_parser = subparsers.add_parser("daily", help="Collect and record today's runs")
    daily_parser.add_argument("--kind", default="coding", help="Work kind (default: coding)")
    daily_parser.add_argument("--device", help="Device ID (default: coding-paid)")

    report_parser = subparsers.add_parser("report", help="30-day independence report")
    report_parser.add_argument("--kind", required=True, help="Work kind")
    report_parser.add_argument("--days", type=int, default=30, help="Days to include (default: 30)")
    report_parser.add_argument("--text", action="store_true", help="Human-readable output")

    args = parser.parse_args()

    if args.command == "daily":
        try:
            import job_events
            with job_events.job_run("independence-ledger") as run:
                daily(device=args.device, kind=args.kind)
                run.summary(f"Recorded {args.kind} runs for today")
        except ImportError:
            daily(device=args.device, kind=args.kind)
    elif args.command == "report":
        rep = report(args.kind, days=args.days)
        if args.text:
            print(f"\nIndependence Report: {rep['kind']}")
            print(f"Baseline: {rep['baseline']}")
            print(f"Local share: {rep['share']}")
            print(f"Quality p50: {rep['quality']['p50']}")
            print(f"Latency p50: {rep['latency_s']['p50']}")
            print(f"Trend: {len(rep['trend'])} days")
        else:
            print(json.dumps(rep, indent=2))
    else:
        parser.print_help()
        sys.exit(1)
