#!/usr/bin/env python3
"""Tests for worker_runs.evaluate() and the per-worker tracking lifecycle.

21 test cases covering dead/stuck/progress-check logic and edge cases.
"""
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import worker_runs  # noqa: E402


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _record(
    kind="builder",
    run_id="test001",
    started_at=None,
    last_progress_at=None,
    finished_at=None,
    status=None,
    pid=None,
    machine="mac-mini",
    resets_used=0,
    **kwargs
) -> dict:
    """Helper to create a test record."""
    now = _now()

    def to_iso(val):
        """Convert to ISO string, or return as-is if already a string."""
        if isinstance(val, str):
            return val
        if isinstance(val, datetime):
            return val.isoformat()
        return (val or now).isoformat()

    return {
        "kind": kind,
        "run_id": run_id,
        "started_at": to_iso(started_at),
        "last_progress_at": to_iso(last_progress_at),
        "finished_at": to_iso(finished_at) if finished_at else None,
        "status": status,
        "pid": pid,
        "machine": machine,
        "resets_used": resets_used,
        **kwargs,
    }


class TestEvaluateAlreadyFinished:
    """Cases 1: passed and failed runs should return green."""

    def test_finished_passed(self):
        """Record marked as passed -> green."""
        now = _now()
        rec = _record(
            finished_at=now - timedelta(minutes=5),
            status="passed",
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "green"
        assert "successfully" in result["reason"]

    def test_finished_failed(self):
        """Record marked as failed but finished -> green (not monitoring anymore)."""
        now = _now()
        rec = _record(
            finished_at=now - timedelta(minutes=5),
            status="failed",
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "green"


class TestDeadProcess:
    """Cases 2a: process ended without finish() being called -> red immediately."""

    def test_dead_process_pid_gone(self):
        """PID no longer alive and no finish() called -> red."""
        now = _now()
        rec = _record(
            started_at=now - timedelta(minutes=1),
            last_progress_at=now - timedelta(minutes=1),
            finished_at=None,
            pid=99999,  # fake PID unlikely to be alive
        )

        def mock_classify(machine):
            return "ok"

        def mock_alive(pid, run_id):
            return False

        with patch("worker_runs._is_process_alive", side_effect=mock_alive):
            result = worker_runs.evaluate(rec, now, classify_unreachable=mock_classify)
            assert result["status"] == "red"
            assert "ended but was never marked finished" in result["reason"]


class TestGreenPhase:
    """Case 3: no progress up to amber limit -> green."""

    def test_builder_green_under_15min(self):
        """Builder with 10 min no progress -> green."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=10),
            last_progress_at=now - timedelta(minutes=10),
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "green"
        assert result["resets_allowed"]

    def test_agent_green_under_10min(self):
        """Agent with 8 min no progress -> green."""
        now = _now()
        rec = _record(
            kind="agent",
            started_at=now - timedelta(minutes=8),
            last_progress_at=now - timedelta(minutes=8),
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "green"


class TestAmberPhase:
    """Case 4: past amber limit, within red limit -> amber (or green if progress_check passes)."""

    def test_builder_amber_at_15min(self):
        """Builder with 20 min no progress -> amber."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=20),
            last_progress_at=now - timedelta(minutes=20),
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "amber"
        assert not result.get("_reset_progress", False)

    def test_progress_check_passes_reset_1(self):
        """Progress check detects activity -> green, increment resets."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=20),
            last_progress_at=now - timedelta(minutes=20),
            resets_used=0,
        )

        def progress_check():
            return True

        result = worker_runs.evaluate(rec, now, progress_check=progress_check)
        assert result["status"] == "green"
        assert result.get("_reset_progress") is True

    def test_progress_check_passes_reset_2(self):
        """Second reset also works."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=35),
            last_progress_at=now - timedelta(minutes=35),
            resets_used=1,
        )

        def progress_check():
            return True

        result = worker_runs.evaluate(rec, now, progress_check=progress_check)
        assert result["status"] == "green"
        assert result.get("_reset_progress") is True


class TestExhaustedResets:
    """Case 5: amber limit hit 3rd time (resets_used >= 2) -> amber regardless of progress_check."""

    def test_third_reset_no_reset_allowed(self):
        """Third time at amber limit (but not past red) -> amber, no reset allowed."""
        now = _now()
        # 20 min is in amber range (15-45), with resets exhausted
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=20),
            last_progress_at=now - timedelta(minutes=20),
            resets_used=2,
        )

        def progress_check():
            return True  # says yes, but we don't care

        result = worker_runs.evaluate(rec, now, progress_check=progress_check)
        assert result["status"] == "amber"
        assert not result["resets_allowed"]

    def test_progress_check_false_in_amber(self):
        """Progress check says no -> amber immediately."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=20),
            last_progress_at=now - timedelta(minutes=20),
            resets_used=0,
        )

        def progress_check():
            return False

        result = worker_runs.evaluate(rec, now, progress_check=progress_check)
        assert result["status"] == "amber"


class TestRedPhase:
    """Case 6: past red limit -> red."""

    def test_builder_red_at_45min(self):
        """Builder with 50 min no progress -> red."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=50),
            last_progress_at=now - timedelta(minutes=50),
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "red"

    def test_agent_red_at_30min(self):
        """Agent with 35 min no progress -> red."""
        now = _now()
        rec = _record(
            kind="agent",
            started_at=now - timedelta(minutes=35),
            last_progress_at=now - timedelta(minutes=35),
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "red"


class TestUnreachableHost:
    """Case 7: host unreachable or asleep -> grey (unknown), never red."""

    def test_host_asleep_stays_unknown(self):
        """Host asleep -> unknown, not red even if stale."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(hours=2),
            last_progress_at=now - timedelta(hours=2),
            machine="macbook-pro",
        )

        def classify_unreachable(machine):
            return "asleep"

        result = worker_runs.evaluate(rec, now, classify_unreachable=classify_unreachable)
        assert result["status"] == "unknown"
        assert "asleep" in result["reason"]

    def test_host_unreachable_stays_unknown(self):
        """Host unreachable -> unknown."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(hours=1),
            last_progress_at=now - timedelta(hours=1),
            machine="remote-node",
        )

        def classify_unreachable(machine):
            return "unreachable"

        result = worker_runs.evaluate(rec, now, classify_unreachable=classify_unreachable)
        assert result["status"] == "unknown"


