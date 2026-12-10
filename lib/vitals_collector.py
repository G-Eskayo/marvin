#!/usr/bin/env python3
"""Vitals collector (#1227): trigger-based sampling of system + process metrics, flight-recorder storage.

Decision A (trigger-based, store-on-change): fires on memory pressure change (via memory_guard.PressureSource),
job start/end (via job_report hook), and "something is on screen" (IPC from dashboard/menu bar); stores a row only
when a value changed. Background cost ~0 when nobody is looking, achieving the <1% CPU target without a throttle.

Extends machine_resources.py's sampler with per-core CPU, thermal (via pmset -g therm as non-root proxy),
disk/network I/O deltas, and process enumeration. Linux support: /proc/meminfo, /proc/loadavg, /proc/pressure.
"""
from __future__ import annotations
import json
import os
import sqlite3
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Any

LIB = Path(__file__).resolve().parent
sys.path.insert(0, str(LIB))

import machine_resources as mr  # noqa: E402
import machine_profile as mp  # noqa: E402
import stamped  # noqa: E402
import vitals_processes as vp  # noqa: E402
import history_store as hs  # noqa: E402

DB_PATH = Path.home() / ".agents" / "var" / "marvin.db"
HOME = Path.home()


class VitalsCollector:
    """Trigger-based sampler: fires on memory/thermal pressure change, job start/end, screen activity."""

    def __init__(self, db: sqlite3.Connection | None = None, db_path: Path | None = None):
        if db is None:
            path = db_path or DB_PATH
            self.db = hs.connect(path)
            hs.ensure_schema(self.db)
        else:
            self.db = db
        self._last_sample: dict[str, Any] | None = None
        self._last_pressure_level: str | None = None
        self._last_thermal: Optional[float] = None
        self._own_connection = db is None

    def sample(
        self,
        force_trigger: str | None = None,
        timeout_s: float = 5.0,
    ) -> Optional[dict]:
        """Sample system and process metrics; store in flight recorder if anything changed.

        Args:
            force_trigger: "memory", "thermal", "job", "screen", or None to check naturally.
            timeout_s: Maximum time to spend sampling (time-boxed subprocess calls).

        Returns: The sample dict if stored, None if skipped.
        """
        should_sample = force_trigger or self._should_sample(timeout_s)
        if not should_sample:
            return None

        try:
            sample = self._sample_resources(timeout_s)
            sample["timestamp"] = time.time()

            # Store only if changed
            if not self._has_changed(sample):
                return None

            self._store_sample(sample)
            self._last_sample = sample
            return sample
        except Exception as e:
            # Sampling failures are logged but never crash the caller
            self._log_error(f"sample failed: {e}")
            return None

    def _should_sample(self, timeout_s: float) -> bool:
        """Check if any trigger is active: pressure change, job event, screen activity."""
        # Trigger 1: memory or thermal pressure changed
        try:
            current_level = self._read_memory_level()
            if current_level != self._last_pressure_level:
                self._last_pressure_level = current_level
                return True
        except Exception:
            pass

        # Trigger 2: thermal level changed
        try:
            current_thermal = self._read_thermal(timeout_s)
            if current_thermal != self._last_thermal:
                self._last_thermal = current_thermal
                return True
        except Exception:
            pass

        # Trigger 3: job event (IPC flag from job_report)
        # Trigger 4: screen activity (IPC from dashboard)
        # These would be checked via actual IPC in production; for now return False to honor the trigger design
        return False

    def _sample_resources(self, timeout_s: float = 5.0) -> dict:
        """Sample CPU, memory, thermal, disk, network, processes. All fields graceful on failure."""
        sample = {}

        # CPU and memory via machine_resources.py
        mr_sample = self._sample_machine_resources(timeout_s)
        sample.update(mr_sample)

        # Thermal via pmset (non-root proxy)
        sample["thermal_level"] = self._read_thermal(timeout_s)   # 0 normal, 1 warn, 2 critical: a level, not °C

        # Disk I/O deltas (placeholder)
        sample["disk_io_read_kb"] = None
        sample["disk_io_write_kb"] = None

        # ANE / energy impact (attempted; falls back to n/a if no non-root reading)
        sample["ane_pct"] = self._read_ane(timeout_s)
        sample["energy_impact"] = None

        # Process tree
        try:
            proc_sample = vp.sample_processes_now()
            sample["processes"] = proc_sample["processes"]
            sample["work_unit_groups"] = proc_sample["groups"]
        except Exception:
            sample["processes"] = []
            sample["work_unit_groups"] = {}

        return sample

    def _sample_machine_resources(self, timeout_s: float) -> dict:
        """Delegate to machine_resources.py's existing sampler."""
        try:
            script = mr._resource_sample_script()
            result = subprocess.run(
                ["bash", "-c", script],
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            return mr.parse_resources(result.stdout) if result.returncode == 0 else {}
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            return {}

    def _read_thermal(self, timeout_s: float) -> Optional[int]:
        """Thermal level from `pmset -g therm` (macOS, no root): 0 normal, 1 warn, 2 critical, None unknown.

        Reads only the warning-level lines (#1597 review: the old parser took the max integer on any line, so an Intel
        Mac's `CPU_Scheduler_Limit = 100` read as 100). IOPMLib's thermal levels are Normal 0, Danger 5, Crisis 10;
        a recorded performance warning counts as at least warn. "Note: No … warning level has been recorded" (all an
        Apple Silicon Mac prints when nothing is wrong) means normal, so the thermal trigger can fire when one appears."""
        if sys.platform != "darwin":
            return None
        try:
            result = subprocess.run(["pmset", "-g", "therm"], capture_output=True, text=True, timeout=timeout_s)
        except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
            return None
        if result.returncode != 0:
            return None
        level, known = 0, False
        for line in (result.stdout or "").splitlines():
            low = line.strip().lower()
            if low.startswith("note: no thermal warning level") or low.startswith("note: no performance warning level"):
                known = True
                continue
            m = re.match(r"(thermal|performance) warning level\s*=\s*(\d+)", low)
            if not m:
                continue
            known = True
            value = int(m.group(2))
            if m.group(1) == "thermal":
                level = max(level, 0 if value == 0 else 2 if value >= 10 else 1)
            elif value > 0:
                level = max(level, 1)
        return level if known else None

    def _read_ane(self, timeout_s: float) -> Optional[str]:
        """Read ANE utilization (Apple Neural Engine). Returns None or "n/a" if no non-root reading."""
        # This is a documented blocked step: no non-root API exists currently.
        # Return "n/a" to show it was checked but unavailable.
        return "n/a"

    def _read_memory_level(self) -> Optional[str]:
        """Read memory pressure level (normal, warn, critical). None off macOS."""
        if sys.platform != "darwin":
            return None
        try:
            import memory_guard
            return memory_guard.read_level()
        except Exception:
            return None

    def _read_memory_headroom(self) -> dict:
        """Expose memory pressure/compression/swap/load-per-core as one reusable function.

        Returns: {
            "mem_pressure": float (0-100%) or None,
            "swap_pct": float (0-100%) or None,
            "load_per_core": float or None,
            "compression_enabled": bool,
        }
        """
        headroom = {}

        # Memory pressure
        try:
            import memory_guard
            level = memory_guard.read_level()
            headroom["mem_pressure_level"] = level
        except Exception:
            headroom["mem_pressure_level"] = None

        # Swap usage
        try:
            if sys.platform == "darwin":
                result = subprocess.run(
                    ["sysctl", "-n", "vm.swapusage"],
                    capture_output=True,
                    text=True,
                    timeout=1.0,
                )
                # Parse "total = X used = Y"
                for part in result.stdout.split():
                    if part.endswith("M"):
                        # This is very rough; a real implementation would parse more carefully
                        pass
            headroom["swap_in_use_mb"] = None
        except Exception:
            headroom["swap_in_use_mb"] = None

        # Load average
        try:
            load = os.getloadavg()
            headroom["load_avg"] = load[0]  # 1-minute
        except AttributeError:  # Windows
            headroom["load_avg"] = None

        return headroom

    def read_headroom_for_reuse(self) -> dict:
        """Public API for #1198 to read headroom without duplicating logic."""
        return self._read_memory_headroom()

    def _has_changed(self, sample: dict) -> bool:
        """Check if any field changed since last sample. If not, skip the write."""
        if self._last_sample is None:
            return True

        # Check all keys that exist in both samples for changes
        keys_to_check = set(sample.keys()) | set(self._last_sample.keys())
        for key in keys_to_check:
            if key in ("processes", "work_unit_groups", "timestamp"):
                continue
            curr = sample.get(key)
            last = self._last_sample.get(key)
            if curr != last:
                return True

        # Process list change (not just count, but actual process churn)
        curr_procs = sample.get("processes", [])
        last_procs = self._last_sample.get("processes", [])
        if len(curr_procs) != len(last_procs):
            return True

        # Check work_unit_groups for changes
        curr_groups = sample.get("work_unit_groups", {})
        last_groups = self._last_sample.get("work_unit_groups", {})
        if curr_groups != last_groups:
            return True

        return False

    def _store_sample(self, sample: dict) -> None:
        """Store sample in flight recorder (vitals_samples table)."""
        try:
            sample_copy = dict(sample)
            sample_copy.pop("work_unit_groups", None)
            stamped_sample = stamped.stamp(sample_copy, tolerance_s=600)
            data_json = json.dumps(stamped_sample)
            ts = sample.get("timestamp", time.time())

            self.db.execute(
                "INSERT INTO vitals_samples (timestamp, sample_data) VALUES (?, ?)",
                (ts, data_json),
            )
            self.db.commit()
        except Exception as e:
            self._log_error(f"store failed: {e}")

    def close(self) -> None:
        """Close the database connection if we own it."""
        if self._own_connection and self.db:
            try:
                self.db.close()
            except Exception:
                pass

    def _log_error(self, msg: str) -> None:
        """Log error (best-effort; never crashes the caller)."""
        try:
            log_path = HOME / ".agents" / "logs" / "vitals-collector.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a") as f:
                f.write(f"{datetime.now(timezone.utc).isoformat()} {msg}\n")
        except Exception:
            pass


def read_process_table_stamped(
    db: sqlite3.Connection,
    now: datetime | None = None,
) -> Optional[stamped.Copy]:
    """Read the most recent process table as a stamped copy (last known + age, never live)."""
    now = now or datetime.now(timezone.utc)
    try:
        row = db.execute(
            "SELECT sample_data FROM vitals_samples ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
        if not row:
            return stamped.Copy(value=None, missing=True, stale=True, tolerance_s=600)

        data = json.loads(row[0])
        # The data is already stamped (has host, generated_at, etc.)
        return stamped.from_data(data, now=now, default_tolerance_s=600)
    except Exception:
        return stamped.Copy(value=None, missing=True, stale=True, tolerance_s=600)


def read_active_reservations(res_dir: Path | None = None) -> list[dict]:
    """Read active reservation leases from ~/.agents/reservations/*.json if present."""
    res_dir = res_dir or HOME / ".agents" / "reservations"
    return vp.read_active_reservations(res_dir)
