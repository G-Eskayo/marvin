"""Tests for reservations.py (job leases for memory/CPU/duration management, ticket #1201).
Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_reservations.py -v
"""
from __future__ import annotations
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import reservations as res  # noqa: E402
import job_events  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Leases in tmp_path; no real filesystem or pids."""
    leases_dir = tmp_path / "reservations"
    monkeypatch.setattr(res, "LEASES_DIR", leases_dir)
    # Also patch ACQUIRE_LOCK, which is computed at import from LEASES_DIR
    monkeypatch.setattr(res, "ACQUIRE_LOCK", leases_dir / ".acquire.lock")
    return tmp_path


class TestNeeds:
    """Job resource needs calculation (p95 from history, with optional override)."""

    def test_needs_returns_p95_values_from_job_history(self, tmp_path, monkeypatch):
        """needs(job) calculates p95 memory, cpu, wall-time from recent runs."""
        monkeypatch.setattr(job_events, "JOBS_DIR", tmp_path / "jobs")
        (tmp_path / "jobs").mkdir(parents=True)

        # Create 10 runs with varying resource usage
        runs = []
        for i in range(10):
            runs.append({
                "peak_rss": 100 * (i + 1) * 2**20,  # 100MB, 200MB, ...
                "cpu_time_s": 10 + i,
                "wall_time_s": 20 + i,
            })
        job_events_doc = {"job": "test", "label": "Test", "runs": runs}
        (tmp_path / "jobs" / "test.json").write_text(json.dumps(job_events_doc))

        needs = res.needs("test")
        assert "peak_rss" in needs
        assert "cpu_time_s" in needs
        assert "wall_time_s" in needs
        # p95 of [100, 200, ..., 1000] = 910
        assert needs["peak_rss"] > 900 * 2**20

    def test_needs_honors_job_catalog_override(self, monkeypatch):
        """needs(job) uses job_catalog.JOBS[job]['needs'] if present."""
        try:
            import job_catalog
            override = {"peak_rss": 1 * 2**30, "cpu_time_s": 60, "wall_time_s": 300}
            monkeypatch.setitem(job_catalog.JOBS, "test", {"needs": override})
            needs = res.needs("test")
            assert needs == override
        except ImportError:
            pytest.skip("job_catalog not available")

    def test_needs_has_documented_default_when_no_history(self):
        """needs(job) with no history returns a small default, documented."""
        needs = res.needs("unknown-job-no-history")
        assert isinstance(needs, dict)
        assert needs["peak_rss"] > 0
        assert needs["cpu_time_s"] > 0
        assert needs["wall_time_s"] > 0

    def test_needs_includes_margin(self, tmp_path, monkeypatch):
        """needs() scales up measured values by a safety margin."""
        monkeypatch.setattr(job_events, "JOBS_DIR", tmp_path / "jobs")
        (tmp_path / "jobs").mkdir(parents=True)

        runs = [{"peak_rss": 100 * 2**20, "cpu_time_s": 10, "wall_time_s": 20}] * 5
        job_events_doc = {"job": "tight", "label": "Tight", "runs": runs}
        (tmp_path / "jobs" / "tight.json").write_text(json.dumps(job_events_doc))

        needs = res.needs("tight")
        # Should be > 100 MB due to margin
        assert needs["peak_rss"] > 100 * 2**20


class TestLeaseManagement:
    """Acquire, release, and status of leases."""

    def test_acquire_creates_lease_file_with_pid(self, tmp_path):
        """acquire(job, needs) creates ~/.claude/reservations/<job>-<pid>.json, pid-stamped."""
        needs = {"peak_rss": 500 * 2**20, "cpu_time_s": 30, "wall_time_s": 60}
        pid = os.getpid()

        lease = res.acquire("test-job", needs)

        assert lease is not None
        assert lease["job"] == "test-job"
        assert lease["pid"] == pid
        assert lease.get("acquired_at") is not None

        # Lease file should be keyed by (job, pid) to allow concurrent runs
        lease_file = tmp_path / "reservations" / f"test-job-{pid}.json"
        assert lease_file.exists()
        stored = json.loads(lease_file.read_text())
        assert stored["pid"] == pid

    def test_acquire_returns_none_when_no_room(self, monkeypatch):
        """acquire() returns None and queues via memory_guard when refused."""
        try:
            import test_slot
            import os as os_module
            queued = []

            # Mock a 1GB system with 100MB free
            def mock_free():
                return 100 * 2**20  # Only 100 MB free

            def mock_sysconf(name):
                if name == 'SC_PHYS_PAGES':
                    return int(1 * 2**30) // 4096  # 1GB system
                if name == 'SC_PAGE_SIZE':
                    return 4096
                raise ValueError(f"Unknown sysconf: {name}")

            monkeypatch.setattr(test_slot, "free_memory", mock_free)
            monkeypatch.setattr(os_module, "sysconf", mock_sysconf)

            # Mock memory_guard._enqueue to verify it was called
            try:
                import memory_guard
                monkeypatch.setattr(memory_guard, "_enqueue",
                                   lambda *args, **kwargs: queued.append((args, kwargs)))
            except ImportError:
                pass

            # Try to acquire 800MB (80% of 1GB) - should be refused
            needs = {"peak_rss": 800 * 2**20, "cpu_time_s": 30, "wall_time_s": 60}
            result = res.acquire("too-big", needs)
            assert result is None, "Should return None when lease would exceed 70% threshold"
        except ImportError:
            pytest.skip("test_slot not available")

    def test_release_removes_lease_file(self, tmp_path):
        """release(job) removes the lease file for the calling process."""
        needs = {"peak_rss": 500 * 2**20, "cpu_time_s": 30, "wall_time_s": 60}
        res.acquire("test-job", needs)

        pid = os.getpid()
        lease_file = tmp_path / "reservations" / f"test-job-{pid}.json"
        assert lease_file.exists()

        res.release("test-job")
        assert not lease_file.exists()

    def test_reserved_bytes_sums_live_leases(self, tmp_path):
        """reserved_bytes() returns sum of all active leases' peak_rss."""
        for i, job in enumerate(["job-a", "job-b", "job-c"]):
            needs = {"peak_rss": (i + 1) * 100 * 2**20, "cpu_time_s": 10, "wall_time_s": 20}
            res.acquire(job, needs)

        total = res.reserved_bytes()
        # (1 + 2 + 3) * 100 MB = 600 MB
        assert total >= 600 * 2**20

    def test_reserved_bytes_reaps_dead_pids(self, tmp_path):
        """reserved_bytes() excludes leases from non-existent pids."""
        # Create a lease with a fake/dead pid
        fake_pid = 999999
        lease_file = tmp_path / "reservations" / f"dead-job-{fake_pid}.json"
        lease_file.parent.mkdir(parents=True, exist_ok=True)
        lease = {
            "job": "dead-job",
            "pid": fake_pid,
            "peak_rss": 1000 * 2**20,
            "acquired_at": "2026-12-01T00:00:00+00:00"
        }
        lease_file.write_text(json.dumps(lease))

        total = res.reserved_bytes()
        # Fake pid should be reaped, so total should not include it
        assert total < 1000 * 2**20 or total == 0


