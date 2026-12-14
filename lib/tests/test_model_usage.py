"""lib/model_usage.py: model usage and cost analysis."""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import model_usage as mu  # noqa: E402
import independence  # noqa: E402


def test_canonical_model_groups_renamed_ids():
    assert mu.canonical_model("claude-haiku-4-5") == "claude-haiku-4-5"
    assert mu.canonical_model("claude-haiku") == "claude-haiku-4-5"
    assert mu.canonical_model("claude-sonnet") == "claude-sonnet-5-5"
    assert mu.canonical_model("claude-sonnet-5-5") == "claude-sonnet-5-5"
    assert mu.canonical_model("claude-opus") == "claude-opus-5-5"
    assert mu.canonical_model("claude-opus-5-5") == "claude-opus-5-5"
    assert mu.canonical_model("?") == "unknown"
    assert mu.canonical_model("") == "unknown"


def test_usage_by_model_aggregates_by_kind_and_model():
    rows = [
        {"day": "2026-10-05", "kind": "coding", "model": "claude-sonnet", "output": 100, "messages": 10},
        {"day": "2026-10-05", "kind": "coding", "model": "claude-sonnet", "output": 200, "messages": 5},
        {"day": "2026-10-05", "kind": "coding", "model": "claude-haiku", "output": 50, "messages": 20},
        {"day": "2026-10-05", "kind": "research", "model": "claude-opus", "output": 1000, "messages": 2},
    ]
    result = mu.usage_by_model(rows, days=30, end="2026-10-05")
    assert result["coding"]["claude-sonnet-5-5"]["output"] == 300
    assert result["coding"]["claude-sonnet-5-5"]["messages"] == 15
    assert result["coding"]["claude-haiku-4-5"]["output"] == 50
    assert result["coding"]["claude-haiku-4-5"]["messages"] == 20
    assert result["research"]["claude-opus-5-5"]["output"] == 1000
    assert result["research"]["claude-opus-5-5"]["messages"] == 2


def test_usage_by_model_computes_share():
    rows = [
        {"day": "2026-10-05", "kind": "coding", "model": "claude-sonnet", "output": 300, "messages": 15},
        {"day": "2026-10-05", "kind": "coding", "model": "claude-haiku", "output": 50, "messages": 20},
    ]
    result = mu.usage_by_model(rows, days=30, end="2026-10-05")
    total = 300 + 50
    assert result["coding"]["claude-sonnet-5-5"]["share"] == 300 / total
    assert result["coding"]["claude-haiku-4-5"]["share"] == 50 / total


def test_usage_by_model_filters_by_date_window():
    rows = [
        {"day": "2026-10-01", "kind": "coding", "model": "claude-sonnet", "output": 100, "messages": 10},
        {"day": "2026-10-05", "kind": "coding", "model": "claude-sonnet", "output": 200, "messages": 5},
        {"day": "2026-10-10", "kind": "coding", "model": "claude-sonnet", "output": 50, "messages": 2},
    ]
    result = mu.usage_by_model(rows, days=7, end="2026-10-08")
    # Window: 2026-10-02 to 2026-10-08 (7 days), so includes only 10-05, not 10-01 and 10-10
    assert result["coding"]["claude-sonnet-5-5"]["output"] == 200
    assert result["coding"]["claude-sonnet-5-5"]["messages"] == 5


def test_quality_for_kind_returns_not_measured_when_baseline_not_ok():
    report_no_baseline = {
        "baseline": "no_baseline",
        "share": "no_runs",
        "quality": {"p50": None, "meets_bar": None},
        "latency_s": {"p50": None, "meets_bar": None},
    }
    result = mu.quality_for_kind("coding", independence_report=report_no_baseline)
    assert result["baseline"] == "no_baseline"
    assert result["share"] == "not measured"


def test_quality_for_kind_returns_quality_when_baseline_ok():
    report_ok = {
        "baseline": "ok",
        "share": 95,
        "quality": {"p50": 95.0, "meets_bar": True},
        "latency_s": {"p50": 2.1, "meets_bar": True},
    }
    result = mu.quality_for_kind("coding", independence_report=report_ok)
    assert result["baseline"] == "ok"
    assert result["share"] == 95
    assert result["quality_p50"] == 95.0
    assert result["latency_p50"] == 2.1


