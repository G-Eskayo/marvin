#!/usr/bin/env python3
"""Tests for the value metrics catalogue and measurement system (marvin#1241).

Coverage: catalogue validation, eligibility logic, measure isolation, watermarking,
publication hand-off, and gap handling.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import value_metrics
import metrics_registry
import ticket_stages

_REAL_WATERMARK = value_metrics._WATERMARK_FILE


@pytest.fixture(autouse=True)
def _sandbox(tmp_path, monkeypatch):
    """No test reads or writes the host's state: the after-merge watermark, the metric snapshots, the ticket stages
    and the inbox all point into this test's own folder (review finding: two hand-off tests used the real watermark,
    so a real one could no-op them and each run moved production idempotency state). A test may patch these again."""
    box = tmp_path / "_sandbox"
    monkeypatch.setattr(value_metrics, "_WATERMARK_FILE", box / "watermark.json")
    monkeypatch.setattr(metrics_registry, "METRICS_DIR", box / "metrics")
    monkeypatch.setattr(ticket_stages, "STAGES_DIR", box / "ticket-stages")
    added = []
    monkeypatch.setattr(value_metrics.inbox, "add", lambda pile, item, *a, **k: added.append((pile, item)) or ({}, True))
    return box


def test_the_sandbox_keeps_every_test_off_the_hosts_files(_sandbox):
    assert value_metrics._WATERMARK_FILE != _REAL_WATERMARK
    assert _sandbox in value_metrics._WATERMARK_FILE.parents
    assert _sandbox in metrics_registry.METRICS_DIR.parents and _sandbox in ticket_stages.STAGES_DIR.parents


class TestCatalogueValidation:
    def test_validate_catalogue_accepts_real_catalogue(self):
        """The real catalogue passes validation."""
        value_metrics.validate_catalogue()

    def test_validate_catalogue_rejects_missing_direction(self, tmp_path, monkeypatch):
        """Missing direction field raises with a clear error."""
        bad = [
            {
                "name": "bad-metric",
                "meaning": "test",
                "unit": "count",
                "source": "local",
                "trigger": "nightly",
                "evidence_scope": "30 days",
            }
        ]
        monkeypatch.setattr(value_metrics, "CATALOGUE", bad)
        with pytest.raises(ValueError, match="direction"):
            value_metrics.validate_catalogue()

    def test_validate_catalogue_rejects_missing_source(self, tmp_path, monkeypatch):
        """Missing source field raises with a clear error."""
        bad = [
            {
                "name": "bad-metric",
                "meaning": "test",
                "unit": "count",
                "direction": "up",
                "trigger": "nightly",
                "evidence_scope": "30 days",
            }
        ]
        monkeypatch.setattr(value_metrics, "CATALOGUE", bad)
        with pytest.raises(ValueError, match="source"):
            value_metrics.validate_catalogue()

    def test_validate_catalogue_rejects_bad_direction(self, tmp_path, monkeypatch):
        """Invalid direction value raises with a clear error."""
        bad = [
            {
                "name": "bad-metric",
                "meaning": "test",
                "unit": "count",
                "direction": "sideways",
                "source": "local",
                "trigger": "nightly",
                "evidence_scope": "30 days",
            }
        ]
        monkeypatch.setattr(value_metrics, "CATALOGUE", bad)
        with pytest.raises(ValueError, match="direction"):
            value_metrics.validate_catalogue()


class TestWindowDirection:
    def test_window_direction_rising_trend(self):
        """An upward trend returns 'up' (literal direction)."""
        points = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        assert value_metrics.window_direction(points, k=5, higher_is_better=True) == "up"

    def test_window_direction_falling_trend(self):
        """A downward trend returns 'down' (literal direction)."""
        points = [10, 9, 8, 7, 6, 5, 4, 3, 2, 1]
        assert value_metrics.window_direction(points, k=5, higher_is_better=False) == "down"

    def test_window_direction_noisy_metric(self):
        """A noisy metric with disagreement between last-k and earlier-k is detected correctly."""
        points = [1, 2, 3, 4, 5, 10, 9, 8, 7, 6]
        result = value_metrics.window_direction(points, k=3, higher_is_better=True)
        assert result == "down"

    def test_window_direction_stable_metric(self):
        """A stable metric (both windows similar) returns 'stable'."""
        points = [5, 5, 5, 5, 5, 5, 5, 5, 5, 5]
        assert value_metrics.window_direction(points, k=5, higher_is_better=True) == "stable"

    def test_window_direction_too_few_points(self):
        """With fewer than 2*k points, function still works (no crash)."""
        points = [1, 2]
        result = value_metrics.window_direction(points, k=5, higher_is_better=True)
        assert result in ("up", "down", "stable")


class TestIsPublicEligible:
    def test_single_snapshot_never_eligible(self):
        """A metric with only one snapshot is not eligible."""
        history = [
            {
                "timestamp": "2026-12-01T10:00:00+00:00",
                "metrics": {"test-metric": {"value": 100, "higher_is_better": True}},
            }
        ]
        assert not value_metrics.is_public_eligible("test-metric", history)

    def test_single_trigger_event_never_eligible(self):
        """Enough snapshots over enough days, but from too few trigger events: only the trigger rule can refuse it.
        (The old version spanned 4 hours, so the 7-day rule refused it first and the trigger rule was never tested.)"""
        base = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)
        # 5 snapshots, span 8 days, but only 2 trigger events (two dates): the bar is 5 / 7 / 3
        stamps = [base + timedelta(minutes=i) for i in range(4)] + [base + timedelta(days=8)]
        history = [{"timestamp": t.isoformat(), "metrics": {"test-metric": {"value": 100 + i}}} for i, t in enumerate(stamps)]
        assert len(history) >= value_metrics.EVIDENCE_BAR_SNAPSHOTS
        assert not value_metrics.is_public_eligible("test-metric", history)
        # Control: the same history with one more trigger event in between is eligible
        history[1]["timestamp"] = (base + timedelta(days=4)).isoformat()
        assert value_metrics.is_public_eligible("test-metric", history)

    def test_the_span_rule_alone_refuses_a_short_history(self):
        base = datetime(2026, 12, 1, 9, 0, 0, tzinfo=timezone.utc)
        history = [{"timestamp": (base + timedelta(days=d)).isoformat(), "metrics": {"m": {"value": d}}} for d in (0, 1, 2, 3, 6)]
        assert not value_metrics.is_public_eligible("m", history)  # 5 snapshots, 5 trigger events, span 6 days
        history[-1]["timestamp"] = (base + timedelta(days=7)).isoformat()
        assert value_metrics.is_public_eligible("m", history)  # span exactly 7 days

    def test_enough_snapshots_enough_days_enough_triggers_eligible(self):
        """With threshold A (5 snapshots, 7 days, 3 triggers), eligibility is granted."""
        base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
        history = [
            {
                "timestamp": (base + timedelta(days=i)).isoformat(),
                "metrics": {"test-metric": {"value": 100 + i, "higher_is_better": True}},
            }
            for i in range(10)
        ]
        assert value_metrics.is_public_eligible("test-metric", history)

    def test_metric_with_gaps_still_eligible(self):
        """Gaps (None values) don't disqualify; they're just skipped."""
        base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
        history = [
            {
                "timestamp": (base + timedelta(days=i)).isoformat(),
                "metrics": {
                    "test-metric": {"value": 100 + i if i % 2 == 0 else None, "higher_is_better": True}
                },
            }
            for i in range(10)
        ]
        assert value_metrics.is_public_eligible("test-metric", history)

    def test_empty_history_not_eligible(self):
        """Empty history is never eligible."""
        assert not value_metrics.is_public_eligible("test-metric", [])


class TestMeasureAndRecord:
    def test_measure_and_record_appends_snapshot(self, tmp_path, monkeypatch):
        """measure_and_record appends a snapshot to metrics_registry."""
        metrics_dir = tmp_path / "metrics"
        monkeypatch.setattr(metrics_registry, "METRICS_DIR", metrics_dir)

        def dummy_measure():
            return 42.0

        monkeypatch.setattr(value_metrics, "MEASURES", {"test": dummy_measure})
        catalogue_entry = {
            "name": "test",
            "meaning": "test metric",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "nightly",
            "evidence_scope": "30 days",
        }

        value_metrics.measure_and_record("test", catalogue_entry=catalogue_entry)
        snapshots = metrics_registry._load_snapshots("value-metrics")
        assert len(snapshots) >= 1
        assert snapshots[-1]["metrics"]["test"]["value"] == 42.0

    def test_measure_and_record_rejects_nan(self, tmp_path, monkeypatch):
        """measure_and_record rejects NaN values and records a gap."""
        metrics_dir = tmp_path / "metrics"
        monkeypatch.setattr(metrics_registry, "METRICS_DIR", metrics_dir)

        def bad_measure():
            return float("nan")

        monkeypatch.setattr(value_metrics, "MEASURES", {"test": bad_measure})
        catalogue_entry = {
            "name": "test",
            "meaning": "test metric",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "nightly",
            "evidence_scope": "30 days",
        }

        value_metrics.measure_and_record("test", catalogue_entry=catalogue_entry)
        snapshots = metrics_registry._load_snapshots("value-metrics")
        assert len(snapshots) >= 1
        assert snapshots[-1]["metrics"]["test"]["value"] is None
        assert "gap" in snapshots[-1]["metrics"]["test"]

    def test_measure_and_record_isolation(self, tmp_path, monkeypatch):
        """measure_and_record isolation: one metric failure doesn't crash other measurements."""
        metrics_dir = tmp_path / "metrics"
        monkeypatch.setattr(metrics_registry, "METRICS_DIR", metrics_dir)

        call_count = 0

        def good_measure():
            return 42.0

        def bad_measure():
            raise ValueError("intentional failure")

        monkeypatch.setattr(
            value_metrics,
            "MEASURES",
            {"good": good_measure, "bad": bad_measure},
        )

        good_entry = {
            "name": "good",
            "meaning": "good metric",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "nightly",
            "evidence_scope": "30 days",
        }
        bad_entry = {
            "name": "bad",
            "meaning": "bad metric",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "nightly",
            "evidence_scope": "30 days",
        }

        value_metrics.measure_and_record("bad", catalogue_entry=bad_entry)
        value_metrics.measure_and_record("good", catalogue_entry=good_entry)

        snapshots = metrics_registry._load_snapshots("value-metrics")
        assert any(s["metrics"].get("good", {}).get("value") == 42.0 for s in snapshots)
        assert any(s["metrics"].get("bad", {}).get("value") is None for s in snapshots)


