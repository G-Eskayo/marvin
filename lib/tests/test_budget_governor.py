#!/usr/bin/env python3
"""Tests for budget_governor.py"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import budget_governor


class TestLineState:
    def test_under(self) -> None:
        assert budget_governor.line_state(50) == "under"

    def test_soft(self) -> None:
        assert budget_governor.line_state(92) == "soft"

    def test_warn(self) -> None:
        assert budget_governor.line_state(96) == "warn"

    def test_hard(self) -> None:
        assert budget_governor.line_state(99.5) == "hard"

    def test_unknown(self) -> None:
        assert budget_governor.line_state(None) == "unknown"

    def test_custom_thresholds(self) -> None:
        assert budget_governor.line_state(85, soft=85, hard=95, warn=90) == "soft"
        assert budget_governor.line_state(92, soft=85, hard=95, warn=90) == "warn"


class TestBudget:
    def test_budget_creation(self) -> None:
        b = budget_governor.Budget("Test", "warn", 92.0, "2026-12-02T10:00:00Z")
        assert b.name == "Test"
        assert b.status == "warn"
        assert b.used_pct == 92.0
        assert b.step == budget_governor.step_from_state("warn")

    def test_budget_to_dict(self) -> None:
        b = budget_governor.Budget("Test", "soft", 90.0, "2026-12-02T10:00:00Z", pace=1.5)
        d = b.to_dict()
        assert d["name"] == "Test"
        assert d["status"] == "soft"
        assert d["pace"] == 1.5


class TestKnownState:
    def test_last_known_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            known_path = Path(tmp) / "known.json"
            # Temporarily override the path
            original_path = budget_governor.KNOWN_STATE_PATH
            try:
                budget_governor.KNOWN_STATE_PATH = known_path
                result = budget_governor.last_known("test")
                assert result is None
            finally:
                budget_governor.KNOWN_STATE_PATH = original_path

    def test_record_and_read_known(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            known_path = Path(tmp) / "known.json"
            original_path = budget_governor.KNOWN_STATE_PATH
            try:
                budget_governor.KNOWN_STATE_PATH = known_path
                budget_governor.KNOWN_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)

                b = budget_governor.Budget("Test", "warn", 92.0, "2026-12-02T10:00:00Z")
                budget_governor.record_known("test-key", b)

                read_back = budget_governor.last_known("test-key")
                assert read_back is not None
                assert read_back.status == "warn"
                assert read_back.used_pct == 92.0
            finally:
                budget_governor.KNOWN_STATE_PATH = original_path


class TestBackgroundGate:
    def test_background_gate_ok(self) -> None:
        # This is a live test so it depends on actual budget state
        # At least verify it returns a tuple
        allowed, reason = budget_governor.background_gate("test-job")
        assert isinstance(allowed, bool)
        assert isinstance(reason, str)


class TestCreditPace:
    def test_credit_pace_under(self) -> None:
        usage = {"name": "test", "status": "under", "used_pct": 30.0, "resets_at": None}
        pace = budget_governor.credit_pace(usage)
        assert pace == "under"

    def test_credit_pace_on(self) -> None:
        usage = {"name": "test", "status": "on", "used_pct": 70.0, "resets_at": None}
        pace = budget_governor.credit_pace(usage)
        assert pace == "on"

    def test_credit_pace_over(self) -> None:
        usage = {"name": "test", "status": "over", "used_pct": 90.0, "resets_at": None}
        pace = budget_governor.credit_pace(usage)
        assert pace == "over"


class TestAutoState:
    def test_get_auto_enabled_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            auto_path = Path(tmp) / "auto.json"
            original_path = budget_governor.AUTO_STATE_PATH
            try:
                budget_governor.AUTO_STATE_PATH = auto_path
                result = budget_governor.get_auto_enabled()
                assert result is False  # default
            finally:
                budget_governor.AUTO_STATE_PATH = original_path

    def test_set_and_get_auto_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            auto_path = Path(tmp) / "auto.json"
            original_path = budget_governor.AUTO_STATE_PATH
            try:
                budget_governor.AUTO_STATE_PATH = auto_path
                budget_governor.AUTO_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)

                budget_governor.set_auto_enabled(True)
                result = budget_governor.get_auto_enabled()
                assert result is True

                budget_governor.set_auto_enabled(False)
                result = budget_governor.get_auto_enabled()
                assert result is False
            finally:
                budget_governor.AUTO_STATE_PATH = original_path


class TestGovernorState:
    def test_governor_state_returns_dict(self) -> None:
        state = budget_governor.governor_state()
        assert isinstance(state, dict)
        assert "budgets" in state
        assert "max_step" in state
        assert "max_state" in state
        assert "auto_enabled" in state
        assert "needs_attention" in state
        assert isinstance(state["budgets"], list)

    def test_governor_state_budget_list(self) -> None:
        state = budget_governor.governor_state()
        for budget in state["budgets"]:
            assert "name" in budget
            assert "status" in budget
            assert "step" in budget


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
