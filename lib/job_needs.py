#!/usr/bin/env python3
"""Resource needs for a job: memory, CPU cores, wall time (ADR 0084: resource-aware scheduling).

A job's declared needs come from one of three places (in order):
  1. Catalog override: job_catalog.JOBS[job]["reservation"] = {"memory_mb": int, "cores": int}
  2. Recorded history: p95 of KEEP_RUNS runs in ~/.claude/logs/jobs/<job>.json, with margin + cap
  3. Safe default: small hard-coded defaults

This module provides a pure function to compute needs. The job itself, job_report.py, and
job_reservations.py never read the catalog, never touch the history, never know about
machine ceilings — they all go through this function.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve()

# A job with zero history defaults to these conservative values.
# A job that never shows up in the history is assumed to be small.
DEFAULT_MEMORY_MB = 128
DEFAULT_CORES = 1
DEFAULT_DURATION_S = 300

# Keep this aligned with job_events.py
KEEP_RUNS = 20
JOBS_DIR = Path.home() / ".claude" / "logs" / "jobs"

# Multiply recorded max/p95 by this margin to allow for variation (20% safety buffer).
MARGIN = 1.2
# Cap total usage at reasonable machine limits (e.g., reserve cores for the owner's apps).
MAX_MEMORY_MB = 8192  # 8 GB is the ceiling even if a job runs bigger once
MAX_CORES = 6  # leave at least 2 for the owner


def _catalog_reservation(job: str, catalog_lookup: Callable[[str], dict | None] | None = None) -> dict | None:
    """Read-only: the catalog override for this job, if it exists."""
    if catalog_lookup is None:
        try:
            import job_catalog
            catalog_lookup = lambda j: job_catalog.JOBS.get(j)
        except ImportError:
            return None
    j = catalog_lookup(job)
    if not j:
        return None
    res = j.get("reservation")
    if isinstance(res, dict):
        return res
    return None


def _percentile_95(values: list[int | float]) -> int | float | None:
    """95th percentile, or None if fewer than 2 values."""
    if len(values) < 2:
        return None
    vals = sorted(values)
    idx = int(0.95 * len(vals))
    return vals[min(idx, len(vals) - 1)]


def _recorded_needs(job: str, jobs_dir: Path | None = None) -> dict | None:
    """p95 of recent recorded runs, with margin and cap. Returns {"memory_mb", "cores", "duration_s"} or None."""
    jobs_dir = jobs_dir or JOBS_DIR
    job_file = jobs_dir / f"{job}.json"
    if not job_file.exists():
        return None
    try:
        doc = json.loads(job_file.read_text())
        runs = doc.get("runs") or []
    except (OSError, ValueError):
        return None
    if not runs:
        return None

    memory_mbs = []
    cores_list = []
    durations = []
    for run in runs:
        res = run.get("resources")
        if not isinstance(res, dict):
            continue
        mem = res.get("memory_mb")
        if isinstance(mem, (int, float)) and mem > 0:
            memory_mbs.append(mem)
        cores = res.get("cores")
        if isinstance(cores, (int, float)) and cores > 0:
            cores_list.append(cores)
        dur = res.get("duration_s")
        if isinstance(dur, (int, float)) and dur > 0:
            durations.append(dur)

    if not memory_mbs and not cores_list and not durations:
        return None

    mem_p95 = _percentile_95(memory_mbs)
    cores_p95 = _percentile_95(cores_list)
    dur_p95 = _percentile_95(durations)

    result = {}
    if mem_p95 is not None:
        result["memory_mb"] = min(int(mem_p95 * MARGIN), MAX_MEMORY_MB)
    if cores_p95 is not None:
        result["cores"] = min(int(cores_p95 * MARGIN), MAX_CORES)
    if dur_p95 is not None:
        result["duration_s"] = int(dur_p95 * MARGIN)
    return result if result else None


def needs(job: str, catalog_lookup: Callable[[str], dict | None] | None = None,
          jobs_dir: Path | None = None) -> dict:
    """Catalog override first; else p95 of recorded runs with margin + cap; else safe default.

    Returns {"memory_bytes": int, "cores": int, "duration_s": int} with all three keys.
    Pure function: no side effects, no state, no assumptions about which fields exist.
    """
    # Try catalog override first
    override = _catalog_reservation(job, catalog_lookup)
    if override:
        mem_mb = min(int(override.get("memory_mb", DEFAULT_MEMORY_MB)), MAX_MEMORY_MB)
        cores = min(int(override.get("cores", DEFAULT_CORES)), MAX_CORES)
        return {
            "memory_bytes": mem_mb * 2**20,
            "cores": cores,
            "duration_s": int(override.get("duration_s", DEFAULT_DURATION_S)),
        }

    # Try recorded history
    recorded = _recorded_needs(job, jobs_dir)
    if recorded:
        return {
            "memory_bytes": int(recorded.get("memory_mb", DEFAULT_MEMORY_MB)) * 2**20,
            "cores": int(recorded.get("cores", DEFAULT_CORES)),
            "duration_s": int(recorded.get("duration_s", DEFAULT_DURATION_S)),
        }

    # Safe default
    return {
        "memory_bytes": DEFAULT_MEMORY_MB * 2**20,
        "cores": DEFAULT_CORES,
        "duration_s": DEFAULT_DURATION_S,
    }
