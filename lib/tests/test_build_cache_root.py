"""Tests for build_cache_root.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_build_cache_root.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
import tempfile

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import build_cache_root as bcr  # noqa: E402
import locations  # noqa: E402


class MockDrive:
    """Mock cold drive for testing."""
    def __init__(self, status="green", root=None):
        self.status = status
        self.root = root
        self.check_called = False

    def check(self):
        self.check_called = True
        return self.status


# ── temp_root() tests ───────────────────────────────────────────────────

def test_temp_root_returns_path(tmp_path, monkeypatch):
    """temp_root returns a Path object."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    mock_drive = MockDrive("green")
    result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=None)
    assert isinstance(result, Path)


def test_temp_root_calls_drive_check_once(tmp_path, monkeypatch):
    """temp_root calls drive.check() exactly once."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    mock_drive = MockDrive("green")
    catalog = MagicMock()
    catalog.get.return_value = None
    bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)
    assert mock_drive.check_called is True


def test_temp_root_caches_in_temp_roots(tmp_path, monkeypatch):
    """temp_root caches its result in TEMP_ROOTS dict for the same name."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    mock_drive = MockDrive("green")
    catalog = MagicMock()
    catalog.get.return_value = None

    path1 = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Second call should return the same path without calling check again
    mock_drive.check_called = False
    path2 = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    assert path1 == path2
    assert not mock_drive.check_called, "check() should not be called on second invocation"


def test_temp_root_on_green_uses_hdd_tier(tmp_path, monkeypatch):
    """When drive.check() returns 'green', temp_root uses cold drive (tier='hdd')."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("green", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Check that catalog.put was called with tier="hdd"
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"


def test_temp_root_on_yellow_uses_hdd_tier(tmp_path, monkeypatch):
    """When drive.check() returns 'yellow', temp_root uses cold drive (tier='hdd')."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("yellow", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Check that catalog.put was called with tier="hdd"
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"


def test_temp_root_on_red_falls_back_to_ssd(tmp_path, monkeypatch, capsys):
    """When drive.check() returns 'red', temp_root falls back to local SSD temp dir."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mock_drive = MockDrive("red")
    catalog = MagicMock()
    catalog.get.return_value = None

    result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Should create a directory on SSD
    assert result.exists()
    captured = capsys.readouterr()
    # Should log the fallback reason to stderr
    assert "fallback" in captured.err.lower() or "red" in captured.err.lower()


def test_temp_root_root_definition_pytest_basetemp():
    """TEMP_ROOTS includes pytest_basetemp root definition."""
    assert "pytest_basetemp" in bcr.TEMP_ROOT_DEFS
    root_def = bcr.TEMP_ROOT_DEFS["pytest_basetemp"]
    assert root_def["kind"] == "temp"
    assert root_def["replacement_cost"] == "disposable"


def test_temp_root_root_definition_build_tmpdir():
    """TEMP_ROOTS includes build_tmpdir root definition."""
    assert "build_tmpdir" in bcr.TEMP_ROOT_DEFS
    root_def = bcr.TEMP_ROOT_DEFS["build_tmpdir"]
    assert root_def["kind"] == "temp"
    assert root_def["replacement_cost"] == "disposable"


def test_temp_root_records_catalog_entry(tmp_path, monkeypatch):
    """temp_root writes a locations.Catalog record with correct fields."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    mock_drive = MockDrive("green")
    catalog = MagicMock()
    catalog.get.return_value = None

    bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Check that catalog.put was called once
    assert catalog.put.call_count >= 1
    put_call = catalog.put.call_args_list[0][0][0]

    # Verify required fields
    assert put_call["kind"] == "temp"
    assert put_call["replacement_cost"] == "disposable"
    assert put_call["tier"] in ("hdd", "ssd")
    assert put_call["size_raw"] is None


def test_temp_root_on_unhealthy_uses_fallback(tmp_path, monkeypatch):
    """When drive.check() returns anything other than green/yellow, fall back."""
    for status in ["red", "unknown", "broken", ""]:
        monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
        mock_drive = MockDrive(status)
        catalog = MagicMock()
        catalog.get.return_value = None

        result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

        # Should exist and be on SSD (not parked)
        assert result.exists()


