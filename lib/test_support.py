"""Shared test support: synchronization and mocking helpers."""
import time


def wait_until(cond, timeout=5.0, interval=0.05) -> bool:
    """Block until cond() returns truthy or timeout elapses.

    Returns True if cond became truthy before the timeout, False otherwise.
    Uses monotonic time to avoid clock drift. Always checks the condition at least once.
    """
    end = time.monotonic() + timeout
    while True:
        if cond():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(interval)