def test_quality_for_kind_rejects_unknown_kind():
    result = mu.quality_for_kind("unknown-kind")
    assert result["baseline"] == "unknown"
    assert result["share"] == "not measured"


def test_join_combines_usage_and_quality():
    usage = {
        "coding": {
            "claude-sonnet-5-5": {"output": 300, "messages": 15, "share": 0.75},
            "claude-haiku-4-5": {"output": 100, "messages": 50, "share": 0.25},
        }
    }
    quality = {
        "coding": {
            "baseline": "ok",
            "share": 95,
            "quality_p50": 95.0,
            "latency_p50": 2.1,
        }
    }
    cells = mu.join(usage, quality, min_sample=20)
    assert len(cells) == 2
    sonnet_cell = next(c for c in cells if c["model"] == "claude-sonnet-5-5")
    assert sonnet_cell["kind"] == "coding"
    assert sonnet_cell["output"] == 300
    assert sonnet_cell["messages"] == 15
    assert sonnet_cell["share"] == 0.75
    assert sonnet_cell["quality_baseline"] == "ok"
    assert sonnet_cell["quality_share"] == 95
    assert sonnet_cell["sample_sufficient"] is False  # 15 < 20
    haiku_cell = next(c for c in cells if c["model"] == "claude-haiku-4-5")
    assert haiku_cell["sample_sufficient"] is True  # 50 >= 20


def test_join_handles_missing_quality():
    usage = {
        "coding": {
            "claude-sonnet-5-5": {"output": 300, "messages": 15, "share": 0.75},
        }
    }
    quality = {}
    cells = mu.join(usage, quality, min_sample=20)
    assert len(cells) == 1
    assert cells[0]["quality_baseline"] == "unknown"
    assert cells[0]["quality_share"] is None


def test_candidate_moves_empty_when_no_per_model_quality():
    # Currently, candidate_moves returns empty because independence only provides kind-level quality
    cells = [
        {
            "kind": "coding",
            "model": "claude-haiku-4-5",
            "messages": 50,
            "sample_sufficient": True,
        },
        {
            "kind": "coding",
            "model": "claude-sonnet-5-5",
            "messages": 100,
            "sample_sufficient": True,
        },
    ]
    moves = mu.candidate_moves(cells, min_sample=20)
    assert moves == []


def test_candidate_moves_with_synthetic_per_model_quality():
    # Stub currently returns [] because independence only provides kind-level quality, not per-model.
    # This test verifies the stub behavior, ready for #875's per-model adapters.
    cells = [
        {
            "kind": "coding",
            "model": "claude-haiku-4-5",
            "messages": 50,
            "sample_sufficient": True,
        },
        {
            "kind": "coding",
            "model": "claude-sonnet-5-5",
            "messages": 100,
            "sample_sufficient": True,
        },
    ]
    moves = mu.candidate_moves(cells, min_sample=20)
    # Stub returns empty; when per-model quality is added, this test should be updated
    # to verify that haiku is flagged as a candidate move vs sonnet (cheaper with same quality)
    assert moves == []


def test_report_reads_cross_machine_merged_usage(monkeypatch):
    # Stub independence.report to avoid calling real ledger
    def mock_independence_report(kind):
        return {"baseline": "ok", "share": 95, "quality": {"p50": 95.0}, "latency_s": {"p50": 2.1}}

    monkeypatch.setattr(independence, "report", mock_independence_report)

    # Synthetic usage_report from two machines
    synthetic_report = {
        "machines": [
            {
                "machine": "mac-mini-1",
                "tokens": {
                    "rows": [
                        {"day": "2026-10-05", "kind": "coding", "model": "claude-sonnet-5-5", "output": 100, "messages": 10},
                    ]
                }
            },
            {
                "machine": "mac-pro-1",
                "tokens": {
                    "rows": [
                        {"day": "2026-10-05", "kind": "coding", "model": "claude-sonnet-5-5", "output": 200, "messages": 5},
                    ]
                }
            },
        ]
    }
    result = mu.report(days=30, min_sample=20, usage_report=synthetic_report, end="2026-10-05")
    assert "generated_at" in result
    assert result["days"] == 30
    assert result["min_sample"] == 20
    assert "usage" in result
    assert "quality" in result
    assert "cells" in result
    assert "candidate_moves" in result
    # Both machines' rows should be merged
    assert result["usage"]["coding"]["claude-sonnet-5-5"]["output"] == 300
    assert result["usage"]["coding"]["claude-sonnet-5-5"]["messages"] == 15


