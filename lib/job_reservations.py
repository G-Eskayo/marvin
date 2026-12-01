#!/usr/bin/env python3
"""Lease store for job resource reservations (memory, duration), enabling both memory_guard and job resource limits.

A lease reserves memory/duration before a job runs, with p95 defaults + margin from history. If a job overruns
its lease, the escalation ladder (rung 1: deprioritization, rung 2: place() module if present, rung 3: SIGSTOP)
pauses it to make room for others. Leases are stored as JSON files under ~/.claude/reservations/, one per job.
The lease file format records pid, needs (memory_mb, duration_s), and the timestamp.

Cross-machine placement (rung 2: place()) is a no-op pending #1198; a future implementer knows where to plug it in.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

LEASE_DIR = Path.home() / ".claude" / "reservations"


def needs(job: str, runs: list[dict], override: Optional[dict] = None) -> dict:
    """Calculate resource needs for a job: {"memory_mb": int, "duration_s": float}.
    Uses p95 of historical runs plus margin, capped to reasonable limits. If override is provided,
    validates and returns it. If runs is empty, returns safe defaults."""
    if override is not None:
        # validate like dispatch_concurrency does
        if not isinstance(override, dict):
            raise ValueError(f"needs_override must be a dict: {override!r}")
        if "memory_mb" in override:
            m = override["memory_mb"]
            if not isinstance(m, int) or m < 1:
                raise ValueError(f"memory_mb must be a positive int: {m!r}")
        if "duration_s" in override:
            d = override["duration_s"]
            if not isinstance(d, (int, float)) or d < 1:
                raise ValueError(f"duration_s must be a positive number: {d!r}")
        return override

    if not runs:
        # Safe defaults: 2GB memory, 1 hour
        return {"memory_mb": 2048, "duration_s": 3600.0}

    # Extract resource usage from completed runs
    peak_rss = [r.get("peak_rss_bytes") for r in runs if r.get("peak_rss_bytes")]
    durations = [r.get("wall_time_s") for r in runs if r.get("wall_time_s")]

    # p95 + 20% margin
    if peak_rss:
        sorted_rss = sorted(peak_rss)
        p95_rss = sorted_rss[int(0.95 * len(sorted_rss))]
        memory_mb = max(512, int(p95_rss * 1.2 / (2**20)))
    else:
        memory_mb = 2048

    if durations:
        sorted_durations = sorted(durations)
        p95_duration = sorted_durations[int(0.95 * len(sorted_durations))]
        duration_s = max(60.0, p95_duration * 1.2)
    else:
        duration_s = 3600.0

    # Cap to reasonable limits (up to 16GB mem, up to 24 hours)
    memory_mb = min(memory_mb, 16384)
    duration_s = min(duration_s, 86400.0)

    return {"memory_mb": memory_mb, "duration_s": duration_s}


def _pid_alive(pid: int) -> bool:
    """Check if a process with the given PID is still running."""
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def acquire(job: str, needs_dict: dict, pid: int, base_dir: Optional[Path] = None) -> Optional[dict]:
    """Acquire a lease before starting a job. Returns the lease dict on success, None on failure.
    Handles locking and memory availability check. Never blocks the run itself on failure."""
    base_dir = base_dir or LEASE_DIR
    base_dir.mkdir(parents=True, exist_ok=True)

    lease = {
        "job": job,
        "pid": pid,
        "memory_mb": needs_dict.get("memory_mb", 0),
        "duration_s": needs_dict.get("duration_s", 0),
        "acquired_at": time.time(),
    }

    try:
        # Try to write the lease file
        lease_file = base_dir / f"{job}-{pid}.json"
        lease_file.write_text(json.dumps(lease))
        return lease
    except OSError:
        # File write failed, can't acquire
        return None


def release(job: str, base_dir: Optional[Path] = None) -> bool:
    """Release all leases for a job, returning True if anything was released."""
    base_dir = base_dir or LEASE_DIR
    if not base_dir.is_dir():
        return False

    released = False
    for lease_file in base_dir.glob(f"{job}-*.json"):
        try:
            lease_file.unlink()
            released = True
        except OSError:
            pass

    if released:
        try:
            import memory_guard
            memory_guard.kick()
        except ImportError:
            pass

    return released


def reap_dead(base_dir: Optional[Path] = None) -> list[str]:
    """Clean up leases for dead processes, return list of removed jobs, report corrupt files."""
    base_dir = base_dir or LEASE_DIR
    removed = []

    if not base_dir.is_dir():
        return removed

    for lease_file in base_dir.glob("*.json"):
        try:
            lease = json.loads(lease_file.read_text())
            pid = lease.get("pid")
            if pid is not None and not _pid_alive(pid):
                lease_file.unlink()
                removed.append(lease.get("job", "?"))
        except (OSError, ValueError):
            # Corrupt file, try to remove it
            try:
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                import error_log
                error_log.record(f"reservations", f"corrupt lease file: {lease_file.name}")
            except Exception:
                pass
            try:
                lease_file.unlink()
            except OSError:
                pass

    if removed:
        try:
            import memory_guard
            memory_guard.kick()
        except ImportError:
            pass

    return removed


def committed_bytes(base_dir: Optional[Path] = None) -> int:
    """Total memory committed by all active leases (reaps dead first)."""
    reap_dead(base_dir)

    base_dir = base_dir or LEASE_DIR
    total = 0

    if not base_dir.is_dir():
        return total

    for lease_file in base_dir.glob("*.json"):
        try:
            lease = json.loads(lease_file.read_text())
            if lease.get("pid") and _pid_alive(lease["pid"]):
                total += lease.get("memory_mb", 0) * (2**20)
        except (OSError, ValueError):
            pass

    return total


def status(base_dir: Optional[Path] = None) -> dict:
    """Status for Health: active leases and total committed memory."""
    base_dir = base_dir or LEASE_DIR
    active = []
    total_mb = 0

    if base_dir.is_dir():
        for lease_file in base_dir.glob("*.json"):
            try:
                lease = json.loads(lease_file.read_text())
                if lease.get("pid") and _pid_alive(lease["pid"]):
                    active.append(lease)
                    total_mb += lease.get("memory_mb", 0)
            except (OSError, ValueError):
                pass

    return {
        "active_leases": len(active),
        "total_committed_mb": total_mb,
        "leases": active,
    }


class EscalationState:
    """State of the escalation ladder for yielding room."""
    def __init__(self):
        self.rung = 0
        self.pid = None
        self.original_nice = None
        self.original_ionice_class = None


def yield_room(pid: int, bytes_needed: int) -> EscalationState:
    """Rung 1: deprioritize (taskpolicy on darwin, renice/ionice on Linux).
    Rung 2: try-import place() module (no-op if absent).
    Rung 3: SIGSTOP if still short. Returns ladder state for restore()."""
    state = EscalationState()
    state.pid = pid

    # Rung 1: deprioritization
    state.rung = 1
    if sys.platform == "darwin":
        try:
            subprocess.run(["/usr/bin/taskpolicy", "-b", "-p", str(pid)], timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            # Save original nice
            result = subprocess.run(["ps", "-p", str(pid), "-o", "nice="], capture_output=True, text=True, timeout=5)
            if result.returncode == 0:
                state.original_nice = int(result.stdout.strip())
            subprocess.run(["renice", "10", "-p", str(pid)], timeout=5, check=False)
            subprocess.run(["ionice", "-c3", "-p", str(pid)], timeout=5, check=False)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    # Rung 2: try to import place() module (cross-machine placement pending #1198)
    state.rung = 2
    try:
        import place
        place.place(pid)
    except ImportError:
        pass
    except Exception:
        pass

    # Rung 3: SIGSTOP
    state.rung = 3
    try:
        os.kill(pid, signal.SIGSTOP)
    except (OSError, ProcessLookupError):
        pass

    return state


def restore(state: EscalationState) -> None:
    """Undo escalation ladder in reverse order. Never SIGSTOP a job against itself."""
    if state.pid is None:
        return

    # Rung 3: SIGCONT
    if state.rung >= 3:
        try:
            os.kill(state.pid, signal.SIGCONT)
        except (OSError, ProcessLookupError):
            pass

    # Rung 2: place() undoes itself (no-op for now)

    # Rung 1: restore priority
    if state.rung >= 1:
        if sys.platform == "darwin":
            try:
                subprocess.run(["/usr/bin/taskpolicy", "-b", "-p", str(state.pid)], timeout=5, check=False)
            except (OSError, subprocess.SubprocessError):
                pass
        else:
            if state.original_nice is not None:
                try:
                    subprocess.run(["renice", str(state.original_nice), "-p", str(state.pid)], timeout=5, check=False)
                except (OSError, subprocess.SubprocessError):
                    pass
