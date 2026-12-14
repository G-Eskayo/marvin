"""Tests for lib/independence.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_independence.py -v
"""
from __future__ import annotations

import json
import socket
import sys
import threading
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import independence as ind  # noqa: E402


@pytest.fixture
def ledger_path(tmp_path):
    return tmp_path / "independence-ledger.jsonl"


@pytest.fixture
def builder_billing_path(tmp_path):
    return tmp_path / "builder-billing.jsonl"


# ---- Test #1: Local run below quality floor is not independent ----

def test_local_run_below_quality_floor_fails_bar():
    """A local run with quality below 95% of paid baseline should not meet the bar."""
    baseline_quality = 95.0
    run_quality = 90.0  # 94.7% of baseline

    result = ind.meets_bar(run_quality, 1.0, baseline_quality, 1.0)
    assert result is False


# ---- Test #2: Kind with zero runs reports "no_runs" ----

def test_kind_with_zero_runs_reports_no_runs(ledger_path):
    """A kind with no runs in window should report 'no_runs', not 0% or exception."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)
    # Create some runs for a different kind, within the window
    ind.record_day("mac-a", "2026-11-05", "research", paid_runs=5, local_runs=2,
                   paid_quality=95.0, paid_latency_s=2.0, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)
    assert result["share"] == "no_runs"
    assert result["trend"] == []


# ---- Test #3: Same run from both Macs is counted once ----

def test_same_run_from_both_macs_counted_once(ledger_path):
    """The same run (by content hash) from both Macs should be recognized as identical and counted once."""
    device1, device2 = "mac-a", "mac-b"
    source, raw = "builder-billing", '{"at": "2026-11-01T10:00:00Z", "task": "t1"}'

    r1 = ind.Run(device1, source, "coding", "paid", raw_line=raw, quality=None, latency_s=None)
    r2 = ind.Run(device2, source, "coding", "paid", raw_line=raw, quality=None, latency_s=None)

    assert r1.id == r2.id  # Same content hash (device not part of hash)

    # Same run_id recorded from both devices; dedup should count it only once
    run_id = r1.id
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

    ind.record_day(device1, "2026-11-05", "coding", paid_runs=1, local_runs=0,
                   paid_quality=95.0, paid_latency_s=2.0, paid_run_ids=[run_id], path=ledger_path)
    ind.record_day(device2, "2026-11-05", "coding", paid_runs=1, local_runs=0,
                   paid_quality=95.0, paid_latency_s=2.0, paid_run_ids=[run_id], path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)
    # Both devices recorded the same run_id; dedup should recognize and count it only once
    assert len(result["trend"]) == 1
    assert result["trend"][0]["date"] == "2026-11-05"
    assert result["trend"][0]["paid_runs"] == 1  # Deduplicated by run_id


# ---- Test #4: Paid runs exist but no quality/latency measured => "no_baseline" ----

def test_no_baseline_when_paid_runs_lack_quality_latency(ledger_path):
    """Paid runs exist but carry no measured quality/latency: baseline should be 'no_baseline'."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)
    ind.record_day("mac-a", "2026-11-09", "coding", paid_runs=10, local_runs=5,
                   paid_quality=None, paid_latency_s=None, path=ledger_path)
    ind.record_day("mac-a", "2026-11-08", "coding", paid_runs=8, local_runs=3,
                   paid_quality=None, paid_latency_s=None, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)
    assert result["baseline"] == "no_baseline"
    assert result["share"] == "no_baseline"


# ---- Test #5: Malformed line in builder-billing is skipped ----

def test_malformed_builder_billing_line_skipped(builder_billing_path):
    """A malformed/truncated JSON line should be skipped; the rest loads."""
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text(
        '{"at": "2026-11-01T10:00:00Z", "task": "t1", "mode": "plan"}\n'
        '{"at": "2026-11-01T10:01:00Z", "task": "t2", BROKEN}\n'  # malformed
        '{"at": "2026-11-01T10:02:00Z", "task": "t3", "mode": "plan"}\n'
    )

    runs = ind.collect_coding_runs(path=builder_billing_path)
    assert len(runs) == 2
    assert all(r.origin == "paid" for r in runs)
    assert all(r.quality is None and r.latency_s is None for r in runs)


