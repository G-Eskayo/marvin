"""Test memory_guard's integration with job_reservations leases."""
from __future__ import annotations
import os
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import memory_guard as mg  # noqa: E402
import job_reservations as jr  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(mg, "STATE_DIR", tmp_path / "mg")
    monkeypatch.setattr(mg, "QUEUE_DIR", tmp_path / "mg" / "queue")
    monkeypatch.setattr(mg, "LOCK_PATH", tmp_path / "mg" / "watch.lock")
    monkeypatch.setattr(mg, "DRAIN_LOCK_PATH", tmp_path / "mg" / "drain.lock")
    monkeypatch.setattr(mg, "LOG_PATH", tmp_path / "logs" / "memory-guard.jsonl")
    monkeypatch.setattr(mg, "STARTED_LOG", tmp_path / "logs" / "memory-guard-started.log")
    monkeypatch.delenv(mg.LEVEL_ENV, raising=False)
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    monkeypatch.setattr(jr, "base_dir", lambda home=None: tmp_path / "reservations")
    return tmp_path


def test_check_refuses_when_free_memory_is_too_tight(tmp_path, monkeypatch):
    # At normal pressure, check() only refuses if free < 100MB, not if free - committed < 100MB
    # (to avoid double-counting running jobs' memory)
    r = mg.check("#1", level="normal", free=50 * 2**20)
    assert r["ok"] is False
    assert r["level"] == "reserved"

    # With 100MB exactly, it should allow (not refuse)
    r = mg.check("#1", level="normal", free=100 * 2**20)
    assert r["ok"] is True


def test_guard_refuses_when_free_memory_is_too_tight():
    # At normal pressure, guard only refuses if free < 100MB, not if free - committed < 100MB
    def mock_free():
        return 50 * 2**20

    def _level():
        return "normal"

    def _no_watcher():
        return None

    def _no_tell(t, m):
        pass

    r = mg.guard("#1", ["true"], "/tmp", level_reader=_level,
                 free_reader=mock_free,
                 start_watcher=_no_watcher, tell=_no_tell)

    assert r["ok"] is False
    assert r["level"] == "reserved"

    # With 100MB exactly and no committed parameter, should allow
    def mock_free_ok():
        return 100 * 2**20

    r = mg.guard("#1", ["true"], "/tmp", level_reader=_level,
                 free_reader=mock_free_ok,
                 start_watcher=_no_watcher, tell=_no_tell)

    assert r["ok"] is True
