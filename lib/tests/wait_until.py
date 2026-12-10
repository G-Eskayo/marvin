#!/usr/bin/env python3
"""wait_until — shared polling utility for tests (marvin#1710).

Loop-then-final-recheck semantics: check the condition periodically within the timeout,
then do one final check at the deadline. This matches merge_gate_progress.test.js's waitFor pattern.
"""
from __future__ import annotations

import time


def wait_until(cond, timeout=5.0, interval=0.05) -> bool:
    """Poll a condition until it's true or timeout expires.

    Args:
        cond: callable returning bool
        timeout: seconds before giving up (default 5.0)
        interval: seconds between checks (default 0.05)

    Returns:
        True if condition became true before timeout, False otherwise.
    """
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(interval)
    # Final recheck at the deadline
    return cond()


if __name__ == "__main__":
    # Unit tests
    import sys

    def test_returns_true_immediately():
        assert wait_until(lambda: True, timeout=1.0) is True

    def test_returns_false_on_timeout():
        assert wait_until(lambda: False, timeout=0.05) is False

    def test_respects_custom_interval():
        start = time.monotonic()
        wait_until(lambda: False, timeout=0.1, interval=0.05)
        elapsed = time.monotonic() - start
        # Should have looped at least once (5ms) and reached close to timeout (100ms)
        assert 0.05 < elapsed < 0.15

    try:
        test_returns_true_immediately()
        test_returns_false_on_timeout()
        test_respects_custom_interval()
        print("All wait_until tests passed.")
        sys.exit(0)
    except AssertionError as e:
        print(f"Test failed: {e}", file=sys.stderr)
        sys.exit(1)
