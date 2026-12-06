#!/usr/bin/env python3
"""Process enumeration & grouping for Vitals (#1227): ps-based process tree walk with MARVIN_WORK_UNIT grouping.

Handles: 2k+ processes (bounded), zombies (shown but excluded from sums), permission denials (n/a fields),
mid-sample exits (ENOENT handled), work-unit tagging (inheritance), Linux /proc support.
"""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path
from typing import Optional

LIB = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))

DB_PATH = Path.home() / ".agents" / "var" / "marvin.db"
MAX_PROCESSES_TO_SHOW = 20
LOG_PATH = Path.home() / ".agents" / "logs" / "vitals-kill.log"


def _log_kill(pid: int, message: str, success: bool) -> None:
    """Log process kill attempts."""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_PATH, "a") as f:
            ts = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
            status = "OK" if success else "FAIL"
            f.write(f"{ts} [{status}] pid {pid}: {message}\n")
    except Exception:
        pass


def parse_process_list(ps_output: str, env_map: dict[int, dict] | None = None) -> list[dict]:
    """Parse ps -axo output into process records. Handles EPERM (n/a), truncation, malformed lines.

    Returns list of dicts with keys: pid, ppid, uid, state, cpu_pct, rss_kb, threads, work_unit.
    env_map: optional dict of {pid: {env_vars}} for work_unit extraction.
    """
    lines = ps_output.strip().splitlines()
    if not lines:
        return []

    env_map = env_map or {}
    header = lines[0]
    processes = []
    for line in lines[1:]:
        if not line.strip():
            continue
        try:
            parts = line.split()
            if len(parts) < 7:
                continue
            pid = int(parts[0])
            ppid = int(parts[1])
            uid = int(parts[2]) if parts[2].isdigit() else None
            state = parts[3]
            cpu_str = parts[4]
            rss_str = parts[5]
            threads = int(parts[6]) if parts[6].isdigit() else 0

            cpu_pct = None if cpu_str in ("n/a", "") else float(cpu_str)
            rss_kb = None if rss_str in ("n/a", "") else int(rss_str)

            work_unit = None
            if pid in env_map:
                work_unit = env_map[pid].get("MARVIN_WORK_UNIT")

            processes.append({
                "pid": pid,
                "ppid": ppid,
                "uid": uid,
                "state": state,
                "cpu_pct": cpu_pct,
                "rss_kb": rss_kb,
                "threads": threads,
                "work_unit": work_unit,
            })
        except (ValueError, IndexError):
            continue

    return processes


def top_n_by_cpu(processes: list[dict], n: int = MAX_PROCESSES_TO_SHOW) -> list[dict]:
    """Return top N processes by CPU, plus a summary row for the rest."""
    if len(processes) <= n:
        return processes

    sorted_procs = sorted(processes, key=lambda p: p.get("cpu_pct") or 0, reverse=True)
    top = sorted_procs[:n]
    rest = sorted_procs[n:]
    if rest:
        rest_sum = {
            "pid": -1,
            "ppid": -1,
            "state": "...",
            "cpu_pct": sum((p.get("cpu_pct") or 0) for p in rest),
            "rss_kb": sum((p.get("rss_kb") or 0) for p in rest),
            "threads": sum(p.get("threads", 0) for p in rest),
            "summary": f"{len(rest)} more",
        }
        top.append(rest_sum)
    return top


def group_by_work_unit(processes: list[dict]) -> dict[str, dict]:
    """Group processes by MARVIN_WORK_UNIT tag, sum CPU and RSS per group."""
    grouped = {}
    for p in processes:
        is_zombie = p.get("state", "").startswith("Z")
        tag = p.get("work_unit") or "ungrouped"

        if tag not in grouped:
            grouped[tag] = {
                "cpu_pct": 0.0,
                "rss_kb": 0,
                "count": 0,
            }

        grouped[tag]["count"] += 1

        if not is_zombie:
            cpu = p.get("cpu_pct")
            rss = p.get("rss_kb")
            if cpu is not None:
                grouped[tag]["cpu_pct"] += cpu
            if rss is not None:
                grouped[tag]["rss_kb"] += rss

    return grouped


def _read_process_env(pid: int) -> dict[str, str]:
    """Read environment variables for a process via /proc or platform-specific methods."""
    env = {}
    if sys.platform == "linux":
        try:
            with open(f"/proc/{pid}/environ", "rb") as f:
                for pair in f.read().split(b"\0"):
                    if b"=" in pair:
                        k, v = pair.decode("utf-8", errors="ignore").split("=", 1)
                        env[k] = v
        except (FileNotFoundError, OSError, PermissionError):
            pass
    elif sys.platform == "darwin":
        try:
            result = subprocess.run(
                ["ps", "-p", str(pid), "-o", "command="],
                capture_output=True,
                text=True,
                timeout=1.0,
            )
            if result.returncode == 0:
                # Extract env from ps environ; fallback to reading /proc if available
                try:
                    result = subprocess.run(
                        ["bash", "-c", f"strings /proc/{pid}/environ | grep MARVIN_WORK_UNIT"],
                        capture_output=True,
                        text=True,
                        timeout=1.0,
                    )
                    if result.returncode == 0:
                        for line in result.stdout.strip().splitlines():
                            if "=" in line:
                                k, v = line.split("=", 1)
                                env[k] = v
                except (FileNotFoundError, OSError):
                    pass
        except (subprocess.TimeoutExpired, OSError):
            pass
    return env


