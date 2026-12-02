#!/usr/bin/env python3
"""Tests for job_reservations.py: resource lease management."""
from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

import pytest

import job_reservations


def test_reserve_creates_lease_file(tmp_path, monkeypatch):
    """reserve() creates a lease file under the reservations dir."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    needs = {"memory_bytes": 512 * 2**20, "cores": 2}
    result = job_reservations.reserve("test-job", needs)
    assert result is True
    lease_file = tmp_path / "test-job.json"
    assert lease_file.exists()
    lease = json.loads(lease_file.read_text())
    assert lease["job"] == "test-job"
    assert lease["pid"] == os.getpid()
    assert lease["memory_bytes"] == 512 * 2**20
    assert lease["cores"] == 2


def test_release_removes_lease(tmp_path, monkeypatch):
    """release() removes the lease file."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    needs = {"memory_bytes": 100 * 2**20, "cores": 1}
    job_reservations.reserve("test-job", needs)
    assert (tmp_path / "test-job.json").exists()
    result = job_reservations.release("test-job")
    assert result is True
    assert not (tmp_path / "test-job.json").exists()


def test_committed_counts_active_leases(tmp_path, monkeypatch):
    """committed() returns the total resources held by active PIDs."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    # Create a lease
    needs1 = {"memory_bytes": 100 * 2**20, "cores": 1}
    job_reservations.reserve("job1", needs1)
    needs2 = {"memory_bytes": 200 * 2**20, "cores": 2}
    job_reservations.reserve("job2", needs2)

    state = job_reservations.committed(dir_path=tmp_path)
    assert state["memory_bytes"] == (100 + 200) * 2**20
    assert state["cores"] == 3
    assert len(state["jobs"]) == 2


def test_committed_ignores_dead_pids(tmp_path, monkeypatch):
    """committed() removes leases with dead PIDs."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    # Create a lease with a dead PID
    tmp_path.mkdir(exist_ok=True)
    dead_lease = tmp_path / "dead-job.json"
    dead_lease.write_text(json.dumps({
        "job": "dead-job",
        "pid": 99999,  # almost certainly not running
        "memory_bytes": 100 * 2**20,
        "cores": 1,
    }))
    # Create an active lease
    needs = {"memory_bytes": 50 * 2**20, "cores": 1}
    job_reservations.reserve("active-job", needs)

    state = job_reservations.committed(dir_path=tmp_path)
    assert state["memory_bytes"] == 50 * 2**20  # Only active lease counted
    assert len(state["jobs"]) == 1
    assert not dead_lease.exists()  # Dead lease was removed


def test_has_room_allows_when_space_available(tmp_path, monkeypatch):
    """has_room() returns ok=True when there's room."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    free_state = {"memory_bytes": 4 * 2**30, "cores": 8}  # plenty free
    needs = {"memory_bytes": 500 * 2**20, "cores": 2}
    result = job_reservations.has_room(needs, free=free_state, dir_path=tmp_path)
    assert result["ok"] is True


def test_has_room_refuses_when_overcommit(tmp_path, monkeypatch):
    """has_room() returns ok=False when resources would be overcommitted."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    # Create an existing reservation
    existing = {"memory_bytes": 7 * 2**30, "cores": 6}
    job_reservations.reserve("big-job", existing)

    free_state = {"memory_bytes": 1 * 2**30, "cores": 2}
    needs = {"memory_bytes": 2 * 2**30, "cores": 1}
    result = job_reservations.has_room(needs, free=free_state, dir_path=tmp_path)
    assert result["ok"] is False
    assert "Would overcommit" in result["message"]


def test_has_room_calls_also_check(tmp_path, monkeypatch):
    """has_room() calls the also() function and respects its decision."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    free_state = {"memory_bytes": 4 * 2**30, "cores": 8}
    needs = {"memory_bytes": 100 * 2**20, "cores": 1}

    # Test when also() returns not-ok
    def also_reject():
        return {"ok": False, "message": "auxiliary check failed"}

    result = job_reservations.has_room(needs, free=free_state, also=also_reject, dir_path=tmp_path)
    assert result["ok"] is False
    assert "auxiliary check failed" in result["message"]


def test_reserve_respects_has_room_check(tmp_path, monkeypatch):
    """reserve() checks has_room before creating the lease."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    free_state = {"memory_bytes": 100 * 2**20, "cores": 1}  # very limited
    needs = {"memory_bytes": 500 * 2**20, "cores": 2}  # more than available
    result = job_reservations.reserve("test-job", needs, free=free_state, dir_path=tmp_path)
    assert result is False
    assert not (tmp_path / "test-job.json").exists()


def test_background_priority_callable(monkeypatch):
    """background_priority is callable without raising (mocked on non-existent PID)."""
    # Should not raise even with invalid PID
    job_reservations.background_priority(99999)


def test_pause_and_resume_callable(monkeypatch):
    """pause() and resume() are callable without raising (mocked on non-existent PID)."""
    job_reservations.pause(99999)
    job_reservations.resume(99999)


def test_status_returns_dict(tmp_path, monkeypatch):
    """status() returns a summary dict."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    result = job_reservations.status(dir_path=tmp_path)
    assert "total_memory_bytes" in result
    assert "total_cores" in result
    assert "active_leases" in result


def test_committed_bytes_shorthand(tmp_path, monkeypatch):
    """committed_bytes() returns just the memory."""
    monkeypatch.setenv(job_reservations.DIR_ENV, str(tmp_path))
    needs = {"memory_bytes": 500 * 2**20, "cores": 1}
    job_reservations.reserve("test-job", needs)
    result = job_reservations.committed_bytes(dir_path=tmp_path)
    assert result == 500 * 2**20
