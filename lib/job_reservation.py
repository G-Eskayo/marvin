#!/usr/bin/env python3
"""Job lease and resource reservation system (marvin#1201, ADR 0083).

Leases prevent OOM and resource contention on shared machines: before a job starts, it acquires a lease
("I need 300 MB, 20 s CPU time, 60 s wall time"). If there's room, it starts immediately. If not,
memory_guard.py refuses and queues the work, using the lease-conflict gate. The lease holds until the job
finishes, then kicks a drain.

The owner-first ladder (rungs 1-3) responds to overruns by dropping priority, then pausing (never killing).

Leases are JSON files in ~/.claude/leases/, named by job and timestamped PID. Each holds the peak
memory/CPU/wall-time needs from job_events, the PID, and when acquired.

    acquired: lease hold time (peak_rss, cpu_time_s, wall_time_s, pid, acquired_at)
    released: lease torn down (expires)
    overrun-notify: a job exceeded its lease (peak_rss, cpu_time_s, wall_time_s, oversub_category)
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import signal
import stat
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve()
LEASES_DIR = Path.home() / ".claude" / "leases"
LEASES_LOCK_PATH = Path.home() / ".claude" / "leases.lock"
LOG_PATH = Path.home() / ".claude" / "logs" / "job-leases.jsonl"

JOB_RE = __import__("re").compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
STAT_DIR = Path.home() / ".claude" / "stats"

# From test_slot.py and resource module: memory ceiling for the machine
# Used to cap needs_for estimates
MACHINE_MEMORY_MB = None  # Will be detected at runtime if needed

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _lock_path(context: str = "leases") -> Path:
    return Path.home() / ".claude" / f"{context}.lock"


@contextmanager
def _file_lock(path: Path):
    """Exclusive file lock guard."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def _read_lease_records(directory: Path | None = None) -> list[dict]:
    """Read all lease files, skipping corrupt ones. Returns list of lease records."""
    directory = directory or LEASES_DIR
    records = []
    if not directory.exists():
        return records
    for f in sorted(directory.glob("*.json")):
        try:
            rec = json.loads(f.read_text())
            rec["_path"] = f
            records.append(rec)
        except (OSError, ValueError):
            _log("corrupt-lease-skipped", path=str(f))
    return records


def _pid_alive(pid: int) -> bool:
    """Check if a PID is alive via os.kill(pid, 0)."""
    try:
        os.kill(pid, 0)
        return True
    except (OSError, TypeError):
        return False


def _reap_dead_leases(directory: Path | None = None) -> int:
    """Remove lease files for dead PIDs. Returns count of reaped leases."""
    directory = directory or LEASES_DIR
    records = _read_lease_records(directory)
    reaped = 0
    for rec in records:
        pid = rec.get("pid")
        if pid and not _pid_alive(pid):
            try:
                rec["_path"].unlink()
                _log("lease-reaped", job=rec.get("job"), pid=pid)
                reaped += 1
            except OSError:
                pass
    return reaped


def _log(event: str, **fields) -> None:
    """Write one JSON line to the leases log. Never raises."""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a") as f:
            entry = {"ts": _now().isoformat(), "event": event, **fields}
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def all_leases(directory: Path | None = None) -> list[dict]:
    """All live leases (after reaping dead PIDs). Each has job, pid, peak_rss, cpu_time_s, wall_time_s, acquired_at."""
    _reap_dead_leases(directory)
    return _read_lease_records(directory)


def committed_bytes(directory: Path | None = None) -> int:
    """Total memory (bytes) committed by all live leases."""
    return sum(lease.get("peak_rss", 0) for lease in all_leases(directory))


def acquire(job: str, pid: int, peak_rss: int | None = None, cpu_time_s: float | None = None,
            wall_time_s: float | None = None, directory: Path | None = None) -> bool:
    """Acquire a lease for a job. Returns True if acquired, False if no room (the caller should queue via memory_guard).
    best-effort: if the lease directory is unwritable, fails open to False (queues the job). Never raises into the job."""
    if not JOB_RE.match(job or ""):
        _log("acquire-bad-job", job=job)
        return False
    directory = directory or LEASES_DIR
    with _file_lock(_lock_path("leases-acquire")):
        _reap_dead_leases(directory)
        leases = _read_lease_records(directory)
        # Check if this job already has an active lease (repeat/overlap case: test 15)
        for lease in leases:
            if lease.get("job") == job:
                return False  # Job already leased; caller should queue
        # Check if there's room
        free = _free_memory_bytes()
        if free is not None and committed_bytes(directory) + (peak_rss or 0) > free:
            _log("acquire-no-room", job=job, need=peak_rss, free=free)
            return False
        # Write the lease
        try:
            directory.mkdir(parents=True, exist_ok=True)
            lease = {
                "job": job,
                "pid": pid,
                "peak_rss": peak_rss,
                "cpu_time_s": cpu_time_s,
                "wall_time_s": wall_time_s,
                "acquired_at": _now().isoformat(),
            }
            lease_file = directory / f"{job}-{pid}-{int(time.time() * 1e6)}.json"
            lease_file.write_text(json.dumps(lease))
            _log("lease-acquired", job=job, pid=pid, peak_rss=peak_rss)
            return True
        except OSError:
            _log("acquire-write-failed", job=job)
            return False


