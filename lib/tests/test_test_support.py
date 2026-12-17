"""Test the shared test-support helpers."""
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import test_support as ts  # noqa: E402


def test_wait_until_returns_true_as_soon_as_cond_is_truthy():
    """Test #19a: Returns True immediately when condition becomes true."""
    start = time.monotonic()
    result = ts.wait_until(lambda: True, timeout=5.0)
    elapsed = time.monotonic() - start
    assert result is True
    assert elapsed < 0.1, f"Should return immediately, took {elapsed}s"


def test_wait_until_returns_false_after_timeout():
    """Test #19b: Returns False after timeout when condition never becomes true."""
    start = time.monotonic()
    result = ts.wait_until(lambda: False, timeout=0.1, interval=0.02)
    elapsed = time.monotonic() - start
    assert result is False
    assert 0.08 < elapsed < 0.2, f"Should wait about 0.1s, took {elapsed}s"


def test_wait_until_does_not_swallow_exceptions():
    """Test #19c: Exceptions from cond are propagated, not retried."""
    def exploding():
        raise ValueError("test error")
    with pytest.raises(ValueError, match="test error"):
        ts.wait_until(exploding, timeout=1.0)


def test_wait_until_zero_timeout_checks_once():
    """Test #19d: timeout=0 checks once and returns immediately."""
    checks = []
    def cond():
        checks.append(1)
        return False
    result = ts.wait_until(cond, timeout=0, interval=0.05)
    assert result is False
    assert len(checks) == 1, f"Should check exactly once, checked {len(checks)} times"


def test_wait_until_success_on_second_check():
    """Test that wait_until retries and eventually succeeds."""
    checks = []
    def cond():
        checks.append(1)
        return len(checks) > 2  # True on 3rd call
    result = ts.wait_until(cond, timeout=5.0, interval=0.01)
    assert result is True
    assert len(checks) >= 3
