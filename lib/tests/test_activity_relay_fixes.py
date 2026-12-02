"""Tests for activity relay fixes (ADR 0074 must-fix defects).

Verifies that:
1. Relay push is async and doesn't block the job/pipeline
2. apply_remote_run does proper upserts (not early returns on duplicates)
3. Cursor advancement only happens on successful apply
4. activity_outbox respects pagination limits
5. Test directories don't relay to real peers

Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_activity_relay_fixes.py -v
"""
from __future__ import annotations
import json
import sys
import threading
import time
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import job_events  # noqa: E402
import ticket_stages  # noqa: E402
import activity_relay  # noqa: E402
import activity_outbox  # noqa: E402


def test_job_events_relay_is_async_in_background_thread(tmp_path, monkeypatch):
    """Verify that job_events._mutate() queues relay in a background thread (doesn't block)."""
    monkeypatch.setattr(job_events, "JOBS_DIR", tmp_path)
    # Prevent real writes to activity-outbox.jsonl
    monkeypatch.setattr(activity_outbox, "PATH", tmp_path / "outbox.jsonl")

    # Track if push was called and from which thread
    push_calls = []
    main_thread_id = threading.current_thread().ident

    def track_push(envelope):
        # Record which thread called us
        push_calls.append({
            "thread_id": threading.current_thread().ident
        })

    with patch("activity_relay.push", side_effect=track_push):
        with job_events.job_run("test-job", directory=tmp_path) as run:
            run.step("Test step")
        # Give background thread time to complete the push
        # Keep this inside the patch context so the mock is active
        time.sleep(0.2)

    assert len(push_calls) > 0, "Relay should have been called"
    # Verify push happened in a different thread (background, not main)
    assert push_calls[0]["thread_id"] != main_thread_id, "Push should run in background thread, not main thread"


def test_job_events_relay_only_for_real_jobs_dir(tmp_path, monkeypatch):
    """Verify that relay is gated on directory == JOBS_DIR (test dirs don't relay)."""
    test_dir = tmp_path / "test-jobs"
    monkeypatch.setattr(job_events, "JOBS_DIR", tmp_path / "real-jobs")
    # Prevent real writes to activity-outbox.jsonl
    monkeypatch.setattr(activity_outbox, "PATH", tmp_path / "outbox.jsonl")

    relay_called = False

    def mock_push(envelope):
        nonlocal relay_called
        relay_called = True

    with patch("activity_relay.push", side_effect=mock_push):
        with job_events.job_run("test-job", directory=test_dir) as run:
            run.step("Test step")

    # Give background thread time to run if it was going to
    time.sleep(0.1)
    assert not relay_called, "Relay should NOT be called for test directories"


def test_apply_remote_run_upserts_not_early_return(tmp_path):
    """Verify that apply_remote_run does upsert, not early return on duplicate (machine, id).

    This tests the defect: "apply_remote_run returns early when (machine, id) already exists,
    so it never upserts. The first snapshot pushed at run start with status 'running' is the
    only one a peer ever keeps."
    """
    job_file = tmp_path / "test-job.json"

    # Create initial run record
    run1 = {
        "id": "run123",
        "machine": "mac-mini-1",
        "status": "running",
        "started_at": "2026-12-01T00:00:00+00:00",
        "finished_at": None,
        "steps": [{"step": "init", "detail": "", "at": "2026-12-01T00:00:00+00:00"}],
        "summary": "",
        "error": "",
    }

    # Apply the initial run
    result1 = job_events.apply_remote_run("test-job", run1, directory=tmp_path)
    assert result1 is True, "First apply should succeed"

    # Now apply a second record with same (machine, id) but different status (should replace)
    run2 = run1.copy()
    run2["status"] = "passed"
    run2["finished_at"] = "2026-12-01T00:01:00+00:00"
    run2["steps"] = run1["steps"] + [{"step": "done", "detail": "", "at": "2026-12-01T00:01:00+00:00"}]
    run2["summary"] = "Done"

    result2 = job_events.apply_remote_run("test-job", run2, directory=tmp_path)
    assert result2 is True, "Second apply with same (machine, id) should also succeed (upsert)"

    # Verify we have exactly one run, not two, and it's the updated one
    doc = json.loads(job_file.read_text())
    runs = doc.get("runs", [])
    assert len(runs) == 1, f"Should have 1 run after upsert, got {len(runs)}"
    assert runs[0]["status"] == "passed", "Run should have been updated to passed status"
    assert runs[0]["summary"] == "Done", "Run should have been updated with new summary"
    assert len(runs[0]["steps"]) == 2, "Run should have all steps from updated record"


