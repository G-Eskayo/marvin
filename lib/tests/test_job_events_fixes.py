"""Tests for job_events fixes (#1163).

Verifies that:
1. job_run manages _CURRENT correctly (no double-push)
2. sys.exit inside job_run is handled correctly
3. Fallback jobs are recorded with the right name
"""
import sys
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import job_events  # noqa: E402


def test_job_run_manages_current_correctly():
    """job_run should push/pop _CURRENT automatically, no double-push."""
    initial_len = len(job_events._CURRENT)

    with job_events.job_run("test-job"):
        # Inside the context, _CURRENT should have one entry
        assert len(job_events._CURRENT) == initial_len + 1
        assert job_events._CURRENT[-1]._job == "test-job"

    # After context, should be back to initial
    assert len(job_events._CURRENT) == initial_len


def test_job_run_pops_even_on_exception():
    """job_run should pop _CURRENT even when an exception occurs."""
    initial_len = len(job_events._CURRENT)

    with pytest.raises(ValueError):
        with job_events.job_run("test-job"):
            assert len(job_events._CURRENT) == initial_len + 1
            raise ValueError("test error")

    # Even with exception, _CURRENT should be cleaned up
    assert len(job_events._CURRENT) == initial_len


def test_job_run_records_exit_zero_as_passed():
    """sys.exit(0) inside job_run should record as passed, not failed."""
    tmpdir = Path("/tmp") / f"job-test-{datetime.now(timezone.utc).timestamp()}"
    tmpdir.mkdir(parents=True, exist_ok=True)

    try:
        with pytest.raises(SystemExit) as exc_info:
            with job_events.job_run("test-exit-zero", directory=tmpdir):
                sys.exit(0)

        assert exc_info.value.code == 0

        # Check the recorded run
        import json
        job_file = tmpdir / "test-exit-zero.json"
        doc = json.loads(job_file.read_text())
        assert len(doc["runs"]) > 0
        last_run = doc["runs"][-1]
        assert last_run["status"] == "passed", f"Expected passed, got {last_run}"
    finally:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_job_run_records_exit_nonzero_as_failed():
    """sys.exit(N) where N != 0 inside job_run should record as failed."""
    tmpdir = Path("/tmp") / f"job-test-{datetime.now(timezone.utc).timestamp()}"
    tmpdir.mkdir(parents=True, exist_ok=True)

    try:
        with pytest.raises(SystemExit) as exc_info:
            with job_events.job_run("test-exit-nonzero", directory=tmpdir):
                sys.exit(42)

        assert exc_info.value.code == 42

        # Check the recorded run
        import json
        job_file = tmpdir / "test-exit-nonzero.json"
        doc = json.loads(job_file.read_text())
        assert len(doc["runs"]) > 0
        last_run = doc["runs"][-1]
        assert last_run["status"] == "failed", f"Expected failed, got {last_run}"
    finally:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_job_id_extracts_fallback_name():
    """job_id() should extract the right job name from XPC_SERVICE_NAME."""
    # Test with primary job
    with patch.dict("os.environ", {"XPC_SERVICE_NAME": "com.marvin.daily-digest"}):
        assert job_events.job_id("fallback-name") == "daily-digest"

    # Test with fallback job
    with patch.dict("os.environ", {"XPC_SERVICE_NAME": "com.marvin.daily-digest-fallback"}):
        assert job_events.job_id("fallback-name") == "daily-digest-fallback"

    # Test without XPC_SERVICE_NAME (terminal session)
    with patch.dict("os.environ", {}, clear=True):
        assert job_events.job_id("my-fallback") == "my-fallback"


def test_fallback_job_recorded_with_correct_name():
    """When a fallback job runs via launchd, it should be recorded under its own name, not the primary."""
    tmpdir = Path("/tmp") / f"job-test-{datetime.now(timezone.utc).timestamp()}"
    tmpdir.mkdir(parents=True, exist_ok=True)

    try:
        # Simulate running as the fallback via launchd
        with patch.dict("os.environ", {"XPC_SERVICE_NAME": "com.marvin.research-colony-fallback"}):
            jid = job_events.job_id("research-colony")
            assert jid == "research-colony-fallback"

            with job_events.job_run(jid, directory=tmpdir):
                pass  # Normal exit

        # Check that the job was recorded under the fallback name
        import json
        job_file = tmpdir / "research-colony-fallback.json"
        assert job_file.exists(), f"Expected job file at {job_file}"

        doc = json.loads(job_file.read_text())
        assert doc["job"] == "research-colony-fallback"
        assert len(doc["runs"]) > 0
        assert doc["runs"][-1]["status"] == "passed"
    finally:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)


def test_step_calls_work_on_current_run():
    """job_events.step() should call step on the current run if one exists."""
    tmpdir = Path("/tmp") / f"job-test-{datetime.now(timezone.utc).timestamp()}"
    tmpdir.mkdir(parents=True, exist_ok=True)

    try:
        with job_events.job_run("test-steps", directory=tmpdir):
            job_events.step("setup", "configured")
            job_events.step("running", "processing")

        # Check that steps were recorded
        import json
        job_file = tmpdir / "test-steps.json"
        doc = json.loads(job_file.read_text())
        last_run = doc["runs"][-1]
        assert len(last_run["steps"]) == 2
        assert last_run["steps"][0]["step"] == "setup"
        assert last_run["steps"][1]["step"] == "running"
    finally:
        import shutil
        shutil.rmtree(tmpdir, ignore_errors=True)
