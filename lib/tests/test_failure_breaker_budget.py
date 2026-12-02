#!/usr/bin/env python3
"""Tests for budget-related additions to failure_breaker.py"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import failure_breaker


class TestSignatureBudget:
    def test_plan_limit_signature(self) -> None:
        reason = "hit your 5-hour limit"
        sig = failure_breaker.signature(reason)
        assert sig == "plan-limit"

    def test_plan_limit_weekly_signature(self) -> None:
        reason = "weekly limit exceeded"
        sig = failure_breaker.signature(reason)
        assert sig == "plan-limit"

    def test_other_signatures_unchanged(self) -> None:
        # Ensure we didn't break existing signatures
        assert failure_breaker.signature("vitest produced no test summary") == "measure:vitest-no-summary"
        assert failure_breaker.signature("the claude model run failed") == "model-unavailable"


class TestNeverTrips:
    def test_plan_limit_in_never_trips(self) -> None:
        assert "plan-limit" in failure_breaker.NEVER_TRIPS


class TestPlanLimitTrip:
    def test_plan_limit_trip_no_usage(self) -> None:
        # With no usage data, should return None
        result = failure_breaker.plan_limit_trip(usage={})
        assert result is None

    def test_plan_limit_trip_reset_passed(self) -> None:
        # If reset has already passed, no trip
        now = datetime.now(timezone.utc)
        past_time = (now - __import__("datetime").timedelta(hours=1)).isoformat()
        usage = {"resets_at": past_time}
        result = failure_breaker.plan_limit_trip(now=now, usage=usage)
        assert result is None

    def test_plan_limit_trip_active(self) -> None:
        # If reset is in the future, should trip
        now = datetime.now(timezone.utc)
        future_time = (now + __import__("datetime").timedelta(hours=1)).isoformat()
        usage = {"resets_at": future_time}
        result = failure_breaker.plan_limit_trip(now=now, usage=usage)
        assert result is not None
        assert result["signature"] == "plan-limit"
        assert "fix" in result


class TestClearProject:
    def test_clear_all_projects(self) -> None:
        # This just logs it; we're checking it doesn't raise
        failure_breaker.clear(project=None)

    def test_clear_one_project(self) -> None:
        failure_breaker.clear(project="G-Eskayo/marvin")


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
