"""job_report.py (#1123, ADR 0083): any scheduled job becomes an honest job_events run. Tries to break it: a refusal
that exits 0, an error-skip, an intentional skip, a crash, a kill, a missing program, a flood of output, binary junk,
output on stderr only, a bad job name."""
from __future__ import annotations
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import job_report as jr  # noqa: E402

PY = sys.executable


@pytest.fixture(autouse=True)
def patch_reservations(tmp_path, monkeypatch):
    """Isolate reservations to tmp_path; prevent real ~/.claude/reservations access."""
    try:
        import reservations
        leases_dir = tmp_path / "reservations"
        monkeypatch.setattr(reservations, "LEASES_DIR", leases_dir)
        monkeypatch.setattr(reservations, "ACQUIRE_LOCK", leases_dir / ".acquire.lock")
    except ImportError:
        pass


def _run(tmp_path, code, job="nightly"):
    out, err = io.StringIO(), io.StringIO()
    rc = jr.run(job, [PY, "-c", code], directory=tmp_path, out=out, err=err)
    doc = json.loads((tmp_path / f"{job}.json").read_text()) if (tmp_path / f"{job}.json").exists() else None
    return rc, (doc["runs"][-1] if doc else None), out.getvalue(), err.getvalue()


def test_a_clean_run_passes_and_its_output_still_reaches_the_launchd_logs(tmp_path):
    rc, run, out, err = _run(tmp_path, "import sys; print('hello'); print('warn', file=sys.stderr)")
    assert rc == 0 and run["status"] == "passed" and out == "hello\n" and err == "warn\n"


def test_a_refusal_that_exits_zero_is_a_failed_run(tmp_path):
    rc, run, *_ = _run(tmp_path, "print('REFUSING to run: conflict markers in lexicon.md')")
    assert rc == 0 and run["status"] == "failed" and "REFUSING" in run["error"]


def test_a_refusal_on_stderr_with_a_timestamp_prefix_is_caught(tmp_path):
    _, run, *_ = _run(tmp_path, "import sys; print('[12:00] REFUSING to push', file=sys.stderr)")
    assert run["status"] == "failed"


@pytest.mark.parametrize("line, failed", [
    ("skipped: the Mini already built today's digest", False),
    ("Skipping: nothing to do", False),
    ("skipped because the token check failed", True),
    ("skipping research: OAuth error 401", True),
    ("the word refusing in lower case is not a refusal", False),
])
def test_only_a_skip_caused_by_an_error_fails(tmp_path, line, failed):
    _, run, *_ = _run(tmp_path, f"print({line!r})")
    assert (run["status"] == "failed") is failed


def test_a_non_zero_exit_fails_with_the_last_line_and_passes_the_status_on(tmp_path):
    rc, run, *_ = _run(tmp_path, "print('step 1'); print('boom: no disk'); raise SystemExit(3)")
    assert rc == 3 and run["status"] == "failed" and run["error"] == "exited with status 3: boom: no disk"


def test_a_killed_job_is_a_failure_with_a_shell_style_status(tmp_path):
    rc, run, *_ = _run(tmp_path, "import os, signal; os.kill(os.getpid(), signal.SIGKILL)")
    assert rc == 137 and run["status"] == "failed"


def test_a_missing_program_is_recorded_not_raised(tmp_path):
    rc = jr.run("nightly", ["/nonexistent/prog"], directory=tmp_path, out=io.StringIO(), err=io.StringIO())
    run = json.loads((tmp_path / "nightly.json").read_text())["runs"][-1]
    assert rc == 127 and run["status"] == "failed" and "could not start" in run["error"]


def test_a_flood_of_output_and_binary_junk_stream_through(tmp_path):
    rc, run, out, _ = _run(tmp_path, "import sys\nfor i in range(20000): print('x' * 50)\nsys.stdout.buffer.write(b'\\xff\\xfe\\x00 end\\n')")
    assert rc == 0 and run["status"] == "passed" and out.count("\n") == 20001 and len(run["summary"]) <= 200


@pytest.mark.parametrize("job", ["", "../etc", "A", "a b", "x" * 80, "nightly;rm"])
def test_a_bad_job_name_writes_nothing_anywhere(tmp_path, job):
    assert jr.run(job, ["/bin/true"], directory=tmp_path) == 2
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("argv", [[], ["job"], ["job", "--"], ["a", "b", "--", "/bin/true"]])
def test_the_cli_refuses_a_malformed_call(argv):
    assert jr.main(argv) == 2