class TestClockSkew:
    """Case 8: last_progress_at in future -> clamp age to 0."""

    def test_future_last_progress_clamps_to_zero(self):
        """Clock skew: last_progress_at > now -> treated as age=0."""
        now = _now()
        future = now + timedelta(minutes=5)
        rec = _record(
            kind="builder",
            last_progress_at=future,
        )
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "green"
        assert "0 min" in result["reason"]


class TestJobLimits:
    """Case 9: scheduled job limits from history."""

    def test_job_with_sufficient_history(self):
        """Job with 3+ successful runs -> use median × (3, 6)."""
        now = _now()
        rec = _record(
            kind="job",
            started_at=now - timedelta(minutes=10),
            last_progress_at=now - timedelta(minutes=10),
            project="research-colony",
        )

        def read_job_runs(job_name):
            # 3 runs of 5, 6, 7 minutes -> median = 6, so limits are 18 min amber, 36 min red
            return [
                {
                    "status": "passed",
                    "started_at": (now - timedelta(hours=1) - timedelta(minutes=5)).isoformat(),
                    "finished_at": (now - timedelta(hours=1)).isoformat(),
                },
                {
                    "status": "passed",
                    "started_at": (now - timedelta(hours=2) - timedelta(minutes=6)).isoformat(),
                    "finished_at": (now - timedelta(hours=2)).isoformat(),
                },
                {
                    "status": "passed",
                    "started_at": (now - timedelta(hours=3) - timedelta(minutes=7)).isoformat(),
                    "finished_at": (now - timedelta(hours=3)).isoformat(),
                },
            ]

        result = worker_runs.evaluate(rec, now, read_job_runs=read_job_runs)
        assert result["status"] == "green"

    def test_job_insufficient_history(self):
        """Job with <3 runs -> unknown limits."""
        now = _now()
        rec = _record(
            kind="job",
            started_at=now - timedelta(minutes=10),
            last_progress_at=now - timedelta(minutes=10),
            project="new-job",
        )

        def read_job_runs(job_name):
            return [
                {
                    "status": "passed",
                    "started_at": (now - timedelta(hours=1) - timedelta(minutes=5)).isoformat(),
                    "finished_at": (now - timedelta(hours=1)).isoformat(),
                },
            ]

        result = worker_runs.evaluate(rec, now, read_job_runs=read_job_runs)
        assert result["status"] == "unknown"


class TestProgressCheckHang:
    """Case 10: progress_check() itself hangs or raises -> treated as no evidence."""

    def test_progress_check_raises(self):
        """Progress check raises -> treated as no progress, don't reset."""
        now = _now()
        rec = _record(
            kind="builder",
            started_at=now - timedelta(minutes=20),
            last_progress_at=now - timedelta(minutes=20),
            resets_used=0,
        )

        def progress_check():
            raise RuntimeError("check hung")

        result = worker_runs.evaluate(rec, now, progress_check=progress_check)
        assert result["status"] == "amber"
        assert not result.get("_reset_progress", False)


