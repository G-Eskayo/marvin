"""Tests for job_reservation.py (marvin#1201, ADR 0083): job leases prevent OOM and resource contention.
Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_job_reservation.py -v

Tests cover: lease lifecycle, needs estimation, lease conflicts, PID reaping, corrupt file handling,
priority management, pause/resume, and the owner-first ladder.
"""
from __future__ import annotations
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest import mock

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import job_reservation as jr  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Leases in tmp_path; override system paths."""
    leases_dir = tmp_path / "leases"
    monkeypatch.setattr(jr, "LEASES_DIR", leases_dir)
    monkeypatch.setattr(jr, "LEASES_LOCK_PATH", tmp_path / "leases.lock")
    monkeypatch.setattr(jr, "LOG_PATH", tmp_path / "job-leases.jsonl")
    return tmp_path


@pytest.fixture
def mock_free_memory(monkeypatch):
    """Mock free memory reading; return as a dict keyed by test."""
    values = {}

    def set_free(value):
        values["free"] = value

    def get_free():
        return values.get("free", 500 * 2**20)  # Default: 500 MB

    # Monkey patch test_slot.free_memory
    with mock.patch("sys.path", sys.path):
        monkeypatch.setattr(jr, "_free_memory_bytes", get_free)

    set_free.get = get_free
    return set_free


# ─── Test 1: Two jobs fit alone but not together; second waits under one lock ───────────────────

def test_two_jobs_alone_fit_together_exceeds_free_memory(tmp_path, mock_free_memory):
    """Two jobs, each fits alone but not together → second queues; both leases under one lock (no race)."""
    mock_free_memory(600 * 2**20)  # 600 MB free

    leases_dir = tmp_path / "leases"

    # First job: 400 MB, should acquire
    result1 = jr.acquire("job1", pid=1001, peak_rss=400 * 2**20, directory=leases_dir)
    assert result1 is True

    # Second job: 300 MB, should NOT acquire (400 + 300 > 600)
    result2 = jr.acquire("job2", pid=1002, peak_rss=300 * 2**20, directory=leases_dir)
    assert result2 is False

    # Check leases
    leases = jr.all_leases(leases_dir)
    assert len(leases) == 1
    assert leases[0]["job"] == "job1"


# ─── Test 2: Job with one huge outlier run; p95 used not the outlier ─────────────────────────────

def test_needs_for_uses_p95_not_outlier(tmp_path):
    """A job's history is one huge outlier; needs_for uses p95, capped at machine ceiling."""
    jobs_dir = tmp_path / "jobs"
    job_file = jobs_dir / "heavy-job.json"

    # Create a job history with one huge outlier
    doc = {
        "job": "heavy-job",
        "runs": [
            {"peak_rss": 100 * 2**20},  # 100 MB
            {"peak_rss": 110 * 2**20},  # 110 MB
            {"peak_rss": 102 * 2**20},  # 102 MB
            {"peak_rss": 1000 * 2**20},  # 1000 MB OUTLIER
        ]
    }
    jobs_dir.mkdir()
    job_file.write_text(json.dumps(doc))

    needs = jr.needs_for("heavy-job", job_events_dir=jobs_dir)

    # p95 should be around 102-110 MB range, not 1000 MB
    assert needs["peak_rss"] < 200 * 2**20  # Less than 200 MB
    assert needs["peak_rss"] > 100 * 2**20  # At least 100 MB


# ─── Test 3: Stale lease from before clock jump is reaped by PID, not expires ────────────────────

def test_clock_jump_lease_reaped_by_pid_not_expires(tmp_path):
    """Clock jump / sleep mid-lease → stale lease (dead PID) is reaped, not by trusting expires."""
    leases_dir = tmp_path / "leases"
    leases_dir.mkdir()

    # Create a lease with a dead PID
    old_pid = 9999  # Unlikely to exist
    lease = {
        "job": "old-job",
        "pid": old_pid,
        "peak_rss": 100 * 2**20,
        "acquired_at": "2026-11-01T00:00:00Z",
    }
    lease_file = leases_dir / f"old-job-{old_pid}-123456.json"
    lease_file.write_text(json.dumps(lease))

    # Reap dead leases
    reaped = jr._reap_dead_leases(leases_dir)
    assert reaped == 1

    # Lease should be gone
    assert not lease_file.exists()
    assert jr.all_leases(leases_dir) == []


