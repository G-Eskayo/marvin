"""Tests for job_reservations.py: memory leases for running jobs."""
from __future__ import annotations
import json
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import job_reservations as jr  # noqa: E402


def test_reserve_and_release(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    import test_slot
    monkeypatch.setattr(test_slot, "free_memory", lambda: 2 * 2**30)

    original_committed = jr.committed_bytes

    def mock_committed(exclude=None, home=None):
        return original_committed(exclude=exclude, home=tmp_path / "reservations")

    monkeypatch.setattr(jr, "committed_bytes", mock_committed)

    lease = jr.reserve("test-job", 512 * 2**20, 60, home=tmp_path)
    assert lease is not None
    assert lease["job"] == "test-job"
    assert lease["bytes"] == 512 * 2**20
    assert lease["pid"] is not None

    committed = jr.committed_bytes(home=tmp_path)
    assert committed == 512 * 2**20

    jr.release("test-job", home=tmp_path)
    committed = jr.committed_bytes(home=tmp_path)
    assert committed == 0


def test_status_reports_leases(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    import test_slot
    monkeypatch.setattr(test_slot, "free_memory", lambda: 2 * 2**30)

    jr.reserve("job1", 256 * 2**20, 60, home=tmp_path)
    jr.reserve("job2", 512 * 2**20, 60, home=tmp_path)

    status = jr.status(home=tmp_path)
    assert len(status["leases"]) == 2
    assert "job1" in status["leases"]
    assert "job2" in status["leases"]
    assert status["leases"]["job1"]["bytes"] == 256 * 2**20
    assert status["leases"]["job2"]["bytes"] == 512 * 2**20


def test_reserve_refuses_when_insufficient_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    def mock_free():
        return 100 * 2**20

    import test_slot
    monkeypatch.setattr(test_slot, "free_memory", mock_free)

    lease1 = jr.reserve("job1", 90 * 2**20, 60, home=tmp_path)
    assert lease1 is not None

    lease2 = jr.reserve("job2", 20 * 2**20, 60, home=tmp_path)
    assert lease2 is None


def test_needs_for_uses_catalog_override(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    import job_catalog

    original_jobs = job_catalog.JOBS.copy()
    job_catalog.JOBS["test-job"] = {
        "machine": "mini",
        "goal": "ns1",
        "reporter": "test",
        "healthy": "test",
        "consumer": "test",
        "needs": {"memory_bytes": 256 * 2**20},
    }

    try:
        needs = jr.needs_for("test-job", [])
        assert needs == 256 * 2**20
    finally:
        job_catalog.JOBS.clear()
        job_catalog.JOBS.update(original_jobs)


def test_needs_for_computes_p95(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    history = [
        {"peak_rss_bytes": 100 * 2**20},
        {"peak_rss_bytes": 150 * 2**20},
        {"peak_rss_bytes": 200 * 2**20},
        {"peak_rss_bytes": 250 * 2**20},
        {"peak_rss_bytes": 300 * 2**20},
    ]

    needs = jr.needs_for("job", history)
    assert needs is not None
    assert 200 * 2**20 <= needs <= 300 * 2**20


def test_dead_pids_are_reaped(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    import test_slot
    import os
    monkeypatch.setattr(test_slot, "free_memory", lambda: 2 * 2**30)

    jr.reserve("job1", 256 * 2**20, 60, home=tmp_path)

    live = jr._live_leases(tmp_path / "reservations")
    assert len(live) == 1

    # Find the lease file (it's named job1-{pid}.json)
    bd = tmp_path / "reservations"
    lease_files = list(bd.glob("job1-*.json"))
    assert len(lease_files) == 1
    lease_path = lease_files[0]

    lease = json.loads(lease_path.read_text())
    lease["pid"] = 999999  # definitely dead (non-existent pid)
    lease_path.write_text(json.dumps(lease))

    live = jr._live_leases(bd)
    assert len(live) == 0
    assert not lease_path.exists()


def test_expired_leases_are_reaped(tmp_path, monkeypatch):
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    import test_slot
    monkeypatch.setattr(test_slot, "free_memory", lambda: 2 * 2**30)

    from datetime import datetime, timezone, timedelta

    jr.reserve("job1", 256 * 2**20, 60, home=tmp_path)

    # Find the lease file (it's named job1-{pid}.json)
    bd = tmp_path / "reservations"
    lease_files = list(bd.glob("job1-*.json"))
    assert len(lease_files) == 1
    lease_path = lease_files[0]

    lease = json.loads(lease_path.read_text())
    lease["expires_at"] = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    lease_path.write_text(json.dumps(lease))

    live = jr._live_leases(bd)
    assert len(live) == 0
    assert not lease_path.exists()


def test_live_pid_not_reaped_while_alive(tmp_path, monkeypatch):
    """Test that a live process's lease is not reaped even if it's still running."""
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    import test_slot
    monkeypatch.setattr(test_slot, "free_memory", lambda: 2 * 2**30)

    jr.reserve("job1", 256 * 2**20, 60, home=tmp_path)

    lease_path = tmp_path / "reservations" / "job1.json"
    lease = json.loads(lease_path.read_text())

    import os
    lease["pid"] = os.getpid()
    lease_path.write_text(json.dumps(lease))

    live = jr._live_leases(tmp_path / "reservations")
    assert len(live) == 1
    assert lease_path.exists()


def test_malformed_lease_is_skipped(tmp_path, monkeypatch):
    """Test that malformed leases (non-dict, missing pid, etc) don't crash _live_leases."""
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")

    bd = tmp_path / "reservations"
    bd.mkdir(parents=True)

    (bd / "bad1.json").write_text("{invalid json")
    (bd / "bad2.json").write_text(json.dumps({"pid": "not-an-int"}))
    (bd / "bad3.json").write_text(json.dumps({"pid": 999999}))

    live = jr._live_leases(bd)
    assert len(live) == 0
