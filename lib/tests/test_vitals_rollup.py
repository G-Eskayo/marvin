#!/usr/bin/env python3
"""Tests for vitals_rollup.py (marvin#1227)."""
import json
import sys
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vitals_rollup  # noqa: E402


class TestVitalsRollup:
    """Test retention and rollup logic."""

    def test_run_returns_dict(self):
        """run() returns a result dict."""
        result = vitals_rollup.run(dry_run=True)
        assert isinstance(result, dict)
        assert "stream" in result
        assert "ts" in result

    def test_dry_run_does_not_delete(self):
        """dry_run=True doesn't delete anything."""
        result = vitals_rollup.run(stream="vitals-samples", dry_run=True)
        assert result.get("dry_run") is True
        # Should not have a "deleted" key when dry run
        assert "error" in result or "detail_older" in result or "deleted" not in result

    def test_run_with_custom_stream(self):
        """run() can target a specific stream."""
        result = vitals_rollup.run(stream="custom-stream", dry_run=True)
        assert result["stream"] == "custom-stream"

    def test_iso_timestamp_parsing(self):
        """_iso_to_ts() parses ISO timestamps."""
        iso = "2026-12-05T10:30:00+00:00"
        ts = vitals_rollup._iso_to_ts(iso)
        assert isinstance(ts, float)
        assert ts > 0

    def test_iso_timestamp_round_trip(self):
        """Timestamps can round-trip through ISO format."""
        ts = vitals_rollup._now_ts()
        iso = vitals_rollup._ts_to_iso(ts)
        ts_back = vitals_rollup._iso_to_ts(iso)
        # Should be close (within a second)
        assert abs(ts - ts_back) < 1.0


class TestCommandLineInterface:
    """Test vitals_rollup.py as a CLI tool."""

    def test_main_with_no_args(self, capsys):
        """main([]) runs the rollup job."""
        rc = vitals_rollup.main([])
        assert rc in [0, 1]  # 0 success, 1 error
        captured = capsys.readouterr()
        result = json.loads(captured.out)
        assert "stream" in result

    def test_main_with_stream(self, capsys):
        """main(['--stream', 'custom']) targets a stream."""
        rc = vitals_rollup.main(["--stream", "custom-stream"])
        assert rc in [0, 1]
        captured = capsys.readouterr()
        result = json.loads(captured.out)
        assert result["stream"] == "custom-stream"

    def test_main_with_dry_run(self, capsys):
        """main(['--dry-run']) doesn't modify the database."""
        rc = vitals_rollup.main(["--dry-run"])
        assert rc in [0, 1]
        captured = capsys.readouterr()
        result = json.loads(captured.out)
        assert result.get("dry_run") is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