def release(job: str, directory: Path | None = None) -> bool:
    """Release a job's lease. Returns True if released, False if not found."""
    directory = directory or LEASES_DIR
    with _file_lock(_lock_path("leases-release")):
        leases = _read_lease_records(directory)
        for rec in leases:
            if rec.get("job") == job:
                try:
                    rec["_path"].unlink()
                    _log("lease-released", job=job)
                    return True
                except OSError:
                    pass
    return False


def needs_for(job: str, job_events_dir: Path | None = None, catalog_path: Path | None = None) -> dict:
    """Estimate resource needs for a job from its history (job_events) and catalog overrides.
    Returns {"peak_rss": bytes, "cpu_time_s": seconds, "wall_time_s": seconds}.

    Uses p95 of recent runs, capped at machine ceiling. If no history, returns small defaults.
    """
    if not JOB_RE.match(job or ""):
        return {"peak_rss": 100 * 2**20, "cpu_time_s": 60, "wall_time_s": 300}

    # Check catalog for override
    catalog = {}
    if catalog_path:
        try:
            catalog = json.loads(catalog_path.read_text()).get("jobs", {})
        except (OSError, ValueError):
            pass
    override = catalog.get(job, {}).get("needs_override")
    if override and isinstance(override, dict):
        return {
            "peak_rss": override.get("peak_rss", 100 * 2**20),
            "cpu_time_s": override.get("cpu_time_s", 60),
            "wall_time_s": override.get("wall_time_s", 300),
        }

    # Read job_events history
    job_events_dir = job_events_dir or Path.home() / ".claude" / "logs" / "jobs"
    events_file = job_events_dir / f"{job}.json"
    if not events_file.exists():
        return {"peak_rss": 100 * 2**20, "cpu_time_s": 60, "wall_time_s": 300}

    try:
        doc = json.loads(events_file.read_text())
        runs = doc.get("runs", [])
        if not runs:
            return {"peak_rss": 100 * 2**20, "cpu_time_s": 60, "wall_time_s": 300}

        # Collect metrics from recent runs
        rss_values = []
        cpu_values = []
        wall_values = []
        for run in runs:
            if "peak_rss" in run:
                rss_values.append(run["peak_rss"])
            if "cpu_time_s" in run:
                cpu_values.append(run["cpu_time_s"])
            if "wall_time_s" in run:
                wall_values.append(run["wall_time_s"])

        # Compute p95 (or max if fewer than 20 runs)
        def p95(values):
            if not values:
                return None
            if len(values) < 20:
                return max(values)
            values_sorted = sorted(values)
            idx = int(len(values_sorted) * 0.95)
            return values_sorted[idx]

        rss = p95(rss_values) or 100 * 2**20
        cpu = p95(cpu_values) or 60
        wall = p95(wall_values) or 300

        # Cap at machine ceiling
        machine_mem = _machine_memory()
        if machine_mem:
            rss = min(rss, int(machine_mem * 0.8))  # Reserve 20% for system

        return {"peak_rss": rss, "cpu_time_s": cpu, "wall_time_s": wall}
    except (OSError, ValueError):
        return {"peak_rss": 100 * 2**20, "cpu_time_s": 60, "wall_time_s": 300}


def lease_conflict(job: str, needs: dict | None = None, directory: Path | None = None) -> tuple[bool, str | None]:
    """Check if starting a job would conflict with live leases. Returns (conflicts, reason).
    Uses test_slot.free_memory() to get available memory."""
    if needs is None:
        needs = needs_for(job)

    free = _free_memory_bytes()
    if free is None:
        return False, None  # Can't read memory; fail open (same as merge_pending)

    committed = committed_bytes(directory)
    need_rss = needs.get("peak_rss", 0)

    if committed + need_rss > free:
        return True, f"leases hold {committed / 2**20:.0f} MB, need {need_rss / 2**20:.0f} MB, {free / 2**20:.0f} MB free"

    return False, None


def _free_memory_bytes() -> int | None:
    """Get free memory in bytes using test_slot.free_memory()."""
    try:
        sys.path.insert(0, str(HERE.parent))
        import test_slot
        return test_slot.free_memory()
    except Exception:
        return None


