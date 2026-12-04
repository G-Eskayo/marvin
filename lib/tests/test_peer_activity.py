"""Tests for peer_activity.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_peer_activity.py -v
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import peer_activity as pa  # noqa: E402


def test_publish_appends_to_the_outbox_under_a_locked_file(tmp_path, monkeypatch):
    """Case 7: locked append-only outbox per (machine, kind)."""
    monkeypatch.setattr(pa, "OUTBOX_DIR", tmp_path)
    monkeypatch.setattr(pa, "DEFAULT_POST", lambda *a, **k: None)  # no-op POST

    # Publish to activity/ticket-1234
    pa.publish("ticket_stage", {"ticket": 1234, "stage": "planning", "status": "started"}, outbox_dir=tmp_path)
    pa.publish("ticket_stage", {"ticket": 1234, "stage": "planning", "status": "passed"}, outbox_dir=tmp_path)
    pa.publish("job_step", {"job": "catalog-refresh", "step": "fetching"}, outbox_dir=tmp_path)

    # Read the outbox files
    outbox_file = tmp_path / "activity.jsonl"
    assert outbox_file.exists()
    lines = outbox_file.read_text().strip().split("\n")
    assert len(lines) == 3

    # Parse and check the structure
    events = [json.loads(line) for line in lines]
    assert events[0]["kind"] == "ticket_stage"
    assert events[0]["payload"]["ticket"] == 1234
    assert events[1]["kind"] == "ticket_stage"
    assert events[1]["payload"]["stage"] == "planning"
    assert events[2]["kind"] == "job_step"


def test_publish_includes_machine_and_timestamp(tmp_path, monkeypatch):
    """Case 9: each event has machine, kind, payload, and timestamp."""
    monkeypatch.setattr(pa, "OUTBOX_DIR", tmp_path)
    monkeypatch.setattr(pa, "DEFAULT_POST", lambda *a, **k: None)

    import machine_profile
    monkeypatch.setattr(machine_profile, "registry_id", lambda: "mac-mini-1")

    pa.publish("ticket_stage", {"ticket": 100}, outbox_dir=tmp_path)

    outbox_file = tmp_path / "activity.jsonl"
    event = json.loads(outbox_file.read_text().strip())

    assert event["kind"] == "ticket_stage"
    assert event["machine"] == "mac-mini-1"
    assert event["payload"] == {"ticket": 100}
    assert "at" in event  # timestamp
    assert isinstance(event["at"], str)


def test_publish_failure_to_post_never_breaks_the_outbox_append(tmp_path, monkeypatch):
    """Case 12: a failed POST to the peer never stops the local outbox write."""
    monkeypatch.setattr(pa, "OUTBOX_DIR", tmp_path)

    # Mock POST to fail
    def failing_post(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(pa, "DEFAULT_POST", failing_post)

    # This should not raise
    pa.publish("ticket_stage", {"ticket": 1}, outbox_dir=tmp_path)

    # But the outbox file should still have the event
    outbox_file = tmp_path / "activity.jsonl"
    assert outbox_file.exists()
    event = json.loads(outbox_file.read_text().strip())
    assert event["payload"]["ticket"] == 1


def test_publish_caps_the_outbox_at_2000_events(tmp_path, monkeypatch):
    """Case 13: bounded at 2000 entries per outbox."""
    monkeypatch.setattr(pa, "OUTBOX_DIR", tmp_path)
    monkeypatch.setattr(pa, "DEFAULT_POST", lambda *a, **k: None)
    monkeypatch.setattr(pa, "MAX_OUTBOX_SIZE", 100)  # use small size for test

    for i in range(150):
        pa.publish("test_event", {"seq": i}, outbox_dir=tmp_path)

    outbox_file = tmp_path / "activity.jsonl"
    lines = outbox_file.read_text().strip().split("\n")
    # Should keep only the most recent 100
    assert len(lines) == 100
    # Verify they are the latest ones
    events = [json.loads(line) for line in lines]
    assert events[0]["payload"]["seq"] == 50  # first 50 were dropped
    assert events[-1]["payload"]["seq"] == 149


def test_publish_uses_best_effort_post_idiom(tmp_path, monkeypatch):
    """Case 14: best-effort POST never raises, using mr_notification.py's pattern."""
    monkeypatch.setattr(pa, "OUTBOX_DIR", tmp_path)

    call_log = []

    def logging_post(url, body, timeout_s=None):
        call_log.append({"url": url, "timeout": timeout_s})
        raise ConnectionError("peer offline")

    monkeypatch.setattr(pa, "DEFAULT_POST", logging_post)

    # This should not raise even though POST fails
    result = pa.publish("test", {"data": 1}, outbox_dir=tmp_path)

    # POST was attempted but failure was silently caught
    assert len(call_log) == 1
    assert call_log[0]["url"] == "http://localhost:7878/peer-activity"
    # Outbox still got the event
    outbox_file = tmp_path / "activity.jsonl"
    assert outbox_file.exists()