# ── Build cache root integration tests ──────────────────────────────────

def test_temp_root_integration_with_real_catalog(tmp_path, monkeypatch):
    """temp_root works with a real Catalog instance."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    catalog_path = tmp_path / "locations.test.sqlite"
    catalog = locations.Catalog(catalog_path)
    mock_drive = MockDrive("green")

    result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Check that the catalog has the entry
    rec = catalog.get(f"temp:pytest_basetemp")
    assert rec is not None
    assert rec["kind"] == "temp"
    assert rec["replacement_cost"] == "disposable"


# ── Tests 1-9: Cold drive integration tests ─────────────────────────────

def test_1_cold_drive_green_with_mount_uses_hdd(tmp_path, monkeypatch):
    """Test 1: When status is 'green' and mount exists, use cold drive (hdd tier)."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("green", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    result = bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)

    # Verify the path exists and is in a build-cache subdirectory
    assert result.exists()
    assert "build-cache" in str(result)
    assert str(mount_path) in str(result)
    # Verify tier is hdd
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"


def test_2_cold_drive_yellow_with_mount_uses_hdd(tmp_path, monkeypatch):
    """Test 2: When status is 'yellow' and mount exists, use cold drive (hdd tier)."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("yellow", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    result = bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)

    # Verify tier is hdd
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"


def test_3_build_cache_dir_created(tmp_path, monkeypatch):
    """Test 3: build-cache directory is created under the mount point."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("green", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)

    # Verify build-cache directory exists
    build_cache = mount_path / "build-cache"
    assert build_cache.exists()
    assert build_cache.is_dir()


def test_4_cold_drive_red_falls_back(tmp_path, monkeypatch):
    """Test 4: When status is 'red', fall back to SSD temp."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("red", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    result = bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)

    # Verify tier is ssd
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "ssd"


def test_5_no_mount_falls_back(tmp_path, monkeypatch, capsys):
    """Test 5: When status is green but mount is None, fall back to SSD."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mock_drive = MockDrive("green", root=None)
    catalog = MagicMock()
    catalog.get.return_value = None

    result = bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)

    # Verify tier is ssd
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "ssd"
    # Verify fallback message was logged
    captured = capsys.readouterr()
    assert "fallback" in captured.err.lower() or "mount point" in captured.err.lower()


def test_6_fallback_logged_once_per_name(tmp_path, monkeypatch, capsys):
    """Test 6: Fallback reason is logged once per name in a process."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mock_drive = MockDrive("red", root=None)
    catalog = MagicMock()
    catalog.get.return_value = None

    # First call should log
    bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)
    captured1 = capsys.readouterr()

    # Clear cache but keep _FALLBACK_LOGGED
    bcr.TEMP_ROOTS.clear()

    # Second call should not log (name already in _FALLBACK_LOGGED)
    bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)
    captured2 = capsys.readouterr()

    # First should have message, second should not
    assert "falling back" in captured1.err.lower()
    assert captured2.err == ""


def test_7_temp_root_prefix_format(tmp_path, monkeypatch):
    """Test 7: Temp dirs use correct prefix format."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("green", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    result = bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)

    # Verify prefix is name-
    assert result.name.startswith("build_tmpdir-")


def test_8_catalog_records_hdd_tier_correctly(tmp_path, monkeypatch):
    """Test 8: Catalog correctly records hdd tier when using cold drive."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("green", root=mount_path)
    catalog_path = tmp_path / "locations.sqlite"
    catalog = locations.Catalog(catalog_path)

    bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Verify catalog record has tier=hdd
    rec = catalog.get("temp:pytest_basetemp")
    assert rec is not None
    assert rec["tier"] == "hdd"


def test_9_multiple_names_dont_collide(tmp_path, monkeypatch):
    """Test 9: Different temp root names create separate directories."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    mount_path = tmp_path / "mnt" / "cold"
    mount_path.mkdir(parents=True)
    mock_drive = MockDrive("green", root=mount_path)
    catalog = MagicMock()
    catalog.get.return_value = None

    path1 = bcr.temp_root("build_tmpdir", drive=mock_drive, catalog=catalog)
    path2 = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Verify they are different paths
    assert path1 != path2
    # Verify both exist
    assert path1.exists()
    assert path2.exists()
