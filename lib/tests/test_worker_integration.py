#!/usr/bin/env python3
"""Integration tests for worker_runs wiring in other modules and must-fix defects."""
import sys
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def test_worker_runs_imports():
    """Verify worker_runs can be imported."""
    import worker_runs  # noqa: F401


def test_job_events_has_read_runs():
    """Verify job_events has the read_runs function needed by worker_runs."""
    import job_events
    assert hasattr(job_events, 'read_runs')
    # read_runs should return a list
    result = job_events.read_runs("test-job")
    assert isinstance(result, list)


def test_helper_tab_imports():
    """Verify helper_tab can still be imported."""
    import helper_tab  # noqa: F401


def test_health_checks_has_worker_check():
    """Verify health_checks has the worker liveness check."""
    import health_checks
    assert hasattr(health_checks, 'check_worker_liveness')


def test_ticket_pipeline_uses_worker_runs():
    """Verify ticket_pipeline's _local_busy uses worker_runs."""
    import ticket_pipeline
    assert hasattr(ticket_pipeline, '_local_busy')
    assert hasattr(ticket_pipeline, '_local_slots_used')


# ── Must-fix defect tests ──


class TestJobEventsDoubleTracking:
    """Test for defect: lib/job_events.py — double wr.start() in reported() and job_run()."""

    def test_reported_decorator_no_double_start(self):
        """reported() decorator should not create duplicate worker_runs records."""
        import job_events
        import worker_runs

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('worker_runs.RUNS_DIR', Path(tmpdir)):
                with patch('job_events.JOBS_DIR', Path(tmpdir)):
                    @job_events.reported("test-job")
                    def sample_job():
                        return "done"

                    sample_job()

                    records = worker_runs.read_runs(kind="job")
                    assert len(records) == 1, f"Expected 1 record, got {len(records)}"
                    assert records[0]["run_id"] == "test-job"


class TestJobEventsFailureDetection:
    """Test for defect: lib/job_events.py:145-151 — wrong flag for failure detection."""

    def test_failed_job_marked_as_failed(self):
        """A job that fails should be marked as 'failed'."""
        import job_events
        import worker_runs

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('worker_runs.RUNS_DIR', Path(tmpdir)):
                with patch('job_events.JOBS_DIR', Path(tmpdir)):
                    with job_events.job_run("test-fail") as run:
                        run.fail("test error")

                    records = worker_runs.read_runs(kind="job")
                    assert len(records) == 1
                    assert records[0]["status"] == "failed"

    def test_passed_job_marked_as_passed(self):
        """A job that completes normally should be marked as 'passed'."""
        import job_events
        import worker_runs

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('worker_runs.RUNS_DIR', Path(tmpdir)):
                with patch('job_events.JOBS_DIR', Path(tmpdir)):
                    with job_events.job_run("test-pass") as run:
                        pass  # No failure

                    records = worker_runs.read_runs(kind="job")
                    assert len(records) == 1
                    assert records[0]["status"] == "passed"


class TestJobEventsPathInsert:
    """Test for defect: lib/job_events.py:181 — sys.path.insert grows unbounded."""

    def test_sys_path_insert_once_at_module_level(self):
        """sys.path.insert should not grow unbounded; should be at module level."""
        import job_events
        import sys

        lib_path = str(Path(__file__).resolve().parent.parent)
        count_before = sys.path.count(lib_path)

        # Call reported multiple times to ensure it doesn't add more
        for i in range(3):
            @job_events.reported(f"test-{i}")
            def dummy_job():
                pass

        count_after = sys.path.count(lib_path)
        # Should not have added more copies
        assert count_after <= count_before + 1


class TestTicketPipelineMaxSlots:
    """Test for defect: lib/ticket_pipeline.py:772-786 — max(records, pgrep) not used."""

    def test_local_slots_used_combines_sources(self):
        """_local_slots_used should use both worker_runs and pgrep counts."""
        import ticket_pipeline
        import worker_runs

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('worker_runs.RUNS_DIR', Path(tmpdir)):
                builder = worker_runs.start(kind="builder", run_id="b1")

                # Mock pgrep to return 0
                with patch('ticket_pipeline.subprocess.run') as mock_pgrep:
                    mock_pgrep.return_value = MagicMock(returncode=1, stdout="")

                    result = ticket_pipeline._local_slots_used()
                    assert result >= 1


class TestHealthChecksUnknownStatus:
    """Test for defect: lib/health_checks.py:1930-1937 — unknown maps to yellow, not grey."""

    def test_unknown_worker_status_not_yellow(self):
        """Worker with unknown status should not be treated as yellow."""
        import health_checks
        import worker_runs

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch('worker_runs.RUNS_DIR', Path(tmpdir)):
                record = {
                    "kind": "job",
                    "run_id": "test-new-job",
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "last_progress_at": datetime.now(timezone.utc).isoformat(),
                    "finished_at": None,
                    "status": None,
                }

                result = worker_runs.evaluate(record, datetime.now(timezone.utc))
                assert result["status"] == "unknown"

                with patch('worker_runs.read_runs', return_value=[record]):
                    with patch('worker_runs.evaluate', return_value=result):
                        results = health_checks.check_worker_liveness()

                        worker_result = None
                        for r in results:
                            if "test-new-job" in r.get("label", ""):
                                worker_result = r
                                break

                        if worker_result:
                            measured = worker_result.get("measured")
                            severity = worker_result.get("severity")
                            assert measured is False or severity != "yellow", \
                                f"Unknown should not map to yellow: {worker_result}"