# ---- Test #6: Local run with only quality, no latency, is excluded ----

def test_local_run_missing_latency_excluded_from_bar():
    """A run with quality but no latency (or vice versa) should be excluded; can't verify bar on unmeasured dimension."""
    result = ind.meets_bar(90.0, None, 95.0, 2.0)  # latency is None
    assert result is None

    result = ind.meets_bar(None, 1.5, 95.0, 2.0)  # quality is None
    assert result is None


# ---- Test #7: Two processes writing same day's ledger are serialized ----

def test_concurrent_ledger_writes_serialized(ledger_path):
    """Two threads writing the same device/date/kind row should produce exactly one row (or last-write-wins)."""
    results = []
    errors = []

    def writer(device, date, kind, offset):
        try:
            ind.record_day(device, date, kind, paid_runs=10 + offset, local_runs=5 + offset,
                           paid_quality=95.0, paid_latency_s=2.0, path=ledger_path)
            results.append(offset)
        except Exception as e:
            errors.append(e)

    t1 = threading.Thread(target=writer, args=("mac-a", "2026-11-01", "coding", 0))
    t2 = threading.Thread(target=writer, args=("mac-a", "2026-11-01", "coding", 1))

    t1.start()
    t2.start()
    t1.join()
    t2.join()

    assert not errors
    assert len(results) == 2

    rows = [json.loads(line) for line in ledger_path.read_text().strip().split("\n") if line.strip()]
    assert len(rows) == 1  # Only one row for today
    assert rows[0]["device"] == "mac-a"
    assert rows[0]["date"] == "2026-11-01"
    assert rows[0]["kind"] == "coding"


# ---- Test #8: Rerunning daily collector on same day is idempotent ----

def test_daily_rerun_same_day_is_idempotent(ledger_path, builder_billing_path):
    """Rerunning the daily collector twice on the same day for the same device should produce one row (overwrite)."""
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text(
        '{"at": "2026-11-01T10:00:00Z", "task": "t1", "mode": "plan"}\n'
        '{"at": "2026-11-01T10:01:00Z", "task": "t2", "mode": "plan"}\n'
    )

    now = datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc)
    today = now.date().isoformat()

    def mock_collector(since):
        return ind.collect_coding_runs(path=builder_billing_path, since=since)

    ind.daily(device="mac-a", kind="coding", since=now - timedelta(days=1),
              path=ledger_path, collector=mock_collector, now=now)
    ind.daily(device="mac-a", kind="coding", since=now - timedelta(days=1),
              path=ledger_path, collector=mock_collector, now=now)

    rows = [json.loads(line) for line in ledger_path.read_text().strip().split("\n") if line.strip()]
    today_rows = [r for r in rows if r.get("date") == today and r.get("kind") == "coding"]
    assert len(today_rows) == 1


# ---- Test #9: Unreadable ledger is tolerated ----

def test_unreadable_ledger_handled_gracefully(ledger_path):
    """An unreadable ledger file: record_day raises, report returns bounded result."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text('{"valid": "row"}')
    ledger_path.chmod(0o000)

    try:
        with pytest.raises(Exception):
            ind.record_day("mac-a", "2026-11-01", "coding", 10, 5, 95.0, 2.0, path=ledger_path)

        result = ind.report("coding", days=30, path=ledger_path)
        assert result["share"] == "no_runs"
    finally:
        ledger_path.chmod(0o644)


# ---- Test #10: 30-day report only reads last 30 days ----

def test_report_bounded_to_30_days(ledger_path):
    """The 30-day report should only read and report the last 30 days' rows."""
    now = datetime(2026, 11, 15, 12, 0, 0, tzinfo=timezone.utc)

    # Write rows for the last 30 days (pruning disabled to test report filtering)
    for i in range(30):
        date = (now - timedelta(days=i)).date().isoformat()
        ind.record_day("mac-a", date, "coding", paid_runs=10, local_runs=2,
                       paid_quality=95.0 - (i * 0.1),  # Varying quality
                       paid_latency_s=2.0, path=ledger_path, prune_days=None)

    result = ind.report("coding", days=30, path=ledger_path, now=now)
    # Report should include all 30 days (no rows are older than the window)
    assert len(result["trend"]) == 30

    # Verify that report filters correctly: test with a smaller window
    result_7days = ind.report("coding", days=7, path=ledger_path, now=now)
    assert len(result_7days["trend"]) == 7