def test_activity_relay_cursor_only_advances_on_success(tmp_path, monkeypatch):
    """Verify that catch_up advances cursor to highest seq in page (even on duplicates).

    This tests the defect: "Catch-up cursor gets stuck when all envelopes in a page
    are duplicates (normal after live push), because apply_remote returns False for
    duplicates and cursor is only advanced on success."
    """
    # Set up backoff dir
    backoff_dir = tmp_path / "backoff"
    monkeypatch.setattr(activity_relay, "BACKOFF_DIR", backoff_dir)

    # Mock machine_profile and remote_macs
    with patch("machine_profile.remote_macs", return_value={"peer1": {"tailscale_name": "peer1.local"}}):
        # Create mock response with two envelopes
        envelopes_data = [
            {"kind": "stage", "machine": "peer1", "seq": 1, "payload": {"ticket_number": 1}},
            {"kind": "stage", "machine": "peer1", "seq": 2, "payload": {"ticket_number": 2}},
        ]

        # Track which envelopes were applied and their results
        apply_results = {1: False, 2: False}  # Both duplicates (already applied by live push)
        apply_calls = []

        def mock_apply(envelope):
            apply_calls.append(envelope)
            return apply_results.get(envelope.get("seq"), False)

        with patch("activity_relay.apply_remote", side_effect=mock_apply):
            # Patch activity_relay.urlopen directly (not urllib.request.urlopen)
            with patch("activity_relay.urlopen") as mock_urlopen:
                # Mock the response
                mock_resp = MagicMock()
                mock_resp.status = 200
                mock_resp.read.return_value = json.dumps({"envelopes": envelopes_data}).encode()
                mock_resp.__enter__ = Mock(return_value=mock_resp)
                mock_resp.__exit__ = Mock(return_value=False)
                mock_urlopen.return_value = mock_resp

                activity_relay._catch_up_from_peer("peer1", {"tailscale_name": "peer1.local"})

        # Check cursor was persisted
        received_file = backoff_dir / "received-peer1"
        assert received_file.exists(), "Cursor file should have been created"
        cursor = int(received_file.read_text().strip())
        # Cursor should advance to highest seq in page (2) even if all were duplicates
        # This prevents stuck loops on pages with all duplicates
        assert cursor == 2, f"Cursor should advance to seq 2 (highest in page), got {cursor}"


def test_activity_outbox_respects_limit(tmp_path, monkeypatch):
    """Verify that activity_outbox.since() respects the limit parameter.

    This tests the defect: "GET /activity-events has no bound on response size.
    A fresh peer asks for up to ~6250 envelopes, exceeding the 1MB maxBuffer."
    """
    outbox_path = tmp_path / "outbox.jsonl"
    monkeypatch.setattr(activity_outbox, "PATH", outbox_path)

    # Create many envelopes
    machine = "test-machine"
    outbox_path.parent.mkdir(parents=True, exist_ok=True)
    outbox_path.touch()  # Create empty file first

    with open(outbox_path, "w") as f:
        for i in range(1, 101):  # Create 100 envelopes
            envelope = {
                "kind": "stage",
                "machine": machine,
                "seq": i,
                "timestamp": f"2026-12-01T00:{i%60:02d}:00+00:00",
                "payload": {"ticket": i}
            }
            f.write(json.dumps(envelope) + "\n")

    # Test without limit - should get all
    all_envelopes = activity_outbox.since(0, machine)
    assert len(all_envelopes) == 100, f"Should have 100 envelopes, got {len(all_envelopes)}"

    # Test with limit
    limited = activity_outbox.since(0, machine, limit=10)
    assert len(limited) == 10, f"Should have 10 envelopes with limit=10, got {len(limited)}"

    # Verify we get the first 10 (not random)
    assert [e["seq"] for e in limited] == list(range(1, 11)), "Should get first N in order"


