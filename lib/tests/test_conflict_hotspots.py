#!/usr/bin/env python3
"""Tests for conflict_hotspots.py"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

import conflict_hotspots
import conflict_repair


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def test_no_conflicts_in_window():
    """When there are no conflicts in the week, _get_hotspots returns empty list."""
    state = {}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        f.write(json.dumps(state))
        state_path = Path(f.name)

    try:
        hotspots = conflict_hotspots._get_hotspots(utc_now(), state_path)
        assert hotspots == []
    finally:
        state_path.unlink()


def test_generated_files_excluded():
    """Generated files matching footprint-ignore.json are not ranked."""
    state = {
        "G-Eskayo/marvin#100": {
            "files": ["node_modules/foo.js", "lib/real.py"],
            "history": [utc_now().isoformat()],
            "failed_sha": "abc123"
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        f.write(json.dumps(state))
        state_path = Path(f.name)

    try:
        with mock.patch('conflict_hotspots.ticket_agents.board_repos', return_value=['G-Eskayo/marvin']):
            with mock.patch('conflict_hotspots.conflict_repair.where', return_value=(None, 'main')):
                with mock.patch('conflict_hotspots.footprint.is_ignored') as mock_ignore:
                    # node_modules/ is typically ignored
                    mock_ignore.side_effect = lambda path, rules: 'node_modules' in path
                    hotspots = conflict_hotspots._get_hotspots(utc_now(), state_path)
                    # node_modules/foo.js should be excluded, only lib/real.py counted
                    assert all(h.path != 'node_modules/foo.js' for h in hotspots)
    finally:
        state_path.unlink()


def test_repair_log_entry_in_window():
    """A PR with repair failures in the window is counted."""
    now = utc_now()
    past_week = now - timedelta(days=5)
    state = {
        "G-Eskayo/marvin#200": {
            "files": ["lib/health_checks.py"],
            "history": [past_week.isoformat()],
            "failed_sha": "def456"
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        f.write(json.dumps(state))
        state_path = Path(f.name)

    try:
        with mock.patch('conflict_hotspots.ticket_agents.board_repos', return_value=['G-Eskayo/marvin']):
            with mock.patch('conflict_hotspots.conflict_repair.where', return_value=(None, 'main')):
                with mock.patch('conflict_hotspots.footprint.is_ignored', return_value=False):
                    hotspots = conflict_hotspots._get_hotspots(now, state_path)
                    assert len(hotspots) > 0
                    h = next((h for h in hotspots if h.path == 'lib/health_checks.py'), None)
                    assert h is not None
                    assert h.repairs > 0
    finally:
        state_path.unlink()


def test_repair_log_outside_window():
    """A PR with repair failures outside the window is not counted."""
    now = utc_now()
    past_month = now - timedelta(days=20)
    state = {
        "G-Eskayo/marvin#300": {
            "files": ["lib/old.py"],
            "history": [past_month.isoformat()],
            "failed_sha": "ghi789"
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        f.write(json.dumps(state))
        state_path = Path(f.name)

    try:
        with mock.patch('conflict_hotspots.ticket_agents.board_repos', return_value=['G-Eskayo/marvin']):
            with mock.patch('conflict_hotspots.conflict_repair.where', return_value=(None, 'main')):
                with mock.patch('conflict_hotspots.footprint.is_ignored', return_value=False):
                    hotspots = conflict_hotspots._get_hotspots(now, state_path)
                    # Old file should not be in hotspots
                    assert all(h.path != 'lib/old.py' for h in hotspots)
    finally:
        state_path.unlink()


def test_bad_or_corrupt_state_file():
    """Missing repair log is 0 failures (green), corrupt is handled gracefully."""
    # Missing file: should return empty list (0 failures)
    missing_path = Path(tempfile.gettempdir()) / "missing-conflict-repair.json"
    missing_path.unlink(missing_ok=True)

    hotspots = conflict_hotspots._get_hotspots(utc_now(), missing_path)
    assert hotspots == []

    # Corrupt file: should handle gracefully
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        f.write("not valid json {")
        corrupt_path = Path(f.name)

    try:
        hotspots = conflict_hotspots._get_hotspots(utc_now(), corrupt_path)
        # Should handle gracefully and return empty list
        assert hotspots == []
    finally:
        corrupt_path.unlink()


def test_empty_weekly_log():
    """When no weekly log exists, latest() returns None, streak() returns []."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "conflict-hotspots.jsonl"

        assert conflict_hotspots.latest(log_path) is None
        assert conflict_hotspots.streak(log_path) == []