# ── resource tracking (ticket #1201) ────────────────────────────────────────────

def test_job_report_captures_wall_time_in_resource_tracking(tmp_path):
    """job_report captures wall_time_s in the job_events record, >= sleep duration."""
    rc, run, *_ = _run(tmp_path, "import time; time.sleep(0.1); print('done')")
    assert rc == 0
    assert run["status"] == "passed"
    assert "wall_time_s" in run, "wall_time_s should be recorded"
    assert run["wall_time_s"] >= 0.1, "wall_time_s should be >= sleep duration"


def test_job_report_captures_cpu_time_and_peak_rss(tmp_path):
    """job_report captures cpu_time_s and peak_rss from the reaped child process."""
    # Burn CPU and allocate memory to ensure measurable values
    code = """
import time
import ctypes
# Allocate 10 MB to get measurable peak_rss
data = bytearray(10 * 2**20)
# Burn CPU for measurable cpu_time_s
for i in range(10000000):
    _ = i * i
print('done')
"""
    rc, run, *_ = _run(tmp_path, code)
    assert rc == 0
    assert run["status"] == "passed"
    # CPU time should be measurable (> 0.01 s for the loop)
    assert "cpu_time_s" in run, "cpu_time_s should be recorded"
    assert run["cpu_time_s"] > 0, f"cpu_time_s should be > 0, got {run.get('cpu_time_s')}"
    # Peak RSS should be measurable (at least 10 MB from the allocation)
    assert "peak_rss" in run, "peak_rss should be recorded"
    assert run["peak_rss"] >= 10 * 2**20, f"peak_rss should be >= 10 MB, got {run.get('peak_rss')}"


def test_job_report_calls_reservations_acquire_before_popen(tmp_path, monkeypatch):
    """job_report calls reservations.acquire() before Popen and release() after wait()."""
    acquired = []
    released = []
    call_order = []

    def mock_acquire(job, needs):
        acquired.append((job, needs))
        call_order.append("acquire")
        return {"job": job, "pid": os.getpid()}

    def mock_release(job):
        released.append(job)
        call_order.append("release")

    try:
        import os
        import reservations
        monkeypatch.setattr(reservations, "acquire", mock_acquire)
        monkeypatch.setattr(reservations, "release", mock_release)

        rc, run, *_ = _run(tmp_path, "print('work')")
        assert rc == 0
        assert len(acquired) > 0, "reservations.acquire() should be called"
        assert len(released) > 0, "reservations.release() should be called"
        assert call_order[0] == "acquire", "acquire should be called before release"
        assert call_order[-1] == "release", "release should be called after acquire"
    except ImportError:
        pytest.skip("reservations not available")


def test_job_report_blocks_when_acquire_returns_none(tmp_path, monkeypatch):
    """job_report blocks the job and returns 0 when acquire() returns None (no room)."""
    def mock_acquire(job, needs):
        return None  # No room available

    try:
        import reservations
        monkeypatch.setattr(reservations, "acquire", mock_acquire)

        rc, run, *_ = _run(tmp_path, "import sys; sys.exit(42)")  # Command should NOT run
        assert rc == 0, "Should return 0 when blocked, not the command's exit code"
        assert run["status"] == "blocked", "Should be marked as blocked, not passed"
        assert "No resource headroom" in run.get("error", ""), "Should explain the block reason"
    except ImportError:
        pytest.skip("reservations not available")


def test_job_report_runs_job_when_acquire_raises_error(tmp_path, monkeypatch):
    """When acquire() raises (infrastructure error), the job runs anyway (fail-open)."""
    def mock_acquire(job, needs):
        raise ValueError("LEASES_DIR creation failed")  # Infrastructure fault

    try:
        import reservations
        monkeypatch.setattr(reservations, "acquire", mock_acquire)

        # Even though acquire() fails, the job should run with its command's exit code
        rc, run, *_ = _run(tmp_path, "import sys; print('ran anyway'); sys.exit(42)")
        assert rc == 42, f"Should run job and pass its exit code, got {rc}"
        assert run["status"] == "failed", "Job status reflects the command's failure"
        assert "ran anyway" in run.get("summary", ""), "Job should have run"
    except ImportError:
        pytest.skip("reservations not available")
