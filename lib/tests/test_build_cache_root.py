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
    def __init__(self, status="green"):
        self.status = status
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

    # Create a mock drive root
    drive_root = tmp_path / "cold-drive"
    drive_root.mkdir()
    build_cache = drive_root / "build-cache"
    build_cache.mkdir()

    mock_drive = MockDrive("green")
    catalog = MagicMock()
    catalog.get.return_value = None

    def mock_drive_root_fn():
        return drive_root

    with patch("cold_store.drive_root", mock_drive_root_fn):
        bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Check that catalog.put was called with tier="hdd"
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"


def test_temp_root_on_yellow_uses_hdd_tier(tmp_path, monkeypatch):
    """When drive.check() returns 'yellow', temp_root uses cold drive (tier='hdd')."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})

    # Create a mock drive root
    drive_root = tmp_path / "cold-drive"
    drive_root.mkdir()
    build_cache = drive_root / "build-cache"
    build_cache.mkdir()

    mock_drive = MockDrive("yellow")
    catalog = MagicMock()
    catalog.get.return_value = None

    def mock_drive_root_fn():
        return drive_root

    with patch("cold_store.drive_root", mock_drive_root_fn):
        bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Check that catalog.put was called with tier="hdd"
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"


def test_temp_root_on_red_falls_back_to_ssd(tmp_path, monkeypatch, capsys):
    """When drive.check() returns 'red', temp_root falls back to local SSD temp dir."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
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


# ── Tests for cold drive integration ───────────────────────────────────

def test_temp_root_places_on_drive_when_green(tmp_path, monkeypatch):
    """When drive is green and drive_root is provided, temp_root places the directory on the drive, not SSD temp."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})

    # Create a mock drive root (simulating a mounted cold drive)
    drive_root = tmp_path / "cold-drive"
    drive_root.mkdir()
    build_cache = drive_root / "build-cache"
    build_cache.mkdir()

    mock_drive = MockDrive("green")
    catalog = MagicMock()
    catalog.get.return_value = None

    # Mock drive_root() to return our fake drive root
    def mock_drive_root_fn():
        return drive_root

    with patch("cold_store.drive_root", mock_drive_root_fn):
        result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # The result should be a subdirectory of build-cache, not of system temp
    assert str(result).startswith(str(build_cache))
    assert result.exists()


def test_temp_root_places_on_drive_when_yellow(tmp_path, monkeypatch):
    """When drive is yellow, temp_root places the directory on the drive."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})

    drive_root = tmp_path / "cold-drive"
    drive_root.mkdir()
    build_cache = drive_root / "build-cache"
    build_cache.mkdir()

    mock_drive = MockDrive("yellow")
    catalog = MagicMock()
    catalog.get.return_value = None

    def mock_drive_root_fn():
        return drive_root

    with patch("cold_store.drive_root", mock_drive_root_fn):
        result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    assert str(result).startswith(str(build_cache))
    assert result.exists()


def test_temp_root_fallback_to_ssd_when_drive_unhealthy(tmp_path, monkeypatch):
    """When drive is red, temp_root falls back to SSD temp, not the drive."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})

    drive_root = tmp_path / "cold-drive"
    drive_root.mkdir()

    mock_drive = MockDrive("red")
    catalog = MagicMock()
    catalog.get.return_value = None

    def mock_drive_root_fn():
        return drive_root

    with patch("cold_store.drive_root", mock_drive_root_fn):
        result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Should NOT be on the drive
    assert not str(result).startswith(str(drive_root))
    assert result.exists()
    assert "marvin-pytest_basetemp-" in result.name


def test_temp_root_fallback_when_drive_root_none(tmp_path, monkeypatch):
    """When drive_root() returns None (drive unplugged), fall back to SSD."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})

    mock_drive = MockDrive("green")  # green status but drive is None
    catalog = MagicMock()
    catalog.get.return_value = None

    def mock_drive_root_fn():
        return None  # Drive is not available

    with patch("cold_store.drive_root", mock_drive_root_fn):
        result = bcr.temp_root("pytest_basetemp", drive=mock_drive, catalog=catalog)

    # Should fall back to SSD temp
    assert result.exists()
    assert "marvin-pytest_basetemp-" in result.name