# ---- Test #11: Empty builder-billing (file exists, zero lines) ----

def test_empty_builder_billing_file_handled(builder_billing_path):
    """An empty builder-billing.jsonl should return zero paid runs, not error."""
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text("")

    runs = ind.collect_coding_runs(path=builder_billing_path)
    assert len(runs) == 0
    assert all(r.origin == "paid" or r is None for r in runs)


# ---- Test #12: meets_bar floor/ceiling semantics ----

def test_meets_bar_exact_boundaries():
    """Test floor/ceiling semantics at exact boundaries."""
    # Exactly at floor: 95% × 95.0 = 90.25, so 90.25 passes, 90.24 fails
    assert ind.meets_bar(90.25, 1.0, 95.0, 2.0) is True
    assert ind.meets_bar(90.24, 1.0, 95.0, 2.0) is False

    # Exactly at ceiling: 1.5× 2.0 = 3.0, so 3.0 passes, 3.01 fails
    assert ind.meets_bar(100.0, 3.0, 95.0, 2.0) is True
    assert ind.meets_bar(100.0, 3.01, 95.0, 2.0) is False

    # Both pass: quality well above floor, latency well below ceiling
    assert ind.meets_bar(96.0, 2.5, 95.0, 2.0) is True

    # Pass quality but fail latency
    assert ind.meets_bar(96.0, 3.1, 95.0, 2.0) is False

    # Pass latency but fail quality
    assert ind.meets_bar(90.0, 2.5, 95.0, 2.0) is False


def test_meets_bar_missing_baseline_dimension():
    """When baseline has only quality or only latency, the missing dimension is not checked."""
    # Only quality baseline
    assert ind.meets_bar(90.0, 1.0, 95.0, None) is False  # Fails quality floor
    assert ind.meets_bar(96.0, 1.0, 95.0, None) is True   # Passes quality floor
    assert ind.meets_bar(96.0, 999.0, 95.0, None) is True  # Latency not checked

    # Only latency baseline
    assert ind.meets_bar(100.0, 3.1, None, 2.0) is False  # Fails latency ceiling
    assert ind.meets_bar(100.0, 2.5, None, 2.0) is True   # Passes latency ceiling
    assert ind.meets_bar(10.0, 2.5, None, 2.0) is True    # Quality not checked


def test_meets_bar_returns_none_for_unmeasured_run():
    """When the run has unmeasured quality or latency, the result is None."""
    assert ind.meets_bar(None, 1.0, 95.0, 2.0) is None
    assert ind.meets_bar(100.0, None, 95.0, 2.0) is None
    assert ind.meets_bar(None, None, 95.0, 2.0) is None


def test_meets_bar_returns_none_for_no_baseline():
    """When baseline is fully missing (both None), the result is None."""
    assert ind.meets_bar(100.0, 1.0, None, None) is None


# ---- Additional test: Builder-billing line filtering by since ----

def test_collect_coding_runs_filters_by_since(builder_billing_path):
    """collect_coding_runs with a since filter should skip older runs."""
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text(
        '{"at": "2026-11-01T10:00:00Z", "task": "t1", "mode": "plan"}\n'
        '{"at": "2026-11-02T10:00:00Z", "task": "t2", "mode": "plan"}\n'
        '{"at": "2026-11-03T10:00:00Z", "task": "t3", "mode": "plan"}\n'
    )

    since = datetime(2026, 11, 2, 12, 0, 0, tzinfo=timezone.utc)
    runs = ind.collect_coding_runs(path=builder_billing_path, since=since)

    assert len(runs) == 1
    assert runs[0].id is not None