def test_report_includes_all_independence_kinds(monkeypatch):
    # Stub independence.report to avoid calling real ledger
    def mock_independence_report(kind):
        return {"baseline": "ok", "share": 95, "quality": {"p50": 95.0}, "latency_s": {"p50": 2.1}}

    monkeypatch.setattr(independence, "report", mock_independence_report)

    synthetic_report = {
        "machines": [
            {
                "machine": "mac-mini-1",
                "tokens": {"rows": []}
            }
        ]
    }
    result = mu.report(usage_report=synthetic_report, end="2026-10-05")
    # Should include quality for all KINDS even if no usage
    for kind in independence.KINDS:
        assert kind in result["quality"]


def test_cell_has_all_required_fields():
    usage = {
        "coding": {
            "claude-sonnet-5-5": {"output": 1000, "messages": 25, "share": 1.0},
        }
    }
    quality = {
        "coding": {
            "baseline": "ok",
            "share": 95,
            "quality_p50": 95.0,
            "latency_p50": 2.1,
        }
    }
    cells = mu.join(usage, quality, min_sample=20)
    assert len(cells) == 1
    cell = cells[0]
    required_fields = ["kind", "model", "output", "messages", "share", "quality_baseline", "quality_share", "sample_sufficient"]
    for field in required_fields:
        assert field in cell, f"Missing field: {field}"


def test_canonical_model_keeps_distinct_generations_apart():
    # Test #3: genuinely different model IDs must stay apart
    assert mu.canonical_model("claude-haiku-4-5") == "claude-haiku-4-5"
    assert mu.canonical_model("claude-haiku-5-5") == "claude-haiku-5-5"
    assert mu.canonical_model("claude-sonnet-4-20250514") == "claude-sonnet-4-20250514"
    assert mu.canonical_model("claude-sonnet-5-5") == "claude-sonnet-5-5"
    assert mu.canonical_model("claude-opus-4-20250805") == "claude-opus-4-20250805"
    assert mu.canonical_model("claude-opus-5-5") == "claude-opus-5-5"


def test_usage_by_model_skips_malformed_rows():
    # Rows with non-numeric output/messages, negative counts, or missing days should be skipped
    rows = [
        {"day": "2026-10-05", "kind": "coding", "model": "claude-sonnet", "output": 100, "messages": 10},
        {"day": "2026-10-05", "kind": "coding", "model": "claude-haiku", "output": "not-a-number", "messages": 5},
        {"day": "2026-10-05", "kind": "coding", "model": "claude-opus", "output": 50, "messages": "also-not-a-number"},
        {"day": "2026-10-05", "kind": "research", "model": "claude-sonnet", "output": -100, "messages": 5},
        {"kind": "research", "model": "claude-sonnet", "output": 200, "messages": 5},
    ]
    result = mu.usage_by_model(rows, days=30, end="2026-10-05")
    # Only the first row (100 output, 10 messages) should be included
    assert "coding" in result
    assert "claude-sonnet-5-5" in result["coding"]
    assert result["coding"]["claude-sonnet-5-5"]["output"] == 100
    assert result["coding"]["claude-sonnet-5-5"]["messages"] == 10
    # Malformed rows should not appear
    assert "haiku" not in str(result)
    assert "opus" not in str(result) or result.get("research") is None


