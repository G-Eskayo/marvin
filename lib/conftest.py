"""Shared test isolation for all lib/ tests (top-level test files and lib/tests/).

Isolates activity relay, sequence counter, and watermarks to prevent network calls
and interference with the real state files during testing.
"""
import pytest


@pytest.fixture(autouse=True)
def _isolate_activity_relay(monkeypatch):
    # activity_relay.push() attempts HTTP requests to peer machines for cross-machine sync (ADR 0083).
    # Tests must never make real network calls; block all relay pushes by default.
    try:
        import activity_relay
        monkeypatch.setattr(activity_relay, "push", lambda *a, **k: None)
    except ImportError:
        pass


@pytest.fixture(autouse=True)
def _isolate_activity_seq(tmp_path_factory, monkeypatch):
    # activity_seq allocates from a shared counter file (~/.agents/var/activity-seq/counter.json).
    # Tests must never write the real counter; redirect to a temp path.
    try:
        import activity_seq
        from pathlib import Path
        seq_dir = Path(tmp_path_factory.mktemp("activity-seq"))
        monkeypatch.setattr(activity_seq, "SEQ_DIR", seq_dir)
        monkeypatch.setattr(activity_seq, "SEQ_FILE", seq_dir / "counter.json")
    except ImportError:
        pass


@pytest.fixture(autouse=True)
def _isolate_activity_watermarks(tmp_path_factory, monkeypatch):
    # activity_watermarks tracks watermarks for remote machines (~/.claude/logs/activity-watermarks.json).
    # Tests must never write the real watermarks; redirect to a temp path.
    try:
        import activity_watermarks
        from pathlib import Path
        watermarks_dir = Path(tmp_path_factory.mktemp("activity-watermarks"))
        monkeypatch.setattr(activity_watermarks, "WATERMARKS_PATH", watermarks_dir / "activity-watermarks.json")
    except ImportError:
        pass
