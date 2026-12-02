#!/usr/bin/env python3
"""Basic tests for eta.py"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "lib"))

import eta


def test_classify_kind():
    """Test kind classification."""
    ticket = {
        "title": "Fix: broken widget",
        "labels": [{"name": "bug"}],
        "body": ""
    }
    assert eta.classify_kind(ticket) == "bug"

    ticket = {
        "title": "Add new feature",
        "labels": [],
        "body": ""
    }
    assert eta.classify_kind(ticket) == "feature"


def test_classify_size():
    """Test size classification."""
    ticket = {
        "title": "Small fix",
        "labels": [{"name": "size:s"}],
        "body": ""
    }
    assert eta.classify_size(ticket) == "small"

    ticket = {
        "title": "Large refactor",
        "labels": [{"name": "size:xl"}],
        "body": ""
    }
    assert eta.classify_size(ticket) == "large"


def test_eta_estimate_dataclass():
    """Test that Estimate dataclass works."""
    est = eta.Estimate(
        start_ms=1000,
        build_ms=5000,
        review_ms=2000,
        total_ms=8000,
        confidence="high",
        at_stage="queued",
        notes=["test"]
    )
    assert est.start_ms == 1000
    assert est.build_ms == 5000
    assert est.total_ms == 8000
    assert est.confidence == "high"


def test_percentile_80():
    """Test percentile calculation."""
    values = [1000, 2000, 3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000]
    p80 = eta._percentile_80(values)
    assert p80 is not None
    # 80th percentile should be around 8000
    assert 7000 <= p80 <= 9000

    # Less than 5 samples should return None
    assert eta._percentile_80([1000, 2000]) is None


def test_estimate_durations():
    """Test duration estimation with no history."""
    result = eta.estimate_durations("G-Eskayo/marvin", None, None, history=[])
    assert result["confidence"] == "no-data"
    assert result["build_ms"] is None
    assert result["review_ms"] is None


if __name__ == "__main__":
    test_classify_kind()
    test_classify_size()
    test_eta_estimate_dataclass()
    test_percentile_80()
    test_estimate_durations()
    print("All tests passed!")
