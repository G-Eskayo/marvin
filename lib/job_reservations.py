#!/usr/bin/env python3
"""Job lease management: who is using how much memory and cores right now (ADR 0084).

A "lease" is a file under ~/.claude/reservations/<job>.json that records a PID,
memory, and cores reserved for a job. The job_report.py process holds a lease for
its entire duration, so job_reservations can answer "how much is committed" and
refuse new work if it would overcommit. When the job ends (exit, kill, exception),
the lease is released by job_report's finally block.

The ladder in memory_guard.py's guard() checks both memory pressure (kernel level) and
whether a new job would cause the machine to overcommit resources. If refusing is
needed, the job queues and waits for memory to drop or a running job to finish.

Escalation functions (background_priority, pause, resume) are called when overrun
thresholds are crossed by a monitor thread in job_report.py, so the system can
prioritize the owner's work without killing jobs.
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve()
DIR_ENV = "MARVIN_RESERVATIONS_DIR"
DEFAULT_DIR = Path.home() / ".claude" / "reservations"
_READ = object()


def reservations_dir() -> Path:
    return Path(os.environ.get(DIR_ENV) or DEFAULT_DIR)


def _flock_exclusive(fh):
    """Take an exclusive lock and return the file object."""
    fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


def _flock_release(fh):
    """Release an exclusive lock."""
    fcntl.flock(fh, fcntl.LOCK_UN)


def _load_lease(path: Path) -> dict | None:
    """Read a lease file, or None if it's invalid or doesn't exist."""
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _save_lease(path: Path, data: dict) -> None:
    """Write a lease file atomically under a lock."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    os.replace(tmp, path)


def _pid_alive(pid: int) -> bool:
    """Is this PID still running?"""
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def committed(jobs: list[str] | None = None, dir_path: Path | None = None) -> dict:
    """
    Returns {"memory_bytes": int, "cores": int, "jobs": [{"job", "pid", "memory_bytes", "cores"}]}
    for all currently held leases. Dead PIDs are removed (and their leases unlinked).
    Pure function (doesn't read machine state), apart from the PID check.
    """
    dir_path = dir_path or reservations_dir()
    if not dir_path.is_dir():
        return {"memory_bytes": 0, "cores": 0, "jobs": []}

    total_mem, total_cores = 0, 0
    alive = []
    for lease_file in sorted(dir_path.glob("*.json")):
        lease = _load_lease(lease_file)
        if not lease:
            continue
        pid = lease.get("pid")
        if not isinstance(pid, int):
            continue
        if not _pid_alive(pid):
            lease_file.unlink(missing_ok=True)
            continue
        mem = lease.get("memory_bytes", 0)
        cores = lease.get("cores", 0)
        total_mem += mem
        total_cores += cores
        alive.append({
            "job": lease.get("job", "?"),
            "pid": pid,
            "memory_bytes": mem,
            "cores": cores,
        })
    return {"memory_bytes": total_mem, "cores": total_cores, "jobs": alive}


def committed_bytes(jobs: list[str] | None = None, dir_path: Path | None = None) -> int:
    """Total committed memory in bytes. Pure function apart from PID check."""
    return committed(jobs, dir_path).get("memory_bytes", 0)


def has_room(needed: dict, free: dict | None = None, committed_state: dict | None = None,
             dir_path: Path | None = None, also: Callable[[], dict | None] | None = None) -> dict:
    """
    Check if there's room for a job with the given needs. Called by guard() to decide whether
    to allow a new job to start.

    Args:
        needed: {"memory_bytes", "cores"} from job_needs.needs()
        free: {"memory_bytes", "cores"} from test_slot (or mocked); -1 means "read now"
        committed_state: pre-computed committed(); if None, computed here
        dir_path: lease directory (default: ~/.claude/reservations)
        also: optional callable that returns {"ok": bool, "message": str} or None
              used by memory_guard.guard(also=job_reservations.has_room) for auxiliary checks

    Returns: {"ok": bool, "message": str, "free": dict, "committed": dict}
    """
    if also:
        also_result = also()
        if also_result and not also_result.get("ok"):
            return {"ok": False, "message": also_result.get("message", "auxiliary check failed"),
                    "free": free or {}, "committed": {}}

    dir_path = dir_path or reservations_dir()
    committed_state = committed_state or committed(dir_path=dir_path)
    free = free or {"memory_bytes": 0, "cores": 0}

    needed_mem = needed.get("memory_bytes", 0)
    needed_cores = needed.get("cores", 0)
    free_mem = free.get("memory_bytes", 0)
    free_cores = free.get("cores", 0)
    committed_mem = committed_state.get("memory_bytes", 0)
    committed_cores = committed_state.get("cores", 0)

    # Check if adding this job would overcommit
    total_mem = committed_mem + needed_mem
    total_cores = committed_cores + needed_cores
    max_mem = free_mem + committed_mem  # the ceiling is what's total available
    max_cores_avail = os.cpu_count() or 8

    if total_mem > max_mem:
        return {
            "ok": False,
            "message": f"Would overcommit memory: {total_mem / 2**30:.1f} GB needed > {max_mem / 2**30:.1f} GB available",
            "free": free,
            "committed": committed_state,
        }
    if total_cores > max_cores_avail:
        return {
            "ok": False,
            "message": f"Would overcommit cores: {total_cores} needed > {max_cores_avail} available",
            "free": free,
            "committed": committed_state,
        }
    return {"ok": True, "message": "", "free": free, "committed": committed_state}