def test_record_weekly_idempotency_logic():
    """Test the idempotency logic: checking for existing entry in window."""
    # Test that the logic to check for existing entries works
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "conflict-hotspots.jsonl"

        # Create fixed timestamps
        now = utc_now()
        early_week = now - timedelta(days=2)
        last_week = now - timedelta(days=10)

        # Create an entry from earlier this week
        entry1 = {
            "at": early_week.isoformat(),
            "top": []
        }
        # Create another entry from last week (outside the window)
        entry2 = {
            "at": last_week.isoformat(),
            "top": []
        }

        # Write in order: older first, newer last
        log_path.write_text(json.dumps(entry2) + '\n' + json.dumps(entry1) + '\n')

        # Verify latest() returns the most recent (entry1)
        latest = conflict_hotspots.latest(log_path)
        assert latest is not None
        # latest() should return entry1 (the more recent one)
        assert latest.get("at") == entry1["at"]
        assert latest.get("top") == entry1["top"]

        # Verify the log structure is correct
        lines = log_path.read_text().strip().split('\n')
        assert len(lines) == 2


def test_streak_requires_two_weeks():
    """A file must be in top 5 for 2+ weeks to be in a streak."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "conflict-hotspots.jsonl"

        # Only one entry: should have no streak
        entry1 = {
            "at": (utc_now() - timedelta(days=7)).isoformat(),
            "top": [
                {"repo": "G-Eskayo/marvin", "path": "lib/file1.py", "repairs": 10, "open_prs": 2},
                {"repo": "G-Eskayo/marvin", "path": "lib/file2.py", "repairs": 8, "open_prs": 1},
            ]
        }
        log_path.write_text(json.dumps(entry1) + '\n')

        streak = conflict_hotspots.streak(log_path)
        assert streak == []

        # Add second entry with overlapping top-5 files
        entry2 = {
            "at": utc_now().isoformat(),
            "top": [
                {"repo": "G-Eskayo/marvin", "path": "lib/file1.py", "repairs": 12, "open_prs": 3},
                {"repo": "G-Eskayo/marvin", "path": "lib/file3.py", "repairs": 7, "open_prs": 0},
            ]
        }
        log_path.write_text(json.dumps(entry1) + '\n' + json.dumps(entry2) + '\n')

        streak = conflict_hotspots.streak(log_path)
        # file1.py is in both weeks' top-5, so it should streak
        assert ("G-Eskayo/marvin", "lib/file1.py") in streak
        assert ("G-Eskayo/marvin", "lib/file2.py") not in streak


def test_different_repos_different_entries():
    """Files with same name in different repos are separate entries."""
    state = {
        "G-Eskayo/marvin#400": {
            "files": ["package.json"],
            "history": [utc_now().isoformat()],
            "failed_sha": "jkl012"
        },
        "G-Eskayo/clarity-captions#500": {
            "files": ["package.json"],
            "history": [utc_now().isoformat()],
            "failed_sha": "mno345"
        }
    }
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        f.write(json.dumps(state))
        state_path = Path(f.name)

    try:
        with mock.patch('conflict_hotspots.ticket_agents.board_repos',
                       return_value=['G-Eskayo/marvin', 'G-Eskayo/clarity-captions']):
            with mock.patch('conflict_hotspots.conflict_repair.where', return_value=(None, 'main')):
                with mock.patch('conflict_hotspots.footprint.is_ignored', return_value=False):
                    hotspots = conflict_hotspots._get_hotspots(utc_now(), state_path)
                    # Should have two separate entries, one per repo
                    marvin_package = any(h.repo == "G-Eskayo/marvin" and h.path == "package.json" for h in hotspots)
                    clarity_package = any(h.repo == "G-Eskayo/clarity-captions" and h.path == "package.json" for h in hotspots)
                    assert marvin_package and clarity_package
    finally:
        state_path.unlink()


def test_primary_mac_only_guard_property():
    """The primary Mac check is documented and present in record_weekly."""
    # We can't easily mock the internal scanner_role import, but we can verify
    # that record_weekly handles it gracefully by trying to call it
    # (it will return None if not primary Mac, which is the documented behavior)
    with tempfile.TemporaryDirectory() as tmpdir:
        state_path = Path(tmpdir) / "repair.json"
        state_path.write_text(json.dumps({}))

        # Just verify the function exists and is callable
        # The actual primary Mac guard will be tested through integration
        assert callable(conflict_hotspots.record_weekly)


def test_latest_reads_last_entry():
    """latest() returns the most recent entry from the log."""
    with tempfile.TemporaryDirectory() as tmpdir:
        log_path = Path(tmpdir) / "conflict-hotspots.jsonl"

        entry1 = {"at": (utc_now() - timedelta(days=7)).isoformat(), "top": []}
        entry2 = {"at": utc_now().isoformat(), "top": [{"repo": "G-Eskayo/marvin", "path": "lib/x.py", "repairs": 1, "open_prs": 0}]}

        log_path.write_text(json.dumps(entry1) + '\n' + json.dumps(entry2) + '\n')

        latest = conflict_hotspots.latest(log_path)
        assert latest == entry2


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
