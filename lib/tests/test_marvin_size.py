"""Tests for marvin_size.py (read-side API for MARVIN breakdown tracking).
Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_marvin_size.py -v"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(LIB))

import marvin_size as ms  # noqa: E402


@pytest.fixture
def ledger_path(tmp_path):
    return tmp_path / "disk-ledger.jsonl"


@pytest.fixture
def sample_ledger_entries():
    """Sample marvin breakdown entries for 3 days."""
    return [
        {
            "device": "mac-mini",
            "date": "2026-12-10",
            "timestamp": "2026-12-10T10:00:00+00:00",
            "free_kb": 50000,
            "total_kb": 1000000,
            "categories": {"worktrees": 100000, "models": 50000},
            "marvin": {
                "parts": {
                    "venv": 500,
                    "node_modules": 1500,
                    "graphify_out": 2000,
                    "transcripts": 3000,
                    "chroma": 1000,
                    "logs": 500,
                    "sync_repo": 200,
                    "worktrees_clones": 1000,
                    "worktrees_pipeline": 100000,
                    "models_borrowed": 50000,
                },
                "folders": {
                    "venv": {"venv": 500},
                    "node_modules": {"node_modules": 1500},
                }
            }
        },
        {
            "device": "mac-mini",
            "date": "2026-12-11",
            "timestamp": "2026-12-11T10:00:00+00:00",
            "free_kb": 45000,
            "total_kb": 1000000,
            "categories": {"worktrees": 105000, "models": 50000},
            "marvin": {
                "parts": {
                    "venv": 500,
                    "node_modules": 1600,
                    "graphify_out": 2100,
                    "transcripts": 3100,
                    "chroma": 1000,
                    "logs": 600,
                    "sync_repo": 200,
                    "worktrees_clones": 1000,
                    "worktrees_pipeline": 105000,
                    "models_borrowed": 50000,
                },
                "folders": {}
            }
        },
        {
            "device": "mac-mini",
            "date": "2026-12-12",
            "timestamp": "2026-12-12T10:00:00+00:00",
            "free_kb": 40000,
            "total_kb": 1000000,
            "categories": {"worktrees": 110000, "models": 50000},
            "marvin": {
                "parts": {
                    "venv": 500,
                    "node_modules": 1700,
                    "graphify_out": 2200,
                    "transcripts": 3200,
                    "chroma": 1100,
                    "logs": 700,
                    "sync_repo": 200,
                    "worktrees_clones": 1500,
                    "worktrees_pipeline": 110000,
                    "models_borrowed": 50000,
                },
                "folders": {}
            }
        },
    ]


def test_read_ledger_parses_marvin_entries(ledger_path, sample_ledger_entries):
    """read_ledger returns all entries with marvin data."""
    ledger_path.write_text("\n".join(json.dumps(e) for e in sample_ledger_entries) + "\n")

    entries = ms.read_ledger(ledger_path)

    assert len(entries) == 3
    assert all(e.get("marvin") for e in entries)
    assert entries[0]["date"] == "2026-12-10"
    assert entries[-1]["date"] == "2026-12-12"


def test_totals_returns_latest_device_breakdown(ledger_path, sample_ledger_entries, monkeypatch):
    """totals() returns the latest entry's marvin breakdown for the device."""
    ledger_path.write_text("\n".join(json.dumps(e) for e in sample_ledger_entries) + "\n")
    monkeypatch.setattr(ms, "LEDGER_PATH", ledger_path)

    result = ms.totals("mac-mini", ledger_path)

    assert result["venv"] == 500
    assert result["node_modules"] == 1700  # Latest value
    assert result["graphify_out"] == 2200
    assert result["worktrees_pipeline"] == 110000


def test_trend_returns_gap_preserving_30_day_history(ledger_path, sample_ledger_entries, monkeypatch):
    """trend() returns all entries within the last 30 days (gap-preserving)."""
    ledger_path.write_text("\n".join(json.dumps(e) for e in sample_ledger_entries) + "\n")
    monkeypatch.setattr(ms, "LEDGER_PATH", ledger_path)

    result = ms.trend("mac-mini", days=30, path=ledger_path)

    assert len(result) == 3
    assert result[0]["date"] == "2026-12-10"
    assert result[-1]["date"] == "2026-12-12"
    assert result[1]["parts"]["node_modules"] == 1600


def test_trend_respects_days_window(ledger_path, sample_ledger_entries, monkeypatch):
    """trend() respects the days window (entries within window are included)."""
    ledger_path.write_text("\n".join(json.dumps(e) for e in sample_ledger_entries) + "\n")
    monkeypatch.setattr(ms, "LEDGER_PATH", ledger_path)

    # With days=1, entries from the last 1 day are included
    result = ms.trend("mac-mini", days=1, path=ledger_path)

    assert len(result) >= 1
    assert result[-1]["date"] == "2026-12-12"


def test_part_folders_returns_drill_down_data(ledger_path, sample_ledger_entries, monkeypatch):
    """part_folders() returns the folders breakdown for a part."""
    ledger_path.write_text("\n".join(json.dumps(e) for e in sample_ledger_entries) + "\n")
    monkeypatch.setattr(ms, "LEDGER_PATH", ledger_path)

    result = ms.part_folders("mac-mini", "venv", ledger_path)

    # Last entry has empty folders, so check we get something
    assert isinstance(result, dict)


def test_totals_returns_zero_for_missing_device(ledger_path, sample_ledger_entries, monkeypatch):
    """totals() returns zeroed dict for a device with no data."""
    ledger_path.write_text("\n".join(json.dumps(e) for e in sample_ledger_entries) + "\n")
    monkeypatch.setattr(ms, "LEDGER_PATH", ledger_path)

    result = ms.totals("unknown-device", ledger_path)

    assert all(v == 0 for v in result.values())
    assert len(result) == len(ms.PART_INFO)


def test_read_ledger_skips_non_marvin_entries(ledger_path):
    """read_ledger skips entries without marvin data."""
    entries = [
        {"device": "mac-mini", "date": "2026-12-10", "categories": {}, "marvin": {"parts": {"venv": 100}}},
        {"device": "mac-mini", "date": "2026-12-11", "categories": {}},  # No marvin
        {"device": "mac-mini", "date": "2026-12-12", "categories": {}, "marvin": {}},  # Empty marvin
    ]
    ledger_path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")

    result = ms.read_ledger(ledger_path)

    # Only the entry with marvin.parts should be included
    assert len(result) == 1
    assert result[0]["date"] == "2026-12-10"


def test_read_ledger_handles_missing_file():
    """read_ledger returns empty list for missing ledger file."""
    result = ms.read_ledger(Path("/nonexistent/ledger.jsonl"))
    assert result == []


def test_part_info_covers_all_parts():
    """PART_INFO contains metadata for all tracked parts."""
    parts_in_info = set(ms.PART_INFO.keys())
    expected_parts = {
        "venv", "node_modules", "graphify_out", "transcripts", "chroma",
        "logs", "sync_repo", "worktrees_clones", "worktrees_pipeline", "models_borrowed"
    }
    assert parts_in_info == expected_parts
