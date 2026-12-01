#!/usr/bin/env python3
"""Tests for ticket_stages locking (ADR 0083): concurrent write safety."""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def test_concurrent_writes_no_loss():
    """Two concurrent writers to the same ticket file both succeed."""
    import ticket_stages
    import machine_profile

    with tempfile.TemporaryDirectory() as tmpdir:
        # Monkey-patch STAGES_DIR
        orig_dir = ticket_stages.STAGES_DIR
        ticket_stages.STAGES_DIR = Path(tmpdir)

        results = []

        def writer(ticket_id, stage_name):
            try:
                ticket_stages.record_stage(
                    ticket_id, stage_name, "passed",
                    detail=f"written by {stage_name}",
                    machine="test-machine"
                )
                results.append((ticket_id, stage_name, True))
            except Exception as e:
                results.append((ticket_id, stage_name, False, str(e)))

        # Spin up two writers to the same ticket
        t1 = threading.Thread(target=writer, args=(1, "planning"))
        t2 = threading.Thread(target=writer, args=(1, "executing"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()

        # Both should have succeeded
        assert len(results) == 2, f"Expected 2 results, got {len(results)}"
        assert all(r[2] for r in results), f"Some writes failed: {results}"

        # File should have both events
        stages = ticket_stages.read_stages(1)
        assert len(stages) == 2, f"Expected 2 events, got {len(stages)}"
        stage_names = {s.get("stage") for s in stages}
        assert stage_names == {"planning", "executing"}, f"Wrong stages: {stage_names}"

        # Both should have seq numbers
        for s in stages:
            assert "seq" in s and s["seq"] > 0, f"Event missing seq: {s}"

        ticket_stages.STAGES_DIR = orig_dir
        print("✓ test_concurrent_writes_no_loss")


def test_seq_in_events():
    """Events include machine and seq."""
    import ticket_stages

    with tempfile.TemporaryDirectory() as tmpdir:
        orig_dir = ticket_stages.STAGES_DIR
        ticket_stages.STAGES_DIR = Path(tmpdir)

        event = ticket_stages.record_stage(2, "claimed", "passed", machine="test-mach")
        assert "seq" in event and event["seq"] > 0, f"Event missing seq: {event}"
        assert event["machine"] == "test-mach", f"Event has wrong machine: {event}"

        ticket_stages.STAGES_DIR = orig_dir
        print("✓ test_seq_in_events")


if __name__ == "__main__":
    test_concurrent_writes_no_loss()
    test_seq_in_events()
    print("\nAll ticket_stages locking tests passed!")