def test_usage_by_model_counts_exactly_days_days(monkeypatch):
    # Test that days=N reads exactly N days, not N+1
    rows = []
    for day in range(1, 11):  # days 1-10
        rows.append({
            "day": f"2026-10-{day:02d}",
            "kind": "coding",
            "model": "claude-sonnet",
            "output": 10,
            "messages": 1
        })

    # days=7, end="2026-10-08": should read 2026-10-02 through 2026-10-08 (7 days)
    result = mu.usage_by_model(rows, days=7, end="2026-10-08")
    # Days in window: 10-02, 10-03, 10-04, 10-05, 10-06, 10-07, 10-08 = 7 days
    # output = 7 * 10 = 70, messages = 7 * 1 = 7
    assert result["coding"]["claude-sonnet-5-5"]["output"] == 70
    assert result["coding"]["claude-sonnet-5-5"]["messages"] == 7


def test_unmoved_candidate_model_share_handles_broken_report(monkeypatch):
    # Test that a broken report raises (doesn't return 0.0)
    def raise_on_report(*args, **kwargs):
        raise ValueError("broken ledger")

    monkeypatch.setattr(mu, "report", raise_on_report)

    import purpose_metrics as pm
    # The metric should raise instead of returning 0.0
    try:
        result = pm._unmoved_candidate_model_share()
        # If it doesn't raise, it should not silently return 0.0
        assert False, "Expected exception but got result: " + str(result)
    except ValueError:
        pass  # This is expected


def test_unmoved_candidate_model_share_uses_correct_key(monkeypatch):
    # Test that the metric calculates the weighted share correctly
    def mock_report(*args, **kwargs):
        return {
            "candidate_moves": [
                {
                    "kind": "coding",
                    "model": "claude-haiku-4-5",
                    "saves_vs": "claude-sonnet-5-5",
                    "cost_ratio": 0.27,
                    "quality_pass": True,
                },
                {
                    "kind": "research",
                    "model": "claude-haiku-4-5",
                    "saves_vs": "claude-sonnet-5-5",
                    "cost_ratio": 0.27,
                    "quality_pass": True,
                }
            ],
            "cells": [
                {
                    "kind": "coding",
                    "model": "claude-sonnet-5-5",
                    "output": 600,  # 60% of 1000 total
                    "share": 0.6,
                },
                {
                    "kind": "research",
                    "model": "claude-sonnet-5-5",
                    "output": 400,  # 40% of 1000 total
                    "share": 0.4,
                }
            ]
        }

    monkeypatch.setattr(mu, "report", mock_report)

    import purpose_metrics as pm
    # The metric should weight by absolute output: 600/1000 + 400/1000 = 1.0
    result = pm._unmoved_candidate_model_share()
    assert result == 1.0


def test_usage_by_model_validates_days():
    try:
        mu.usage_by_model([], days=0)
        assert False, "Should have raised ValueError for days=0"
    except ValueError as e:
        assert "days must be > 0" in str(e)

    try:
        mu.usage_by_model([], days=-5)
        assert False, "Should have raised ValueError for negative days"
    except ValueError as e:
        assert "days must be > 0" in str(e)

    try:
        mu.usage_by_model([], days=50000)
        assert False, "Should have raised ValueError for excessive days"
    except ValueError as e:
        assert "days must be <=" in str(e)


def test_report_validates_min_sample():
    try:
        mu.report(min_sample=0, usage_report={"machines": []})
        assert False, "Should have raised ValueError for min_sample=0"
    except ValueError as e:
        assert "min_sample must be > 0" in str(e)

    try:
        mu.report(min_sample=-10, usage_report={"machines": []})
        assert False, "Should have raised ValueError for negative min_sample"
    except ValueError as e:
        assert "min_sample must be > 0" in str(e)


def test_canonical_model_groups_timestamped_versions():
    # Test that versioned/timestamped model IDs are grouped correctly
    assert mu.canonical_model("claude-sonnet-5-5-20261001") == "claude-sonnet-5-5"
    assert mu.canonical_model("claude-haiku-4-5-20250901") == "claude-haiku-4-5"
    assert mu.canonical_model("claude-opus-5-5-20261215") == "claude-opus-5-5"
    # Non-matching versions stay as-is
    assert mu.canonical_model("claude-sonnet-4-20250514") == "claude-sonnet-4-20250514"