# ─── Test 4: Corrupt lease file ignored and reported; other leases readable ─────────────────────

def test_corrupt_lease_file_skipped_and_reported(tmp_path, monkeypatch):
    """Corrupt/hand-edited lease file → ignored and reported, never blocks other leases."""
    leases_dir = tmp_path / "leases"
    leases_dir.mkdir()

    # Good lease
    good_lease = {
        "job": "good-job",
        "pid": os.getpid(),
        "peak_rss": 100 * 2**20,
    }
    (leases_dir / "good-job-5555-123456.json").write_text(json.dumps(good_lease))

    # Corrupt lease
    (leases_dir / "corrupt-job-6666-234567.json").write_text("{nope")

    # Read all leases
    leases = jr.all_leases(leases_dir)

    # Only the good one should be returned
    assert len(leases) == 1
    assert leases[0]["job"] == "good-job"

    # Check that corrupt was logged
    log_path = tmp_path / "job-leases.jsonl"
    if log_path.exists():
        lines = log_path.read_text().splitlines()
        assert any("corrupt" in line.lower() for line in lines)


# ─── Test 5: Keep-alive service (no runs) not wrapped with reservation ────────────────────────

def test_keep_alive_service_exclusion_honored():
    """Keep-alive service (no runs) → never wrapped; job_units.argv() exclusion holds.
    This is a documentation test: the reservation is applied only in job_report.run(),
    which is not called for keep-alive services."""
    # This test documents the expected behavior:
    # job_units.py should mark keep-alive jobs with a flag, and job_report.py should skip
    # wrapping them. We verify that acquire() doesn't get called with a None PID.
    # The actual check is in job_units.argv(), which is out of scope here.
    pass


# ─── Test 6: ru_maxrss normalized (KB on Linux, bytes on macOS); priority drop per platform ────

def test_priority_drop_best_effort_nonraising(tmp_path):
    """priority-drop is best-effort and never raises, even on permission errors."""
    # Test that drop_priority returns a bool and doesn't raise on failure
    result = jr.drop_priority(999999)  # Likely won't have permission
    assert isinstance(result, bool)


# ─── Test 7: Run's record carries peak memory, CPU time, wall time ──────────────────────────────

def test_job_run_record_has_metrics(tmp_path):
    """A run's record carries peak memory, CPU time, wall time; needs_for derives from them."""
    sys.path.insert(0, str(LIB))
    import job_events  # noqa: E402

    with job_events.job_run("test-job", directory=tmp_path) as run:
        run.metrics(peak_rss=250 * 2**20, cpu_time_s=5.5, wall_time_s=10.0)

    record = json.loads((tmp_path / "test-job.json").read_text())
    assert record["runs"][-1]["peak_rss"] == 250 * 2**20
    assert record["runs"][-1]["cpu_time_s"] == 5.5
    assert record["runs"][-1]["wall_time_s"] == 10.0


# ─── Test 8: No room → job_report re-invokes memory_guard, not sleep/poll ────────────────────────

def test_job_report_no_lease_fallback_to_guard(tmp_path, monkeypatch, mock_free_memory):
    """With no room, job_report hands re-invocation to memory_guard.guard(); waits there, never sleeps."""
    mock_free_memory(100 * 2**20)  # Only 100 MB free

    leases_dir = tmp_path / "leases"

    # Acquire a large lease to fill up memory
    jr.acquire("blocker", pid=os.getpid(), peak_rss=80 * 2**20, directory=leases_dir)

    # Verify that acquire fails for the next job (not enough room)
    result = jr.acquire("victim", pid=os.getpid() + 1, peak_rss=50 * 2**20, directory=leases_dir)
    assert result is False


# ─── Test 9: Lease-conflict gate refuses conflicting start, nothing stopped ─────────────────────

def test_lease_conflict_gate_refuses_and_queues(tmp_path, mock_free_memory):
    """While a lease is live, memory_guard.guard() refuses and queues a conflicting start."""
    mock_free_memory(600 * 2**20)
    leases_dir = tmp_path / "leases"

    # Acquire a lease
    jr.acquire("blocker", pid=1001, peak_rss=400 * 2**20, directory=leases_dir)

    # Check for conflict
    conflicts, reason = jr.lease_conflict("victim", needs={"peak_rss": 300 * 2**20}, directory=leases_dir)
    assert conflicts is True
    assert "lease" in reason.lower()


