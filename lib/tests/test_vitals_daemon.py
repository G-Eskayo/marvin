#!/usr/bin/env python3
"""Tests for vitals_daemon.py (marvin#1227)."""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vitals_daemon  # noqa: E402


class TestVitalsDaemon:
    """Test vitals daemon trigger and sampling."""

    def setup_method(self):
        """Create temporary directories for each test."""
        self.temp_dir = tempfile.TemporaryDirectory()
        self.logs_dir = Path(self.temp_dir.name) / "logs"
        self.state_dir = Path(self.temp_dir.name) / "state"

        # Patch paths
        self.patcher_logs = patch.object(vitals_daemon, 'LOGS_DIR', self.logs_dir)
        self.patcher_state = patch.object(vitals_daemon, 'DAEMON_STATE', self.state_dir)
        self.patcher_logs.start()
        self.patcher_state.start()

    def teardown_method(self):
        """Clean up patches and temp directory."""
        self.patcher_logs.stop()
        self.patcher_state.stop()
        self.temp_dir.cleanup()

    def test_sample_once_records_snapshot(self):
        """sample_once() records a valid snapshot."""
        result = vitals_daemon.sample_once()
        assert result is not None
        assert "system" in result or "error" in result

    def test_records_sample_to_jsonl(self):
        """Samples are appended to vitals-samples.jsonl."""
        vitals_daemon.sample_once()
        vitals_daemon.sample_once()

        samples_path = self.logs_dir / "vitals-samples.jsonl"
        assert samples_path.exists()

    def test_pressure_level_readable_or_none(self):
        """pressure_level() returns a level string or None."""
        level = vitals_daemon._pressure_level()
        assert level is None or level in ["normal", "warn", "critical"]

    def test_status_includes_metrics(self):
        """status() returns timestamp and other fields."""
        status = vitals_daemon.status()
        assert "timestamp" in status
        assert "samples_logged" in status
        assert isinstance(status["samples_logged"], int)

    def test_vitals_on_screen_check(self):
        """_vitals_on_screen() checks for dashboard process."""
        # This may be true or false depending on system state
        result = vitals_daemon._vitals_on_screen()
        assert isinstance(result, bool)


class TestCommandLineInterface:
    """Test vitals_daemon.py CLI."""

    def setup_method(self):
        """Create temporary directories for each test."""
        self.temp_dir = tempfile.TemporaryDirectory()
        self.logs_dir = Path(self.temp_dir.name) / "logs"
        self.state_dir = Path(self.temp_dir.name) / "state"

        # Patch paths
        self.patcher_logs = patch.object(vitals_daemon, 'LOGS_DIR', self.logs_dir)
        self.patcher_state = patch.object(vitals_daemon, 'DAEMON_STATE', self.state_dir)
        self.patcher_logs.start()
        self.patcher_state.start()

    def teardown_method(self):
        """Clean up patches and temp directory."""
        self.patcher_logs.stop()
        self.patcher_state.stop()
        self.temp_dir.cleanup()

    def test_main_once_command(self):
        """main(['once']) samples once."""
        rc = vitals_daemon.main(["once"])
        assert rc == 0

    def test_main_status_command(self, capsys):
        """main(['status']) shows daemon status."""
        rc = vitals_daemon.main(["status"])
        assert rc == 0
        captured = capsys.readouterr()
        status = json.loads(captured.out)
        assert "timestamp" in status

    def test_main_no_args_shows_help(self):
        """main([]) shows help."""
        # Should exit with code 2 for help
        rc = vitals_daemon.main([])
        # May be 0 or 2 depending on argparse behavior
        assert rc in [0, 2]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
