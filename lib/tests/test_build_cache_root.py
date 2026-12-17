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


# ── temp_root() tests ───────────────────────────────────────────────────

def test_temp_root_returns_path(tmp_path, monkeypatch):
    """temp_root returns a Path object."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())
    result = bcr.temp_root("pytest_basetemp", drive=None, catalog=None)
    assert isinstance(result, Path)


def test_temp_root_caches_in_temp_roots(tmp_path, monkeypatch):
    """temp_root caches its result in TEMP_ROOTS dict for the same name."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())

    path1 = bcr.temp_root("pytest_basetemp", drive=None, catalog=None)

    # Second call should return the same path
    path2 = bcr.temp_root("pytest_basetemp", drive=None, catalog=None)

    assert path1 == path2


def test_temp_root_on_green_uses_hdd_tier(tmp_path, monkeypatch):
    """When cold drive is healthy (green), temp_root uses cold drive (tier='hdd')."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())

    # Mock drive mount and health check
    drive_mount = tmp_path / "cold-drive"
    build_cache = drive_mount / "build-cache"
    build_cache.mkdir(parents=True)

    monkeypatch.setattr("cold_store.drive_root", lambda: drive_mount)
    monkeypatch.setattr("cold_drive.check", lambda: {"severity": "green"})

    catalog = MagicMock()
    result = bcr.temp_root("pytest_basetemp", drive=None, catalog=catalog)

    # Check that catalog.put was called with tier="hdd"
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"
    assert result.exists()


def test_temp_root_on_yellow_uses_hdd_tier(tmp_path, monkeypatch):
    """When cold drive is marginally healthy (yellow), temp_root uses cold drive (tier='hdd')."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())

    # Mock drive mount and health check
    drive_mount = tmp_path / "cold-drive"
    build_cache = drive_mount / "build-cache"
    build_cache.mkdir(parents=True)

    monkeypatch.setattr("cold_store.drive_root", lambda: drive_mount)
    monkeypatch.setattr("cold_drive.check", lambda: {"severity": "yellow"})

    catalog = MagicMock()
    result = bcr.temp_root("pytest_basetemp", drive=None, catalog=catalog)

    # Check that catalog.put was called with tier="hdd"
    assert catalog.put.called
    put_call = catalog.put.call_args[0][0]
    assert put_call["tier"] == "hdd"
    assert result.exists()


def test_temp_root_on_red_falls_back_to_ssd(tmp_path, monkeypatch, capsys):
    """When cold drive is unhealthy (red), temp_root falls back to local SSD temp dir."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())

    # Mock a drive mount that exists but is not a directory (simulates build-cache missing)
    drive_mount = tmp_path / "cold-drive"
    drive_mount.mkdir()

    monkeypatch.setattr("cold_store.drive_root", lambda: drive_mount)
    monkeypatch.setattr("cold_drive.check", lambda: {"severity": "red"})

    catalog = MagicMock()
    result = bcr.temp_root("pytest_basetemp", drive=None, catalog=catalog)

    # Should create a directory on SSD
    assert result.exists()
    captured = capsys.readouterr()
    # Should log the fallback reason to stderr
    assert "unavailable" in captured.err.lower() or "red" in captured.err.lower()


def test_temp_root_on_unavailable_uses_ssd(tmp_path, monkeypatch, capsys):
    """When cold drive is unavailable, temp_root falls back to local SSD temp dir."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())

    monkeypatch.setattr("cold_store.drive_root", lambda: None)
    monkeypatch.setattr("cold_drive.check", lambda: None)

    catalog = MagicMock()
    result = bcr.temp_root("pytest_basetemp", drive=None, catalog=catalog)

    # Should create a directory on SSD
    assert result.exists()


def test_temp_root_root_definition_pytest_basetemp():
    """TEMP_ROOT_DEFS includes pytest_basetemp root definition."""
    assert "pytest_basetemp" in bcr.TEMP_ROOT_DEFS
    root_def = bcr.TEMP_ROOT_DEFS["pytest_basetemp"]
    assert root_def["kind"] == "temp"
    assert root_def["replacement_cost"] == "disposable"


def test_temp_root_root_definition_build_tmpdir():
    """TEMP_ROOT_DEFS includes build_tmpdir root definition."""
    assert "build_tmpdir" in bcr.TEMP_ROOT_DEFS
    root_def = bcr.TEMP_ROOT_DEFS["build_tmpdir"]
    assert root_def["kind"] == "temp"
    assert root_def["replacement_cost"] == "disposable"


def test_temp_root_records_catalog_entry(tmp_path, monkeypatch):
    """temp_root writes a locations.Catalog record with correct fields."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())

    catalog = MagicMock()
    bcr.temp_root("pytest_basetemp", drive=None, catalog=catalog)

    # Check that catalog.put was called once
    assert catalog.put.call_count >= 1
    put_call = catalog.put.call_args_list[0][0][0]

    # Verify required fields
    assert put_call["kind"] == "temp"
    assert put_call["replacement_cost"] == "disposable"
    assert put_call["tier"] in ("hdd", "ssd")
    assert put_call["size_raw"] is None


# ── Build cache root integration tests ──────────────────────────────────

def test_temp_root_integration_with_real_catalog(tmp_path, monkeypatch):
    """temp_root works with a real Catalog instance."""
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})
    monkeypatch.setattr(bcr, "_FALLBACK_LOGGED", set())

    catalog_path = tmp_path / "locations.test.sqlite"
    catalog = locations.Catalog(catalog_path)

    result = bcr.temp_root("pytest_basetemp", drive=None, catalog=catalog)

    # Check that the catalog has the entry
    rec = catalog.get(f"temp:pytest_basetemp")
    assert rec is not None
    assert rec["kind"] == "temp"
    assert rec["replacement_cost"] == "disposable"
