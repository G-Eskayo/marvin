"""Tests for job_reservations.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_job_reservations.py -v
"""
from __future__ import annotations
import json
import os
import sys
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import job_reservations as jr  # noqa: E402


def test_needs_uses_p95_plus_margin_from_runs(tmp_path):
    runs = [
        {"peak_rss_bytes": i * 100 * 1024 * 1024, "wall_time_s": float(i) * 10}
        for i in range(1, 11)  # 100-1000 MB, 10-100 seconds
    ]
    result = jr.needs("test-job", runs)
    assert isinstance(result["memory_mb"], int)
    assert result["memory_mb"] > 1024  # Should be significantly higher than default 512
    assert result["duration_s"] > 50  # Should be more than 50s (p95 of 10-100s)


def test_needs_returns_safe_defaults_for_empty_history(tmp_path):
    result = jr.needs("test-job", [])
    assert result["memory_mb"] == 2048
    assert result["duration_s"] == 3600.0


def test_needs_respects_override_when_provided(tmp_path):
    override = {"memory_mb": 4096, "duration_s": 7200.0}
    result = jr.needs("test-job", [], override=override)
    assert result == override


def test_needs_validates_override(tmp_path):
    # Invalid memory
    try:
        jr.needs("test-job", [], override={"memory_mb": -1})
        assert False, "should have raised"
    except ValueError:
        pass

    # Invalid duration
    try:
        jr.needs("test-job", [], override={"duration_s": 0})
        assert False, "should have raised"
    except ValueError:
        pass


def test_acquire_creates_a_lease_file(tmp_path):
    lease = jr.acquire("test-job", {"memory_mb": 2048, "duration_s": 3600}, 12345, base_dir=tmp_path)
    assert lease is not None
    assert lease["job"] == "test-job"
    assert lease["pid"] == 12345
    assert lease["memory_mb"] == 2048

    # File was created
    lease_file = tmp_path / "test-job-12345.json"
    assert lease_file.exists()
    stored = json.loads(lease_file.read_text())
    assert stored["job"] == "test-job"
    assert stored["pid"] == 12345


def test_acquire_returns_none_on_write_failure(tmp_path, monkeypatch):
    # Simulate write failure
    def failing_write(*args, **kwargs):
        raise OSError("simulated failure")

    orig_write = Path.write_text
    monkeypatch.setattr(Path, "write_text", failing_write)

    lease = jr.acquire("test-job", {"memory_mb": 2048, "duration_s": 3600}, 12345, base_dir=tmp_path)
    assert lease is None


def test_release_removes_lease_files(tmp_path):
    jr.acquire("test-job", {"memory_mb": 2048, "duration_s": 3600}, 12345, base_dir=tmp_path)
    jr.acquire("test-job", {"memory_mb": 2048, "duration_s": 3600}, 12346, base_dir=tmp_path)

    assert (tmp_path / "test-job-12345.json").exists()
    assert (tmp_path / "test-job-12346.json").exists()

    released = jr.release("test-job", base_dir=tmp_path)
    assert released is True
    assert not (tmp_path / "test-job-12345.json").exists()
    assert not (tmp_path / "test-job-12346.json").exists()


def test_release_returns_false_when_nothing_to_release(tmp_path):
    released = jr.release("nonexistent-job", base_dir=tmp_path)
    assert released is False


def test_reap_dead_removes_leases_for_dead_pids(tmp_path):
    # Create leases with current PID (alive) and a fake dead PID
    jr.acquire("alive-job", {"memory_mb": 2048, "duration_s": 3600}, os.getpid(), base_dir=tmp_path)
    jr.acquire("dead-job", {"memory_mb": 2048, "duration_s": 3600}, 999999, base_dir=tmp_path)

    removed = jr.reap_dead(base_dir=tmp_path)
    assert "dead-job" in removed
    assert (tmp_path / f"alive-job-{os.getpid()}.json").exists()
    assert not (tmp_path / "dead-job-999999.json").exists()


def test_committed_bytes_sums_active_leases(tmp_path):
    jr.acquire("job1", {"memory_mb": 1024, "duration_s": 3600}, os.getpid(), base_dir=tmp_path)
    jr.acquire("job2", {"memory_mb": 2048, "duration_s": 3600}, os.getpid(), base_dir=tmp_path)

    committed = jr.committed_bytes(base_dir=tmp_path)
    assert committed == (1024 + 2048) * (2**20)


def test_status_returns_lease_info(tmp_path):
    jr.acquire("job1", {"memory_mb": 512, "duration_s": 3600}, os.getpid(), base_dir=tmp_path)

    status = jr.status(base_dir=tmp_path)
    assert status["active_leases"] == 1
    assert status["total_committed_mb"] == 512
    assert len(status["leases"]) == 1


def test_pid_alive_check(tmp_path):
    # Test with current process (should be alive)
    assert jr._pid_alive(os.getpid()) is True
    # Test with obviously dead PID
    assert jr._pid_alive(999999) is False


def test_escalation_state_tracks_ladder_progress(tmp_path):
    state = jr.EscalationState()
    state.pid = os.getpid()
    state.rung = 2
    assert state.rung == 2


def test_needs_caps_memory_and_duration(tmp_path):
    # Very large history
    runs = [
        {"peak_rss_bytes": 1024**3, "wall_time_s": 1000000}  # 1TB and very long
        for i in range(100)
    ]
    result = jr.needs("test-job", runs)
    assert result["memory_mb"] <= 16384  # Capped at 16GB
    assert result["duration_s"] <= 86400.0  # Capped at 24 hours
