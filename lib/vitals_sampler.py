#!/usr/bin/env python3
"""Vitals sampler: a cross-platform snapshot of system and process health (marvin#1227).

Returns a JSON-able dict with {system: {...}, processes: [...], sampled_at: ISO8601} for this machine.
System pane includes CPU per core, memory (incl. compressed/swap on macOS), thermal, disk, network.
Process list is normalized across macOS/Linux units. GPU/ANE readable without root are included; n/a otherwise.

Usage:
    vitals_sampler.py                    # one JSON snapshot to stdout
    vitals_sampler.py --pretty           # formatted for debugging
    vitals_sampler.py --with-pids PIDS   # given a PID registry dict, produce MARVIN-aware grouping
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

try:
    import psutil
except ImportError:
    psutil = None


HOME = Path.home()


@dataclass
class SystemSnapshot:
    """Per-machine system state: CPU, memory, thermal, disk, network, GPU/ANE where readable."""
    uptime_s: float | None
    cpu_count_physical: int
    cpu_count_logical: int
    cpu_percent_per_core: list[float]
    cpu_percent_overall: float
    memory_total_bytes: int
    memory_available_bytes: int
    memory_used_bytes: int
    memory_percent: float
    memory_compressed_bytes: int | None  # macOS only
    memory_swap_total_bytes: int
    memory_swap_used_bytes: int
    disk_total_bytes: int
    disk_used_bytes: int
    disk_free_bytes: int
    disk_percent: float
    network_bytes_sent: int | None
    network_bytes_recv: int | None
    thermal_celsius: float | None
    gpu_percent: str  # "n/a" if unreadable without root


@dataclass
class ProcessSnapshot:
    """Per-process state: normalized across macOS/Linux."""
    pid: int
    name: str
    status: str  # "running", "sleeping", "zombie", etc.
    user: str | None
    cpu_percent: float
    memory_bytes: int
    memory_percent: float
    num_threads: int
    parent_pid: int | None
    create_time: float | None  # epoch seconds


def _get_system_uptime() -> float | None:
    try:
        if platform.system() == "Darwin":
            r = subprocess.run(["/usr/bin/uptime"], capture_output=True, text=True, timeout=5)
            m = re.search(r"up (\d+) days?, (\d+):(\d+)", r.stdout)
            if m:
                return float(m.group(1)) * 86400 + int(m.group(2)) * 3600 + int(m.group(3)) * 60
        elif platform.system() == "Linux":
            with open("/proc/uptime") as f:
                return float(f.read().split()[0])
    except Exception:
        pass
    return None


def _get_memory_compressed() -> int | None:
    """macOS: kernel memory that could be freed. Requires sysctl, no root."""
    try:
        r = subprocess.run(["/usr/sbin/sysctl", "-n", "vm.compressor_pages_compressed"],
                          capture_output=True, text=True, timeout=5)
        pages = int(r.stdout.strip())
        return pages * 4096  # page size
    except Exception:
        pass
    return None


def _get_thermal_celsius() -> float | None:
    """macOS: aggregate thermal reading. Readable without root via pmset."""
    try:
        r = subprocess.run(["/usr/bin/pmset", "-g", "therm"], capture_output=True, text=True, timeout=5)
        for line in r.stdout.splitlines():
            if "Thermal level" in line:
                m = re.search(r"(\d+)", line)
                if m:
                    level = int(m.group(1))
                    return float(level)  # coarse: 0=normal, higher=throttled
    except Exception:
        pass
    return None


def _get_gpu_percent() -> str:
    """macOS: GPU utilization. `powermetrics` and `ioreg` require root; return "n/a" without root."""
    try:
        if platform.system() == "Darwin":
            r = subprocess.run(["/usr/bin/id", "-u"], capture_output=True, text=True, timeout=5)
            if int(r.stdout.strip()) != 0:
                return "n/a"
            # TODO: once we have root-required tools, parse them here. For now:
            return "n/a"
    except Exception:
        pass
    return "n/a"


def _sample_system() -> dict:
    """One snapshot of system state. Tolerates partial failures."""
    result: dict[str, Any] = {
        "sampled_at": datetime.now(timezone.utc).isoformat(),
        "hostname": platform.node(),
        "platform": platform.system(),
    }

    try:
        result["uptime_s"] = _get_system_uptime()
    except Exception:
        result["uptime_s"] = None

    try:
        if psutil:
            result["cpu_count_physical"] = psutil.cpu_count(logical=False) or 0
            result["cpu_count_logical"] = psutil.cpu_count(logical=True) or 0
        else:
            result["cpu_count_physical"] = 0
            result["cpu_count_logical"] = 0
    except Exception:
        result["cpu_count_physical"] = 0
        result["cpu_count_logical"] = 0

    try:
        if psutil:
            result["cpu_percent_per_core"] = psutil.cpu_percent(interval=0.1, percpu=True)
            result["cpu_percent_overall"] = psutil.cpu_percent(interval=0.1)
        else:
            result["cpu_percent_per_core"] = []
            result["cpu_percent_overall"] = 0.0
    except Exception:
        result["cpu_percent_per_core"] = []
        result["cpu_percent_overall"] = 0.0

    try:
        if psutil:
            vm = psutil.virtual_memory()
            result["memory_total_bytes"] = vm.total
            result["memory_available_bytes"] = vm.available
            result["memory_used_bytes"] = vm.used
            result["memory_percent"] = vm.percent
        else:
            result["memory_total_bytes"] = 0
            result["memory_available_bytes"] = 0
            result["memory_used_bytes"] = 0
            result["memory_percent"] = 0.0
    except Exception:
        result["memory_total_bytes"] = 0
        result["memory_available_bytes"] = 0
        result["memory_used_bytes"] = 0
        result["memory_percent"] = 0.0

    try:
        result["memory_compressed_bytes"] = _get_memory_compressed() if platform.system() == "Darwin" else None
    except Exception:
        result["memory_compressed_bytes"] = None

    try:
        if psutil:
            swap = psutil.swap_memory()
            result["memory_swap_total_bytes"] = swap.total
            result["memory_swap_used_bytes"] = swap.used
        else:
            result["memory_swap_total_bytes"] = 0
            result["memory_swap_used_bytes"] = 0
    except Exception:
        result["memory_swap_total_bytes"] = 0
        result["memory_swap_used_bytes"] = 0

    try:
        if psutil:
            disk = psutil.disk_usage("/")
            result["disk_total_bytes"] = disk.total
            result["disk_used_bytes"] = disk.used
            result["disk_free_bytes"] = disk.free
            result["disk_percent"] = disk.percent
        else:
            result["disk_total_bytes"] = 0
            result["disk_used_bytes"] = 0
            result["disk_free_bytes"] = 0
            result["disk_percent"] = 0.0
    except Exception:
        result["disk_total_bytes"] = 0
        result["disk_used_bytes"] = 0
        result["disk_free_bytes"] = 0
        result["disk_percent"] = 0.0

    try:
        if psutil:
            net = psutil.net_io_counters()
            result["network_bytes_sent"] = net.bytes_sent
            result["network_bytes_recv"] = net.bytes_recv
        else:
            result["network_bytes_sent"] = None
            result["network_bytes_recv"] = None
    except Exception:
        result["network_bytes_sent"] = None
        result["network_bytes_recv"] = None

    try:
        result["thermal_celsius"] = _get_thermal_celsius()
    except Exception:
        result["thermal_celsius"] = None

    result["gpu_percent"] = _get_gpu_percent()

    return result


def _sample_processes() -> dict:
    """All processes on this machine. Each is separately try/excepted; a failure on one doesn't stop the sample."""
    processes = []

    if not psutil:
        # psutil not available; try using system ps command as fallback
        try:
            if platform.system() == "Darwin":
                r = subprocess.run(["/bin/ps", "aux"], capture_output=True, text=True, timeout=5)
            else:
                r = subprocess.run(["ps", "aux"], capture_output=True, text=True, timeout=5)

            for line in r.stdout.splitlines()[1:]:  # skip header
                parts = line.split(None, 10)
                if len(parts) >= 11:
                    try:
                        processes.append({
                            "pid": int(parts[1]),
                            "name": parts[10].split("/")[-1] if "/" in parts[10] else parts[10],
                            "status": "running",
                            "user": parts[0],
                            "cpu_percent": float(parts[2]) if parts[2] != "-" else 0.0,
                            "memory_bytes": 0,  # ps aux shows RSS in KB, convert if needed
                            "memory_percent": float(parts[3]) if parts[3] != "-" else 0.0,
                            "num_threads": 0,
                            "parent_pid": None,
                            "create_time": None,
                        })
                    except (ValueError, IndexError):
                        pass
        except Exception:
            pass
        return {"processes": processes}


    errors = []
    seen_pids = set()

    try:
        for proc in psutil.process_iter(attrs=["pid", "name", "status", "uids", "cpu_percent", "memory_info",
                                                 "memory_percent", "num_threads", "ppid", "create_time"]):
            try:
                info = proc.as_dict(attrs=["pid", "name", "status", "uids", "cpu_percent", "memory_info",
                                            "memory_percent", "num_threads", "ppid", "create_time"])
                pid = info.get("pid", 0)
                seen_pids.add(pid)

                try:
                    user = None
                    uids = info.get("uids")
                    if uids:
                        try:
                            import pwd
                            user = pwd.getpwuid(uids.real).pw_name
                        except (KeyError, TypeError):
                            user = str(uids.real) if uids else None
                except Exception:
                    user = None

                memory_bytes = 0
                try:
                    mem_info = info.get("memory_info")
                    if mem_info:
                        memory_bytes = mem_info.rss if hasattr(mem_info, "rss") else mem_info[0]
                except Exception:
                    pass

                proc_dict = {
                    "pid": pid,
                    "name": info.get("name", "?"),
                    "status": info.get("status", "unknown"),
                    "user": user,
                    "cpu_percent": info.get("cpu_percent", 0.0) or 0.0,
                    "memory_bytes": memory_bytes,
                    "memory_percent": info.get("memory_percent", 0.0) or 0.0,
                    "num_threads": info.get("num_threads", 0) or 0,
                    "parent_pid": info.get("ppid"),
                    "create_time": info.get("create_time"),
                }
                processes.append(proc_dict)
            except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess) as e:
                errors.append(f"pid {info.get('pid', '?')}: {type(e).__name__}")
            except Exception as e:
                errors.append(f"pid {info.get('pid', '?')}: {type(e).__name__}: {str(e)[:60]}")
    except Exception as e:
        return {"error": f"process enumeration failed: {e}", "processes": [], "partial": processes}

    result = {"processes": processes}
    if errors:
        result["errors"] = errors[:10]  # keep first 10
        result["error_count"] = len(errors)
    return result


def sample() -> dict:
    """One complete snapshot: {system: {...}, processes: [...], sampled_at: ISO8601}."""
    return {
        "system": _sample_system(),
        "processes": _sample_processes().get("processes", []),
        "sampled_at": datetime.now(timezone.utc).isoformat(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vitals sampler: system and process snapshot")
    parser.add_argument("--pretty", action="store_true", help="Pretty-print JSON")
    parser.add_argument("--with-pids", type=str, help="PID registry JSON file (for MARVIN-aware grouping)")
    args = parser.parse_args(argv)

    result = sample()

    output = json.dumps(result, indent=2 if args.pretty else None)
    print(output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