def test_activity_outbox_since_with_offset_respects_limit(tmp_path, monkeypatch):
    """Verify that activity_outbox.since() respects limit even with an offset."""
    outbox_path = tmp_path / "outbox.jsonl"
    monkeypatch.setattr(activity_outbox, "PATH", outbox_path)

    machine = "test-machine"
    outbox_path.parent.mkdir(parents=True, exist_ok=True)
    outbox_path.touch()  # Create empty file first

    with open(outbox_path, "w") as f:
        for i in range(1, 101):  # Create 100 envelopes
            envelope = {
                "kind": "stage",
                "machine": machine,
                "seq": i,
                "timestamp": f"2026-12-01T00:{i%60:02d}:00+00:00",
                "payload": {"ticket": i}
            }
            f.write(json.dumps(envelope) + "\n")

    # Get envelopes since seq 50 with limit 10
    limited = activity_outbox.since(50, machine, limit=10)
    assert len(limited) == 10, f"Should have 10 envelopes, got {len(limited)}"
    # Should start from seq 51 (since is exclusive)
    assert [e["seq"] for e in limited] == list(range(51, 61)), "Should get envelopes 51-60"


def test_ticket_stages_relay_is_async_in_background_thread(tmp_path, monkeypatch):
    """Verify that ticket_stages.record_stage() queues relay in a background thread."""
    monkeypatch.setattr(ticket_stages, "STAGES_DIR", tmp_path)
    monkeypatch.setattr(ticket_stages, "DEFAULT_STAGES_DIR", tmp_path)
    # Prevent real writes to activity-outbox.jsonl
    monkeypatch.setattr(activity_outbox, "PATH", tmp_path / "outbox.jsonl")

    # Track if push was called and from which thread
    push_calls = []
    main_thread_id = threading.current_thread().ident

    def track_push(envelope):
        # Record which thread called us
        push_calls.append({
            "thread_id": threading.current_thread().ident
        })

    with patch("activity_relay.push", side_effect=track_push):
        # Monkey-patch to also disable work nudge
        with patch.object(ticket_stages, "_nudge_work"):
            ticket_stages.record_stage(42, "planning", "started")
        # Give the background thread time to complete (append + network might take a bit)
        # Keep this inside the patch context so the mock is active
        time.sleep(1.0)

    assert len(push_calls) > 0, f"Relay should have been called; got {len(push_calls)} calls"
    # Verify push happened in a different thread (background, not main)
    assert push_calls[0]["thread_id"] != main_thread_id, "Push should run in background thread, not main thread"


def test_ticket_stages_relay_only_for_real_stages_dir(tmp_path, monkeypatch):
    """Verify that relay is gated on directory == DEFAULT_STAGES_DIR (test dirs don't relay)."""
    test_dir = tmp_path / "test-stages"
    real_dir = tmp_path / "real-stages"
    monkeypatch.setattr(ticket_stages, "STAGES_DIR", test_dir)
    monkeypatch.setattr(ticket_stages, "DEFAULT_STAGES_DIR", real_dir)
    # Prevent real writes to activity-outbox.jsonl
    monkeypatch.setattr(activity_outbox, "PATH", tmp_path / "outbox.jsonl")

    relay_called = False

    def mock_push(envelope):
        nonlocal relay_called
        relay_called = True

    with patch("activity_relay.push", side_effect=mock_push):
        # Monkey-patch to also disable work nudge
        with patch.object(ticket_stages, "_nudge_work"):
            ticket_stages.record_stage(42, "planning", "started")

    # Give background thread time to run if it was going to
    time.sleep(0.1)
    assert not relay_called, "Relay should NOT be called when STAGES_DIR != DEFAULT_STAGES_DIR"


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
