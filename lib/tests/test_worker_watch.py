"""Tests for lib/worker_watch.py: pure classification logic."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import worker_watch


def test_verdict_running():
    """A recently-started worker is running."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=100,
        alive=True,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "running"
    assert grant is False


def test_verdict_amber_idle():
    """A worker idle for the amber threshold is amber."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=901,  # just over 15 min
        alive=True,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "amber"
    assert grant is False


def test_verdict_red_idle():
    """A worker idle for the red threshold is red."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=2701,  # just over 45 min
        alive=True,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "red"
    assert grant is False


def test_verdict_dead_recent():
    """A recently-dead worker is failed, no reset grant."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=100,
        alive=False,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "failed"
    assert grant is False


def test_verdict_dead_old_no_grant():
    """A dead worker old enough is red, but no grant without the flag."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=2701,
        alive=False,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "red"
    assert grant is False


def test_verdict_dead_old_with_grant():
    """A dead worker old enough grants a reset if requested."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=2701,
        alive=False,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap, now_grants_reset=True)
    assert color == "red"
    assert grant is True


def test_verdict_unreachable():
    """An unreachable worker is amber."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=100,
        alive=None,
        reachable=False,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "amber"
    assert grant is False


def test_verdict_progress_resets():
    """A worker with progress resets is red."""
    snap = worker_watch.WorkerSnapshot(
        kind="pipeline_builder",
        idle_s=100,
        alive=True,
        reachable=True,
        progress_resets=1,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "red"
    assert grant is False


def test_verdict_spawned_agent_amber():
    """spawned_agent has shorter thresholds: 10 min amber."""
    snap = worker_watch.WorkerSnapshot(
        kind="spawned_agent",
        idle_s=601,  # just over 10 min
        alive=True,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "amber"


def test_verdict_spawned_agent_red():
    """spawned_agent has shorter thresholds: 30 min red."""
    snap = worker_watch.WorkerSnapshot(
        kind="spawned_agent",
        idle_s=1801,  # just over 30 min
        alive=True,
        reachable=True,
        progress_resets=0,
        busy_signal=None,
    )
    color, reason, grant = worker_watch.verdict(snap)
    assert color == "red"


def test_scheduled_job_limits_with_history():
    """scheduled_job_limits uses 3x/6x multipliers on known runtime."""
    amber, red = worker_watch.scheduled_job_limits(600)  # 10 min usual
    assert amber == 1800  # 30 min
    assert red == 3600    # 60 min


def test_scheduled_job_limits_no_history():
    """scheduled_job_limits uses 45/120 min fallback when no history."""
    amber, red = worker_watch.scheduled_job_limits(None)
    assert amber == 2700  # 45 min
    assert red == 7200    # 120 min


def test_kind_limits():
    """KIND_LIMITS covers all the documented kinds."""
    assert "pipeline_builder" in worker_watch.KIND_LIMITS
    assert "chat_helper" in worker_watch.KIND_LIMITS
    assert "spawned_agent" in worker_watch.KIND_LIMITS
    assert worker_watch.KIND_LIMITS["pipeline_builder"] == (900, 2700)
    assert worker_watch.KIND_LIMITS["chat_helper"] == (900, 2700)
    assert worker_watch.KIND_LIMITS["spawned_agent"] == (600, 1800)
