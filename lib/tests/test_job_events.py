"""Tests for job_events.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_job_events.py -v
"""
from __future__ import annotations
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import job_events as je  # noqa: E402

T0 = datetime(2026, 10, 5, 12, tzinfo=timezone.utc)


def read(tmp_path, job="demo"):
    return json.loads((tmp_path / f"{job}.json").read_text())


def test_a_run_records_each_step_as_it_happens(tmp_path):
    with je.job_run("demo", directory=tmp_path) as run:
        run.step("fetching", "18 repos")
        doc = read(tmp_path)  # visible mid-run, so the dashboard can show progress
        assert doc["runs"][-1]["status"] == "running"
        assert doc["runs"][-1]["steps"][-1]["step"] == "fetching"
        run.step("writing")
    last = read(tmp_path)["runs"][-1]
    assert last["status"] == "passed" and last["finished_at"]
    assert [s["step"] for s in last["steps"]] == ["fetching", "writing"]


def test_a_summary_can_be_attached_to_the_run(tmp_path):
    with je.job_run("demo", directory=tmp_path) as run:
        run.summary("30 projects")
    assert read(tmp_path)["runs"][-1]["summary"] == "30 projects"


def test_an_exception_marks_the_run_failed_with_the_error_and_still_raises(tmp_path):
    try:
        with je.job_run("demo", directory=tmp_path) as run:
            run.step("fetching")
            raise RuntimeError("offline")
    except RuntimeError:
        pass
    else:
        raise AssertionError("must re-raise")
    last = read(tmp_path)["runs"][-1]
    assert last["status"] == "failed" and "offline" in last["error"]
    assert last["steps"][-1]["step"] == "fetching"


def test_history_keeps_only_the_most_recent_runs(tmp_path):
    for i in range(je.KEEP_RUNS + 5):
        with je.job_run("demo", directory=tmp_path) as run:
            run.summary(f"run {i}")
    runs = read(tmp_path)["runs"]
    assert len(runs) == je.KEEP_RUNS
    assert runs[-1]["summary"] == f"run {je.KEEP_RUNS + 4}"


def test_recording_never_breaks_the_job_it_observes(tmp_path):
    blocker = tmp_path / "blocked"
    blocker.write_text("a file where the directory should be")
    with je.job_run("demo", directory=blocker / "sub") as run:  # cannot be created
        run.step("still works")
    # no exception escaped


def test_a_corrupt_history_file_is_replaced_not_fatal(tmp_path):
    (tmp_path / "demo.json").write_text("{nope")
    with je.job_run("demo", directory=tmp_path):
        pass
    assert read(tmp_path)["runs"][-1]["status"] == "passed"


def test_status_of_distinguishes_running_idle_failed_and_crashed():
    def doc(status, started_ago_min, finished=True):
        s = T0 - timedelta(minutes=started_ago_min)
        return {"job": "x", "runs": [{"status": status, "started_at": s.isoformat(), "finished_at": (s.isoformat() if finished else None), "steps": []}]}

    assert je.status_of(doc("running", 1, finished=False), T0) == "running"
    assert je.status_of(doc("running", 120, finished=False), T0) == "crashed"  # started long ago, never finished
    assert je.status_of(doc("passed", 5), T0) == "idle"
    assert je.status_of(doc("failed", 5), T0) == "failed"
    assert je.status_of({"job": "x", "runs": []}, T0) == "never"


def test_a_job_can_mark_its_run_failed_without_raising(tmp_path):
    with je.job_run("demo", directory=tmp_path) as run:
        run.fail("rate limited; kept last good")
    last = read(tmp_path)["runs"][-1]
    assert last["status"] == "failed" and last["error"] == "rate limited; kept last good"


def test_reporting_the_same_step_again_updates_it_instead_of_adding_a_duplicate(tmp_path):
    with je.job_run("demo", directory=tmp_path) as run:
        run.step("GitHub repos")
        run.step("GitHub repos", "18 found")
        run.step("Local folders")
    steps = read(tmp_path)["runs"][-1]["steps"]
    assert [(s["step"], s["detail"]) for s in steps] == [("GitHub repos", "18 found"), ("Local folders", "")]


# ── generic reporting for launchd jobs ──────────────────────────────────────

def test_job_id_comes_from_the_launchd_label_when_there_is_one(monkeypatch):
    monkeypatch.setenv("XPC_SERVICE_NAME", "com.marvin.research-colony")
    assert je.job_id("fallback") == "research-colony"
    monkeypatch.setenv("XPC_SERVICE_NAME", "com.giles.tidy-agent")
    assert je.job_id("fallback") == "tidy-agent"
    monkeypatch.setenv("XPC_SERVICE_NAME", "0")  # what a terminal session sets
    assert je.job_id("fallback") == "fallback"
    monkeypatch.delenv("XPC_SERVICE_NAME")
    assert je.job_id("fallback") == "fallback"


def test_reported_wraps_a_main_function_and_names_the_run_after_the_launchd_label(tmp_path, monkeypatch):
    monkeypatch.setattr(je, "JOBS_DIR", tmp_path)
    monkeypatch.setenv("XPC_SERVICE_NAME", "com.marvin.daily-digest")

    @je.reported("check-and-trigger-merge", "Merge trigger")
    def main():
        je.step("Doing the thing", "detail")
        return 7

    assert main() == 7
    doc = json.loads((tmp_path / "daily-digest.json").read_text())
    assert doc["runs"][-1]["status"] == "passed"
    assert doc["runs"][-1]["steps"][0]["step"] == "Doing the thing"