class TestProcessLivenessVsPID:
    """Case 11: PID reuse - must match by command line, not bare PID."""

    def test_pid_reused_by_different_process(self):
        """Old PID gets reused for unrelated process -> should detect as dead."""
        now = _now()
        rec = _record(
            pid=1234,
            started_at=now - timedelta(minutes=1),
            finished_at=None,
        )

        def mock_alive(pid, run_id):
            # PID exists but command doesn't match our worker
            return False

        with patch("worker_runs._is_process_alive", side_effect=mock_alive):
            result = worker_runs.evaluate(rec, now)
            assert result["status"] == "red"


class TestNoneFields:
    """Case 12: missing/None fields in record -> graceful handling."""

    def test_missing_last_progress_at(self):
        """last_progress_at is None -> treat as age = 0."""
        now = _now()
        rec = _record(last_progress_at=None)
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "green"

    def test_malformed_iso_timestamp(self):
        """Garbage timestamp -> parse returns None, treated as green."""
        now = _now()
        rec = _record(last_progress_at="not-a-timestamp")
        result = worker_runs.evaluate(rec, now)
        # _parse_iso returns None, age = 0, should be green
        assert result["status"] == "green"


class TestHelperWithChildPID:
    """Case 13: helper record with child PID that gets killed."""

    def test_helper_child_pid_killed(self):
        """Child process killed but no finish() -> red."""
        now = _now()
        rec = _record(
            kind="helper",
            pid=5678,
            started_at=now - timedelta(minutes=1),
            finished_at=None,
        )

        def mock_alive(pid, run_id):
            return False

        with patch("worker_runs._is_process_alive", side_effect=mock_alive):
            result = worker_runs.evaluate(rec, now)
            assert result["status"] == "red"


class TestUnknownKind:
    """Case 14: unknown worker kind -> unknown."""

    def test_unknown_kind_returns_unknown(self):
        """Kind "foo" is not recognized -> unknown."""
        now = _now()
        rec = _record(kind="foo")
        result = worker_runs.evaluate(rec, now)
        assert result["status"] == "unknown"
        assert "cannot determine limits" in result["reason"]


class TestMultipleRecords:
    """Case 15: concurrent records for same ticket on one machine."""

    def test_two_builders_same_ticket(self):
        """Two builder records with different run_ids -> both track independently."""
        now = _now()
        rec1 = _record(run_id="builder-001", project="marvin", ticket_number=100)
        rec2 = _record(
            run_id="builder-002",
            project="marvin",
            ticket_number=100,
            started_at=now - timedelta(minutes=1),
        )

        result1 = worker_runs.evaluate(rec1, now)
        result2 = worker_runs.evaluate(rec2, now)

        # Both should be evaluated independently
        assert result1["status"] == "green"
        assert result2["status"] == "green"


class TestResetProgressDeadline:
    """Case 16: WorkerRun.reset_progress_deadline() increments resets_used."""

    def test_reset_increments_counter(self):
        """Calling reset_progress_deadline increments resets_used."""
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("worker_runs.RUNS_DIR", Path(tmpdir)):
                run = worker_runs.start(kind="builder", run_id="reset-test")
                # Read the record to verify resets_used
                recs = worker_runs.read_runs()
                assert len(recs) == 1
                assert recs[0]["resets_used"] == 0

                # Reset
                run.reset_progress_deadline()

                # Read again
                recs = worker_runs.read_runs()
                assert len(recs) == 1
                assert recs[0]["resets_used"] == 1


class TestStartAndProgress:
    """Integration: start(), progress(), finish() lifecycle."""

    def test_full_lifecycle(self):
        """Start -> progress -> finish -> evaluate each stage."""
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch("worker_runs.RUNS_DIR", Path(tmpdir)):
                now = _now()

                # Start
                run = worker_runs.start(
                    kind="builder",
                    run_id="lifecycle-1",
                    pid=9999,
                )
                recs = worker_runs.read_runs()
                assert len(recs) == 1
                assert recs[0]["status"] is None

                # Progress
                run.progress()
                recs = worker_runs.read_runs()
                assert len(recs) == 1

                # Finish
                run.finish("passed")
                recs = worker_runs.read_runs()
                assert len(recs) == 1
                assert recs[0]["status"] == "passed"

                # Evaluate
                result = worker_runs.evaluate(recs[0], now)
                assert result["status"] == "green"
