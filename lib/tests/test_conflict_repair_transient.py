"""A repair that failed for a reason outside the PR is tried again; repair runs the affected tests (marvin#1704).

2026-12-10: #1624 and #1647 failed repair with "pytest … timed out after 1500 seconds" while the Mini ran at load
12-16. attempt() remembered every failure against the head commit, so neither PR was repaired again until someone
pushed. And repair ran the whole ~8,000-test suite, which is why it timed out.
    ~/.agents/venv/bin/python -m pytest lib/tests/test_conflict_repair_transient.py -v
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conflict_repair as cr  # noqa: E402

PR = {"number": 5, "headRefName": "h", "headRefOid": "sha1"}
TIMEOUT = f"tests fail after resolving the conflict:\n{cr.TRANSIENT_MARK} the test run timed out after 1500 s"
REAL = "tests fail after resolving the conflict:\nFAILED lib/tests/test_x.py::test_y - assert 1 == 2"


@pytest.fixture
def clone(monkeypatch):
    monkeypatch.setattr(cr, "where", lambda repo: ("/clone", "main"))


def _repair(reason, calls=None):
    def run(repo, head, clone, base, pr=None):
        if calls is not None:
            calls.append(pr["headRefOid"])
        return {"outcome": "rebuild", "files": ["a.py"], "reason": reason, "cost_usd": 0.0}
    return run


# ── which reasons are transient ──

@pytest.mark.parametrize("reason", [
    TIMEOUT,
    "repair could not run: Command '['git', 'fetch']' timed out after 300 seconds",
    "repair could not run: fatal: unable to access 'https://github.com/o/r/': Could not resolve host: github.com",
    "tests fail after resolving the conflict:\nOSError: [Errno 28] No space left on device",
    "repair could not run: error: RPC failed; curl 56 Connection reset by peer",
])
def test_reasons_outside_the_pr_are_transient(reason):
    assert cr.transient(reason)


@pytest.mark.parametrize("reason", [
    REAL,
    # a real assertion whose message mentions a timeout is the PR's failure, not the machine's
    "tests fail after resolving the conflict:\nAssertionError: expected 'timed out after 30 s' in the log",
    "real conflicts (an existing line changed on both sides) in: a.py",
    "model resolution verification failed",
    "",
])
def test_the_prs_own_failures_are_not_transient(reason):
    assert not cr.transient(reason)


# ── attempt() ──

def test_a_test_timeout_leaves_the_pr_eligible_on_the_next_scan(tmp_path, clone):
    state, calls = tmp_path / "s.json", []
    first = cr.attempt("o/r", PR, cr.Budget(5), state, _repair(TIMEOUT, calls))
    assert first["outcome"] == "later" and first.get("transient")
    cr.attempt("o/r", PR, cr.Budget(5), state, _repair(TIMEOUT, calls))
    assert calls == ["sha1", "sha1"]                       # tried again, same commit


def test_a_real_failure_is_remembered_as_before(tmp_path, clone):
    state, calls = tmp_path / "s.json", []
    assert cr.attempt("o/r", PR, cr.Budget(5), state, _repair(REAL, calls))["outcome"] == "rebuild"
    again = cr.attempt("o/r", PR, cr.Budget(5), state, _repair(REAL, calls))
    assert calls == ["sha1"] and again["outcome"] == "rebuild" and again["cost_usd"] == 0.0


def test_three_timeouts_in_a_row_on_one_commit_are_remembered_and_say_so(tmp_path, clone):
    state, calls = tmp_path / "s.json", []
    outs = [cr.attempt("o/r", PR, cr.Budget(5), state, _repair(TIMEOUT, calls)) for _ in range(4)]
    assert [o["outcome"] for o in outs] == ["later", "later", "rebuild", "rebuild"]
    assert calls == ["sha1"] * 3                           # the 4th is answered from memory, no run
    rec = json.loads(state.read_text())["o/r#5"]
    assert rec["failed_sha"] == "sha1" and "3 transient failures in a row" in rec["reason"]


def test_a_new_commit_starts_the_transient_count_again(tmp_path, clone):
    state, calls = tmp_path / "s.json", []
    for _ in range(2):
        cr.attempt("o/r", PR, cr.Budget(5), state, _repair(TIMEOUT, calls))
    for _ in range(2):
        out = cr.attempt("o/r", {**PR, "headRefOid": "sha2"}, cr.Budget(5), state, _repair(TIMEOUT, calls))
    assert out["outcome"] == "later"


def test_transient_retries_still_spend_the_scan_budget(tmp_path, clone):
    state, calls, budget = tmp_path / "s.json", [], cr.Budget(2)
    outs = [cr.attempt("o/r", {**PR, "number": n}, budget, state, _repair(TIMEOUT, calls)) for n in (1, 2, 3)]
    assert len(calls) == 2 and outs[2] == {"outcome": "later", "cost_usd": 0.0}


def test_transient_failures_never_count_toward_the_repair_alarm(tmp_path, clone):
    state = tmp_path / "s.json"
    for _ in range(2):
        cr.attempt("o/r", PR, cr.Budget(5), state, _repair(TIMEOUT))
    assert cr.read_failures(state) == ([], 0)              # not a failure, and not an "undated" one either


def test_a_remembered_failure_keeps_its_history_when_a_later_commit_times_out(tmp_path, clone):
    state = tmp_path / "s.json"
    cr.attempt("o/r", PR, cr.Budget(5), state, _repair(REAL))
    cr.attempt("o/r", {**PR, "headRefOid": "sha2"}, cr.Budget(5), state, _repair(TIMEOUT))
    events, undated = cr.read_failures(state)
    assert len(events) == 1 and undated == 0


# ── the test step runs the affected set ──

def _repo(tmp_path):
    r = tmp_path / "repo"
    (r / "lib" / "tests").mkdir(parents=True)
    (r / "lib" / "alpha.py").write_text("X = 1\n")
    (r / "lib" / "beta.py").write_text("Y = 2\n")
    (r / "lib" / "tests" / "test_alpha.py").write_text("import alpha\n")
    (r / "lib" / "tests" / "test_beta.py").write_text("import beta\n")
    (r / "conftest.py").write_text("")
    subprocess.run(["git", "init", "-q"], cwd=r, check=True)
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    return r


def test_the_test_step_selects_only_the_tests_the_change_reaches(tmp_path):
    r = _repo(tmp_path)
    args, env, selected = cr.pytest_plan(str(r), ["lib/alpha.py"])
    try:
        assert selected and Path(env["MARVIN_SELECTED_TESTS"]) == selected
        picked = selected.read_text().split()
        assert "lib/tests/test_alpha.py" in picked and "lib/tests/test_beta.py" not in picked
    finally:
        if selected:
            selected.unlink(missing_ok=True)


def test_a_change_to_how_all_tests_run_selects_the_full_suite(tmp_path):
    r = _repo(tmp_path)
    args, env, selected = cr.pytest_plan(str(r), ["conftest.py", "lib/alpha.py"])
    assert selected is None and "MARVIN_SELECTED_TESTS" not in env


def test_the_selection_file_is_removed_after_the_run(tmp_path, monkeypatch):
    r = _repo(tmp_path)
    seen, real = {}, subprocess.run

    def fake_run(cmd, cwd=None, env=None, **kw):
        if "pytest" not in cmd:                            # git, from the selection: the real thing
            return real(cmd, cwd=cwd, env=env, **kw)
        seen["file"] = Path(env["MARVIN_SELECTED_TESTS"])
        assert seen["file"].exists()
        return subprocess.CompletedProcess(cmd, 0, "1 passed", "")
    monkeypatch.setattr(cr.subprocess, "run", fake_run)
    ok, _ = cr.default_tests(cr.MARVIN, str(r), ["lib/alpha.py"])
    assert ok and not seen["file"].exists()


def test_nothing_collected_from_a_selection_is_a_pass(tmp_path, monkeypatch):
    r = _repo(tmp_path)
    real = subprocess.run
    monkeypatch.setattr(cr.subprocess, "run", lambda cmd, **kw: real(cmd, **kw) if "pytest" not in cmd
                        else subprocess.CompletedProcess(cmd, 5, "no tests ran", ""))
    assert cr.default_tests(cr.MARVIN, str(r), ["lib/alpha.py"])[0]


def test_a_test_timeout_is_reported_as_transient(tmp_path, monkeypatch):
    r = _repo(tmp_path)

    real = subprocess.run

    def slow(cmd, **kw):
        if "pytest" not in cmd:
            return real(cmd, **kw)
        raise subprocess.TimeoutExpired(cmd, 1500)
    monkeypatch.setattr(cr.subprocess, "run", slow)
    ok, out = cr.default_tests(cr.MARVIN, str(r), ["lib/alpha.py"])
    assert not ok and cr.transient(f"tests fail after resolving the conflict:\n{out}")
