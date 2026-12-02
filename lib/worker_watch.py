"""Worker health tracking: classify running tasks as running/amber/red based on idle time and progress (ticket #920).

A snapshot is {kind, idle_s, alive, reachable, progress_resets, busy_signal}, classified into color states that
drive health checks and the dashboard's Work tab. Used by health_checks, job_events, chat_helpers, and
ticket_pipeline to give each worker type a fresh health judgment without duplicating the classification logic.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class WorkerSnapshot:
    """A moment-in-time view of a worker: how long it's been idle, whether it's still alive, and progress resets."""
    kind: str                   # "pipeline_builder", "chat_helper", "spawned_agent"
    idle_s: int                 # seconds since the last sign of life (progress update or start)
    alive: bool | None          # True if the process is alive, False if dead, None if unknown
    reachable: bool             # True if the host/process can be probed
    progress_resets: int        # number of times progress was reset (a sign of stall detection)
    busy_signal: bool | None    # True if the worker reports busy, False if idle, None if unknown


KIND_LIMITS = {
    # (idle_s_before_amber, idle_s_before_red)
    "pipeline_builder": (900, 2700),     # 15 min -> 45 min
    "chat_helper": (900, 2700),          # 15 min -> 45 min
    "spawned_agent": (600, 1800),        # 10 min -> 30 min
}


def scheduled_job_limits(usual_run_s: int | None) -> tuple[int, int]:
    """Idle thresholds for a scheduled job, based on its usual runtime: 3x for amber, 6x for red.
    When usual_run_s is None (no history), uses the 45/120-min fallback."""
    if usual_run_s is None:
        return 2700, 7200  # 45 min -> 120 min
    return usual_run_s * 3, usual_run_s * 6


def verdict(
    snapshot: WorkerSnapshot,
    now_grants_reset: bool = False,
) -> tuple[str, str, bool]:
    """Classify a snapshot into (color, reason, grant_reset).

    color: "running" | "amber" | "red" | "failed" | "blocked" | "idle" (varies by kind/context)
    reason: one-line explanation
    grant_reset: True if a progress reset can be granted (worker is dead and old enough)
    """
    limits = KIND_LIMITS.get(snapshot.kind, (900, 2700))
    amber_s, red_s = limits

    # Dead but old enough to reset: red state, can grant a reset if requested
    if snapshot.alive is False and snapshot.idle_s >= red_s:
        reason = f"{snapshot.kind} dead {snapshot.idle_s // 60} min ago"
        grant = now_grants_reset
        return "red", reason, grant

    # Dead but recent: might still be getting cleaned up
    if snapshot.alive is False:
        return "failed", f"{snapshot.kind} dead {snapshot.idle_s // 60} min ago", False

    # Unreachable: amber (can't tell if it's really stuck)
    if not snapshot.reachable:
        return "amber", f"{snapshot.kind} not reachable", False

    # Progress resets suggest stall detection kicked in: red
    if snapshot.progress_resets > 0:
        return "red", f"{snapshot.kind} had {snapshot.progress_resets} stall reset(s)", False

    # Idle thresholds: amber first, then red
    if snapshot.idle_s >= red_s:
        return "red", f"{snapshot.kind} idle {snapshot.idle_s // 60} min", False
    if snapshot.idle_s >= amber_s:
        return "amber", f"{snapshot.kind} idle {snapshot.idle_s // 60} min", False

    # Still running
    return "running", f"{snapshot.kind} running", False