class TestAfterMergeIdempotency:
    def test_after_merge_watermark_prevents_double_runs(self, tmp_path, monkeypatch):
        """after_merge() with same watermark is a no-op (second run doesn't re-emit)."""
        import machine_profile

        metrics_dir = tmp_path / "metrics"
        states_dir = tmp_path / "ticket-stages"
        monkeypatch.setattr(metrics_registry, "METRICS_DIR", metrics_dir)
        monkeypatch.setattr(ticket_stages, "STAGES_DIR", states_dir)
        monkeypatch.setattr(value_metrics, "_WATERMARK_FILE", tmp_path / "watermark.json")
        monkeypatch.setattr(machine_profile, "machine_label", lambda: "test-machine")

        def measure():
            return 42.0

        monkeypatch.setattr(value_metrics, "MEASURES", {"test": measure})

        catalogue_entry = {
            "name": "test",
            "meaning": "test",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "on-merge",
            "evidence_scope": "30 days",
        }

        monkeypatch.setattr(value_metrics, "CATALOGUE", [catalogue_entry])
        value_metrics.validate_catalogue()

        base_time = datetime(2026, 12, 1, 10, 0, 0, tzinfo=timezone.utc)
        base_ts = base_time.isoformat()

        done_event = {
            "ticket": "1",
            "stage": "done",
            "status": "passed",
            "timestamp": base_ts,
        }

        monkeypatch.setattr(ticket_stages, "list_tracked_tickets", lambda: ["1"])
        monkeypatch.setattr(ticket_stages, "read_stages", lambda t: [done_event])

        inbox_calls = []

        def mock_inbox_add(pile, item):
            inbox_calls.append((pile, item))

        monkeypatch.setattr(value_metrics.inbox, "add", mock_inbox_add)

        value_metrics.after_merge(now=base_time)
        first_snapshots = metrics_registry._load_snapshots("value-metrics")
        first_calls = len(inbox_calls)

        value_metrics.after_merge(now=base_time)
        second_snapshots = metrics_registry._load_snapshots("value-metrics")
        second_calls = len(inbox_calls)

        assert len(first_snapshots) >= 1, "First run should write a snapshot"
        assert len(second_snapshots) == len(first_snapshots), "Second run should not write new snapshots"
        assert second_calls == first_calls, "Second run should not emit new inbox items"
        watermark_data = json.loads((tmp_path / "watermark.json").read_text())
        assert watermark_data["last_done_timestamp"] == base_ts


