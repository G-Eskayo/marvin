#!/usr/bin/env python3
"""Per-worker health assessment: live status and failure patterns (ADR 0057).

Rates workers (builders, chat helpers, scheduled jobs) on severity (red/amber/grey/green)
based on liveness, age, and retry count. Probes are timeout-bounded and never raise —
failures return None ("can't tell").

Usage:
    from worker_vitals import severity, pid_busy, pane_progressed
    s = severity("builder", dead=False, reachable=True, age_s=120, resets_used=0)
    # → {"severity": "amber", "why": "running 2 min"}

    busy = pid_busy(1234)  # None if can't tell, True/False if known

    progressed = pane_progressed(wezterm_instance, pane_id, "old stdout")
"""
from __future__ import annotations

import subprocess
import time
from typing import Any

LIMITS = {
    "builder": {"max_age_s": 45 * 60, "warn_age_s": 15 * 60},
    "chat_helper": {"max_age_s": 45 * 60, "warn_age_s": 15 * 60},
    "spawned_agent": {"max_age_s": 30 * 60, "warn_age_s": 10 * 60},
    "scheduled_job": {"max_age_s": 6 * 3600, "warn_age_s": 3 * 3600},
}


def severity(
    kind: str,
    *,
    dead: bool,
    reachable: bool | None,
    age_s: float,
    resets_used: int = 0,
    usual_s: float | None = None,
) -> dict[str, Any]:
    """Worker severity: red (failed) | amber (slow/retrying) | grey (stale) | green (running fresh).

    Args:
        kind: "builder" | "chat_helper" | "spawned_agent" | "scheduled_job"
        dead: True if the process is gone (os.kill sig 0 failed)
        reachable: True if still reachable (responding to probes), False/None if not/unknown
        age_s: seconds since last visible progress
        resets_used: how many times this worker has restarted
        usual_s: typical duration for this job (for scheduled jobs only)

    Returns:
        {"severity": "red"|"amber"|"grey"|"green", "why": human-readable reason}
    """
    if dead:
        return {"severity": "red", "why": "process ended"}
    if reachable is False or (reachable is None and age_s > 300):
        return {"severity": "grey", "why": "not responding"}
    if reachable is None:
        return {"severity": "grey", "why": "can't reach (probe failed)"}

    limits = LIMITS.get(kind, LIMITS["scheduled_job"])
    max_age = limits["max_age_s"]
    warn_age = limits["warn_age_s"]

    if resets_used >= 2:
        status = f"restarted {resets_used} times"
        return {"severity": "amber", "why": status}

    if age_s >= max_age:
        return {"severity": "red", "why": f"running {_fmt_age(age_s)} (timeout)"}
    if age_s >= warn_age:
        return {"severity": "amber", "why": f"running {_fmt_age(age_s)}"}

    return {"severity": "green", "why": f"running {_fmt_age(age_s)}"}


def pid_busy(pid: int, run=None) -> bool | None:
    """Is a PID consuming CPU right now? None if can't tell (timeout, permission, etc).

    Uses ps -o %cpu with a 2s timeout. Returns True (busy) or False (idle) only if the
    process exists and ps succeeds; None otherwise (can't tell)."""
    run = run or subprocess.run
    try:
        proc = run(
            ["ps", "-o", "%cpu=", "-p", str(int(pid))],
            capture_output=True,
            text=True,
            timeout=2,
        )
        if proc.returncode != 0:
            return None
        cpu = proc.stdout.strip()
        if not cpu:
            return None
        try:
            return float(cpu) > 0.1
        except ValueError:
            return None
    except (OSError, subprocess.TimeoutExpired, TypeError, ValueError):
        return None


def pane_progressed(
    wezterm,
    pane: str | int,
    prev_text: str,
    run=None,
) -> bool | None:
    """Has a WezTerm pane produced new output since `prev_text`? None if can't tell.

    Returns True (new content) or False (identical) if readable; None on timeout, error,
    or permission denied."""
    try:
        wez = wezterm
        new_text = wez.get_text(int(pane))
        return new_text != prev_text if new_text is not None else None
    except (OSError, subprocess.TimeoutExpired, TypeError, ValueError, AttributeError):
        return None


def _fmt_age(seconds: float) -> str:
    """Human-readable age: '30 sec', '2 min', '1.5 hrs'."""
    if seconds < 60:
        return f"{int(seconds)} sec"
    if seconds < 3600:
        mins = seconds / 60
        return f"{mins:.1f} min".rstrip("0").rstrip(".")
    hrs = seconds / 3600
    return f"{hrs:.1f} hr" + ("s" if hrs >= 2 else "")
