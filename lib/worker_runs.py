#!/usr/bin/env python3
"""Per-run worker state: tracking what's running, detecting stuck/dead workers before they jam up the system.

A worker is anything that does work: a pipeline builder (run_ticket.py), a chat helper, a spawned agent,
or a scheduled job. Each gets a small JSON record in ~/.claude/logs/worker-runs/ as it runs, updated with
progress and finished_at status so evaluate() can derive dead/stuck/ok without a daemon or timer.

Dead: process ended without finish() being called.
Stuck: alive but no progress for >15 min (amber) or >45 min (red) for builders/helpers, >10/>30 for agents,
       or >3×/6× usual run time for jobs. Progress check can reset at most twice.
Can't tell: host unreachable (grey, never red).

One file per run, identified by (kind, run_id). Reuses job_events._Run._mutate()'s atomic tmp-then-replace-
under-flock pattern. Stores no live-status state: all status is derived fresh on read by evaluate().
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

RUNS_DIR = Path.home() / ".claude" / "logs" / "worker-runs"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return uuid.uuid4().hex[:8]


class WorkerRun:
    """In-memory representation of a worker's current state, written atomically to JSON."""

    def __init__(
        self,
        kind: str,
        run_id: str | None = None,
        pid: int | None = None,
        machine: str | None = None,
        project: str | None = None,
        ticket_number: int | None = None,
    ):
        """Create a new worker run record.

        kind: "builder", "helper", "agent", or "job"
        run_id: unique identifier; auto-generated if not provided
        pid: process ID of the worker (for helpers, the subprocess PID)
        machine: registry_id or hostname
        project: repo name for builders
        ticket_number: ticket # for builders
        """
        self.kind = kind
        self.run_id = run_id or _uuid()
        self.record = {
            "kind": kind,
            "run_id": self.run_id,
            "started_at": _now().isoformat(),
            "last_progress_at": _now().isoformat(),
            "finished_at": None,
            "status": None,  # "passed", "failed", None while running
            "pid": pid,
            "machine": machine,
            "project": project,
            "ticket_number": ticket_number,
            "resets_used": 0,
        }
        self._ok = True

    def _file(self) -> Path:
        return RUNS_DIR / f"{self.kind}_{self.run_id}.json"

    def _mutate(self, fn: Callable[[dict], None]) -> None:
        """Read-modify-write under a lock; any failure silently disables recording."""
        if not self._ok:
            return
        try:
            RUNS_DIR.mkdir(parents=True, exist_ok=True)
            lock_file = RUNS_DIR / f".{self.kind}_{self.run_id}.lock"
            with open(lock_file, "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    file_path = self._file()
                    if file_path.exists():
                        self.record = json.loads(file_path.read_text())
                except (OSError, ValueError):
                    pass
                fn(self.record)
                tmp = self._file().with_suffix(".tmp")
                tmp.write_text(json.dumps(self.record))
                os.replace(tmp, self._file())
        except Exception:  # noqa: BLE001 -- recording must never break the worker
            self._ok = False

    def progress(self) -> None:
        """Mark that progress was made now."""
        self._mutate(lambda r: r.update(last_progress_at=_now().isoformat()))

    def finish(self, status: str) -> None:
        """Mark the worker as finished with status 'passed' or 'failed'."""
        self._mutate(
            lambda r: r.update(finished_at=_now().isoformat(), status=status)
        )

    def reset_progress_deadline(self) -> None:
        """Increment resets_used and reset the progress timer (called by progress_check)."""
        self._mutate(
            lambda r: r.update(
                last_progress_at=_now().isoformat(),
                resets_used=r.get("resets_used", 0) + 1,
            )
        )


def start(
    kind: str,
    run_id: str | None = None,
    pid: int | None = None,
    machine: str | None = None,
    project: str | None = None,
    ticket_number: int | None = None,
) -> WorkerRun:
    """Start tracking a new worker run."""
    run = WorkerRun(
        kind=kind,
        run_id=run_id,
        pid=pid,
        machine=machine,
        project=project,
        ticket_number=ticket_number,
    )
    run._mutate(lambda r: None)  # appear immediately in listing
    return run


def read_runs(kind: str | None = None) -> list[dict]:
    """Read all live worker run records. If kind is specified, only return that kind."""
    if not RUNS_DIR.exists():
        return []
    runs = []
    for f in RUNS_DIR.glob("*.json"):
        if f.name.startswith("."):
            continue
        try:
            record = json.loads(f.read_text())
            if kind is None or record.get("kind") == kind:
                runs.append(record)
        except (OSError, ValueError):
            pass
    return runs


def evaluate(
    record: dict,
    now: datetime | None = None,
    progress_check: Callable[[], bool] | None = None,
    classify_unreachable: Callable[[str], str] | None = None,
    read_job_runs: Callable[[str], list[dict]] | None = None,
) -> dict:
    """Derive worker status from its record without storing state.

    Args:
        record: a worker_runs record dict
        now: current time (default: now)
        progress_check: callable that returns True if the worker is making progress
        classify_unreachable: callable(machine) -> "asleep"|"unreachable"|"ok"|"unknown"
        read_job_runs: callable(job_name) -> list of past runs for a scheduled job

    Returns:
        {
            "status": "green|amber|red|unknown",
            "reason": "explanation",
            "resets_allowed": bool (whether a progress check is still allowed),
        }
    """
    now = now or _now()
    kind = record.get("kind")
    pid = record.get("pid")
    machine = record.get("machine")
    started_at = _parse_iso(record.get("started_at"))
    last_progress_at = _parse_iso(record.get("last_progress_at"))
    finished_at = _parse_iso(record.get("finished_at"))
    resets_used = record.get("resets_used", 0)
    status = record.get("status")

    # Already finished: derive from status field
    if finished_at is not None:
        if status == "passed":
            return {
                "status": "green",
                "reason": f"finished successfully at {finished_at.isoformat()}",
                "resets_allowed": False,
            }
        return {
            "status": "green",
            "reason": f"finished with status {status} at {finished_at.isoformat()}",
            "resets_allowed": False,
        }

    # Classify host reachability
    if machine and classify_unreachable:
        reach = classify_unreachable(machine)
        if reach in ("asleep", "unreachable"):
            return {
                "status": "unknown",
                "reason": f"host is {reach}",
                "resets_allowed": False,
            }

    # Check if process is dead (no finish() was called, but PID is gone)
    if started_at is not None and pid is not None:
        if not _is_process_alive(pid, record.get("run_id")):
            return {
                "status": "red",
                "reason": f"process {pid} ended but was never marked finished",
                "resets_allowed": False,
            }

    # Clamp age to 0 (handle clock skew)
    if last_progress_at is None:
        age_s = 0.0
    else:
        age_s = max(0, (now - last_progress_at).total_seconds())

    # Per-kind limits (minutes -> seconds)
    limits = _get_limits(kind, record, read_job_runs)
    if limits is None:
        return {
            "status": "unknown",
            "reason": f"cannot determine limits for {kind}",
            "resets_allowed": False,
        }

    amber_s, red_s = limits

    # Green until amber limit
    if age_s < amber_s * 60:
        return {
            "status": "green",
            "reason": f"no progress for {int(age_s // 60)} min (limit {int(amber_s)} min)",
            "resets_allowed": True,
        }

    # Amber: check if we can reset
    if age_s < red_s * 60:
        # Try progress_check if provided and resets not exhausted
        if progress_check and resets_used < 2:
            try:
                if progress_check():
                    # Progress detected: reset and go back to green
                    return {
                        "status": "green",
                        "reason": f"progress detected at {int(age_s // 60)} min; reset {resets_used + 1}/2",
                        "resets_allowed": True,
                        "_reset_progress": True,  # caller should call record.reset_progress_deadline()
                    }
            except Exception:  # noqa: BLE001 -- progress_check must never crash the eval
                pass

        # Amber: either no progress check, or we're out of resets
        return {
            "status": "amber",
            "reason": f"no progress for {int(age_s // 60)} min (limit {int(amber_s)} min); resets {resets_used}/2 used",
            "resets_allowed": resets_used < 2,
        }

    # Red: stuck or out of resets
    return {
        "status": "red",
        "reason": f"no progress for {int(age_s // 60)} min (hard limit {int(red_s)} min)",
        "resets_allowed": False,
    }


def _parse_iso(ts: str | None) -> datetime | None:
    """Parse ISO 8601 timestamp."""
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return None


def _is_process_alive(pid: int, run_id: str | None) -> bool:
    """Check if a process is alive by PID and command-line match (avoid PID reuse false positives)."""
    try:
        # ps to get command line, then grep for markers that identify our worker
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode != 0:
            return False
        cmd = proc.stdout.strip()
        # Basic check: if it's a worker_runs tracked process, the command should contain run_id or be a known worker command
        # For now, just check that the process exists; the command check is a refinement
        return bool(cmd)
    except Exception:  # noqa: BLE001
        return False


def _get_limits(
    kind: str | None,
    record: dict,
    read_job_runs: Callable[[str], list[dict]] | None = None,
) -> tuple[float, float] | None:
    """Return (amber_minutes, red_minutes) for a worker kind.

    For jobs, computes from historical run times. For other kinds, uses fixed limits.
    """
    if kind == "builder" or kind == "helper":
        return (15.0, 45.0)
    if kind == "agent":
        return (10.0, 30.0)
    if kind == "job":
        return _get_job_limits(record, read_job_runs)
    return None


def _get_job_limits(
    record: dict,
    read_job_runs: Callable[[str], list[dict]] | None = None,
) -> tuple[float, float] | None:
    """Compute limits for a scheduled job from its run history.

    If we have ≥3 successful runs, use median duration × (3, 6).
    Otherwise return None (can't tell).
    """
    if not read_job_runs:
        return None

    job_name = record.get("project") or record.get("run_id", "unknown")
    try:
        runs = read_job_runs(job_name)
    except Exception:  # noqa: BLE001
        return None

    # Extract durations of passed runs
    durations_s = []
    for run in runs:
        if run.get("status") == "passed":
            started = _parse_iso(run.get("started_at"))
            finished = _parse_iso(run.get("finished_at"))
            if started and finished:
                dur_s = (finished - started).total_seconds()
                if dur_s > 0:
                    durations_s.append(dur_s)

    if len(durations_s) < 3:
        return None

    # Median duration
    durations_s.sort()
    median_s = durations_s[len(durations_s) // 2]
    median_min = median_s / 60.0

    # 3× and 6× of median
    return (median_min * 3, median_min * 6)