# ---- Test full report with baseline, local runs, and trend ----

def test_report_full_with_baseline_and_local_runs(ledger_path):
    """A report with paid baseline and local runs should compute share and bar status."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

    # Write some days with paid and local runs
    for i in range(10):
        date = (now - timedelta(days=i)).date().isoformat()
        ind.record_day("mac-a", date, "coding", paid_runs=10, local_runs=5,
                       paid_quality=95.0, paid_latency_s=2.0, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)

    assert result["baseline"] == "ok"
    assert isinstance(result["share"], int)
    assert 0 <= result["share"] <= 100
    assert len(result["trend"]) == 10


# ---- Test kinds constant ----

def test_kinds_constant_is_defined():
    """KINDS should be a tuple of supported work kinds."""
    assert isinstance(ind.KINDS, tuple)
    assert "coding" in ind.KINDS
    assert "research" in ind.KINDS
    assert len(ind.KINDS) == 6


# ---- Defect fix: CLI rejects non-coding kinds ----

def test_daily_rejects_non_coding_kinds(ledger_path):
    """The daily() function should reject non-coding kinds until adapters exist."""
    with pytest.raises(ValueError, match="Only 'coding' kind is supported"):
        ind.daily(device="mac-a", kind="research", path=ledger_path)

    with pytest.raises(ValueError, match="Only 'coding' kind is supported"):
        ind.daily(device="mac-a", kind="review", path=ledger_path)


def test_daily_uses_hostname_for_device(ledger_path, builder_billing_path):
    """The daily() function should use the actual hostname when device is not specified."""
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text('{"at": "2026-11-01T10:00:00Z", "task": "t1"}\n')

    now = datetime(2026, 11, 1, 12, 0, 0, tzinfo=timezone.utc)

    def mock_collector(since):
        return ind.collect_coding_runs(path=builder_billing_path, since=since)

    ind.daily(device=None, kind="coding", path=ledger_path, collector=mock_collector, now=now)

    rows = [json.loads(line) for line in ledger_path.read_text().strip().split("\n") if line.strip()]
    assert len(rows) == 1
    # Device should be the hostname, not the constant "coding-paid"
    assert rows[0]["device"] == socket.gethostname()


# ---- Test bar constants ----

def test_bar_constants_defined():
    """The bar constants should be defined and in reasonable ranges."""
    assert 0.90 <= ind.QUALITY_FLOOR_RATIO <= 1.0
    assert 1.0 <= ind.LATENCY_CEILING_RATIO <= 2.0
    assert ind.QUALITY_FLOOR_RATIO == 0.95
    assert ind.LATENCY_CEILING_RATIO == 1.5


# ---- Defect fix: Daily CLI handles UTC timestamp properly ----

def test_daily_keys_each_run_to_its_own_date(ledger_path, builder_billing_path):
    """#1649 review: daily() looked back to yesterday's start and wrote every run to today's row, so yesterday's runs
    were counted again today (about 2x). Each run now lands on the date of its own `at`; yesterday's row is rewritten
    with its complete set, which is idempotent."""
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text(
        '{"at": "2026-11-03T23:59:00Z", "task": "t1"}\n'  # yesterday, after the last daily run
        '{"at": "2026-11-04T00:00:00Z", "task": "t2"}\n'
        '{"at": "2026-11-04T12:00:00Z", "task": "t3"}\n'
    )
    collector = lambda since: ind.collect_coding_runs(path=builder_billing_path, since=since)
    ind.daily(device="mac-a", kind="coding", path=ledger_path, collector=collector,
              now=datetime(2026, 11, 4, 12, 0, 0, tzinfo=timezone.utc))
    rows = {r["date"]: r for r in (json.loads(l) for l in ledger_path.read_text().splitlines() if l.strip())}
    assert rows["2026-11-04"]["paid_runs"] == 2 and rows["2026-11-03"]["paid_runs"] == 1


def test_two_days_of_daily_runs_never_count_a_run_twice(ledger_path, builder_billing_path):
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text('{"at": "2026-11-03T10:00:00Z", "task": "a"}\n{"at": "2026-11-04T10:00:00Z", "task": "b"}\n')
    collector = lambda since: ind.collect_coding_runs(path=builder_billing_path, since=since)
    for day in (3, 4):
        ind.daily(device="mac-a", kind="coding", path=ledger_path, collector=collector,
                  now=datetime(2026, 11, day, 23, 0, 0, tzinfo=timezone.utc))
    rows = [json.loads(l) for l in ledger_path.read_text().splitlines() if l.strip()]
    assert sum(r["paid_runs"] for r in rows) == 2


def test_the_headline_share_dedups_a_run_reported_by_both_macs(ledger_path):
    """#1649 review: report() summed local_runs per row, so one run reported by two Macs counted twice in the share
    while the trend counted it once."""
    base = dict(kind="coding", paid_runs=1, paid_quality=0.9, paid_latency_s=10.0, paid_run_ids=["p1"])
    ind.record_day("mac-a", "2026-11-04", local_runs=2, local_quality=0.95, local_latency_s=5.0,
                   local_run_ids=["l1", "l2"], path=ledger_path, prune_days=None, **base)
    ind.record_day("mac-b", "2026-11-04", local_runs=1, local_quality=0.5, local_latency_s=50.0,
                   local_run_ids=["l1"], path=ledger_path, prune_days=None, **base)
    out = ind.report("coding", days=3650, path=ledger_path)
    trend_local = sum(t["local_runs"] for t in out["trend"])
    assert trend_local == 2
    assert out["share"] == 100           # l1 and l2 counted once each, from the row that first reported them


# ---- Defect fix: Timezone mismatch in timestamp parsing ----

def test_collect_coding_runs_skips_naive_timestamps(builder_billing_path):
    """collect_coding_runs should skip naive timestamps (can't compare with aware since)."""
    builder_billing_path.parent.mkdir(parents=True, exist_ok=True)
    builder_billing_path.write_text(
        '{"at": "2026-11-02T10:00:00Z", "task": "t1"}\n'
        '{"at": "2026-11-03T10:00:00", "task": "t2"}\n'  # Naive (no timezone)
        '{"at": "2026-11-04T10:00:00Z", "task": "t3"}\n'
    )

    since = datetime(2026, 11, 2, 12, 0, 0, tzinfo=timezone.utc)
    runs = ind.collect_coding_runs(path=builder_billing_path, since=since)

    # Should include only t3 (after since). t1 is before since, t2 is naive so skipped.
    assert len(runs) == 1  # Only t3
    assert runs[0].quality is None and runs[0].latency_s is None


# ---- Defect fix: Local quality/latency storage and usage ----

def test_record_day_stores_local_quality_latency(ledger_path):
    """record_day should store and preserve local_quality and local_latency."""
    ind.record_day("mac-a", "2026-11-05", "coding", paid_runs=10, local_runs=5,
                   paid_quality=95.0, paid_latency_s=2.0,
                   local_quality=93.0, local_latency_s=2.5, path=ledger_path)

    rows = [json.loads(line) for line in ledger_path.read_text().strip().split("\n") if line.strip()]
    assert len(rows) == 1
    assert rows[0]["local_quality"] == 93.0
    assert rows[0]["local_latency_s"] == 2.5


# ---- Defect fix: Share is bar-pass share, not usage share ----

def test_share_is_bar_pass_share_not_usage_share(ledger_path):
    """share should be the percentage of local runs meeting the bar, not usage share."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

    # Day 1: 10 paid, 10 local, but local quality is below floor
    ind.record_day("mac-a", "2026-11-05", "coding", paid_runs=10, local_runs=10,
                   paid_quality=95.0, paid_latency_s=2.0,
                   local_quality=90.0, local_latency_s=2.0, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)

    # Usage share would be 10 / (10 + 10) = 50%
    # Bar-pass share: 90.0 < 95.0 * 0.95 = 90.25, so 0 runs pass, share = 0%
    assert result["share"] == 0

    # Day 2: Local runs pass the bar
    ind.record_day("mac-a", "2026-11-06", "coding", paid_runs=10, local_runs=10,
                   paid_quality=95.0, paid_latency_s=2.0,
                   local_quality=96.0, local_latency_s=2.0, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)

    # Day 1: 0 pass / 10 local
    # Day 2: 10 pass / 10 local
    # Total: 10 pass / 20 local = 50%
    assert result["share"] == 50


# ---- Defect fix: Meets bar compares local metrics against baseline ----

def test_report_compares_local_against_baseline(ledger_path):
    """The report should compare local quality/latency against baseline, not baseline against itself."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

    # Set up baseline from paid runs
    ind.record_day("mac-a", "2026-11-05", "coding", paid_runs=10, local_runs=5,
                   paid_quality=95.0, paid_latency_s=2.0,
                   local_quality=96.0, local_latency_s=1.9, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)

    # Local quality p50 = 96.0, baseline = 95.0, floor = 90.25 → passes
    # Local latency p50 = 1.9, baseline = 2.0, ceiling = 3.0 → passes
    assert result["quality"]["meets_bar"] is True
    assert result["latency_s"]["meets_bar"] is True


# ---- Defect fix: Trend is deduplicated by date ----

def test_trend_deduplicated_by_date(ledger_path):
    """Trend should have one entry per date, summing data across devices."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

    # Same date, two devices
    ind.record_day("mac-a", "2026-11-05", "coding", paid_runs=5, local_runs=2,
                   paid_quality=95.0, paid_latency_s=2.0, path=ledger_path)
    ind.record_day("mac-b", "2026-11-05", "coding", paid_runs=3, local_runs=1,
                   paid_quality=95.0, paid_latency_s=2.0, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)

    # Trend should have one entry for 2026-11-05, summing both devices
    assert len(result["trend"]) == 1
    assert result["trend"][0]["date"] == "2026-11-05"
    assert result["trend"][0]["paid_runs"] == 8
    assert result["trend"][0]["local_runs"] == 3


# ---- Defect fix: Trend bar_pass uses local metrics ----

def test_trend_bar_pass_counts_local_runs_meeting_bar(ledger_path):
    """Trend bar_pass should count local runs that meet the bar."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

    # Day 1: 10 local runs, only 5 meet the bar (quality below floor)
    ind.record_day("mac-a", "2026-11-05", "coding", paid_runs=20, local_runs=10,
                   paid_quality=95.0, paid_latency_s=2.0,
                   local_quality=90.0, local_latency_s=2.0, path=ledger_path)

    result = ind.report("coding", days=30, path=ledger_path, now=now)

    assert len(result["trend"]) == 1
    assert result["trend"][0]["bar_pass"] == 0  # 90.0 < 90.25, so 0 pass


# ---- Defect fix: Kind filter logic ----

def test_kind_filter_before_empty_check(ledger_path):
    """Kind filter should run before the empty-rows check; don't return early for other kinds."""
    now = datetime(2026, 11, 10, 12, 0, 0, tzinfo=timezone.utc)

    # Create data for two kinds on same day
    ind.record_day("mac-a", "2026-11-05", "research", paid_runs=5, local_runs=2,
                   paid_quality=95.0, paid_latency_s=2.0, path=ledger_path)
    ind.record_day("mac-a", "2026-11-05", "coding", paid_runs=10, local_runs=3,
                   paid_quality=94.0, paid_latency_s=2.5, path=ledger_path)

    # Report on "review" (which has no rows) should say "no_runs", not "no_baseline"
    result = ind.report("review", days=30, path=ledger_path, now=now)
    assert result["baseline"] == "no_baseline"
    assert result["share"] == "no_runs"
    assert result["trend"] == []

    # Report on "coding" should work normally
    result = ind.report("coding", days=30, path=ledger_path, now=now)
    assert result["baseline"] == "ok"
    assert isinstance(result["share"], int)
    assert len(result["trend"]) == 1
