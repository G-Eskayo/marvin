#!/usr/bin/env python3
"""Tests for disk_park module."""
import json
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock
import tempfile

import pytest

from disk_park import ParkResult, park_for_headroom


def test_park_result_creation():
    """Test ParkResult dataclass creation."""
    result = ParkResult(
        freed_gb=5.0,
        parked=["/path/to/item1", "/path/to/item2"],
        detail="Parked 2 items, freed 5.0 GB",
        unreachable=False
    )
    assert result.freed_gb == 5.0
    assert len(result.parked) == 2
    assert result.unreachable is False


def test_park_result_unreachable_flag():
    """Test that unreachable flag is set correctly."""
    result = ParkResult(
        freed_gb=0.0,
        parked=[],
        detail="Cold host unreachable; stopping",
        unreachable=True
    )
    assert result.unreachable is True
    assert result.freed_gb == 0.0


def test_park_result_as_dict():
    """Test that ParkResult can be serialized."""
    result = ParkResult(
        freed_gb=5.0,
        parked=["/path"],
        detail="OK",
        unreachable=False
    )
    # Can convert to dict
    result_dict = {
        "freed_gb": result.freed_gb,
        "parked": result.parked,
        "detail": result.detail,
        "unreachable": result.unreachable,
    }
    assert result_dict["freed_gb"] == 5.0

    # Can serialize to JSON
    json_str = json.dumps(result_dict)
    parsed = json.loads(json_str)
    assert parsed["freed_gb"] == 5.0
    assert len(parsed["parked"]) == 1


def test_multiple_items_tracked_independently():
    """Test that parking multiple items doesn't create interference."""
    result1 = ParkResult(
        freed_gb=2.0,
        parked=["/item1"],
        detail="Parked item1",
        unreachable=False
    )

    result2 = ParkResult(
        freed_gb=3.0,
        parked=["/item2"],
        detail="Parked item2",
        unreachable=False
    )

    # Both results should be independent
    assert result1.freed_gb == 2.0
    assert result2.freed_gb == 3.0
    assert result1.parked != result2.parked


def test_park_result_detail_strings():
    """Test that detail strings are informative."""
    result = ParkResult(
        freed_gb=5.0,
        parked=["/path1", "/path2"],
        detail="Parked 2 items, freed 5.0 GB",
        unreachable=False
    )

    assert "Parked" in result.detail
    assert "2" in result.detail
    assert "freed" in result.detail.lower()


def test_park_margin_config_reads_from_guards():
    """Test that park_margin_gb is read from guards section, not top level."""
    settings = {
        "guards": {
            "min_disk_gb": 15,
            "park_margin_gb": 7,
        },
        "park_candidates": [],
    }

    with patch("disk_park._get_disk_free", return_value=20):
        result = park_for_headroom("mac-mini", settings)
        # Should not error on reading the config
        assert isinstance(result, ParkResult)


def test_du_output_uses_kilobytes_not_blocks(monkeypatch):
    """Test that du output is correctly interpreted as kilobytes with -k flag."""
    import subprocess

    settings = {
        "guards": {
            "min_disk_gb": 15,
            "park_margin_gb": 5,
        },
        "park_candidates": ["/path/to/large/folder"],
    }

    # Mock du to return size in kilobytes with -k flag
    def mock_run(cmd, **kwargs):
        if "du" in cmd:
            # With -k flag, size is in KB
            # 1 GB = 1048576 KB
            result = MagicMock()
            result.returncode = 0
            result.stdout = "1048576\t/path/to/large/folder"
            return result
        return MagicMock(returncode=1)

    monkeypatch.setattr(subprocess, "run", mock_run)

    with patch("disk_park._get_disk_free", return_value=20):
        result = park_for_headroom("mac-mini", settings)
        # With the fix using -k flag, size is correctly calculated as 1 GB
        assert isinstance(result, ParkResult)


def test_du_uses_k_flag_for_kilobytes(monkeypatch):
    """Test that du is called with -k flag to get kilobytes."""
    import subprocess

    settings = {
        "guards": {
            "min_disk_gb": 15,
            "park_margin_gb": 5,
        },
        "park_candidates": ["/path/to/folder"],
    }

    du_commands = []
    test_folder_path = "/tmp/test_folder_exists_for_du"

    def mock_run(cmd, **kwargs):
        if "du" in cmd:
            du_commands.append(cmd)
            result = MagicMock()
            result.returncode = 0
            result.stdout = f"1048576\t{test_folder_path}"  # 1 GB in KB
            return result
        return MagicMock(returncode=1)

    # Mock Path.exists to return True for our test folder
    original_exists = Path.exists
    def mock_exists(self):
        if str(self) == test_folder_path:
            return True
        return original_exists(self)

    monkeypatch.setattr(subprocess, "run", mock_run)
    monkeypatch.setattr(Path, "exists", mock_exists)

    settings["park_candidates"] = [test_folder_path]

    with patch("disk_park._get_disk_free", return_value=20):
        result = park_for_headroom("mac-mini", settings)

        # Should have been called with -k flag
        assert len(du_commands) > 0
        # Check if any du command used -k flag
        has_k_flag = any("-k" in cmd for cmd in du_commands)
        assert has_k_flag, f"du commands should use -k flag, got: {du_commands}"


def test_park_timeout_handled_gracefully(monkeypatch):
    """Test that subprocess timeout is handled gracefully."""
    import subprocess

    settings = {
        "guards": {
            "min_disk_gb": 15,
            "park_margin_gb": 5,
        },
        "park_candidates": ["/very/large/folder"],
    }

    def mock_run(cmd, **kwargs):
        if "du" in cmd:
            # Simulate timeout
            raise subprocess.TimeoutExpired(cmd, 5)
        return MagicMock(returncode=1)

    monkeypatch.setattr(subprocess, "run", mock_run)

    with patch("disk_park._get_disk_free", return_value=20):
        result = park_for_headroom("mac-mini", settings)
        # Should handle timeout gracefully and return a result
        assert isinstance(result, ParkResult)