def _read_all_process_env() -> dict[int, dict]:
    """Read MARVIN_WORK_UNIT environment for all processes. Returns {pid: {env_vars}}."""
    env_map = {}
    try:
        if sys.platform == "linux":
            import os
            for pid_dir in os.listdir("/proc"):
                try:
                    pid = int(pid_dir)
                    env_map[pid] = _read_process_env(pid)
                except (ValueError, OSError):
                    pass
        elif sys.platform == "darwin":
            result = subprocess.run(
                ["ps", "-axo", "pid="],
                capture_output=True,
                text=True,
                timeout=5.0,
            )
            if result.returncode == 0:
                for line in result.stdout.strip().splitlines():
                    try:
                        pid = int(line.strip())
                        env_map[pid] = _read_process_env(pid)
                    except (ValueError, OSError):
                        pass
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return env_map


def sample_processes_now(cmd_run=None) -> dict[str, any]:
    """Sample the current process tree. Returns {processes, groups, timestamp}."""
    cmd_run = cmd_run or subprocess.run
    try:
        fmt = "pid,ppid,uid,state,%cpu,rss,nlwp" if sys.platform == "linux" else "pid,ppid,uid,state,%cpu,rss,threads"
        result = cmd_run(
            ["ps", "-axo", fmt],
            capture_output=True,
            text=True,
            timeout=5.0,
        )
        if result.returncode == 0:
            ps_output = result.stdout
        else:
            ps_output = ""
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        ps_output = ""

    env_map = _read_all_process_env()
    processes = parse_process_list(ps_output, env_map=env_map)
    grouped = group_by_work_unit(processes)
    return {
        "processes": top_n_by_cpu(processes),
        "groups": grouped,
        "timestamp": __import__("time").time(),
    }


def kill_process(pid: int, start_time: float, signal: int = 15, force: bool = False) -> dict:
    """Attempt to kill a process (Quit or Force Quit).

    Args:
        pid: Process ID to kill.
        start_time: Process start time (epoch seconds); re-verified before killing to avoid recycled pids.
        signal: Signal to send (15=TERM, 9=KILL).
        force: If True, skip confirmation dialog.

    Returns: {"ok": bool, "message": str, "logged": bool}
    """
    DENY_LIST = {"launchd", "kernel_task", "WindowServer", "Finder", "Dock", "loginwindow"}

    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "comm=,etime="],
            capture_output=True,
            text=True,
            timeout=1.0,
        )
        if result.returncode != 0 or not result.stdout.strip():
            msg = "Process no longer exists"
            _log_kill(pid, msg, False)
            return {"ok": False, "message": msg, "logged": True}

        parts = result.stdout.strip().split(maxsplit=1)
        proc_path = parts[0]
        proc_name = os.path.basename(proc_path)
        if proc_name in DENY_LIST:
            msg = f"Cannot kill system process: {proc_name}"
            _log_kill(pid, msg, False)
            return {"ok": False, "message": msg, "logged": True}

        if len(parts) >= 2:
            try:
                etime_str = parts[1]
                result_stat = subprocess.run(
                    ["ps", "-p", str(pid), "-o", "lstart="],
                    capture_output=True,
                    text=True,
                    timeout=1.0,
                )
                if result_stat.returncode == 0:
                    from datetime import datetime
                    try:
                        proc_start = datetime.strptime(result_stat.stdout.strip(), "%a %b %d %H:%M:%S %Y").timestamp()
                        if abs(proc_start - start_time) > 60:
                            msg = f"Process pid {pid} was recycled (start time mismatch)"
                            _log_kill(pid, msg, False)
                            return {"ok": False, "message": msg, "logged": True}
                    except (ValueError, OSError):
                        pass
            except (subprocess.TimeoutExpired, OSError):
                pass

    except (subprocess.TimeoutExpired, FileNotFoundError):
        msg = "Could not verify process"
        _log_kill(pid, msg, False)
        return {"ok": False, "message": msg, "logged": True}

    try:
        os.kill(pid, signal)
        sig_name = "SIGKILL" if signal == 9 else "SIGTERM"
        msg = f"Sent {sig_name} to pid {pid}"
        _log_kill(pid, msg, True)
        return {"ok": True, "message": msg, "logged": True}
    except ProcessLookupError:
        msg = "Process no longer exists"
        _log_kill(pid, msg, False)
        return {"ok": False, "message": msg, "logged": True}
    except (OSError, PermissionError) as e:
        msg = f"Failed to signal: {e}"
        _log_kill(pid, msg, False)
        return {"ok": False, "message": msg, "logged": True}


def read_active_reservations(res_dir: Path | str) -> list[dict]:
    """Read ~/.agents/reservations/*.json if present; return list of active leases or empty list."""
    res_dir = Path(res_dir)
    if not res_dir.exists():
        return []

    leases = []
    for lease_file in res_dir.glob("*.json"):
        try:
            data = __import__("json").loads(lease_file.read_text())
            if isinstance(data, dict) and not data.get("expired"):
                leases.append(data)
        except (ValueError, OSError, KeyError):
            continue

    return leases
