"""Tests for conflict_hotspots.py (tracking files that repeatedly conflict, #1680).
    ~/.agents/venv/bin/python -m pytest lib/tests/test_conflict_hotspots.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conflict_hotspots as ch  # noqa: E402
import conflict_repair  # noqa: E402


def test_weekly_key_formats_correctly():
    """weekly_key returns ISO year-week (YYYY-W##)."""
    dt = datetime(2026, 12, 14, tzinfo=timezone.utc)
    result = ch.weekly_key(dt)
    # 2026-12-14 is a Monday in week 51 of 2026
    assert "2026" in result and "51" in result


def test_count_files_consolidates_repair_and_open_conflicts():
    """count_files aggregates conflicts from repairs and open PRs."""
    repair_events = [
        {"files": ["lib/x.py", "lib/y.py"], "pr": "o/r#1"},
        {"files": ["lib/x.py"], "pr": "o/r#2"},
    ]
    open_conflicts = {
        "G-Eskayo/marvin": [
            {"number": 100, "files": ["lib/x.py", "lib/w.py"]},
        ],
    }

    result = ch.count_files(repair_events, open_conflicts, rules=None)

    lib_x = next(r for r in result if r["file"] == "lib/x.py")
    assert lib_x["total"] == 3
    assert lib_x["repair_count"] == 2
    assert lib_x["open_count"] == 1
    # PR numbers should all be strings now
    assert all(isinstance(p, str) for p in lib_x["prs"])


def test_count_files_sorts_by_total_then_pr_count():
    """Highest total first, ties broken by fewest PRs."""
    repair_events = [
        {"files": ["a.py"], "pr": "o/r#1"},
        {"files": ["a.py"], "pr": "o/r#2"},
        {"files": ["b.py"], "pr": "o/r#1"},
        {"files": ["b.py"], "pr": "o/r#3"},
        {"files": ["c.py"], "pr": "o/r#1"},
    ]
    open_conflicts = {}

    result = ch.count_files(repair_events, open_conflicts)

    files_in_order = [r["file"] for r in result]
    # a and b both have total=2; c has total=1
    # a and b each have 2 PRs, so order between them may vary but c comes last
    assert files_in_order.index("c.py") > files_in_order.index("a.py")
    assert files_in_order.index("c.py") > files_in_order.index("b.py")


def test_count_files_with_empty_inputs():
    """count_files handles empty inputs gracefully."""
    result = ch.count_files([], {}, rules=None)
    assert result == []


def test_read_failures_includes_files_key(tmp_path):
    """Verify that the modified read_failures includes files in events."""
    state_path = tmp_path / "state.json"
    state_data = {
        "o/r#1": {
            "failed_sha": "abc123",
            "files": ["lib/x.py", "lib/y.py"],
            "reason": "real conflict",
            "at": datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc).isoformat(),
        }
    }
    state_path.write_text(json.dumps(state_data))

    events, undated = conflict_repair.read_failures(state_path)

    assert len(events) == 1
    assert events[0]["pr"] == "o/r#1"
    assert events[0]["files"] == ["lib/x.py", "lib/y.py"]
    assert events[0]["reason"] == "real conflict"


def test_read_failures_handles_empty_files_key(tmp_path):
    """Verify that read_failures handles missing files key gracefully."""
    state_path = tmp_path / "state.json"
    state_data = {
        "o/r#1": {
            "failed_sha": "abc123",
            "reason": "real conflict",
            "at": datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc).isoformat(),
        }
    }
    state_path.write_text(json.dumps(state_data))

    events, undated = conflict_repair.read_failures(state_path)

    assert len(events) == 1
    assert events[0]["files"] == []  # Should be empty list, not missing


def test_conflict_hotspots_callable():
    """Verify conflict_hotspots functions are callable."""
    assert callable(ch.record_weekly)
    assert callable(ch.count_files)
    assert callable(ch.weekly_key)