class TestPublicEligibleHandOff:
    def test_eligible_metric_emits_inbox_once_per_change(self, tmp_path, monkeypatch):
        """An eligible metric that changes emits to inbox once (uses compare())."""
        import machine_profile

        metrics_dir = tmp_path / "metrics"
        states_dir = tmp_path / "ticket-stages"
        monkeypatch.setattr(metrics_registry, "METRICS_DIR", metrics_dir)
        monkeypatch.setattr(ticket_stages, "STAGES_DIR", states_dir)
        monkeypatch.setattr(machine_profile, "machine_label", lambda: "test-machine")

        def measure():
            return 42.0

        monkeypatch.setattr(value_metrics, "MEASURES", {"test": measure})

        catalogue_entry = {
            "name": "test",
            "meaning": "test",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "on-merge",
            "evidence_scope": "30 days",
        }

        monkeypatch.setattr(value_metrics, "CATALOGUE", [catalogue_entry])

        base = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
        history = [
            {
                "timestamp": (base + timedelta(days=i)).isoformat(),
                "metrics": {"test": {"value": 100.0 + i, "higher_is_better": True}},
            }
            for i in range(10)
        ]
        metrics_dir.mkdir(parents=True, exist_ok=True)
        (metrics_dir / "value-metrics.test-machine.json").write_text(json.dumps(history))

        monkeypatch.setattr(ticket_stages, "list_tracked_tickets", lambda: [])

        inbox_calls = []

        def mock_inbox_add(pile, item):
            inbox_calls.append((pile, item))

        monkeypatch.setattr(value_metrics.inbox, "add", mock_inbox_add)

        def mock_is_eligible(*args, **kwargs):
            return True

        monkeypatch.setattr(value_metrics, "is_public_eligible", mock_is_eligible)

        value_metrics.after_merge()

        assert len([c for c in inbox_calls if c[0] == "public-metrics"]) >= 1

    def test_ineligible_metric_does_not_emit(self, tmp_path, monkeypatch):
        """An ineligible metric doesn't emit to inbox."""
        import machine_profile

        metrics_dir = tmp_path / "metrics"
        states_dir = tmp_path / "ticket-stages"
        monkeypatch.setattr(metrics_registry, "METRICS_DIR", metrics_dir)
        monkeypatch.setattr(ticket_stages, "STAGES_DIR", states_dir)
        monkeypatch.setattr(machine_profile, "machine_label", lambda: "test-machine")

        def measure():
            return 42.0

        monkeypatch.setattr(value_metrics, "MEASURES", {"test": measure})

        catalogue_entry = {
            "name": "test",
            "meaning": "test",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "on-merge",
            "evidence_scope": "30 days",
        }

        monkeypatch.setattr(value_metrics, "CATALOGUE", [catalogue_entry])

        monkeypatch.setattr(ticket_stages, "list_tracked_tickets", lambda: [])

        inbox_calls = []

        def mock_inbox_add(pile, item):
            inbox_calls.append((pile, item))

        monkeypatch.setattr(value_metrics.inbox, "add", mock_inbox_add)

        def mock_is_eligible(*args, **kwargs):
            return False

        monkeypatch.setattr(value_metrics, "is_public_eligible", mock_is_eligible)

        value_metrics.after_merge()

        assert len([c for c in inbox_calls if c[0] == "public-metrics"]) == 0


