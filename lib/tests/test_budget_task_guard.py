#!/usr/bin/env python3
"""Tests for budget_task_guard.py"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import budget_task_guard


class TestBudgetTaskGuard:
    def test_ask_at_usage_returns_none_or_string(self) -> None:
        """ask_at_usage should return None or a reason string."""
        result = budget_task_guard.ask_at_usage("Agent", {})
        assert result is None or isinstance(result, str)

    def test_main_returns_zero(self) -> None:
        """main() should always return 0 (never fail)."""
        result = budget_task_guard.main()
        assert result == 0

    def test_main_with_valid_json_input(self, monkeypatch) -> None:
        """main() should handle valid JSON input gracefully."""
        import io
        input_data = json.dumps({"tool": "Agent", "params": {}})
        monkeypatch.setattr("sys.stdin", io.StringIO(input_data))
        result = budget_task_guard.main()
        assert result == 0

    def test_main_with_invalid_json_input(self, monkeypatch) -> None:
        """main() should handle invalid JSON gracefully."""
        import io
        monkeypatch.setattr("sys.stdin", io.StringIO("not valid json"))
        result = budget_task_guard.main()
        assert result == 0

    def test_main_with_empty_input(self, monkeypatch) -> None:
        """main() should handle empty input gracefully."""
        import io
        monkeypatch.setattr("sys.stdin", io.StringIO(""))
        result = budget_task_guard.main()
        assert result == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
