"""Tests for build_cache_root.py (marvin#1437, #1801). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_build_cache_root.py -v

A fake drive stands in for the cold volume: a folder (with a space in its name, like "MARVIN-Cold 1") and a status.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import build_cache_root as bcr  # noqa: E402
import locations  # noqa: E402


class FakeDrive:
    def __init__(self, root: Path | None, status="green"):
        self.root, self.status, self.checks = root, status, 0

    def check(self):
        self.checks += 1
        return self.status


@pytest.fixture
def drive(tmp_path):
    root = tmp_path / "Volumes" / "MARVIN-Cold 1"
    root.mkdir(parents=True)
    return FakeDrive(root)


@pytest.fixture
def ssd(tmp_path):
    p = tmp_path / "ssd tmp"
    p.mkdir()
    return p


@pytest.fixture(autouse=True)
def _fresh_roots(monkeypatch):
    monkeypatch.setattr(bcr, "TEMP_ROOTS", {})


def ok(_):
    return True


# ── where each root goes ───────────────────────────────────────────────

@pytest.mark.parametrize("status", ["green", "yellow"])
def test_build_tmpdir_lives_on_the_cold_volume_when_usable(drive, ssd, status, capsys):
    drive.status = status
    path, tier = bcr.place("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok)
    assert tier == "hdd"
    assert path.parent == drive.root / "build-cache" / "build_tmpdir"
    assert path.is_dir() and not any(path.iterdir())
    assert capsys.readouterr().err == ""


def test_pytest_basetemp_stays_on_the_ssd_even_with_the_drive_up(drive, ssd):
    # The drive is a hard disk: 15-35% slower suites, so basetemps stay on the SSD (and are removed after the run).
    path, tier = bcr.place("pytest_basetemp", drive=drive, ssd_base=ssd, child_probe=ok)
    assert tier == "ssd" and path.parent == ssd
    assert path.name.startswith("marvin-pytest-")
    assert drive.checks == 0, "a root that never goes to the drive must not spin it up"


@pytest.mark.parametrize("status", ["red", "unknown", "absent", "", "broken"])
def test_a_drive_that_isnt_usable_falls_back_to_the_ssd_with_one_line(drive, ssd, status, capsys):
    drive.status = status
    path, tier = bcr.place("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok)
    assert tier == "ssd" and path.parent == ssd and path.is_dir()
    err = capsys.readouterr().err.strip().splitlines()
    assert len(err) == 1 and "build_tmpdir" in err[0] and str(path) in err[0]
    assert not (drive.root / "build-cache").exists()


def test_green_but_no_mount_point_falls_back(ssd, capsys):
    path, tier = bcr.place("build_tmpdir", drive=FakeDrive(None, "green"), ssd_base=ssd, child_probe=ok)
    assert tier == "ssd" and "not mounted" in capsys.readouterr().err


def test_a_mount_that_vanished_after_the_probe_falls_back(tmp_path, ssd, capsys):
    gone = FakeDrive(tmp_path / "Volumes" / "MARVIN-Cold", "green")   # probe passed an hour ago; now unplugged
    (tmp_path / "Volumes").mkdir()
    (tmp_path / "Volumes").chmod(0o500)   # /Volumes isn't ours to create mount points in
    try:
        path, tier = bcr.place("build_tmpdir", drive=gone, ssd_base=ssd, child_probe=ok)
    finally:
        (tmp_path / "Volumes").chmod(0o700)
    assert tier == "ssd" and path.is_dir()
    assert "couldn't make" in capsys.readouterr().err


def test_shell_refused_on_the_volume_falls_back(drive, ssd, capsys):
    # macOS grants removable-volume access per program: our Python may write, /bin/sh may not.
    path, tier = bcr.place("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=lambda p: False)
    assert tier == "ssd"
    assert "/bin/sh" in capsys.readouterr().err


def test_the_real_shell_probe_handles_a_path_with_spaces(tmp_path):
    folder = tmp_path / "MARVIN Cold 1" / "build cache"
    folder.mkdir(parents=True)
    assert bcr.shell_can_write(folder)
    assert list(folder.iterdir()) == []
    folder.chmod(0o500)
    try:
        assert not bcr.shell_can_write(folder)
    finally:
        folder.chmod(0o700)


def test_unknown_root_is_refused():
    with pytest.raises(ValueError):
        bcr.place("nope")


# ── removal ─────────────────────────────────────────────────────────────

def test_scratch_removes_its_folder_after_the_run(drive, ssd):
    with bcr.scratch("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok) as p:
        (p / "model.mlmodelc").mkdir()
        (p / "model.mlmodelc" / "weights.bin").write_bytes(b"x" * 1024)
    assert not p.exists()
    assert list((drive.root / "build-cache" / "build_tmpdir").iterdir()) == []


def test_scratch_removes_its_folder_on_an_exception(drive, ssd):
    with pytest.raises(RuntimeError):
        with bcr.scratch("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok) as p:
            raise RuntimeError("build failed")
    assert not p.exists()


def test_drive_vanishing_mid_run_doesnt_raise_on_cleanup(drive, ssd):
    with bcr.scratch("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok) as p:
        shutil.rmtree(drive.root)   # unplugged
    assert not p.exists()


def test_two_runs_get_different_folders(drive, ssd):
    with bcr.scratch("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok) as a, \
            bcr.scratch("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok) as b:
        assert a != b and a.is_dir() and b.is_dir()


def test_a_killed_runs_leftover_goes_once_a_day_old_and_a_live_one_stays(drive, ssd):
    base = drive.root / "build-cache" / "build_tmpdir"
    base.mkdir(parents=True)
    old, live, other = base / "marvin-build-dead0001", base / "marvin-build-live0002", base / "keep-me"
    for d in (old, live, other):
        d.mkdir()
    day_ago = time.time() - bcr.STALE_AFTER_S - 60
    os.utime(old, (day_ago, day_ago))
    os.utime(other, (day_ago, day_ago))
    path, _ = bcr.place("build_tmpdir", drive=drive, ssd_base=ssd, child_probe=ok)
    assert not old.exists() and live.exists() and other.exists() and path.exists()


def test_temp_root_is_one_folder_per_process_and_remade_if_removed(drive, ssd, monkeypatch):
    monkeypatch.setattr(bcr, "_ssd_base", lambda name: ssd)
    a = bcr.temp_root("build_tmpdir", drive=drive, child_probe=ok)
    assert bcr.temp_root("build_tmpdir", drive=drive, child_probe=ok) == a
    assert drive.checks == 1
    shutil.rmtree(a)   # an old caller removed it itself
    b = bcr.temp_root("build_tmpdir", drive=drive, child_probe=ok)
    assert b.is_dir() and b != a
    bcr._remove_roots()
    assert not b.exists()


# ── the real drive lookup ───────────────────────────────────────────────

def test_cold_volume_reads_cold_drive_and_cold_store(monkeypatch, tmp_path):
    import cold_drive
    import cold_store
    monkeypatch.setattr(cold_drive, "check", lambda: {"severity": "yellow"})
    monkeypatch.setattr(cold_store, "drive_root", lambda: tmp_path)
    v = bcr.ColdVolume()
    assert v.check() == "yellow" and v.root == tmp_path


def test_cold_volume_on_a_machine_without_a_drive_is_absent(monkeypatch):
    import cold_drive
    import cold_store
    monkeypatch.setattr(cold_drive, "check", lambda: None)   # Linux box: no config/cold-drive.json for it
    monkeypatch.setattr(cold_store, "drive_root", lambda: None)
    assert bcr.ColdVolume().check() == "absent" and bcr.ColdVolume().root is None


def test_cold_volume_check_that_crashes_reads_unknown(monkeypatch):
    import cold_drive

    def boom():
        raise RuntimeError("diskutil hung")
    monkeypatch.setattr(cold_drive, "check", boom)
    assert bcr.ColdVolume().check().startswith("unknown")


def test_the_suite_never_reaches_the_real_drive():
    # conftest stands in a no-drive default: no test may write the real cold volume or run diskutil.
    assert bcr.default_drive().check() == "absent"


# ── catalog ─────────────────────────────────────────────────────────────

def test_records_a_catalog_entry_with_where_it_went(drive, ssd):
    catalog = MagicMock()
    path, _ = bcr.place("build_tmpdir", drive=drive, catalog=catalog, ssd_base=ssd, child_probe=ok)
    rec = catalog.put.call_args[0][0]
    assert rec["id"] == "temp:build_tmpdir" and rec["kind"] == "temp"
    assert rec["replacement_cost"] == "disposable" and rec["tier"] == "hdd" and rec["location"] == str(path)


def test_works_with_a_real_catalog(drive, ssd, tmp_path):
    catalog = locations.Catalog(tmp_path / "locations.test.sqlite")
    bcr.place("pytest_basetemp", drive=drive, catalog=catalog, ssd_base=ssd, child_probe=ok)
    rec = catalog.get("temp:pytest_basetemp")
    assert rec is not None and rec["tier"] == "ssd" and rec["kind"] == "temp"


def test_a_killed_runs_leftover_on_the_ssd_goes_too(ssd):
    old = ssd / "marvin-pytest-dead0001"
    old.mkdir()
    day_ago = time.time() - bcr.STALE_AFTER_S - 60
    os.utime(old, (day_ago, day_ago))
    bcr.place("pytest_basetemp", ssd_base=ssd)
    assert not old.exists()
