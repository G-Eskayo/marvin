"""Polling utility: wait_until(cond, timeout=5.0, interval=0.05) -> bool.

Pure function, no module state. Shared replacement for the four existing _wait_for helpers
in lib/tests/{test_job_hooks,test_memory_guard,test_dispatch_fallback,test_test_slot}.py.
"""
import time


def wait_until(cond, timeout=5.0, interval=0.05) -> bool:
    """Poll cond() until it returns True or timeout elapses, whichever comes first.

    Args:
        cond: A callable that returns a boolean. Exceptions propagate immediately.
        timeout: Maximum seconds to wait (0 or negative: check once and return immediately).
        interval: Sleep duration between checks (minimum enforced: don't busy-spin).

    Returns:
        True if cond() returned True before timeout, False otherwise.
        Never raises; cond() exceptions propagate immediately.
    """
    if interval <= 0:
        interval = 0.001  # Enforce minimum to prevent busy-spin.

    end = time.monotonic() + timeout
    while True:
        if cond():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(min(interval, end - time.monotonic()))
