"""Tests for timing_check.py — verify detection of blocking timing operations."""
import pytest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import timing_check


class TestTimingCheckPatterns:
    """Test the scan() function with various timing patterns."""

    def test_detects_import_time_in_py_test(self):
        """import time should be flagged in .test.py files."""
        added = [("lib/tests/test_something.py", 10, "import time")]
        blocking, notes = timing_check.scan(added)
        assert any("wait_until" in msg for msg in blocking)

    def test_detects_time_sleep_call_in_py_test(self):
        """time.sleep() calls should be flagged."""
        added = [("lib/tests/test_something.py", 15, "    time.sleep(0.5)")]
        blocking, notes = timing_check.scan(added)
        assert any("wait_until" in msg for msg in blocking)

    def test_detects_import_time_from_statement(self):
        """from time import sleep should be flagged."""
        added = [("lib/tests/test_something.py", 5, "from time import sleep, monotonic")]
        blocking, notes = timing_check.scan(added)
        assert any("wait_until" in msg for msg in blocking)

    def test_detects_await_sleep_in_js_test(self):
        """await sleep/wait patterns in JS tests should be flagged."""
        added = [("dashboard/test/something.test.js", 20, "    await sleep(100)")]
        blocking, notes = timing_check.scan(added)
        assert any("waitUntil" in msg for msg in blocking)

    def test_detects_set_timeout_in_js_test(self):
        """setTimeout in JS test code should be flagged."""
        added = [("dashboard/test/something.test.js", 25, "    setTimeout(() => { done() }, 1000)")]
        blocking, notes = timing_check.scan(added)
        assert any("waitUntil" in msg for msg in blocking)

    def test_detects_set_interval_in_js_test(self):
        """setInterval in JS test code should be flagged."""
        added = [("dashboard/test/something.test.js", 30, "    setInterval(() => { check() }, 500)")]
        blocking, notes = timing_check.scan(added)
        assert any("waitUntil" in msg for msg in blocking)

    def test_detects_hardcoded_timeout_ms(self):
        """Hardcoded timeout=X ms should be flagged."""
        added = [("lib/tests/test_something.py", 35, "    result = do_something(timeout=5000)")]
        blocking, notes = timing_check.scan(added)
        assert any("hardcoded timeout" in msg for msg in blocking)

    def test_detects_hardcoded_timeout_seconds(self):
        """Hardcoded timeout=X seconds should be flagged."""
        added = [("dashboard/test/something.test.js", 40, "    const result = await waitFor(cond, 3000)")]
        blocking, notes = timing_check.scan(added)
        assert any("hardcoded timeout" in msg for msg in blocking)

    def test_detects_time_monotonic_call(self):
        """time.monotonic() calls should be flagged."""
        added = [("lib/tests/test_something.py", 45, "    start = time.monotonic()")]
        blocking, notes = timing_check.scan(added)
        assert any("clock operation" in msg for msg in blocking)

    def test_detects_date_now_call(self):
        """Date.now() calls should be flagged."""
        added = [("dashboard/test/something.test.js", 50, "    const start = Date.now()")]
        blocking, notes = timing_check.scan(added)
        assert any("clock operation" in msg for msg in blocking)

    def test_allows_wait_until_in_py(self):
        """Lines using wait_until should be allowed."""
        added = [("lib/tests/test_something.py", 55, "from wait_until import wait_until")]
        blocking, notes = timing_check.scan(added)
        assert len(blocking) == 0
        assert len(notes) > 0

    def test_allows_wait_until_import_in_js(self):
        """Lines using waitUntil should be allowed."""
        added = [("dashboard/test/something.test.js", 60, "import { waitUntil } from './support/wait_until.js'")]
        blocking, notes = timing_check.scan(added)
        assert len(blocking) == 0
        assert len(notes) > 0

    def test_ignores_non_test_files(self):
        """Non-test files should not be scanned."""
        added = [("lib/timing_check.py", 65, "time.sleep(1)")]
        blocking, notes = timing_check.scan(added)
        assert len(blocking) == 0

    def test_ignores_sleep_in_comment(self):
        """sleep() in comments should be allowed."""
        added = [("lib/tests/test_something.py", 70, "    # time.sleep(5) — the old way")]
        blocking, notes = timing_check.scan(added)
        assert len(blocking) == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
