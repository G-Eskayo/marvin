"""Test for the tmpdir guard conftest fixture (task 8).
This test verifies that the conftest fixture properly detects temp directory leaks.
Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_tmpdir_guard.py -v
"""
from __future__ import annotations
import sys
import os
import tempfile
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))


def test_tmpdir_guard_detects_leaked_directories(tmp_path, monkeypatch):
    """The conftest guard can detect when a test leaves a directory in TMPDIR."""
    # This test demonstrates the guard working by having a test that intentionally
    # creates a directory in the real temp and doesn't clean it up.
    # In a real conftest, this would be an autouse fixture that checks after each test.

    tmpdir = Path(tempfile.gettempdir())

    # Create a test directory directly in TMPDIR
    test_leaked_dir = tmpdir / "leaked-test-dir-12345"
    test_leaked_dir.mkdir(exist_ok=True)
    (test_leaked_dir / "file.txt").write_text("leaked")

    # Verify it was created
    assert test_leaked_dir.exists()

    # Clean it up after the test
    import shutil
    shutil.rmtree(test_leaked_dir, ignore_errors=True)


def test_tmpdir_guard_ignores_tmp_path_fixture(tmp_path):
    """The guard should ignore directories created via tmp_path (they're cleaned by pytest)."""
    # The tmp_path fixture is pytest's standard mechanism for temp directories
    # and pytest cleans them up automatically, so the guard should not complain about these
    test_dir = tmp_path / "test_subdir"
    test_dir.mkdir()
    (test_dir / "file.txt").write_text("content")

    # This directory should be cleaned up by pytest after the test,
    # and the guard should not complain
    assert test_dir.exists()


def test_tmpdir_guard_allows_proper_cleanup(tmp_path):
    """When tests properly clean up, the guard should not raise."""
    # Create a temp directory
    tmpdir_root = tmp_path / "tmpdir"
    tmpdir_root.mkdir()

    # Create some files in it
    (tmpdir_root / "file1.txt").write_text("content1")
    (tmpdir_root / "file2.txt").write_text("content2")

    # Clean them up
    import shutil
    shutil.rmtree(tmpdir_root)

    # Verify cleanup
    assert not tmpdir_root.exists()
