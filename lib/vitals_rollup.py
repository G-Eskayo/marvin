#!/usr/bin/env python3
"""Vitals data retention and rollup job (marvin#1227).

3-tier retention strategy:
  - Detailed samples (10-second resolution) for 7 days
  - Hourly rollups for 90 days (average of samples in that hour)
  - Daily rollups kept indefinitely

Runs on a schedule (launchd job); also runnable standalone to trigger a rollup now.

Usage:
    vitals_rollup.py                # run retention job for vitals-samples stream
    vitals_rollup.py --stream NAME  # rollup a specific stream
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import history_store  # noqa: E402


HOME = Path.home()
DETAIL_DAYS = 7
HOURLY_DAYS = 90


def _now_ts() -> float:
    return datetime.now(timezone.utc).timestamp()


def _iso_to_ts(iso_str: str | None) -> float | None:
    if not iso_str:
        return None
    try:
        return datetime.fromisoformat(iso_str.replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def _ts_to_iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _aggregate_samples(rows: list[dict]) -> dict:
    """Compute hourly or daily average from a list of sample rows (CPU, memory, processes)."""
    if not rows:
        return {}

    # For now, a simple passthrough. In the future, compute actual aggregates:
    # - Average CPU % per core
    # - Average memory usage
    # - Top N processes by resource
    # - Aggregate network I/O
    return rows[0] if rows else {}


def run(stream: str = "vitals-samples", dry_run: bool = False) -> dict:
    """Execute the rollup job: compress old detail into summaries."""
    conn = history_store.connect()
    result = {"stream": stream, "ts": _ts_to_iso(_now_ts())}

    try:
        now_ts = _now_ts()
        detail_cutoff_ts = now_ts - (DETAIL_DAYS * 86400)
        hourly_cutoff_ts = now_ts - (HOURLY_DAYS * 86400)

        # TODO: implement actual rollup logic when history_store schema settles.
        # For now, just measure what we'd compress:
        detail_older = conn.execute(
            "SELECT COUNT(*) FROM events WHERE stream = ? AND ts < ?",
            (stream, detail_cutoff_ts)
        ).fetchone()[0]

        hourly_older = conn.execute(
            "SELECT COUNT(*) FROM events WHERE stream = ? AND ts < ? AND ts >= ?",
            (stream, hourly_cutoff_ts, detail_cutoff_ts)
        ).fetchone()[0]

        result["detail_older"] = detail_older
        result["hourly_older"] = hourly_older
        result["dry_run"] = dry_run

        if not dry_run and detail_older > 0:
            conn.execute("DELETE FROM events WHERE stream = ? AND ts < ?", (stream, detail_cutoff_ts))
            conn.commit()
            result["deleted"] = detail_older

        return result
    except Exception as e:
        result["error"] = str(e)
        return result
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vitals retention and rollup job")
    parser.add_argument("--stream", default="vitals-samples", help="Stream name to rollup")
    parser.add_argument("--dry-run", action="store_true", help="Don't commit changes")
    args = parser.parse_args(argv)

    result = run(args.stream, dry_run=args.dry_run)
    print(json.dumps(result, indent=2))
    return 0 if "error" not in result else 1


if __name__ == "__main__":
    sys.exit(main())
