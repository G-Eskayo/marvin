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
    assert len(result) == len(ms.PART_INFO) - 1  # every part but borrowed models (design test 5)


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


# ── review round (2026-12-14) ─────────────────────────────────────────────────────────────────────────────────────

def _write(path, entries):
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))


def _entry(day, device="mac-mini", **parts):
    return {"device": device, "date": day, "marvin": {"parts": parts, "folders": {"venv": {"venv": parts.get("venv", 0)}},
                                                       "borrowed": {"models": 9}}}


def test_trend_shows_a_part_that_was_not_measured_as_a_gap_never_a_number(ledger_path):
    _write(ledger_path, [_entry("2026-12-10", venv=500, logs=7),
                         _entry("2026-12-11", venv="not measured (protected)", logs=8)])
    got = ms.trend("mac-mini", 30, ledger_path)
    assert got[1]["parts"] == {"venv": None, "logs": 8}
    assert got[1]["not_measured"] == {"venv": "not measured (protected)"}
    assert got[0]["parts"] == {"venv": 500, "logs": 7} and got[0]["not_measured"] == {}


def test_trend_never_carries_borrowed_models_even_from_older_entries(ledger_path):
    _write(ledger_path, [_entry("2026-12-10", venv=1, models_borrowed=50000)])
    assert ms.trend("mac-mini", 30, ledger_path)[0]["parts"] == {"venv": 1}


def test_totals_keep_the_reason_and_drop_borrowed_models(ledger_path):
    _write(ledger_path, [_entry("2026-12-10", venv="not measured (timed out)", logs=3, models_borrowed=50000)])
    assert ms.totals("mac-mini", ledger_path) == {"venv": "not measured (timed out)", "logs": 3}


def test_totals_with_no_data_for_the_device_list_every_part_but_borrowed_models(ledger_path):
    _write(ledger_path, [_entry("2026-12-10", device="other", venv=1)])
    got = ms.totals("mac-mini", ledger_path)
    assert set(got) == set(ms.PART_INFO) - {"models_borrowed"} and set(got.values()) == {0}


def _cli(capsys, argv):
    assert ms.main(argv) == 0
    return json.loads(capsys.readouterr().out)


def test_cli_dispatches_each_command(ledger_path, capsys):
    _write(ledger_path, [_entry("2026-12-10", venv=5), _entry("2026-12-11", venv=6)])
    base = ["--ledger", str(ledger_path), "--device", "mac-mini"]
    assert _cli(capsys, base + ["summary"]) == {"venv": 6}
    assert [p["parts"]["venv"] for p in _cli(capsys, base + ["trend", "--days", "30"])] == [5, 6]
    assert _cli(capsys, base + ["folders"]) == {"venv": {"venv": 6}}             # every part's folders
    assert _cli(capsys, base + ["folders", "--part", "venv"]) == {"venv": 6}      # one part's
    assert _cli(capsys, base) == {"venv": 6}                                       # no command: the summary


def test_cli_defaults_to_this_macs_id_and_the_real_ledger_path(ledger_path, capsys, monkeypatch):
    _write(ledger_path, [_entry("2026-12-10", device="this-mac", venv=42)])
    monkeypatch.setattr(ms, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr(ms.machine_profile, "registry_id", lambda: "this-mac")
    assert _cli(capsys, ["summary"]) == {"venv": 42}
    assert ms.totals() == {"venv": 42} and ms.part_folders(part="venv") == {"venv": 42}


def test_trend_defaults_to_the_last_30_days(ledger_path):
    _write(ledger_path, [_entry("2026-11-10", venv=1), _entry("2026-11-11", venv=2), _entry("2026-12-11", venv=3)])
    assert [p["date"] for p in ms.trend("mac-mini", path=ledger_path)] == ["2026-11-11", "2026-12-11"]


def test_part_folders_for_a_device_with_no_entry_is_empty(ledger_path):
    _write(ledger_path, [_entry("2026-12-10", venv=1)])
    assert ms.part_folders("other-mac", None, ledger_path) == {}
    assert ms.part_folders("other-mac", "venv", ledger_path) == {}