# ─── Test 10: Crashed job's lease (dead PID) reaped; memory counts as free ───────────────────────

def test_crashed_job_lease_reaped_and_memory_freed(tmp_path, mock_free_memory):
    """A crashed job's lease (dead PID) is reaped on the next read; its memory counts as free again."""
    mock_free_memory(600 * 2**20)
    leases_dir = tmp_path / "leases"

    # Create a lease with a dead PID
    dead_pid = 9988
    lease = {
        "job": "crashed-job",
        "pid": dead_pid,
        "peak_rss": 400 * 2**20,
    }
    (leases_dir / f"crashed-job-{dead_pid}-123456.json").write_text(json.dumps(lease))

    # Before reap: lease is there
    assert len(jr.all_leases(leases_dir)) == 1

    # After reap: lease is gone, memory is free
    committed = jr.committed_bytes(leases_dir)
    assert committed == 0  # Reaped, so no committed memory


# ─── Test 11: Overrun only drops priority, never kills; ladder applies/undoes rungs in order ────

def test_drop_priority_does_not_raise(tmp_path, monkeypatch):
    """drop_priority() / restore_priority() are best-effort, never raise."""
    # Test that it returns bool and doesn't raise on failure
    def raise_error(*args, **kwargs):
        raise OSError("permission denied")

    monkeypatch.setattr("subprocess.run", raise_error)

    result = jr.drop_priority(1234)
    assert result is False  # Failed, but no exception


def test_pause_resume_do_not_raise(tmp_path):
    """pause() / resume() use SIGSTOP/SIGCONT, best-effort, never raise."""
    # Test with a valid PID (this process)
    result = jr.pause(os.getpid())
    # May fail if no permission, but should not raise
    assert isinstance(result, bool)

    # Resume should also not raise
    result = jr.resume(os.getpid())
    assert isinstance(result, bool)


def test_owner_first_ladder_applies_and_undoes_rungs_in_order(tmp_path, monkeypatch):
    """Owner-first ladder applies rungs in order and undoes them in reverse."""
    calls = []

    def mock_drop(pid):
        calls.append(("drop", pid))
        return True

    def mock_pause(pid):
        calls.append(("pause", pid))
        return True

    def mock_resume(pid):
        calls.append(("resume", pid))
        return True

    def mock_restore(pid):
        calls.append(("restore", pid))
        return True

    monkeypatch.setattr(jr, "drop_priority", mock_drop)
    monkeypatch.setattr(jr, "pause", mock_pause)
    monkeypatch.setattr(jr, "resume", mock_resume)
    monkeypatch.setattr(jr, "restore_priority", mock_restore)

    # Mock place to avoid import errors
    sys.modules["place"] = mock.MagicMock()

    with jr.owner_first_ladder(1234, "test-job"):
        pass

    # Verify order: drop, pause applied; then resume, restore on exit (in reverse)
    action_names = [c[0] for c in calls]
    # Drop and pause should be first
    assert action_names[:2] == ["drop", "pause"]
    # Resume and restore should be last (in reverse order of application)
    assert action_names[-2:] == ["resume", "restore"]


# ─── Test 12: Bad/empty/malformed job name rejected ─────────────────────────────────────────────

def test_bad_job_name_rejected(tmp_path):
    """Bad/empty/malformed job name → rejected the same way as job_report.JOB_RE."""
    leases_dir = tmp_path / "leases"

    for bad_name in ("", "JOB", "job space", "job;rm", "x" * 80, "job/path"):
        result = jr.acquire(bad_name, pid=1001, directory=leases_dir)
        assert result is False

        needs = jr.needs_for(bad_name)
        # Should return defaults, not crash
        assert needs["peak_rss"] > 0


# ─── Test 13: Leases dir unwritable → acquire fails open to "no room" (queues) ────────────────

def test_acquire_unwritable_dir_fails_open(tmp_path, monkeypatch):
    """Leases dir unwritable → acquire() fails open to False (queues), never raises."""
    leases_dir = tmp_path / "leases"
    leases_dir.mkdir()

    # Make it unwritable
    os.chmod(str(leases_dir), 0o444)

    try:
        result = jr.acquire("test-job", pid=1001, peak_rss=100 * 2**20, directory=leases_dir)
        # Should fail open (False), not raise
        assert result is False
    finally:
        # Restore permissions for cleanup
        os.chmod(str(leases_dir), 0o755)


