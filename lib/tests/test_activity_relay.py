#!/usr/bin/env python3
"""Tests for activity_relay.py, focusing on defect fixes for JSON serialization and field passing."""
import json
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))
import activity_relay  # noqa: E402


class TestActivityRelayPush:
    """Test the push() function's JSON serialization and subprocess handling."""

    def test_push_with_null_values_serializes_correctly(self):
        """Test that null/None values in payload are properly JSON-encoded, not embedded as Python literals."""
        with patch('subprocess.Popen') as mock_popen:
            # Simulate a payload with None values (from ticket_stage cost_usd or finished_at)
            payload = {"cost_usd": None, "title": None, "ticket_number": 123}
            activity_relay.push("ticket_stage", payload)

            # Verify Popen was called (indicating push succeeded)
            assert mock_popen.called
            args, kwargs = mock_popen.call_args
            script = args[0][2]  # The -c argument is the script

            # The script should contain proper JSON representation, not Python literals
            assert "null" in script  # JSON null, not Python None
            assert "\"ticket_number\": 123" in script

    def test_push_with_boolean_values_serializes_correctly(self):
        """Test that boolean values are properly JSON-encoded."""
        with patch('subprocess.Popen') as mock_popen:
            payload = {"is_active": True, "is_finished": False}
            activity_relay.push("job_event", payload)

            assert mock_popen.called
            args = mock_popen.call_args[0]
            script = args[0][2]

            # JSON uses lowercase true/false, not Python True/False
            assert "true" in script
            assert "false" in script

    def test_push_with_non_dict_payload_returns_early(self):
        """Test that non-dict payloads are rejected."""
        with patch('subprocess.Popen') as mock_popen:
            activity_relay.push("test_kind", "not a dict")
            activity_relay.push("test_kind", None)
            activity_relay.push("test_kind", [1, 2, 3])

            # Should not call Popen for any of these
            assert not mock_popen.called

    def test_push_with_non_serializable_raises_no_error(self):
        """Test that payloads with non-JSON-serializable objects don't crash push()."""
        with patch('subprocess.Popen') as mock_popen:
            # A set is not JSON-serializable
            payload = {"data": {1, 2, 3}}
            # Should not raise, just silently fail to push
            try:
                activity_relay.push("test_kind", payload)
            except TypeError:
                # We expect this to silently return, not raise
                pytest.fail("push() should not raise on non-serializable payload")

            # Popen should not be called because json.dumps() fails
            assert not mock_popen.called

    def test_push_script_does_not_reference_post_detached_co_consts(self):
        """Test that the subprocess script doesn't contain fragile code object references."""
        with patch('subprocess.Popen') as mock_popen:
            payload = {"kind": "test", "value": 42}
            activity_relay.push("test_kind", payload)

            args = mock_popen.call_args[0]
            script = args[0][2]

            # The script should NOT contain __code__.co_consts or similar fragile references
            assert "__code__" not in script
            assert "co_consts" not in script


class TestActivityRelaySequence:
    """Test the next_seq() function."""

    def test_next_seq_increments(self, tmp_path, monkeypatch):
        """Test that next_seq() returns increasing sequence numbers."""
        state_file = tmp_path / "state.json"
        monkeypatch.setattr(activity_relay, "RELAY_STATE_FILE", state_file)

        seq1 = activity_relay.next_seq()
        seq2 = activity_relay.next_seq()
        seq3 = activity_relay.next_seq()

        assert seq1 > 0
        assert seq2 == seq1 + 1
        assert seq3 == seq2 + 1

    def test_next_seq_persists_across_calls(self, tmp_path, monkeypatch):
        """Test that sequence numbers persist to disk."""
        state_file = tmp_path / "state.json"
        monkeypatch.setattr(activity_relay, "RELAY_STATE_FILE", state_file)

        seq1 = activity_relay.next_seq()
        # Read the state file
        state = json.loads(state_file.read_text())
        assert state["seq"] == seq1

    def test_next_seq_on_missing_or_corrupt_file_starts_at_1(self, tmp_path, monkeypatch):
        """Test that next_seq() handles missing or corrupt state files gracefully."""
        state_file = tmp_path / "state.json"
        monkeypatch.setattr(activity_relay, "RELAY_STATE_FILE", state_file)

        # First call should work and return 1
        seq = activity_relay.next_seq()
        assert seq == 1

    def test_next_seq_on_bad_json_starts_fresh(self, tmp_path, monkeypatch):
        """Test that next_seq() recovers from corrupted JSON in state file."""
        state_file = tmp_path / "state.json"
        state_file.write_text("not valid json {]")
        monkeypatch.setattr(activity_relay, "RELAY_STATE_FILE", state_file)

        # Should start fresh
        seq = activity_relay.next_seq()
        assert seq == 1

    def test_next_seq_on_exception_returns_zero(self, tmp_path, monkeypatch):
        """Test that next_seq() returns 0 on unexpected errors."""
        state_file = tmp_path / "state.json"
        monkeypatch.setattr(activity_relay, "RELAY_STATE_FILE", state_file)

        # Create a read-only parent directory to trigger permission error
        read_only = tmp_path / "readonly"
        read_only.mkdir()
        read_only.chmod(0o444)
        bad_state_file = read_only / "state.json"
        monkeypatch.setattr(activity_relay, "RELAY_STATE_FILE", bad_state_file)

        seq = activity_relay.next_seq()
        # Should return 0 on error
        assert seq == 0

        # Clean up
        read_only.chmod(0o755)