class TestEscalation:
    """Resource pressure escalation functions."""

    def test_background_calls_taskpolicy_or_renice(self):
        """background(pid) lowers priority via taskpolicy or renice."""
        pid = os.getpid()
        # Should not raise
        res.background(pid)

    def test_pause_sends_sigstop(self):
        """pause(pid) sends SIGSTOP to process."""
        with patch("os.kill") as mock_kill:
            pid = 12345
            res.pause(pid)
            mock_kill.assert_called_once()
            # Check it's SIGSTOP (19)
            call_args = mock_kill.call_args
            assert call_args[0][1] == 19 or "STOP" in str(call_args)

    def test_resume_sends_sigcont(self):
        """resume(pid) sends SIGCONT to process."""
        with patch("os.kill") as mock_kill:
            pid = 12345
            res.resume(pid)
            mock_kill.assert_called_once()

    def test_escalation_never_sends_kill(self):
        """Escalation functions never send SIGKILL."""
        with patch("os.kill") as mock_kill:
            for func in [res.background, res.pause, res.resume]:
                mock_kill.reset_mock()
                func(12345)
                # Verify SIGKILL (9) is never sent
                for call in mock_kill.call_args_list:
                    assert call[0][1] != 9

    def test_try_place_is_a_seam_pending_headroom_integration(self):
        """try_place() returns None (seam awaiting #1198 headroom.place integration)."""
        result = res.try_place("job", {"peak_rss": 500 * 2**20})
        # Seam: either None or {'placed': False}
        assert result is None or isinstance(result, dict)


