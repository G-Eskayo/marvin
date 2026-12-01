#!/usr/bin/env python3
"""Live per-machine resources monitoring: disk/mem/swap/CPU/GPU/thermal with 30s cadence.

Phase 1 of ticket #130. Collects resource metrics locally every 30s, appends to
~/.claude/logs/machine-resources.<device_id>.jsonl, trims to 24h rolling window.
No SSH: collector runs locally only. Cross-machine visibility via existing
~/.claude sync layer: dashboard reads both machines' files off local disk.

Reachability (asleep/unreachable) comes from existing health:status() channel.
Asleep/unreachable is not re-derived here; staleness (no sample in 2+ intervals)
is a secondary signal for greying out numbers, not for classification.

AC1 extensions (ticket #909):
- Linux support: /proc/meminfo + /proc/stat for CPU delta
- Thermal throttling: pmset -g therm (macOS) or /sys/class/thermal (Linux)
- ANE utilization: always None (no non-root source), with blocked_reason
- Top-N process snapshot: bounded list of busiest processes per sample
- On-change gating: skip writes when nothing changes (reduces log growth)
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402
import host_os  # noqa: E402

HOME = Path.home()
RESOURCES_LOG_DIR = HOME / ".claude" / "logs"
RESOURCES_LOG_SUFFIX = ".jsonl"

# Sample interval (seconds): how often the launchd job runs
SAMPLE_INTERVAL = 30

# 24-hour window: trim to last N entries (assume ~2880 samples/day at 30s intervals)
MAX_SAMPLES_PER_24H = 2880

# Stale threshold: after N intervals of silence, considered stale (for UI opacity)
STALE_INTERVALS = 2

# Top N processes to capture per sample
TOP_PROCESS_COUNT = 5

# Tolerance for on-change gating: if all numeric fields are within this %, skip write
CHANGE_TOLERANCE = 0.5

# Heartbeat: write anyway if the last entry is older than this (in seconds)
HEARTBEAT_INTERVAL = 60


def _resource_sample_script_macos() -> str:
    """macOS resource sampling script. Outputs key=value lines."""
    return r'''
# Timestamp
echo "timestamp=$(date -u +%s)"

# Memory pressure
if /usr/bin/memory_pressure 2>/dev/null | /usr/bin/grep -q "System-wide memory"; then
  echo "mem_pressure=$(/usr/bin/memory_pressure 2>/dev/null | /usr/bin/grep "System-wide memory" | /usr/bin/awk '{print $NF}' | /usr/bin/sed 's/%//')"
else
  echo "mem_pressure="
fi

# Swap usage
SWAPUSAGE=$(/usr/sbin/sysctl -n vm.swapusage 2>/dev/null || echo "")
if [ -n "$SWAPUSAGE" ]; then
  SWAP_TOTAL=$(/bin/echo "$SWAPUSAGE" | /usr/bin/awk '{print $3}' | /usr/bin/sed 's/M$//')
  SWAP_USED=$(/bin/echo "$SWAPUSAGE" | /usr/bin/awk '{print $8}' | /usr/bin/sed 's/M$//')
  if [ -n "$SWAP_TOTAL" ] && [ "$SWAP_TOTAL" != "0" ]; then
    echo "swap_pct=$(/usr/bin/awk "BEGIN {printf \"%.0f\", 100.0 * $SWAP_USED / $SWAP_TOTAL}")"
  else
    echo "swap_pct=0"
  fi
else
  echo "swap_pct="
fi

# CPU usage
CPU_LINE=$(top -l 1 -n 1 2>/dev/null | /usr/bin/head -2 | /usr/bin/tail -1 | /usr/bin/grep -oE '[0-9.]+%' | /usr/bin/head -1)
if [ -n "$CPU_LINE" ]; then
  echo "cpu_pct=${CPU_LINE%?}"
else
  echo "cpu_pct="
fi

# GPU (Apple Silicon only)
GPU_UTIL=$(/usr/sbin/ioreg -r -l -d 1 -c AGXAccelerator 2>/dev/null | /usr/bin/grep -i "utilization" | /usr/bin/grep -oE '[0-9]+' | /usr/bin/tail -1)
if [ -n "$GPU_UTIL" ]; then
  echo "gpu_pct=$GPU_UTIL"
else
  echo "gpu_pct="
fi

# Thermal throttling (CPU_Speed_Limit: 100=no throttle)
THERMAL=$(/usr/bin/pmset -g therm 2>/dev/null | /usr/bin/grep "CPU_Speed_Limit" | /usr/bin/awk '{print $NF}')
if [ -n "$THERMAL" ] && [ "$THERMAL" != "0" ]; then
  echo "thermal_pct=$((100 - $THERMAL))"
else
  echo "thermal_pct="
fi

# Disk
/bin/df -k "$HOME" | /usr/bin/awk 'NR==2 {
  total=$2; free=$4
  printf "disk_total_kb=%d\n", total
  printf "disk_free_kb=%d\n", free
  if (total > 0) printf "disk_pct=%.0f\n", 100.0 * free / total
}'

# Top processes by CPU (macOS)
top -l 1 -n ''' + str(TOP_PROCESS_COUNT) + r''' -o cpu 2>/dev/null | /usr/bin/tail -''' + str(TOP_PROCESS_COUNT) + r''' | /usr/bin/awk '{printf "top_process=%s:%s\n", $1, $3}' || true
'''


def _resource_sample_script_linux() -> str:
    """Linux resource sampling script. Outputs key=value lines."""
    return r'''
# Timestamp
echo "timestamp=$(date -u +%s)"

# Memory from /proc/meminfo
if [ -r /proc/meminfo ]; then
  MEMAVAIL=$(grep "^MemAvailable:" /proc/meminfo | awk '{print $2}')
  MEMTOTAL=$(grep "^MemTotal:" /proc/meminfo | awk '{print $2}')
  if [ -n "$MEMAVAIL" ] && [ -n "$MEMTOTAL" ] && [ "$MEMTOTAL" != "0" ]; then
    echo "mem_pressure=$(awk "BEGIN {printf \"%.0f\", 100.0 * (1 - $MEMAVAIL / $MEMTOTAL)}")"
  else
    echo "mem_pressure="
  fi
else
  echo "mem_pressure="
fi

# Swap from /proc/meminfo
SWAPTOTAL=$(grep "^SwapTotal:" /proc/meminfo 2>/dev/null | awk '{print $2}')
SWAPFREE=$(grep "^SwapFree:" /proc/meminfo 2>/dev/null | awk '{print $2}')
if [ -n "$SWAPTOTAL" ] && [ -n "$SWAPFREE" ] && [ "$SWAPTOTAL" != "0" ]; then
  SWAPUSED=$((SWAPTOTAL - SWAPFREE))
  echo "swap_pct=$(awk "BEGIN {printf \"%.0f\", 100.0 * $SWAPUSED / $SWAPTOTAL}")"
else
  echo "swap_pct="
fi

# CPU usage % from /proc/stat delta (over ~SAMPLE_INTERVAL)
STAT_FILE="$HOME/.claude/logs/proc-stat.last"
if [ -r /proc/stat ]; then
  CPULINE=$(head -1 /proc/stat)
  total_ticks=$(echo "$CPULINE" | awk '{s=0; for(i=2;i<=NF;i++) s+=$i; print s}')
  work_ticks=$(echo "$CPULINE" | awk '{print $2+$3+$4}')

  mkdir -p "$(dirname "$STAT_FILE")"
  if [ -f "$STAT_FILE" ]; then
    read -r last_total last_work < "$STAT_FILE" 2>/dev/null || last_total=""
    if [ -n "$last_total" ] && [ "$total_ticks" -gt "$last_total" ]; then
      delta_total=$((total_ticks - last_total))
      delta_work=$((work_ticks - last_work))
      CPU_PCT=$(awk "BEGIN {printf \"%.1f\", 100.0 * $delta_work / $delta_total}")
      echo "cpu_pct=$CPU_PCT"
    else
      echo "cpu_pct="
    fi
  else
    echo "cpu_pct="
  fi
  echo "$total_ticks $work_ticks" > "$STAT_FILE"
else
  echo "cpu_pct="
fi

# GPU (not available on Linux)
echo "gpu_pct="

# Thermal from /sys/class/thermal (/temp is in millidegrees C)
if [ -d /sys/class/thermal ]; then
  for zone in /sys/class/thermal/thermal_zone*/temp; do
    if [ -r "$zone" ]; then
      TEMP=$(cat "$zone" 2>/dev/null | tr -d ' \n')
      if [ -n "$TEMP" ] && [ "$TEMP" -gt 0 ]; then
        THERMAL_C=$(awk "BEGIN {printf \"%.0f\", $TEMP / 1000}")
        echo "thermal_pct=$THERMAL_C"
        break
      fi
    fi
  done
fi
if [ -z "$THERMAL_C" ]; then
  echo "thermal_pct="
fi

# Disk
df -B 1 "$HOME" 2>/dev/null | awk 'NR==2 {
  total=$2; free=$4
  printf "disk_total_kb=%d\n", total / 1024
  printf "disk_free_kb=%d\n", free / 1024
  if (total > 0) printf "disk_pct=%.0f\n", 100.0 * free / total
}' || true

# Top processes by CPU (Linux) - skip header, take top 5 busiest
ps aux --sort=-%cpu 2>/dev/null | head -n $((''' + str(TOP_PROCESS_COUNT) + ''' + 1)) | tail -n ''' + str(TOP_PROCESS_COUNT) + r''' | awk '{
  if (NF < 3) next
  cpu_str = $3
  if (cpu_str ~ /^[0-9.]+$/) {
    printf "top_process=%s:%s\n", $1, cpu_str
  }
}' || true
'''


def _resource_sample_script() -> str:
    """Dispatcher to the OS-specific sampling script."""
    os = host_os.os_name()
    if os == "macos":
        return _resource_sample_script_macos()
    elif os == "linux":
        return _resource_sample_script_linux()
    else:
        return _resource_sample_script_macos()  # fallback


def parse_resources(text: str, tz: timezone | None = None) -> dict:
    """Parse resource sample output into a dict.

    Handles:
    - Empty/missing fields (returns None)
    - Truncated output (skips bad lines, doesn't raise)
    - Malformed numeric fields (skips, doesn't crash)
    - Multiple lines per key (accumulates into lists, e.g. top_process lines)
    """
    tz = tz or timezone.utc
    raw = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        try:
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if key == "top_process":
                if key not in raw:
                    raw[key] = []
                raw[key].append(val)
            else:
                raw[key] = val
        except ValueError:
            continue

    def float_or_none(key):
        v = raw.get(key, "")
        if isinstance(v, list):
            return None
        try:
            return float(v) if v else None
        except ValueError:
            return None

    def int_or_none(key):
        v = raw.get(key, "")
        if isinstance(v, list):
            return None
        try:
            return int(v) if v else None
        except ValueError:
            return None

    ts = int_or_none("timestamp")
    top_processes = raw.get("top_process", [])
    if isinstance(top_processes, list):
        top_procs = []
        for p in top_processes:
            if ":" not in p:
                continue
            try:
                pid_or_user = p.split(":")[0]
                cpu_pct = float(p.split(":")[1])
                top_procs.append({"pid_or_user": pid_or_user, "cpu_pct": cpu_pct})
            except (ValueError, IndexError):
                continue
        top_procs = top_procs[:TOP_PROCESS_COUNT]
    else:
        top_procs = []

    return {
        "timestamp": ts,
        "timestamp_iso": datetime.fromtimestamp(ts, tz=tz).isoformat() if ts else None,
        "mem_pressure": float_or_none("mem_pressure"),
        "swap_pct": float_or_none("swap_pct"),
        "cpu_pct": float_or_none("cpu_pct"),
        "gpu_pct": float_or_none("gpu_pct"),
        "thermal_pct": float_or_none("thermal_pct"),
        "ane_pct": None,  # Always None; blocked_reason explains why
        "ane_blocked_reason": "needs root (powermetrics ane_power)",
        "disk_free_kb": int_or_none("disk_free_kb"),
        "disk_total_kb": int_or_none("disk_total_kb"),
        "disk_pct": float_or_none("disk_pct"),
        "top_processes": top_procs,  # Bounded list of dicts: [{"pid_or_user": str, "cpu_pct": float}]
    }


def sample_now(device_id: str | None = None, run=subprocess.run) -> dict:
    """Capture one resource sample on this machine (local only, no SSH).

    Returns parsed resources dict. On error (timeout, command fails),
    returns dict with all None values (except ane_blocked_reason), never raises.
    """
    device_id = device_id or machine_profile.registry_id()
    script = _resource_sample_script()
    try:
        proc = run(["bash", "-s"], input=script, capture_output=True, text=True, timeout=10)
        return parse_resources(proc.stdout)
    except Exception:
        return {
            "timestamp": None,
            "timestamp_iso": None,
            "mem_pressure": None,
            "swap_pct": None,
            "cpu_pct": None,
            "gpu_pct": None,
            "thermal_pct": None,
            "ane_pct": None,
            "ane_blocked_reason": "needs root (powermetrics ane_power)",
            "disk_free_kb": None,
            "disk_total_kb": None,
            "disk_pct": None,
            "top_processes": [],
        }


def _numeric_changed(sample: dict, last: dict | None, tolerance: float = CHANGE_TOLERANCE) -> bool:
    """True if any numeric field changed beyond tolerance between samples. Used for on-change gating."""
    if last is None:
        return True
    numeric_keys = ["mem_pressure", "swap_pct", "cpu_pct", "gpu_pct", "thermal_pct", "disk_pct"]
    for key in numeric_keys:
        curr = sample.get(key)
        prev = last.get(key)
        if curr is None and prev is None:
            continue
        if curr is None or prev is None:
            return True  # None -> value or value -> None is a change
        if isinstance(curr, (int, float)) and isinstance(prev, (int, float)):
            if abs(curr - prev) > tolerance:
                return True
    return False


def _is_stale_entry(entry: dict) -> bool:
    """True if entry is older than the heartbeat interval."""
    ts = entry.get("timestamp")
    if ts is None:
        return True
    age_s = time.time() - ts
    return age_s > HEARTBEAT_INTERVAL


def append_sample(sample: dict, device_id: str | None = None, path: Path | None = None) -> bool:
    """Append one sample to the JSONL history file, trim to 24h, skip write if nothing changed.

    Same-file writes are atomic via rename. Handles missing log dir. Returns True if written, False if skipped.
    Uses on-change gating (plan_usage.py pattern) to reduce log growth, but always writes
    when the last entry is older than the heartbeat interval to ensure regular samples.
    """
    device_id = device_id or machine_profile.registry_id()
    path = path or (RESOURCES_LOG_DIR / f"machine-resources.{device_id}{RESOURCES_LOG_SUFFIX}")

    path.parent.mkdir(parents=True, exist_ok=True)

    # Read existing entries
    existing = []
    if path.exists():
        try:
            for line in path.read_text().splitlines():
                if line.strip():
                    try:
                        existing.append(json.loads(line))
                    except json.JSONDecodeError:
                        pass  # Skip malformed lines
        except OSError:
            existing = []

    # Build entry with new fields
    entry = {
        "timestamp": sample.get("timestamp"),
        "timestamp_iso": sample.get("timestamp_iso"),
        "mem_pressure": sample.get("mem_pressure"),
        "swap_pct": sample.get("swap_pct"),
        "cpu_pct": sample.get("cpu_pct"),
        "gpu_pct": sample.get("gpu_pct"),
        "thermal_pct": sample.get("thermal_pct"),
        "ane_pct": sample.get("ane_pct"),
        "ane_blocked_reason": sample.get("ane_blocked_reason"),
        "disk_free_kb": sample.get("disk_free_kb"),
        "disk_total_kb": sample.get("disk_total_kb"),
        "disk_pct": sample.get("disk_pct"),
        "top_processes": sample.get("top_processes", []),
    }

    # On-change gating: skip write if nothing changed AND the last entry is fresh
    last_entry = existing[-1] if existing else None
    if not _numeric_changed(entry, last_entry) and last_entry and not _is_stale_entry(last_entry):
        return False

    existing.append(entry)

    # Trim to 24h: keep last N entries
    cutoff_idx = max(0, len(existing) - MAX_SAMPLES_PER_24H)
    trimmed = existing[cutoff_idx:]

    # Write atomically (write to temp, rename)
    temp_path = path.with_suffix(".tmp")
    try:
        temp_path.write_text("\n".join(json.dumps(e) for e in trimmed) + "\n")
        temp_path.replace(path)
        return True
    except OSError:
        return False  # Silently fail if unwritable


def read_samples(device_id: str | None = None, path: Path | None = None) -> list[dict]:
    """Read all samples from the JSONL history file.

    Returns list of sample dicts, oldest first. Empty list if file doesn't exist.
    Skips malformed lines.
    """
    device_id = device_id or machine_profile.registry_id()
    path = path or (RESOURCES_LOG_DIR / f"machine-resources.{device_id}{RESOURCES_LOG_SUFFIX}")

    if not path.exists():
        return []

    samples = []
    try:
        for line in path.read_text().splitlines():
            if line.strip():
                try:
                    samples.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    except OSError:
        pass
    return samples


def is_stale(samples: list[dict]) -> bool:
    """True if the most recent sample is older than (SAMPLE_INTERVAL * STALE_INTERVALS) seconds."""
    if not samples:
        return True
    latest = samples[-1]
    ts = latest.get("timestamp")
    if ts is None:
        return True
    age_s = time.time() - ts
    return age_s > SAMPLE_INTERVAL * STALE_INTERVALS


if __name__ == "__main__":
    # Standalone: capture one sample and append to history
    device = machine_profile.registry_id()
    sample = sample_now(device)
    if sample.get("timestamp"):
        append_sample(sample, device)
        print(f"Sampled {device}: {sample.get('disk_pct'):.0f}% disk free")
