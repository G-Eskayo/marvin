#!/usr/bin/env python3
"""Job resource reservations (leases) for memory, CPU, and wall time (ticket #1201).

A job_report-wrapped job reserves (acquires) resources before its command runs,
so the system knows not to start another job that would exceed headroom. The job
releases its lease when finished. The dashboard shows live leases; Health shows
how much is reserved.

Lease schema: ~/.claude/reservations/<job>.json, one per job, pid-stamped.
If a process dies, its lease is reaped (not counted) on the next reserved_bytes() call.
Escalation ladder: background (taskpolicy -b) → pause (SIGSTOP) → resume (SIGCONT).
Never kills.

    needs(job)                    p95 resource needs from last N job_events runs; honors
                                  job_catalog.JOBS[job]["needs"] override; small default.
    acquire(job, needs)           lease the job; None when no headroom (queued via memory_guard).
    release(job)                  remove the lease.
    reserved_bytes()              sum of live (pid-checked) leases' peak_rss.
    background(pid)               lower priority (taskpolicy or renice).
    pause(pid) / resume(pid)      SIGSTOP/SIGCONT.
    try_place(job, needs)         seam: headroom.place(job, needs) if importable, else None.

Integration: job_report calls acquire() before Popen, release() after wait(). memory_guard's
check() accounts for reserved_bytes(). Health shows leases() health check. memory_guard queues
refusals (via memory_guard._enqueue as key="lease:<job>").
"""
from __future__ import annotations

import fcntl
import json
import os
import signal
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve()
LEASES_DIR = Path.home() / ".claude" / "reservations"
ACQUIRE_LOCK = LEASES_DIR / ".acquire.lock"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def needs(job: str) -> dict:
    """Resource needs for a job: p95 from history, catalog override, or small default.
    Returns {"peak_rss": bytes, "cpu_time_s": float, "wall_time_s": float}."""
    try:
        import job_catalog
        if job in job_catalog.JOBS and "needs" in job_catalog.JOBS[job]:
            override = job_catalog.JOBS[job]["needs"]
            if isinstance(override, dict) and all(k in override for k in ("peak_rss", "cpu_time_s", "wall_time_s")):
                return override
    except ImportError:
        pass

    # Try to read history
    try:
        import job_events
        jobs_file = job_events.JOBS_DIR / f"{job}.json"
        if jobs_file.exists():
            doc = json.loads(jobs_file.read_text())
            runs = [r for r in doc.get("runs", []) if r.get("peak_rss") and r.get("cpu_time_s") and r.get("wall_time_s")]
            if len(runs) >= 5:
                # Calculate p95
                rss_vals = sorted([r["peak_rss"] for r in runs])
                cpu_vals = sorted([r["cpu_time_s"] for r in runs])
                wall_vals = sorted([r["wall_time_s"] for r in runs])
                p95_idx = max(0, int(len(runs) * 0.95) - 1)
                p95_rss = rss_vals[p95_idx]
                p95_cpu = cpu_vals[p95_idx]
                p95_wall = wall_vals[p95_idx]
                # Add margin
                margin = 1.3
                return {
                    "peak_rss": int(p95_rss * margin),
                    "cpu_time_s": p95_cpu * margin,
                    "wall_time_s": p95_wall * margin,
                }
    except Exception:
        pass

    # Default: conservative, well-documented
    return {
        "peak_rss": 100 * 2**20,  # 100 MB
        "cpu_time_s": 10.0,
        "wall_time_s": 30.0,
    }


