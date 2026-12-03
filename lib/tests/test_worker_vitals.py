"""Tests for worker_vitals.py: worker health assessment."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import worker_vitals as wv  # noqa: E402


class TestSeverity:
    def test_dead_process_is_red(self):
        s = wv.severity("builder", dead=True, reachable=True, age_s=0, resets_used=0)
        assert s["severity"] == "red" and "ended" in s["why"]

    def test_unreachable_is_grey(self):
        s = wv.severity("builder", dead=False, reachable=False, age_s=100, resets_used=0)
        assert s["severity"] == "grey"

    def test_unknown_reachable_and_young_is_grey(self):
        s = wv.severity("builder", dead=False, reachable=None, age_s=100, resets_used=0)
        assert s["severity"] == "grey"

    def test_unknown_reachable_and_old_is_grey(self):
        s = wv.severity("builder", dead=False, reachable=None, age_s=400, resets_used=0)
        assert s["severity"] == "grey"

    def test_two_resets_is_amber_capped(self):
        s = wv.severity("builder", dead=False, reachable=True, age_s=5, resets_used=2)
        assert s["severity"] == "amber" and "restarted 2" in s["why"]

    def test_three_resets_is_amber_capped(self):
        s = wv.severity("builder", dead=False, reachable=True, age_s=5, resets_used=3)
        assert s["severity"] == "amber" and "restarted 3" in s["why"]

    def test_one_reset_ok_at_young_age(self):
        s = wv.severity("builder", dead=False, reachable=True, age_s=5, resets_used=1)
        assert s["severity"] == "green"

    def test_builder_timeout_at_45_min(self):
        s = wv.severity("builder", dead=False, reachable=True, age_s=45 * 60, resets_used=0)
        assert s["severity"] == "red"

    def test_builder_amber_at_15_min(self):
        s = wv.severity("builder", dead=False, reachable=True, age_s=15 * 60, resets_used=0)
        assert s["severity"] == "amber"

    def test_builder_green_under_15_min(self):
        s = wv.severity("builder", dead=False, reachable=True, age_s=5 * 60, resets_used=0)
        assert s["severity"] == "green"

    def test_chat_helper_same_limits_as_builder(self):
        s = wv.severity("chat_helper", dead=False, reachable=True, age_s=15 * 60, resets_used=0)
        assert s["severity"] == "amber"

    def test_spawned_agent_timeout_at_30_min(self):
        s = wv.severity("spawned_agent", dead=False, reachable=True, age_s=30 * 60, resets_used=0)
        assert s["severity"] == "red"

    def test_spawned_agent_amber_at_10_min(self):
        s = wv.severity("spawned_agent", dead=False, reachable=True, age_s=10 * 60, resets_used=0)
        assert s["severity"] == "amber"

    def test_scheduled_job_timeout_at_6h(self):
        s = wv.severity("scheduled_job", dead=False, reachable=True, age_s=6 * 3600, resets_used=0)
        assert s["severity"] == "red"

    def test_scheduled_job_amber_at_3h(self):
        s = wv.severity("scheduled_job", dead=False, reachable=True, age_s=3 * 3600, resets_used=0)
        assert s["severity"] == "amber"

    def test_why_includes_age_for_running(self):
        s = wv.severity("builder", dead=False, reachable=True, age_s=120, resets_used=0)
        assert "2" in s["why"] or "2.0" in s["why"]  # 2 min


class TestPidBusy:
    def test_busy_pid_returns_true(self):
        import os

        result = wv.pid_busy(os.getpid())
        assert result is True  # current process is running

    def test_dead_pid_returns_none(self):
        result = wv.pid_busy(999999)
        assert result is None  # very unlikely pid exists

    def test_timeout_returns_none(self):
        def timeout_run(*args, **kwargs):
            raise subprocess.TimeoutExpired("ps", 2)

        import subprocess

        result = wv.pid_busy(1, run=timeout_run)
        assert result is None

    def test_non_numeric_pid_returns_none(self):
        result = wv.pid_busy("not-a-number")  # type: ignore
        assert result is None


class TestPaneProgressed:
    def test_pane_progressed_same_text_returns_false(self):
        # Mock WezTerm that returns same text
        class MockWezterm:
            def get_text(self, pane):
                return "old text"

        result = wv.pane_progressed(MockWezterm(), 1, "old text")
        assert result is False

    def test_pane_progressed_new_text_returns_true(self):
        class MockWezterm:
            def get_text(self, pane):
                return "new text"

        result = wv.pane_progressed(MockWezterm(), 1, "old text")
        assert result is True

    def test_pane_progressed_get_text_fails_returns_none(self):
        class MockWezterm:
            def get_text(self, pane):
                raise OSError("not found")

        result = wv.pane_progressed(MockWezterm(), 1, "old text")
        assert result is None

    def test_pane_progressed_none_get_text_returns_none(self):
        class MockWezterm:
            def get_text(self, pane):
                return None

        result = wv.pane_progressed(MockWezterm(), 1, "old text")
        assert result is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
