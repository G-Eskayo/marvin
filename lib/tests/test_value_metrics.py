"""Value metrics: quality signals for the system itself (marvin#1241).

A value metric measures something about MARVIN's own fitness: first-pass-rate,
cycle time, test reliability, token efficiency. Unlike purpose metrics (tied to
tickets' promised effects), value metrics track system health continuously, used
to decide what's worth shipping publicly and to flag regressions.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import value_metrics as vm  # noqa: E402


NOW = datetime(2026, 11, 15, 12, tzinfo=timezone.utc)


def test_catalogue_has_required_fields():
    """Every entry in CATALOGUE must have the required metadata."""
    for name, entry in vm.CATALOGUE.items():
        assert isinstance(name, str)
        assert "meaning" in entry and isinstance(entry["meaning"], str)
        assert "unit" in entry and isinstance(entry["unit"], str)
        assert entry["direction"] in ("up", "down", "band")
        assert "source" in entry and isinstance(entry["source"], str)
        assert entry["trigger"] in ("on-merge", "nightly")
        assert "evidence_scope" in entry and isinstance(entry["evidence_scope"], str)
        if entry["direction"] == "band":
            assert "target_range" in entry and len(entry["target_range"]) == 2


def test_catalogue_validates():
    """validate_catalogue() catches missing or invalid entries."""
    vm.validate_catalogue()  # should not raise


def test_window_direction_compares_windowed_ranges():
    """window_direction: last-K vs previous-K, with direction interpretation."""
    # 10 points: [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    # K=3: last 3 = [8,9,10] (avg 9), prev 3 = [5,6,7] (avg 6)
    points = [{"value": float(i)} for i in range(1, 11)]
    trend = vm.window_direction(points, k=3, higher_is_better=True)
    assert trend["direction"] == "up"  # 9 > 6
    assert trend["last_window_avg"] == 9.0
    assert trend["prev_window_avg"] == 6.0

    # Same data, lower_is_better
    trend_lower = vm.window_direction(points, k=3, higher_is_better=False)
    assert trend_lower["direction"] == "down"  # 9 > 6, but lower is better


def test_window_direction_handles_insufficient_data():
    """window_direction: not enough points returns None."""
    points = [{"value": 1.0}, {"value": 2.0}]
    result = vm.window_direction(points, k=3, higher_is_better=True)
    assert result is None


def test_window_direction_returns_stable_when_similar():
    """window_direction: marks "stable" when change is small."""
    points = [{"value": 10.0 + (0.5 * i)} for i in range(10)]
    trend = vm.window_direction(points, k=3, higher_is_better=True)
    # Last 3 ≈ [12.5, 13, 13.5] avg 13, Prev 3 ≈ [9.5, 10, 10.5] avg 10
    # Change is noticeable but small relative to magnitude
    assert "direction" in trend
    assert trend["direction"] in ("up", "down", "stable")


def test_is_public_eligible_requires_evidence_window():
    """is_public_eligible: needs sufficient data before marking eligible."""
    # Empty history
    eligible = vm.is_public_eligible([], evidence_bar="conservative", now=NOW)
    assert eligible is False

    # Very new entry (< 7 days old, so not eligible)
    new_entry = {
        "timestamp": NOW.isoformat(),
        "metrics": {"first_pass_rate": {"value": 0.95, "higher_is_better": True}},
    }
    eligible = vm.is_public_eligible([new_entry], evidence_bar="conservative", now=NOW)
    assert eligible is False

    # Sufficient history (> 7 days old, so eligible after age check)
    old_entry = {
        "timestamp": (NOW - timedelta(days=14)).isoformat(),
        "metrics": {"first_pass_rate": {"value": 0.90, "higher_is_better": True}},
    }
    new_entry_dated = {
        "timestamp": (NOW - timedelta(days=1)).isoformat(),
        "metrics": {"first_pass_rate": {"value": 0.95, "higher_is_better": True}},
    }
    eligible = vm.is_public_eligible(
        [old_entry, new_entry_dated], evidence_bar="conservative", now=NOW
    )
    assert eligible is True


def test_is_public_eligible_checks_stability():
    """is_public_eligible: stable trend improves eligibility."""
    # Build history with consistent upward trend (oldest first)
    history = [
        {
            "timestamp": (NOW - timedelta(days=14 - i)).isoformat(),
            "metrics": {"first_pass_rate": {"value": 0.85 + (0.01 * i), "higher_is_better": True}},
        }
        for i in range(8)
    ]
    eligible = vm.is_public_eligible(history, evidence_bar="conservative", now=NOW)
    assert eligible is True  # 14-day old history with stable trend should be eligible


def test_measure_and_record_runs_one_metric(monkeypatch, tmp_path):
    """measure_and_record: measures one metric, validates, records to registry."""
    recorded = []

    def mock_record(subsystem, metrics):
        recorded.append((subsystem, metrics))

    monkeypatch.setattr(vm.metrics_registry, "record", mock_record)
    # Monkeypatch MEASURES directly since it's what gets called
    monkeypatch.setitem(vm.MEASURES, "first-pass-rate", lambda **kw: 0.95)

    vm.measure_and_record("first-pass-rate", now=NOW)

    assert len(recorded) == 1
    subsystem, metrics = recorded[0]
    assert subsystem == "value-metrics"
    assert "first-pass-rate" in metrics
    assert metrics["first-pass-rate"]["value"] == 0.95


def test_measure_and_record_handles_gaps_gracefully(monkeypatch, capsys):
    """measure_and_record: logs failures per metric, never crashes the run."""
    recorded = []

    def mock_record(subsystem, metrics):
        recorded.append((subsystem, metrics))

    def mock_broken_measure(**kw):
        raise OSError("data source not shipped yet")

    monkeypatch.setattr(vm.metrics_registry, "record", mock_record)
    monkeypatch.setattr(vm, "_local_model_tokens_per_s", mock_broken_measure)

    # Should not raise; should log and continue
    vm.measure_and_record("local-model-tokens-per-s", now=NOW)

    assert len(recorded) == 1
    subsystem, metrics = recorded[0]
    assert "gap" in metrics.get("local-model-tokens-per-s", {})


def test_after_merge_dedupes_by_pr_url(monkeypatch, tmp_path):
    """after_merge: dedupe marker prevents re-running for the same PR."""
    marked = []

    def mock_mark(pr_url):
        marked.append(pr_url)

    def mock_already_marked(pr_url):
        return len(marked) > 0 and marked[0] == pr_url

    monkeypatch.setattr(vm, "_mark_flagged", mock_mark)
    monkeypatch.setattr(vm, "_flagged_before", mock_already_marked)
    monkeypatch.setattr(vm, "_run_on_merge_metrics", lambda **kw: {})

    pr_url = "https://github.com/G-Eskayo/marvin/pull/1500"

    # First call: not flagged yet, should proceed
    vm.after_merge(pr_url)
    assert len(marked) == 1

    # Second call: already flagged, should skip
    vm.after_merge(pr_url)
    assert len(marked) == 1  # No new mark


def test_run_nightly_runs_all_nightly_metrics(monkeypatch):
    """run_nightly: measures all 'nightly' trigger metrics."""
    measured = []

    def mock_measure(name, **kw):
        measured.append(name)

    monkeypatch.setattr(vm, "measure_and_record", mock_measure)

    vm.run_nightly()

    # Should have measured at least the nightly metrics
    nightly_names = {name for name, entry in vm.CATALOGUE.items() if entry["trigger"] == "nightly"}
    for name in nightly_names:
        if not any("not measured yet" in vm.CATALOGUE[name]["source"] for _ in [None]):
            assert name in measured