def _machine_memory() -> int | None:
    """Get total machine memory in bytes."""
    try:
        import test_slot
        if sys.platform == "darwin":
            result = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=5)
            lines = result.stdout.splitlines()
            for line in lines:
                if "Pages wired down" in line or "total" in line.lower():
                    pass  # Try another approach
            # On macOS, use sysctl hw.memsize
            result = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                return int(result.stdout.strip())
        else:
            # Linux: read from /proc/meminfo
            meminfo = Path("/proc/meminfo").read_text()
            for line in meminfo.splitlines():
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) * 1024
    except Exception:
        pass
    return None


def drop_priority(pid: int) -> bool:
    """Lower a process's priority (best-effort, non-raising). Returns True if changed."""
    try:
        import host_os
        if host_os.os_name() == "linux":
            # On Linux: renice (CPU) + ionice (I/O)
            subprocess.run(["renice", "-n", "10", "-p", str(pid)], capture_output=True, timeout=5)
            subprocess.run(["ionice", "-c", "3", "-p", str(pid)], capture_output=True, timeout=5)
        else:
            # On macOS: taskpolicy
            subprocess.run(["taskpolicy", "-b", "-p", str(pid)], capture_output=True, timeout=5)
        return True
    except Exception:
        return False


def restore_priority(pid: int) -> bool:
    """Restore a process's priority (best-effort, non-raising). Returns True if changed."""
    try:
        import host_os
        if host_os.os_name() == "linux":
            # On Linux: renice to 0 (normal)
            subprocess.run(["renice", "-n", "0", "-p", str(pid)], capture_output=True, timeout=5)
            subprocess.run(["ionice", "-c", "2", "-p", str(pid)], capture_output=True, timeout=5)
        else:
            # On macOS: taskpolicy restore
            subprocess.run(["taskpolicy", "-c", "default", "-p", str(pid)], capture_output=True, timeout=5)
        return True
    except Exception:
        return False


def pause(pid: int) -> bool:
    """Pause a process with SIGSTOP (best-effort, non-raising). Returns True if paused."""
    try:
        os.kill(pid, signal.SIGSTOP)
        return True
    except (OSError, TypeError):
        return False


def resume(pid: int) -> bool:
    """Resume a process with SIGCONT (best-effort, non-raising). Returns True if resumed."""
    try:
        os.kill(pid, signal.SIGCONT)
        return True
    except (OSError, TypeError):
        return False


@contextmanager
def owner_first_ladder(pid: int, job: str):
    """Context manager: apply the three rungs in order (priority drop → pause → resume).
    Undoes applied rungs in reverse order on exit, never kills. Rung 2 (placement via place()) is a soft,
    defensive no-op until #1198 ships."""
    applied = []
    try:
        # Rung 1: drop priority
        if drop_priority(pid):
            applied.append("priority")
            _log("ladder-rung-1", job=job, pid=pid, action="priority-drop")

        # Rung 2: soft placement call (defensive no-op for now, #1198)
        try:
            import place
            if place.place():
                applied.append("placement")
                _log("ladder-rung-2", job=job, pid=pid, action="placement")
        except Exception:
            pass

        # Rung 3: pause
        if pause(pid):
            applied.append("paused")
            _log("ladder-rung-3", job=job, pid=pid, action="pause")

        yield
    finally:
        # Undo in reverse order
        for rung in reversed(applied):
            if rung == "paused":
                resume(pid)
                _log("ladder-undo", job=job, pid=pid, action="resume")
            elif rung == "priority":
                restore_priority(pid)
                _log("ladder-undo", job=job, pid=pid, action="priority-restore")


def status(directory: Path | None = None) -> dict:
    """Return status for Health: list of live leases and their details."""
    leases = all_leases(directory)
    return {
        "leases_count": len(leases),
        "total_committed_mb": int(committed_bytes(directory) / 2**20),
        "leases": [
            {
                "job": lease.get("job"),
                "pid": lease.get("pid"),
                "peak_rss_mb": int(lease.get("peak_rss", 0) / 2**20),
                "cpu_time_s": lease.get("cpu_time_s"),
                "wall_time_s": lease.get("wall_time_s"),
                "acquired_at": lease.get("acquired_at"),
            }
            for lease in leases
        ],
    }


def _cli(argv: list[str]) -> int:
    """CLI: status (for Health) and needs <job> (debug)."""
    if argv[:1] == ["status"]:
        print(json.dumps(status()))
        return 0
    if argv[:1] == ["needs"] and len(argv) == 2:
        job = argv[1]
        print(json.dumps(needs_for(job)))
        return 0
    print("usage: job_reservation.py status | needs <job>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