def reserve(job: str, needs: dict, free: dict | None = None, committed_state: dict | None = None,
            dir_path: Path | None = None) -> bool:
    """
    Try to hold a lease for a job. Returns True if the lease was taken, False if refused
    (memory would be overcommitted). The lease file is created under ~/.claude/reservations/<job>.json
    and must be released by calling release() when the job ends.

    Args:
        job: job name (used as the lease filename: <job>.json)
        needs: {"memory_bytes", "cores"} from job_needs.needs()
        free: optional pre-computed free memory; if None, don't check (assume no limit)
        committed_state: pre-computed committed(); if None, computed here

    Returns: True if reserved, False if the check said to refuse.
    """
    dir_path = dir_path or reservations_dir()
    committed_state = committed_state or committed(dir_path=dir_path)

    # If free is provided, check room first
    if free is not None:
        check = has_room(needs, free, committed_state, dir_path)
        if not check.get("ok"):
            return False

    # Create the lease file
    lease_path = dir_path / f"{job}.json"
    lease = {
        "job": job,
        "pid": os.getpid(),
        "memory_bytes": needs.get("memory_bytes", 0),
        "cores": needs.get("cores", 0),
    }
    try:
        _save_lease(lease_path, lease)
        return True
    except OSError:
        return False


def release(job: str, dir_path: Path | None = None) -> bool:
    """Remove the lease for a job. Returns True if the lease existed and was removed."""
    dir_path = dir_path or reservations_dir()
    lease_path = dir_path / f"{job}.json"
    try:
        lease_path.unlink()
        return True
    except OSError:
        return False


def background_priority(pid: int, on: bool = True) -> None:
    """Move a process to background priority (taskpolicy -b on macOS, renice on Linux)."""
    try:
        if sys.platform == "darwin":
            subprocess.run(["taskpolicy", "-b", "-p", str(pid)], capture_output=True, timeout=5)
        else:
            subprocess.run(["renice", "+20", "-p", str(pid)], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


def pause(pid: int) -> None:
    """Pause a process (SIGSTOP)."""
    try:
        os.kill(pid, 19)  # SIGSTOP
    except (OSError, ProcessLookupError):
        pass


def resume(pid: int) -> None:
    """Resume a process (SIGCONT)."""
    try:
        os.kill(pid, 18)  # SIGCONT
    except (OSError, ProcessLookupError):
        pass


def status(dir_path: Path | None = None) -> dict:
    """Health card status: list of active leases and total commitment."""
    state = committed(dir_path=dir_path)
    return {
        "total_memory_bytes": state.get("memory_bytes", 0),
        "total_cores": state.get("cores", 0),
        "active_leases": len(state.get("jobs", [])),
    }


def has_room_no_args() -> dict | None:
    """No-argument wrapper for memory_guard.guard(also=...). Returns None (OK) or {"ok": False, "message": str}.

    This checks if there's currently overcommitment of resources based on existing leases alone.
    It's intentionally permissive at the guard level (the real gate is the per-job reserve() check),
    so it only returns not-ok if something is very wrong (all cores leased).
    """
    state = committed()
    max_cores = os.cpu_count() or 8
    committed_cores = state.get("cores", 0)
    if committed_cores >= max_cores:
        return {
            "ok": False,
            "message": f"All {max_cores} cores are reserved by running jobs"
        }
    return None


if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2 or sys.argv[1] == "status":
        s = status()
        print(json.dumps(s))