def acquire(job: str, need: dict) -> dict | None:
    """Lease resources for a job; None when no room (work is queued via memory_guard).
    Returns {"job": str, "pid": int, "peak_rss": bytes, "cpu_time_s": float, "wall_time_s": float, "acquired_at": str}."""
    pid = os.getpid()

    # Acquire lock to prevent concurrent lease checks/creation
    LEASES_DIR.mkdir(parents=True, exist_ok=True)
    ACQUIRE_LOCK.parent.mkdir(parents=True, exist_ok=True)

    try:
        with open(ACQUIRE_LOCK, "a") as lock_fh:
            fcntl.flock(lock_fh, fcntl.LOCK_EX)
            try:
                # Check headroom
                try:
                    # Try to integrate with headroom.place() for the full smart decision
                    result = try_place(job, need)
                    if result is not None:
                        if not result.get("placed", False):
                            # No room; enqueue via memory_guard
                            _enqueue_via_memory_guard(job, need)
                            return None
                except Exception:
                    pass

                # Fallback: simple check against available headroom
                # Leases shouldn't consume > 70% of total physical memory, leaving 30% for active work and OS
                try:
                    import test_slot
                    free = test_slot.free_memory()
                    already_reserved = reserved_bytes()
                    # To get total physical memory, use os.sysconf on Unix
                    try:
                        if hasattr(os, 'sysconf') and 'SC_PHYS_PAGES' in os.sysconf_names:
                            total_phys = os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
                        else:
                            # Fallback: use psutil if available
                            import psutil
                            total_phys = psutil.virtual_memory().total
                    except Exception:
                        # Last resort: estimate from free + reserved + a guess at used
                        total_phys = (already_reserved + free + 2 * 2**30) if (already_reserved + free) > 0 else 16 * 2**30

                    # Check if adding this lease would exceed threshold
                    total_leases_after = already_reserved + need["peak_rss"]
                    threshold = total_phys * 0.7  # 70% of total
                    if total_leases_after > threshold:
                        # Not enough room
                        _enqueue_via_memory_guard(job, need)
                        return None
                except Exception:
                    pass  # Can't check; allow the lease

                # Create lease, keyed by (job, pid) to avoid overwriting concurrent runs
                lease = {
                    "job": job,
                    "pid": pid,
                    "peak_rss": need["peak_rss"],
                    "cpu_time_s": need["cpu_time_s"],
                    "wall_time_s": need["wall_time_s"],
                    "acquired_at": _now().isoformat(),
                }
                lease_file = LEASES_DIR / f"{job}-{pid}.json"
                try:
                    lease_file.write_text(json.dumps(lease))
                except Exception:
                    pass  # Recording never breaks the job

                return lease
            finally:
                fcntl.flock(lock_fh, fcntl.LOCK_UN)
    except Exception:
        # If locking fails, allow the lease (better to run without tracking than to block)
        return {"job": job, "pid": pid, "peak_rss": need["peak_rss"],
                "cpu_time_s": need["cpu_time_s"], "wall_time_s": need["wall_time_s"],
                "acquired_at": _now().isoformat()}


def release(job: str) -> None:
    """Remove a lease. Verifies the pid matches before unlinking to avoid removing a sibling's lease."""
    pid = os.getpid()
    lease_file = LEASES_DIR / f"{job}-{pid}.json"
    try:
        # Read the lease to verify it's ours before unlinking
        if lease_file.exists():
            try:
                lease = json.loads(lease_file.read_text())
                if lease.get("pid") == pid:
                    lease_file.unlink()
            except (json.JSONDecodeError, OSError):
                # File corrupted or can't read; unlink anyway
                lease_file.unlink(missing_ok=True)
    except Exception:
        pass  # Never breaks the job

    # Wake up any work waiting for this lease to free up
    try:
        import memory_guard
        memory_guard.kick()
    except Exception:
        pass  # Never breaks the job


def reserved_bytes() -> int:
    """Sum of all active (live-pid) leases' peak_rss."""
    if not LEASES_DIR.exists():
        return 0

    total = 0
    for lease_file in LEASES_DIR.glob("*.json"):
        try:
            lease = json.loads(lease_file.read_text())
            pid = lease.get("pid")
            if pid and not _is_alive(pid):
                # Reap dead pid
                lease_file.unlink(missing_ok=True)
                continue
            total += lease.get("peak_rss", 0)
        except Exception:
            continue

    return total


def _is_alive(pid: int) -> bool:
    """Check if a process is alive (non-destructively)."""
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def background(pid: int) -> None:
    """Lower priority: taskpolicy -b (macOS) or renice (Unix)."""
    try:
        import host_os
        os_name = host_os.os_name()
    except Exception:
        os_name = sys.platform

    try:
        if os_name == "darwin" or sys.platform == "darwin":
            # macOS taskpolicy
            result = subprocess.run(["taskpolicy", "-b", "-p", str(pid)], capture_output=True, timeout=5)
            if result.returncode != 0:
                raise OSError(f"taskpolicy failed: {result.stderr.decode() if result.stderr else 'unknown error'}")
        else:
            # Linux/Unix: renice
            subprocess.run(["renice", "-n", "10", "-p", str(pid)], capture_output=False, check=True, timeout=5)
    except Exception:
        pass  # Never breaks


def pause(pid: int) -> None:
    """Send SIGSTOP."""
    try:
        os.kill(pid, signal.SIGSTOP)
    except Exception:
        pass


def resume(pid: int) -> None:
    """Send SIGCONT."""
    try:
        os.kill(pid, signal.SIGCONT)
    except Exception:
        pass


def try_place(job: str, need: dict) -> dict | None:
    """Seam: smart placement check (awaiting #1198 headroom.place integration).
    Returns {"placed": bool} or None when not implemented."""
    try:
        import headroom
        return headroom.place(job, need)
    except (ImportError, AttributeError):
        return None


def _enqueue_via_memory_guard(job: str, need: dict) -> None:
    """Enqueue refusal via memory_guard's queue with key='lease:<job>'."""
    try:
        import memory_guard
        # Create a placeholder command (won't be run; this is just queueing the refusal)
        memory_guard._enqueue(f"reserve {job}", ["true"], None, key=f"lease:{job}")
        memory_guard.kick()
    except Exception:
        pass  # Never breaks


# CLI for testing
def main(argv: list[str]) -> int:
    if not argv or argv[0] == "--help":
        print(__doc__.strip())
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