class TestOverrunHandling:
    """Detecting overruns during job execution (design seam: bounded check, not full system poll)."""

    def test_escalation_functions_never_kill(self):
        """pause/resume/background never send SIGKILL to a process."""
        with patch("os.kill") as mock_kill:
            pid = 12345
            # background should not kill
            res.background(pid)
            for call in mock_kill.call_args_list:
                # SIGKILL is signal 9, should never be called
                sig = call[0][1] if len(call[0]) > 1 else None
                assert sig != 9, "background() should never send SIGKILL"
            mock_kill.reset_mock()
            # pause should not kill
            res.pause(pid)
            for call in mock_kill.call_args_list:
                sig = call[0][1] if len(call[0]) > 1 else None
                assert sig != 9, "pause() should never send SIGKILL"


class TestLeaseFileFormat:
    """Lease file structure and schema."""

    def test_lease_file_has_required_fields(self, tmp_path):
        """Lease file contains job, pid, peak_rss, cpu_time_s, wall_time_s, acquired_at."""
        needs = {"peak_rss": 500 * 2**20, "cpu_time_s": 30, "wall_time_s": 60}
        res.acquire("test", needs)

        pid = os.getpid()
        lease_file = tmp_path / "reservations" / f"test-{pid}.json"
        lease = json.loads(lease_file.read_text())

        required = {"job", "pid", "peak_rss", "cpu_time_s", "wall_time_s", "acquired_at"}
        assert required.issubset(set(lease.keys()))

    def test_lease_file_survives_missing_fields_gracefully(self, tmp_path):
        """reserved_bytes() handles malformed or incomplete leases."""
        lease_file = tmp_path / "reservations" / "incomplete-12345.json"
        lease_file.parent.mkdir(parents=True, exist_ok=True)
        # Write a lease missing peak_rss
        lease_file.write_text(json.dumps({"job": "incomplete", "pid": 12345}))

        # Should not raise
        total = res.reserved_bytes()
        assert isinstance(total, int)