def test_reported_records_failures_and_reraises(tmp_path, monkeypatch):
    monkeypatch.setattr(je, "JOBS_DIR", tmp_path)
    monkeypatch.delenv("XPC_SERVICE_NAME", raising=False)

    @je.reported("boom-job")
    def main():
        raise ValueError("bad input")

    try:
        main()
    except ValueError:
        pass
    else:
        raise AssertionError("must re-raise")
    assert json.loads((tmp_path / "boom-job.json").read_text())["runs"][-1]["status"] == "failed"


def test_a_clean_sys_exit_is_a_pass_and_a_nonzero_exit_is_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(je, "JOBS_DIR", tmp_path)
    monkeypatch.delenv("XPC_SERVICE_NAME", raising=False)

    @je.reported("exits-ok")
    def ok():
        sys.exit(0)

    @je.reported("exits-bad")
    def bad():
        sys.exit(3)

    for fn in (ok, bad):
        try:
            fn()
        except SystemExit:
            pass
    assert json.loads((tmp_path / "exits-ok.json").read_text())["runs"][-1]["status"] == "passed"
    assert json.loads((tmp_path / "exits-bad.json").read_text())["runs"][-1]["status"] == "failed"


def test_a_nonzero_exit_keeps_the_reason_the_job_gave(tmp_path, monkeypatch):
    # marvin#1123 0.5: "exited with status 1" must not replace the real reason ("OAuth session expired").
    monkeypatch.setattr(je, "JOBS_DIR", tmp_path)
    monkeypatch.delenv("XPC_SERVICE_NAME", raising=False)

    @je.reported("says-why")
    def main():
        je._CURRENT[-1].fail("running review: claude exit 1: OAuth session expired")
        sys.exit(1)

    try:
        main()
    except SystemExit as e:
        assert e.code == 1
    run = json.loads((tmp_path / "says-why.json").read_text())["runs"][-1]
    assert run["status"] == "failed"
    assert run["error"] == "running review: claude exit 1: OAuth session expired"


def test_a_clean_exit_after_a_recorded_failure_is_still_a_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(je, "JOBS_DIR", tmp_path)
    monkeypatch.delenv("XPC_SERVICE_NAME", raising=False)

    @je.reported("fails-then-exits-0")
    def main():
        je._CURRENT[-1].fail("half done")
        sys.exit(0)

    try:
        main()
    except SystemExit:
        pass
    run = json.loads((tmp_path / "fails-then-exits-0.json").read_text())["runs"][-1]
    assert (run["status"], run["error"]) == ("failed", "half done")


def test_step_outside_any_run_is_a_harmless_no_op():
    je.step("nothing is running")  # must not raise


# ── blocked: the job ran fine but couldn't do its work (marvin#1421) ───────────────────────────────────────────────

def test_a_blocked_run_finishes_blocked_with_its_reason(tmp_path):
    with je.job_run("demo", directory=tmp_path) as run:
        run.block("disk 13.4 GB free on mac-mini-1, minimum 15")
    last = read(tmp_path)["runs"][-1]
    assert last["status"] == "blocked" and "13.4 GB" in last["error"] and last["finished_at"]
    assert je.status_of(read(tmp_path)) == "blocked"


def test_a_failure_outranks_a_block(tmp_path):
    with je.job_run("demo", directory=tmp_path) as run:
        run.block("no machine")
        run.fail("boom")
    assert read(tmp_path)["runs"][-1]["status"] == "failed"


def test_a_blocked_run_is_not_an_error_log_entry(tmp_path, monkeypatch):
    import error_log
    seen = []
    monkeypatch.setattr(error_log, "record", lambda *a, **k: seen.append(a))
    with je.job_run("demo", directory=tmp_path) as run:
        run.block("no machine")
    assert seen == []   # the stall health check reports it, once, through the one alert path


# ── resource usage tracking (ticket #1201) ────────────────────────────────────────────────────

def test_record_includes_peak_rss_cpu_time_wall_time_fields(tmp_path):
    """job_events record carries peak_rss, cpu_time_s, wall_time_s when set."""
    with je.job_run("demo", directory=tmp_path) as run:
        # Set resource fields (via a setter or directly on record)
        run.record["peak_rss"] = 500 * 2**20
        run.record["cpu_time_s"] = 25.5
        run.record["wall_time_s"] = 30.0
    last = read(tmp_path)["runs"][-1]
    assert last.get("peak_rss") == 500 * 2**20
    assert last.get("cpu_time_s") == 25.5
    assert last.get("wall_time_s") == 30.0


def test_resource_fields_never_raise_when_unset(tmp_path):
    """job_events record works without resource fields (never raises, never requires them)."""
    with je.job_run("demo", directory=tmp_path) as run:
        run.step("work")
        # Don't set any resource fields
    last = read(tmp_path)["runs"][-1]
    # Must be present but may be missing, None, or absent
    assert last.get("peak_rss") is None or isinstance(last.get("peak_rss"), int)
    assert last.get("cpu_time_s") is None or isinstance(last.get("cpu_time_s"), (int, float))
    assert last.get("wall_time_s") is None or isinstance(last.get("wall_time_s"), (int, float))