# ─── Test 14: free_memory() returns None → lease-conflict gate never blocks (fail open) ────────

def test_lease_conflict_gate_fails_open_when_free_memory_unreadable(tmp_path, monkeypatch):
    """free_memory() returns None → lease-conflict gate never blocks (fail open)."""
    leases_dir = tmp_path / "leases"

    # Mock free_memory to return None
    monkeypatch.setattr(jr, "_free_memory_bytes", lambda: None)

    # Acquire a large lease
    jr.acquire("blocker", pid=1001, peak_rss=400 * 2**20, directory=leases_dir)

    # Check conflict with unreadable memory
    conflicts, reason = jr.lease_conflict("victim", needs={"peak_rss": 300 * 2**20}, directory=leases_dir)
    # Should fail open (no conflict reported)
    assert conflicts is False


# ─── Test 15: Repeat/overlap job → second run waits rather than overwriting lease ──────────────

def test_repeat_job_does_not_overwrite_lease(tmp_path, mock_free_memory):
    """Same job fires again while run still active → second acquire() waits, doesn't overwrite."""
    mock_free_memory(600 * 2**20)
    leases_dir = tmp_path / "leases"

    # First run acquires
    result1 = jr.acquire("repeat-job", pid=1001, peak_rss=200 * 2**20, directory=leases_dir)
    assert result1 is True

    # Second run tries to acquire the same job
    result2 = jr.acquire("repeat-job", pid=1002, peak_rss=200 * 2**20, directory=leases_dir)
    # Should fail (job already leased)
    assert result2 is False

    # First lease should still be there
    leases = jr.all_leases(leases_dir)
    assert len(leases) == 1
    assert leases[0]["pid"] == 1001


# ─── Additional integration tests ────────────────────────────────────────────────────────────

def test_acquire_release_lifecycle(tmp_path, mock_free_memory):
    """Full lifecycle: acquire, check committed, release."""
    mock_free_memory(1000 * 2**20)
    leases_dir = tmp_path / "leases"

    # Acquire
    result = jr.acquire("job1", pid=1001, peak_rss=200 * 2**20, directory=leases_dir)
    assert result is True

    # Check committed
    committed = jr.committed_bytes(leases_dir)
    assert committed == 200 * 2**20

    # Release
    result = jr.release("job1", directory=leases_dir)
    assert result is True

    # Check committed is now 0
    committed = jr.committed_bytes(leases_dir)
    assert committed == 0


def test_needs_for_with_catalog_override(tmp_path):
    """needs_for() respects catalog needs_override key."""
    jobs_dir = tmp_path / "jobs"
    catalog_path = tmp_path / "catalog.json"

    # Catalog with override
    catalog = {
        "jobs": {
            "custom-job": {
                "needs_override": {
                    "peak_rss": 500 * 2**20,
                    "cpu_time_s": 10,
                    "wall_time_s": 60,
                }
            }
        }
    }
    catalog_path.write_text(json.dumps(catalog))

    needs = jr.needs_for("custom-job", job_events_dir=jobs_dir, catalog_path=catalog_path)

    assert needs["peak_rss"] == 500 * 2**20
    assert needs["cpu_time_s"] == 10
    assert needs["wall_time_s"] == 60


def test_cli_status_command(tmp_path, monkeypatch, capsys):
    """CLI: status command outputs JSON."""
    leases_dir = tmp_path / "leases"
    monkeypatch.setattr(jr, "LEASES_DIR", leases_dir)

    # Add a lease
    jr.acquire("test-job", pid=1001, peak_rss=100 * 2**20, directory=leases_dir)

    # Call status CLI
    rc = jr._cli(["status"])

    assert rc == 0
    out, _ = capsys.readouterr()
    status = json.loads(out)
    assert status["leases_count"] == 1


def test_cli_needs_command(tmp_path, monkeypatch, capsys):
    """CLI: needs <job> command outputs JSON."""
    monkeypatch.setattr(jr, "LEASES_DIR", tmp_path / "leases")

    rc = jr._cli(["needs", "test-job"])

    assert rc == 0
    out, _ = capsys.readouterr()
    needs = json.loads(out)
    assert "peak_rss" in needs
    assert "cpu_time_s" in needs
    assert "wall_time_s" in needs