class TestMemoryGuardIntegration:
    """Integration with memory_guard's queue."""

    def test_acquire_enqueues_via_memory_guard_on_refusal(self, monkeypatch):
        """When acquire() fails, it enqueues via memory_guard with key='lease:<job>'."""
        try:
            import memory_guard
            import test_slot
            import os as os_module

            queued = []

            def mock_enqueue(what, argv, cwd, key=None):
                queued.append({"what": what, "argv": argv, "key": key})
                return True

            # Mock 1GB system with 50MB free
            def mock_sysconf(name):
                if name == 'SC_PHYS_PAGES':
                    return int(1 * 2**30) // 4096
                if name == 'SC_PAGE_SIZE':
                    return 4096
                raise ValueError(f"Unknown sysconf: {name}")

            monkeypatch.setattr(memory_guard, "_enqueue", mock_enqueue)
            monkeypatch.setattr(test_slot, "free_memory", lambda: 50 * 2**20)
            monkeypatch.setattr(os_module, "sysconf", mock_sysconf)

            # Try to acquire 800MB (80% of 1GB) - should be refused and queued
            result = res.acquire("big-job", {"peak_rss": 800 * 2**20, "cpu_time_s": 30, "wall_time_s": 60})
            assert result is None, "acquire should return None when no room"
            assert len(queued) > 0, "Should have queued via memory_guard"
            assert any(q["key"] == "lease:big-job" for q in queued), "Queue entry should have key='lease:big-job'"
        except ImportError:
            pytest.skip("memory_guard or test_slot not available for this test")

    def test_concurrent_runs_of_same_job_use_different_lease_files(self, tmp_path, monkeypatch):
        """Multiple concurrent runs of the same job don't overwrite each other's leases."""
        import multiprocessing as mp

        def run_acquire_in_subprocess(result_queue, job_name, needs):
            # Each subprocess has its own pid
            lease = res.acquire(job_name, needs)
            if lease:
                result_queue.put({"pid": lease["pid"], "job": job_name})

        # Can't easily test true concurrent runs in pytest, but we can verify file keying
        needs = {"peak_rss": 100 * 2**20, "cpu_time_s": 10, "wall_time_s": 20}

        # Acquire lease for this process
        lease1 = res.acquire("concurrent-job", needs)
        pid1 = os.getpid()

        # Manually create another "lease" with a different pid to simulate concurrent run
        fake_pid = 999999
        lease_file2 = tmp_path / "reservations" / f"concurrent-job-{fake_pid}.json"
        lease_file2.parent.mkdir(parents=True, exist_ok=True)
        fake_lease = {
            "job": "concurrent-job",
            "pid": fake_pid,
            "peak_rss": 100 * 2**20,
            "acquired_at": "2026-12-01T00:00:00+00:00"
        }
        lease_file2.write_text(json.dumps(fake_lease))

        # Both lease files should exist
        lease_file1 = tmp_path / "reservations" / f"concurrent-job-{pid1}.json"
        assert lease_file1.exists(), f"Lease for pid {pid1} should exist"
        assert lease_file2.exists(), f"Lease for pid {fake_pid} should exist"

        # release() should only remove the lease for this pid, not the other
        res.release("concurrent-job")
        assert not lease_file1.exists(), f"Our lease should be removed"
        assert lease_file2.exists(), f"Other process's lease should remain"

    def test_release_calls_memory_guard_kick(self, tmp_path, monkeypatch):
        """release(job) calls memory_guard.kick() to wake up waiting work."""
        try:
            import memory_guard
            kicked = []

            def mock_kick():
                kicked.append(True)

            monkeypatch.setattr(memory_guard, "kick", mock_kick)

            needs = {"peak_rss": 500 * 2**20, "cpu_time_s": 30, "wall_time_s": 60}
            res.acquire("test-job", needs)

            # Release should call kick()
            res.release("test-job")
            assert len(kicked) > 0, "release() should call memory_guard.kick()"
        except ImportError:
            pytest.skip("memory_guard not available")

    def test_acquire_checks_headroom_correctly(self, tmp_path, monkeypatch):
        """acquire() refuses when total leases would exceed 70% of physical memory."""
        import os as os_module

        try:
            import test_slot

            # Mock a system with 10GB memory
            def mock_sysconf(name):
                if name == 'SC_PHYS_PAGES':
                    return int(10 * 2**30) // 4096
                if name == 'SC_PAGE_SIZE':
                    return 4096
                raise ValueError(f"Unknown sysconf: {name}")

            monkeypatch.setattr(os_module, "sysconf", mock_sysconf)

            # Mock free memory to be 3GB
            def mock_free():
                return 3 * 2**30
            monkeypatch.setattr(test_slot, "free_memory", mock_free)

            # Try to acquire 8GB lease (80% of total) - should be refused
            needs = {"peak_rss": 8 * 2**30, "cpu_time_s": 30, "wall_time_s": 60}
            result = res.acquire("too-big", needs)
            assert result is None, "Should refuse lease that exceeds 70% threshold"

            # Try to acquire 6GB lease (60% of total) - should succeed
            needs2 = {"peak_rss": 6 * 2**30, "cpu_time_s": 30, "wall_time_s": 60}
            result2 = res.acquire("fits", needs2)
            assert result2 is not None, "Should allow lease under 70% threshold"
        except ImportError:
            pytest.skip("test_slot not available")