class TestGapHandling:
    def test_gap_marked_not_zero(self, tmp_path, monkeypatch):
        """A measured value that is None/gap is recorded as None, never 0."""
        metrics_dir = tmp_path / "metrics"
        monkeypatch.setattr(metrics_registry, "METRICS_DIR", metrics_dir)

        def measure():
            raise OSError("source not ready")

        monkeypatch.setattr(value_metrics, "MEASURES", {"test": measure})

        catalogue_entry = {
            "name": "test",
            "meaning": "test",
            "unit": "count",
            "direction": "up",
            "source": "test",
            "trigger": "nightly",
            "evidence_scope": "30 days",
        }

        value_metrics.measure_and_record("test", catalogue_entry=catalogue_entry)
        snapshots = metrics_registry._load_snapshots("value-metrics")
        last = snapshots[-1]["metrics"]["test"]
        assert last["value"] is None
        assert "gap" in last


# ── the measures themselves, on made-up stage files (never the host's) ────────────────────────────────────────────

def _stages(monkeypatch, by_ticket):
    monkeypatch.setattr(value_metrics.ticket_stages, "list_tracked_tickets", lambda *a, **k: list(by_ticket))
    monkeypatch.setattr(value_metrics.ticket_stages, "read_stages", lambda t, *a, **k: by_ticket[t])


