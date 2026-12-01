"""The daily disk ledger records MARVIN's cold drive beside the internal disk (part of marvin#1420), as its own field,
never inside `categories`: those are shares of the internal disk, and the panel adds them up. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_cold_drive_ledger.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import cold_drive  # noqa: E402
import disk_categories as dc  # noqa: E402
import disk_ledger as dl  # noqa: E402

GB = 10**9
COLD, TM = "cold-uuid", "tm-uuid"
CONFIG = {"host": "mac-mini-1", "cold": {"name": "MARVIN-Cold", "uuid": COLD},
          "time_machine": {"name": "MARVIN-TM", "uuid": TM, "quota_bytes": 400 * GB}}


def vol(in_use, free=5_900 * GB, locked=False, mount="/Volumes/X"):
    return {"CapacityInUse": in_use, "APFSContainerFree": free, "APFSContainerSize": 6000 * GB,
            "Locked": locked, "MountPoint": mount}


def measure(info, config=CONFIG, here="mac-mini-1"):
    return cold_drive.ledger_record(config=config, here=here, info=lambda u: info.get(u))


def test_connected_drive_records_each_volume_and_usable_free_space_in_kb():
    r = measure({COLD: vol(50 * GB), TM: vol(100 * GB)})
    assert r == {"connected": True, "cold_used_kb": 50 * GB // 1024, "tm_used_kb": 100 * GB // 1024,
                 "free_kb": 5_600 * GB // 1024, "size_kb": 6000 * GB // 1024}


def test_unplugged_is_recorded_as_not_connected_so_a_gap_is_visible():
    assert measure({}) == {"connected": False}


def test_locked_counts_as_not_connected():
    assert measure({COLD: vol(0, locked=True, mount="")}) == {"connected": False}


def test_no_drive_here_records_nothing():
    assert measure({COLD: vol(1)}, config=None) is None
    assert measure({COLD: vol(1)}, here="macbook-pro-1") is None


def test_missing_figures_are_left_out_not_zeroed():
    r = measure({COLD: {"MountPoint": "/Volumes/X", "Locked": False}})
    assert r == {"connected": True}


def test_ledger_entry_carries_the_cold_drive_beside_categories(tmp_path):
    p = tmp_path / "ledger.jsonl"
    rec = {"connected": True, "cold_used_kb": 1}
    dl.append_entry({"other": 5}, 10, 20, device="mac-mini-1", path=p, cold_drive=rec)
    row = json.loads(p.read_text())
    assert row["cold_drive"] == rec
    assert "cold_drive" not in row["categories"]


def test_ledger_entry_without_a_drive_has_no_field(tmp_path):
    p = tmp_path / "ledger.jsonl"
    dl.append_entry({"other": 5}, 10, 20, device="mac-mini-1", path=p)
    assert "cold_drive" not in json.loads(p.read_text())


def test_a_drive_measurement_that_raises_never_stops_the_ledger(monkeypatch, tmp_path):
    def boom():
        raise RuntimeError("diskutil hung")
    monkeypatch.setattr(dl, "_cold_drive_record", boom)
    assert dl.cold_drive_or_none() is None


def _write(p, rows):
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))


def test_summary_reports_latest_and_growth_over_about_a_week(tmp_path):
    p = tmp_path / "ledger.jsonl"
    t = datetime(2026, 12, 10, tzinfo=timezone.utc)
    rows = []
    for days_ago, used in [(14, 10), (7, 40), (3, 60), (0, 100)]:
        d = t - timedelta(days=days_ago)
        rows.append({"device": "mac-mini-1", "date": d.date().isoformat(), "timestamp": d.isoformat(),
                     "categories": {}, "cold_drive": {"connected": True, "cold_used_kb": used, "free_kb": 1000 - used}})
    rows.append({"device": "macbook-pro-1", "date": t.date().isoformat(), "timestamp": t.isoformat(),
                 "categories": {}, "cold_drive": {"connected": True, "cold_used_kb": 999}})
    _write(p, rows)
    s = dc.cold_drive_summary("mac-mini-1", p)
    assert s["latest"]["cold_used_kb"] == 100
    assert s["week_growth_kb"] == 60  # against the entry 7 days back, not the oldest one


def test_summary_growth_skips_days_the_drive_was_unplugged(tmp_path):
    p = tmp_path / "ledger.jsonl"
    t = datetime(2026, 12, 10, tzinfo=timezone.utc)
    rows = [{"device": "mac-mini-1", "timestamp": (t - timedelta(days=8)).isoformat(),
             "cold_drive": {"connected": True, "cold_used_kb": 10}},
            {"device": "mac-mini-1", "timestamp": (t - timedelta(days=7)).isoformat(),
             "cold_drive": {"connected": False}},
            {"device": "mac-mini-1", "timestamp": t.isoformat(), "cold_drive": {"connected": True, "cold_used_kb": 30}}]
    _write(p, rows)
    s = dc.cold_drive_summary("mac-mini-1", p)
    assert s["week_growth_kb"] == 20


def test_summary_when_latest_is_unplugged_says_so_and_has_no_growth(tmp_path):
    p = tmp_path / "ledger.jsonl"
    t = datetime(2026, 12, 10, tzinfo=timezone.utc)
    _write(p, [{"device": "mac-mini-1", "timestamp": (t - timedelta(days=7)).isoformat(),
                "cold_drive": {"connected": True, "cold_used_kb": 10}},
               {"device": "mac-mini-1", "timestamp": t.isoformat(), "cold_drive": {"connected": False}}])
    s = dc.cold_drive_summary("mac-mini-1", p)
    assert s["latest"] == {"connected": False}
    assert s["week_growth_kb"] is None


def test_summary_with_no_drive_history_is_none(tmp_path):
    p = tmp_path / "ledger.jsonl"
    _write(p, [{"device": "mac-mini-1", "timestamp": "2026-12-10T00:00:00+00:00", "categories": {"other": 1}}])
    assert dc.cold_drive_summary("mac-mini-1", p) is None


def test_category_summary_is_unchanged_by_the_drive(tmp_path):
    p = tmp_path / "ledger.jsonl"
    _write(p, [{"device": "mac-mini-1", "timestamp": "2026-12-10T00:00:00+00:00", "categories": {"other": 1},
                "cold_drive": {"connected": True, "cold_used_kb": 5}}])
    assert set(dc.summary("mac-mini-1", p)) == {"other"}


def test_tests_never_see_the_real_drive():
    assert cold_drive.check() is None
    assert cold_drive.ledger_record() is None
