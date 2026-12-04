"""Tests for spec_recheck.py -- pre-dispatch check for superseded tickets (ADR 0086).
Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_spec_recheck.py -v
"""
from __future__ import annotations
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import spec_recheck as sr  # noqa: E402

NOW = datetime(2026, 10, 5, 12, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clear_verdict_cache():
    """Clear the verdict cache before each test to prevent cross-test contamination."""
    sr.clear_cache()
    yield
    sr.clear_cache()


def iso(days_ago=0.0):
    return (NOW - timedelta(days=days_ago)).isoformat()


def ticket(n=1, body="test spec", title="Test", updated=0):
    return {"number": n, "title": title, "body": body, "updatedAt": iso(updated)}


# ── is_stale ────────────────────────────────────────────────────────────────

def test_is_stale_checks_days_since_last_update():
    assert sr.is_stale(ticket(updated=35), NOW, days=30) is True
    assert sr.is_stale(ticket(updated=25), NOW, days=30) is False
    assert sr.is_stale(ticket(updated=30), NOW, days=30) is True


def test_is_stale_handles_missing_or_bad_dates():
    assert sr.is_stale({"number": 1}, NOW) is False
    assert sr.is_stale({"updatedAt": "not-a-date"}, NOW) is False


def test_is_stale_uses_provided_now_or_defaults_to_now():
    t = ticket(updated=1)
    # With the provided NOW (1 day ago), it's not stale
    assert sr.is_stale(t, NOW, days=30) is False
    # With a future date, it becomes stale
    future = NOW + timedelta(days=35)
    assert sr.is_stale(t, future, days=30) is True


# ── check ────────────────────────────────────────────────────────────────

def test_check_returns_none_when_input_is_invalid():
    assert sr.check(None, []) is None
    assert sr.check(ticket(), None) is None
    assert sr.check({"number": 1}, []) is None  # no body or title
    assert sr.check(ticket(), []) is None  # no candidates


def test_check_fails_open_on_judge_failure():
    def bad_judge(prompt):
        raise Exception("judge crashed")
    result = sr.check(ticket(), [ticket(n=2)], judge=bad_judge)
    assert result is None


def test_check_returns_none_when_judge_response_is_unreadable():
    def unclear_judge(prompt):
        return "not a recognizable response"
    result = sr.check(ticket(), [ticket(n=2)], judge=unclear_judge)
    assert result is None


def test_check_recognizes_supersede_response():
    def mock_judge(prompt):
        return "SUPERSEDE: #2 covers the same work"
    result = sr.check(ticket(), [ticket(n=2)], judge=mock_judge)
    assert result is not None
    assert result["verdict"] == "supersede"
    assert "#2" in result["reason"]


def test_check_recognizes_proceed_response():
    def mock_judge(prompt):
        return "PROCEED: not covered by any other ticket"
    result = sr.check(ticket(), [ticket(n=2)], judge=mock_judge)
    assert result is not None
    assert result["verdict"] == "proceed"
    assert "not covered" in result["reason"]


def test_check_truncates_long_reasons():
    def mock_judge(prompt):
        return "SUPERSEDE: " + "x" * 300
    result = sr.check(ticket(), [ticket(n=2)], judge=mock_judge)
    assert len(result["reason"]) <= 200