def _ev(stage, status="ok", ts="2026-12-01T00:00:00+00:00"):
    return {"stage": stage, "status": status, "timestamp": ts}


def test_send_back_rate_counts_a_failed_verify_on_a_finished_ticket_only(monkeypatch):
    _stages(monkeypatch, {
        1: [_ev("claimed"), _ev("verifying", "failed"), _ev("done")],    # sent back, then finished
        2: [_ev("claimed"), _ev("verifying", "ok"), _ev("done")],        # clean
        3: [_ev("claimed"), _ev("building", "failed"), _ev("done")],     # a failure, but not a send-back
        4: [_ev("claimed"), _ev("verifying", "failed")],                 # not finished: not counted at all
    })
    assert value_metrics.MEASURES["send-back-rate"]() == pytest.approx(100 / 3)


def test_tests_on_main_is_all_or_nothing(tmp_path, monkeypatch):
    f = tmp_path / "main-health.json"
    monkeypatch.setattr(value_metrics, "MAIN_HEALTH_STATE", f)
    f.write_text('{"ok": true}')
    assert value_metrics._tests_on_main_pass_rate() == 100.0
    f.write_text('{"ok": false}')
    assert value_metrics._tests_on_main_pass_rate() == 0.0
    f.write_text('{}')
    with pytest.raises(ValueError):
        value_metrics._tests_on_main_pass_rate()


def test_an_unknown_metric_is_refused_by_name():
    with pytest.raises(ValueError, match="unknown metric: no-such-metric"):
        value_metrics.measure_and_record("no-such-metric")


def test_after_merge_keeps_the_newest_done_time_as_its_watermark(monkeypatch):
    _stages(monkeypatch, {
        1: [_ev("done", ts="2026-12-03T00:00:00+00:00")],
        2: [_ev("done", ts="2026-12-09T00:00:00+00:00")],
        3: [_ev("done", ts="2026-12-05T00:00:00+00:00")],
    })
    monkeypatch.setattr(value_metrics, "measure_and_record", lambda *a, **k: None)
    value_metrics.after_merge()
    assert value_metrics._read_watermark() == "2026-12-09T00:00:00+00:00"
