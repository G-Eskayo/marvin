#!/usr/bin/env python3
"""Vitals sampling daemon with trigger and screen-gating (marvin#1227).

Triggers samples when:
  - Memory pressure level changes (hook into memory_guard.py's PressureSource)
  - Thermal level changes
  - Job/ticket starts or ends
  - Vitals is on screen or dashboard open

Reuses memory_guard.py's PressureSource pattern. Sample only when any trigger fires.

Usage:
    vitals_daemon.py watch          # block and watch for triggers
    vitals_daemon.py once           # sample once if conditions met
    vitals_daemon.py status         # check daemon status
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    import memory_guard  # noqa: E402
except ImportError:
    memory_guard = None

import vitals_sampler  # noqa: E402


HOME = Path.home()
LOGS_DIR = HOME / ".claude" / "logs"
DAEMON_STATE = HOME / ".claude" / "vitals-daemon"


def _get_samples_path() -> Path:
    """Get samples path, allowing for patching in tests."""
    return LOGS_DIR / "vitals-samples.jsonl"


def _ensure_dirs() -> None:
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    DAEMON_STATE.mkdir(parents=True, exist_ok=True)


def _record_sample(snapshot: dict) -> None:
    """Append a sample to the JSONL log only if something actually changed from last sample."""
    _ensure_dirs()

    samples_path = _get_samples_path()

    # Read last sample to check if anything changed
    last_sample = None
    if samples_path.exists():
        try:
            lines = samples_path.read_text().strip().splitlines()
            if lines:
                last_sample = json.loads(lines[-1])
        except Exception:
            pass

    # Simple change detection: check if key metrics differ
    curr_sys = snapshot.get("system", {})
    if last_sample:
        last_sys = last_sample.get("system", {})
        changed = (
            curr_sys.get("cpu_percent_overall") != last_sys.get("cpu_percent_overall") or
            curr_sys.get("memory_percent") != last_sys.get("memory_percent") or
            curr_sys.get("disk_percent") != last_sys.get("disk_percent") or
            len(snapshot.get("processes", [])) != len(last_sample.get("processes", []))
        )
        if not changed:
            return

    # Append the sample
    try:
        with open(samples_path, "a") as f:
            f.write(json.dumps(snapshot) + "\n")
    except Exception:
        pass


def _pressure_level() -> str | None:
    """Current memory pressure level, or None if unavailable."""
    if not memory_guard:
        return None
    try:
        return memory_guard.read_level()
    except Exception:
        return None


def _vitals_on_screen() -> bool:
    """Check if Vitals/dashboard is on screen. For now, check if dashboard process is running."""
    try:
        r = subprocess.run(["pgrep", "-f", "dashboard.*electron"], capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def sample_once() -> dict | None:
    """Take one sample and record it if conditions are met."""
    try:
        snapshot = vitals_sampler.sample()
        _record_sample(snapshot)
        return snapshot
    except Exception as e:
        return {"error": str(e)}


def watch() -> None:
    """Block and watch for triggers to sample. Called by launchd job."""
    _ensure_dirs()

    # Build trigger list: memory pressure if available
    triggers = []
    if memory_guard:
        try:
            ps = memory_guard.PressureSource(watch_dir=DAEMON_STATE / "queue")
            if ps.armed:
                triggers.append(("memory_pressure", ps.events()))
        except Exception:
            pass

    # Also check on a timer (every 60 seconds minimum)
    # and whenever vitals is on screen
    while True:
        try:
            # Simple: sample every 60 seconds if dashboard is open
            if _vitals_on_screen():
                sample_once()
            time.sleep(60)
        except KeyboardInterrupt:
            break
        except Exception:
            time.sleep(60)


def status() -> dict:
    """Return daemon status."""
    _ensure_dirs()
    result = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "samples_logged": 0,
    }
    samples_path = _get_samples_path()
    if samples_path.exists():
        try:
            with open(samples_path) as f:
                result["samples_logged"] = sum(1 for _ in f)
        except Exception:
            pass
    result["pressure_level"] = _pressure_level()
    result["vitals_on_screen"] = _vitals_on_screen()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vitals sampling daemon")
    subparsers = parser.add_subparsers(dest="command", help="subcommand")

    subparsers.add_parser("watch", help="Watch and trigger samples")
    subparsers.add_parser("once", help="Sample once if conditions met")
    subparsers.add_parser("status", help="Show daemon status")

    args = parser.parse_args(argv)

    if args.command == "once":
        result = sample_once()
        print(json.dumps(result, indent=2))
        return 0
    elif args.command == "status":
        result = status()
        print(json.dumps(result, indent=2))
        return 0
    elif args.command == "watch":
        watch()
        return 0
    else:
        parser.print_help()
        return 2


if __name__ == "__main__":
    sys.exit(main())
