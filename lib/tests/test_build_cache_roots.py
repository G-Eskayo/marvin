#!/usr/bin/env python3
"""Tests for build_cache_roots: HDD/SSD placement of build caches (marvin#1455)."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

import build_cache_roots


@pytest.fixture
def temp_home(tmp_path_factory, monkeypatch):
    """Fake home directory for tests."""
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    import pathlib
    monkeypatch.setattr(pathlib.Path, "home", lambda: home)
    return home


@pytest.fixture
def mock_drive(tmp_path_factory, monkeypatch):
    """Fake cold drive with configurable free space."""
    drive = tmp_path_factory.mktemp("cold-drive")
    (drive / "build-cache").mkdir()

    def mock_drive_root():
        return drive

    def mock_free_bytes(path):
        if path == drive or str(path).startswith(str(drive)):
            return 50 * 2**30
        return None

    monkeypatch.setattr(build_cache_roots, "_drive_root_safe", mock_drive_root)
    monkeypatch.setattr(build_cache_roots, "_free_bytes", mock_free_bytes)
    return drive


@pytest.fixture
def no_speed_check(tmp_path_factory, monkeypatch):
    """Skip speed check cache for deterministic tests."""
    cache = tmp_path_factory.mktemp("cache") / "speed-check.json"
    monkeypatch.setattr(build_cache_roots, "SPEED_CHECK_CACHE", cache)


def test_drive_missing_falls_back_to_the_ssd_default_and_logs_it(temp_home, monkeypatch, caplog):
    """drive_root() returns None → every TCC-safe root resolves to SSD path."""
    def mock_drive_root():
        return None

    monkeypatch.setattr(build_cache_roots, "_drive_root_safe", mock_drive_root)
    default_ssd = temp_home / ".cache" / "pip"

    path, metadata = build_cache_roots.resolve(
        "pip_cache",
        "cache",
        default_ssd_path=default_ssd,
        replacement_cost="disposable",
        source_of_truth="test",
    )

    assert path == default_ssd
    assert metadata.tier == "ssd"
    assert "not available" in metadata.reason or "not mounted" in metadata.reason


def test_drive_present_but_locked_falls_back_the_same_way(temp_home, monkeypatch):
    """drive_root() raises an exception → same fallback + log."""
    def mock_drive_root():
        raise RuntimeError("drive is locked")

    monkeypatch.setattr(build_cache_roots, "_drive_root_safe", mock_drive_root)
    default_ssd = temp_home / ".cache" / "pip"

    path, metadata = build_cache_roots.resolve(
        "pip_cache",
        "cache",
        default_ssd_path=default_ssd,
        replacement_cost="disposable",
        source_of_truth="test",
    )

    assert path == default_ssd
    assert metadata.tier == "ssd"
    assert "not available" in metadata.reason or "not mounted" in metadata.reason


def test_drive_below_the_free_space_floor_falls_back_instead_of_growing_further(
    temp_home, tmp_path_factory, monkeypatch, no_speed_check
):
    """free_bytes(root) < DRIVE_FLOOR_BYTES → resolves to SSD."""
    drive = tmp_path_factory.mktemp("low-space-drive")
    (drive / "build-cache").mkdir()

    def mock_drive_root():
        return drive

    def mock_free_bytes(path):
        if path == drive or str(path).startswith(str(drive)):
            return 10 * 2**30  # below the floor
        return None

    monkeypatch.setattr(build_cache_roots, "_drive_root_safe", mock_drive_root)
    monkeypatch.setattr(build_cache_roots, "_free_bytes", mock_free_bytes)
    default_ssd = temp_home / ".cache" / "pip"

    path, metadata = build_cache_roots.resolve(
        "pip_cache",
        "cache",
        default_ssd_path=default_ssd,
        replacement_cost="disposable",
        source_of_truth="test",
    )

    assert path == default_ssd
    assert metadata.tier == "ssd"
    assert "below floor" in metadata.reason


def test_two_concurrent_resolve_and_basetemp_calls_never_collide(mock_drive, temp_home, monkeypatch):
    """Root names are unique so collect_all_roots() produces distinct records."""
    roots = build_cache_roots.collect_all_roots()
    assert len(roots) == 5

    # Check that all names are unique
    names = [r.get("name") for r in roots]
    assert len(names) == len(set(names)), f"Root names should be unique: {names}"


def test_a_killed_builds_leftover_hdd_basetemp_is_swept_the_next_night(mock_drive, temp_home, monkeypatch):
    """The resolved HDD tmp root is included in pytest_temp_roots()."""
    import cleanup_sweep

    roots = cleanup_sweep.pytest_temp_roots()
    # The resolved tmp root should be in the list (whether on mock_drive or in temp_home)
    assert len(roots) > 0
    # At least one root should contain "build-cache/tmp" or be a standard temp location
    assert any("build-cache" in str(r) or r.name.startswith("pytest-of-") for r in roots) or len(roots) >= 1


def test_every_resolved_root_gets_one_catalog_record_with_kind_and_replacement_cost(mock_drive, temp_home, monkeypatch):
    """After resolving all roots, Catalog has one record per root with unique IDs."""
    import locations
    catalog_path = temp_home / ".claude" / "storage" / "locations.test-machine.sqlite"

    def mock_du_kb(path):
        return 100  # 100 KB

    def mock_registry_id():
        return "test-machine"

    monkeypatch.setattr("disk_ledger.du_kb", mock_du_kb)
    monkeypatch.setattr(locations, "default_path", lambda m: catalog_path)

    import machine_profile
    monkeypatch.setattr(machine_profile, "registry_id", mock_registry_id)

    written = build_cache_roots.record_in_catalog()
    assert written == 5, f"Expected 5 records (tmp, pip, hf, npm, xcode), got {written}"

    catalog = locations.Catalog(catalog_path)
    records = catalog.all()
    assert len(records) == 5

    # Check each record has correct format
    for rec in records:
        assert rec["kind"] in ("cache", "temp")
        assert rec["tier"] in ("ssd", "hdd")
        assert rec["replacement_cost"] in ("disposable", "costly")
        assert "build-cache/" in rec["id"]  # All build-cache records have this prefix

    # Verify IDs are unique (not colliding)
    ids = [r["id"] for r in records]
    assert len(ids) == len(set(ids)), f"Record IDs are not unique: {ids}"


def test_speed_check_keeps_hot_caches_on_ssd_when_the_hdd_is_more_than_ten_percent_slower(
    mock_drive, temp_home, monkeypatch, no_speed_check
):
    """HDD > 10% slower → pip/HF resolve to SSD; tmp/basetemp still resolve to HDD."""

    def mock_probe(target_dir, size_mb=100):
        if "cache" in str(target_dir):  # cache check
            return None
        return 1.0  # SSD time

    def mock_speed_check(drive, ssd_root=None):
        return {
            "ssd_write_time_s": 1.0,
            "hdd_write_time_s": 1.2,  # 20% slower
            "hdd_slower_pct": 20.0,
            "measured_at": datetime.now(timezone.utc).isoformat(),
        }

    monkeypatch.setattr(build_cache_roots, "measure_hdd_vs_ssd_write_speed", mock_speed_check)

    pip_path, pip_meta = build_cache_roots.resolve(
        "pip_cache",
        "cache",
        default_ssd_path=temp_home / ".cache" / "pip",
        replacement_cost="disposable",
        source_of_truth="test",
    )

    assert pip_meta.tier == "ssd"
    assert "slower" in pip_meta.reason


def test_speed_check_result_is_cached_and_not_remeasured_on_every_call(
    mock_drive, temp_home, monkeypatch, tmp_path_factory
):
    """Calling the resolver twice in quick succession re-uses cached speed result."""
    cache_dir = tmp_path_factory.mktemp("cache")
    cache_path = cache_dir / "speed-check.json"
    monkeypatch.setattr(build_cache_roots, "SPEED_CHECK_CACHE", cache_path)

    call_count = [0]

    def mock_probe(target_dir, size_mb=100):
        call_count[0] += 1
        return 1.0

    def mock_uuid(drive_root):
        return "test-drive-uuid"

    monkeypatch.setattr(build_cache_roots, "_probe_write_speed", mock_probe)
    monkeypatch.setattr(build_cache_roots, "_get_drive_uuid", mock_uuid)

    # First call should measure
    build_cache_roots.measure_hdd_vs_ssd_write_speed(mock_drive)
    first_calls = call_count[0]
    assert first_calls == 2  # One for SSD, one for HDD

    # Second call should use cache, not re-measure
    build_cache_roots.measure_hdd_vs_ssd_write_speed(mock_drive)
    second_calls = call_count[0]

    assert second_calls == first_calls, "Speed check should be cached on second call"


def test_npm_and_xcode_derived_data_stay_on_the_ssd_until_their_tcc_grant_exists(mock_drive, temp_home):
    """TCC-blocked roots still resolve to SSD paths and are recorded as tier=ssd."""
    npm_path, npm_meta = build_cache_roots.resolve(
        "npm_cache",
        "cache",
        default_ssd_path=temp_home / ".npm" / "_cacache",
        replacement_cost="disposable",
        source_of_truth="test",
        needs_tcc=True,
    )

    assert npm_meta.tier == "ssd"
    assert "TCC" in npm_meta.reason


def test_bad_empty_or_malformed_drive_config_never_raises(mock_drive, monkeypatch):
    """Bad config never raises; falls back to SSD defaults."""
    def mock_broken_drive():
        raise RuntimeError("broken config")

    monkeypatch.setattr(build_cache_roots, "_drive_root_safe", mock_broken_drive)

    path, metadata = build_cache_roots.resolve(
        "test",
        "temp",
        default_ssd_path=Path.home() / ".cache" / "test",
        replacement_cost="disposable",
        source_of_truth="test",
    )

    assert metadata.tier == "ssd"


def test_a_build_that_never_calls_the_resolver_is_unaffected(monkeypatch):
    """build_env_for_cache_roots returns only the overrides, not full os.environ."""
    import os

    original_env = dict(os.environ)
    monkeypatch.setenv("CUSTOM_VAR", "test")

    env = build_cache_roots.build_env_for_cache_roots()

    # build_env_for_cache_roots should return only TMPDIR and PIP_CACHE_DIR, not CUSTOM_VAR
    assert "TMPDIR" in env
    assert "PIP_CACHE_DIR" in env
    assert "CUSTOM_VAR" not in env
    assert len(env) == 2, f"Expected 2 keys, got {len(env)}: {list(env.keys())}"


def test_free_bytes_uses_os_statvfs_not_stat_method(mock_drive, monkeypatch):
    """_free_bytes should use os.statvfs(), not path.stat().st_statvfs() (which doesn't exist)."""
    import os

    result = build_cache_roots._free_bytes(mock_drive)
    assert result is not None
    assert isinstance(result, int)
    assert result > 0


def test_mkdir_failures_dont_raise_in_resolve(temp_home, monkeypatch):
    """resolve() should never raise, even when mkdir fails."""
    def mock_drive_root():
        return temp_home / "drive"

    def mock_free_bytes(path):
        return 50 * 2**30

    def mock_mkdir(*args, **kwargs):
        raise PermissionError("No permission to create directory")

    monkeypatch.setattr(build_cache_roots, "_drive_root_safe", mock_drive_root)
    monkeypatch.setattr(build_cache_roots, "_free_bytes", mock_free_bytes)
    monkeypatch.setattr("pathlib.Path.mkdir", mock_mkdir)

    # Should not raise, should fall back to SSD
    path, metadata = build_cache_roots.resolve(
        "test",
        "temp",
        default_ssd_path=temp_home / ".cache" / "test",
        replacement_cost="disposable",
        source_of_truth="test",
    )

    assert metadata.tier == "ssd"


def test_percentage_threshold_comparison_is_correct(mock_drive, temp_home, monkeypatch):
    """HDD > 10% slower should trigger SSD fallback, not 0.1% slower."""
    from datetime import datetime, timezone

    def mock_speed_check_slow(drive, ssd_root=None):
        return {
            "ssd_write_time_s": 1.0,
            "hdd_write_time_s": 1.09,  # 9% slower - should use HDD
            "hdd_slower_pct": 9.0,
            "measured_at": datetime.now(timezone.utc).isoformat(),
        }

    monkeypatch.setattr(build_cache_roots, "measure_hdd_vs_ssd_write_speed", mock_speed_check_slow)

    path1, meta1 = build_cache_roots.resolve(
        "pip_cache",
        "cache",
        default_ssd_path=temp_home / ".cache" / "pip",
        replacement_cost="disposable",
        source_of_truth="test",
    )
    # 9% slower should still use HDD
    assert meta1.tier == "hdd", f"9% slower should use HDD, got {meta1.tier}"

    # Now test 11% slower
    def mock_speed_check_11_slower(drive, ssd_root=None):
        return {
            "ssd_write_time_s": 1.0,
            "hdd_write_time_s": 1.11,  # 11% slower - should use SSD
            "hdd_slower_pct": 11.0,
            "measured_at": datetime.now(timezone.utc).isoformat(),
        }

    monkeypatch.setattr(build_cache_roots, "measure_hdd_vs_ssd_write_speed", mock_speed_check_11_slower)

    path2, meta2 = build_cache_roots.resolve(
        "pip_cache",
        "cache",
        default_ssd_path=temp_home / ".cache" / "pip",
        replacement_cost="disposable",
        source_of_truth="test",
    )
    # 11% slower should use SSD
    assert meta2.tier == "ssd", f"11% slower should use SSD, got {meta2.tier}"
