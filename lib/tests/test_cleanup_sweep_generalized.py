"""Tests for the generalized prefix-allowlist sweep in cleanup_sweep.py.
Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_cleanup_sweep_generalized.py -v
"""
from __future__ import annotations
import sys
import os
from pathlib import Path
import tempfile

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import cleanup_sweep  # noqa: E402


def test_generalized_sweep_removes_old_pytest_temps(tmp_path, monkeypatch):
    """The generalized sweep removes old pytest temp directories matching known prefixes."""
    # Create some old temp directories with known prefixes
    tmpdir_root = tmp_path / "tmpdir"
    tmpdir_root.mkdir()

    # Create some old "pytest-of-user" structures with aged directories
    pytest_owner = tmpdir_root / "pytest-of-user"
    pytest_owner.mkdir(parents=True)

    # Create one very old directory
    old_dir = pytest_owner / "pytest-123"
    old_dir.mkdir()
    (old_dir / "test_file.txt").write_text("old content")

    # Create a newer directory (to avoid the "keep newest" logic)
    new_dir = pytest_owner / "pytest-456"
    new_dir.mkdir()
    (new_dir / "test_file.txt").write_text("new content")

    # Set the old dir mtime to be old, new dir to be recent
    old_time = 90000.0  # An old timestamp
    os.utime(old_dir, (old_time, old_time))
    for f in old_dir.iterdir():
        os.utime(f, (old_time, old_time))

    new_time = 99000.0  # A more recent timestamp
    os.utime(new_dir, (new_time, new_time))

    # Monkeypatch to test with our custom tmpdir_root
    monkeypatch.setattr(cleanup_sweep, "TMP_ROOTS", [tmpdir_root])

    # Run trim with everything old enough and no open files (now=100000, min_age_s=1)
    result = cleanup_sweep.trim_pytest_temps(roots=[tmpdir_root], now=100000, min_age_s=1, open_paths=set())

    # Should have removed the old directory
    assert "pytest-123" in result.get("removed", [])
    # Verify the directory is gone
    assert not old_dir.exists()
    # Keep the newer one
    assert new_dir.exists()


def test_generalized_sweep_keeps_recent_temps(tmp_path, monkeypatch):
    """The generalized sweep keeps recently-modified temp directories."""
    tmpdir_root = tmp_path / "tmpdir"
    tmpdir_root.mkdir()

    pytest_owner = tmpdir_root / "pytest-of-user"
    pytest_owner.mkdir(parents=True)

    # Create a recent directory (within min_age_s)
    recent_dir = pytest_owner / "pytest-456"
    recent_dir.mkdir()
    (recent_dir / "test_file.txt").write_text("recent content")

    # Monkeypatch
    monkeypatch.setattr(cleanup_sweep, "TMP_ROOTS", [tmpdir_root])

    # Run trim with a recent mtime (now = 0)
    result = cleanup_sweep.trim_pytest_temps(roots=[tmpdir_root], now=0, min_age_s=3600)

    # Should keep the recent directory
    assert recent_dir.exists()
    assert "pytest-456" in str(result.get("kept", []))


def test_generalized_sweep_respects_prefix_allowlist(tmp_path, monkeypatch):
    """The generalized sweep only removes directories matching known prefixes."""
    tmpdir_root = tmp_path / "tmpdir"
    tmpdir_root.mkdir()

    # Create directories with different prefixes
    unknown_dir = tmpdir_root / "unknown-temp-dir"
    unknown_dir.mkdir()
    (unknown_dir / "file.txt").write_text("content")

    # Set old mtime
    old_time = 90000.0
    os.utime(unknown_dir, (old_time, old_time))

    # Monkeypatch
    monkeypatch.setattr(cleanup_sweep, "TMP_ROOTS", [tmpdir_root])

    # Run trim with no open files
    result = cleanup_sweep.trim_pytest_temps(roots=[tmpdir_root], now=100000, min_age_s=1, open_paths=set())

    # Should keep the unknown directory (it's not in a pytest-of-* folder, so not trimmed)
    assert unknown_dir.exists()


def test_generalized_sweep_handles_multiple_roots(tmp_path, monkeypatch):
    """The generalized sweep can clean multiple temp roots."""
    tmpdir1 = tmp_path / "tmpdir1"
    tmpdir2 = tmp_path / "tmpdir2"
    tmpdir1.mkdir()
    tmpdir2.mkdir()

    # Create old and new dirs in both
    for tmpdir in [tmpdir1, tmpdir2]:
        pytest_owner = tmpdir / "pytest-of-user"
        pytest_owner.mkdir(parents=True)

        # Create old dir
        old_dir = pytest_owner / "pytest-999"
        old_dir.mkdir()
        (old_dir / "file.txt").write_text("old")

        # Create newer dir
        new_dir = pytest_owner / "pytest-888"
        new_dir.mkdir()
        (new_dir / "file.txt").write_text("new")

        # Set old mtime for old_dir
        old_time = 90000.0
        os.utime(old_dir, (old_time, old_time))
        for f in old_dir.iterdir():
            os.utime(f, (old_time, old_time))

        # Set newer mtime for new_dir
        new_time = 99000.0
        os.utime(new_dir, (new_time, new_time))

    # Monkeypatch
    monkeypatch.setattr(cleanup_sweep, "TMP_ROOTS", [tmpdir1, tmpdir2])

    # Run trim on both with no open files
    result = cleanup_sweep.trim_pytest_temps(roots=[tmpdir1, tmpdir2], now=100000, min_age_s=1, open_paths=set())

    # Both old directories should be gone
    assert not (tmpdir1 / "pytest-of-user" / "pytest-999").exists()
    assert not (tmpdir2 / "pytest-of-user" / "pytest-999").exists()
    # Newer ones should stay
    assert (tmpdir1 / "pytest-of-user" / "pytest-888").exists()
    assert (tmpdir2 / "pytest-of-user" / "pytest-888").exists()
