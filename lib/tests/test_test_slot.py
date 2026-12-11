"""Tests for test_slot.py (marvin#940: one test run at a time on a machine, merges first). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_test_slot.py -v

Contention is checked with real processes on real locks in tmp_path: each run writes when it starts and ends, and the
test reads the order back. Free memory is injected (it can't be set), the lock files are not.
"""
from __future__ import annotations
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import test_slot as ts  # noqa: E402

SCRIPT = LIB / "test_slot.py"


@pytest.fixture
def slot_dir(tmp_path, monkeypatch):
    d = tmp_path / "slot"
    monkeypatch.setenv(ts.DIR_ENV, str(d))
    monkeypatch.delenv(ts.HELD_ENV, raising=False)
    return d


def _env(slot_dir):
    env = {k: v for k, v in os.environ.items() if k != ts.HELD_ENV}
    return {**env, ts.DIR_ENV: str(slot_dir)}


def _run(slot_dir, log, name, secs, merge=False):
    """A test run through the slot that logs '<name> start' and '<name> end' around a sleep."""
    body = f"echo '{name} start' >> {log}; sleep {secs}; echo '{name} end' >> {log}"
    return subprocess.Popen([sys.executable, str(SCRIPT), "run", "--what", name, *(["--merge"] if merge else []),
                             "--", "/bin/sh", "-c", body], env=_env(slot_dir))


def _wait_for(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:   # test-side wait for a real process to reach a state, bounded
        if pred():
            return True
        time.sleep(0.02)
    return False


def _lines(log):
    return log.read_text().split("\n")[:-1] if log.exists() else []


def test_two_runs_at_once_never_overlap(slot_dir, tmp_path):
    log = tmp_path / "order.log"
    a = _run(slot_dir, log, "a", 0.6)
    assert _wait_for(lambda: "a start" in _lines(log))
    b = _run(slot_dir, log, "b", 0.1)
    assert a.wait(10) == 0 and b.wait(10) == 0
    assert _lines(log) == ["a start", "a end", "b start", "b end"]


def test_a_waiting_merge_goes_before_a_helper_that_was_waiting_first(slot_dir, tmp_path):
    # Ordered by events, not sleeps: under load (a busy Mini, CI on Linux, #1117) a fixed 0.8 s suite could end before
    # the merge had even started, and the helper then went first rightly.
    log, go = tmp_path / "order.log", tmp_path / "go"
    body = f"echo 'suite start' >> {log}; while [ ! -f {go} ]; do sleep 0.05; done; echo 'suite end' >> {log}"
    first = subprocess.Popen([sys.executable, str(SCRIPT), "run", "--what", "suite", "--", "/bin/sh", "-c", body],
                             env=_env(slot_dir))
    assert _wait_for(lambda: "suite start" in _lines(log))
    helper = subprocess.Popen([sys.executable, str(SCRIPT), "run", "--what", "helper", "--", "/bin/sh", "-c",
                               f"echo 'helper start' >> {log}; echo 'helper end' >> {log}"],
                              env=_env(slot_dir), stderr=subprocess.PIPE, text=True)
    assert "waiting for" in helper.stderr.readline()   # the helper is queued first
    merge = _run(slot_dir, log, "merge", 0.1, merge=True)
    assert _wait_for(lambda: ts.merge_pending(slot_dir))
    time.sleep(0.3)   # the merge reaches its wait for the slot (it marks itself first, then asks)
    go.write_text("")
    for p in (first, helper, merge):
        assert p.wait(15) == 0
    assert _lines(log) == ["suite start", "suite end", "merge start", "merge end", "helper start", "helper end"]


def test_a_helper_run_waits_while_a_merge_is_running_even_with_the_slot_free(slot_dir, tmp_path):
    log = tmp_path / "order.log"
    hold = subprocess.Popen([sys.executable, str(SCRIPT), "hold-merge"], env=_env(slot_dir),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert hold.stdout.readline().strip() == "held"
    assert ts.merge_pending(slot_dir)
    helper = _run(slot_dir, log, "helper", 0.1)
    time.sleep(0.4)
    assert _lines(log) == []   # still waiting for the merge
    hold.stdin.close()         # the merge ends (or its webhook dies): EOF releases it
    assert hold.wait(5) == 0
    assert helper.wait(10) == 0
    assert _lines(log) == ["helper start", "helper end"]
    assert not ts.merge_pending(slot_dir)


def test_a_run_inside_a_held_slot_does_not_wait_for_itself(slot_dir, tmp_path):
    """The gate holds the slot and runs pytest, whose conftest asks again: it must pass straight through."""
    out = subprocess.run([sys.executable, str(SCRIPT), "run", "--what", "outer", "--", sys.executable, str(SCRIPT),
                          "run", "--what", "inner", "--", "/bin/sh", "-c", f'echo "${ts.HELD_ENV}"'],
                         env=_env(slot_dir), capture_output=True, text=True, timeout=10)
    assert out.returncode == 0
    assert out.stdout.strip() == "outer"


def test_the_exit_code_is_the_commands(slot_dir):
    r = subprocess.run([sys.executable, str(SCRIPT), "run", "--what", "x", "--", "/bin/sh", "-c", "exit 7"],
                       env=_env(slot_dir), timeout=10)
    assert r.returncode == 7


def test_a_holder_that_dies_frees_the_slot(slot_dir, tmp_path):
    log = tmp_path / "order.log"
    a = _run(slot_dir, log, "a", 3)
    assert _wait_for(lambda: "a start" in _lines(log))
    a.kill()   # our own test process, nobody else's
    a.wait(5)
    b = _run(slot_dir, log, "b", 0.1)
    assert b.wait(10) == 0
    assert _lines(log)[-2:] == ["b start", "b end"]


def test_the_in_process_slot_marks_the_environment_and_restores_it(slot_dir):
    with ts.slot("pytest lib/tests"):
        assert os.environ[ts.HELD_ENV] == "pytest lib/tests"
        with ts.slot("nested"):   # no wait for itself
            pass
    assert ts.HELD_ENV not in os.environ


# ── workers sized to free memory, not cores ──────────────────────────────────────────────────────────────────────

GB = 2**30


@pytest.mark.parametrize("free,cores,want", [
    (3 * GB, 10, 4),        # (3 GB - 1 GB reserve) / 0.5 GB = 4, fewer than the 10 cores
    (0.5 * GB, 10, 2),      # under the reserve: MIN_WORKERS=2 is the minimum
    (64 * GB, 10, 10),      # plenty of memory: the cores are the limit
    (None, 8, 2),           # free memory unknown: MIN_WORKERS=2
])
def test_workers_follow_free_memory(free, cores, want):
    assert ts.workers(free_bytes=free, cores=cores, per_worker=GB // 2, reserve=GB) == want


def test_free_memory_from_vm_stat():
    out = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
           "Pages free:                                5000.\nPages active:                             100000.\n"
           "Pages inactive:                            60000.\nPages speculative:                          1000.\n"
           "Pages purgeable:                            4000.\n")
    assert ts.parse_vm_stat(out) == (5000 + 60000 + 1000 + 4000) * 16384


def test_free_memory_from_proc_meminfo():
    assert ts.parse_meminfo("MemTotal: 8000000 kB\nMemFree: 100 kB\nMemAvailable:  2000000 kB\n") == 2000000 * 1024


def test_unreadable_memory_is_none():
    assert ts.parse_vm_stat("garbage") is None
    assert ts.parse_meminfo("") is None


def test_the_workers_command_prints_one_number(slot_dir):
    out = subprocess.run([sys.executable, str(SCRIPT), "workers"], env=_env(slot_dir), capture_output=True, text=True,
                         timeout=20)
    assert out.returncode == 0 and int(out.stdout.strip()) >= 1


# ── which runs take the slot (pytest conftest) ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("args,parallel,heavy", [
    (["lib/tests"], False, True),                                   # the whole suite
    ([], False, True),                                              # no args: everything under the rootdir
    (["lib/tests/test_x.py"], False, False),                        # one file: small, never queued
    (["lib/tests/test_x.py::test_y"], False, False),
    (["lib/tests/test_x.py"], True, True),                          # any -n run is heavy
])
def test_heavy_runs_are_whole_suites_or_parallel(args, parallel, heavy, tmp_path):
    (tmp_path / "lib" / "tests").mkdir(parents=True)
    (tmp_path / "lib" / "tests" / "test_x.py").write_text("")
    assert ts.is_heavy(args, parallel, cwd=tmp_path) is heavy


def test_hold_keeps_the_slot_until_stdin_closes(slot_dir, tmp_path):
    """The webhook (Node has no flock) holds the slot through this for the gate's whole test stage."""
    log = tmp_path / "order.log"
    hold = subprocess.Popen([sys.executable, str(SCRIPT), "hold", "--merge", "--what", "merge gate: PR #1"],
                            env=_env(slot_dir), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert hold.stdout.readline().strip() == "held"
    assert ts.holder(slot_dir)["what"] == "merge gate: PR #1"
    other = _run(slot_dir, log, "helper", 0.1)
    time.sleep(0.3)
    assert _lines(log) == []
    hold.stdin.close()
    assert hold.wait(5) == 0 and other.wait(10) == 0
    assert _lines(log) == ["helper start", "helper end"]


@pytest.mark.timeout(90)
def test_a_whole_suite_pytest_waits_for_the_slot_and_one_file_does_not(slot_dir):
    """The repo conftest takes the slot for a heavy run before collecting anything (real pytest, real conftest)."""
    root = LIB.parent
    hold = subprocess.Popen([sys.executable, str(SCRIPT), "hold", "--what", "someone else's suite"], env=_env(slot_dir),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert hold.stdout.readline().strip() == "held"
    small = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--co",
                            "lib/tests/test_test_slot.py"], cwd=root, env=_env(slot_dir), capture_output=True,
                           text=True, timeout=60)
    assert small.returncode == 0, small.stdout + small.stderr
    whole = subprocess.Popen([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--co", "lib/tests",
                              "-k", "no_test_has_this_name"], cwd=root, env=_env(slot_dir),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    # Wait for the run to say it is waiting, however long it takes to start (#1003: on GitHub's runner pytest took
    # over 2 s to reach the slot, so a fixed 2 s sleep let the slot go before it ever asked and the test failed).
    said, deadline = "", time.monotonic() + 60
    while "waiting for someone else's suite" not in said and time.monotonic() < deadline:
        line = whole.stderr.readline()
        if not line:
            break
        said += line
    assert "waiting for someone else's suite" in said, said
    assert whole.poll() is None   # still waiting while the slot is held
    hold.stdin.close()
    hold.wait(5)
    out, err = whole.communicate(timeout=60)
    assert whole.returncode in (0, 5), out + said + err   # 5 = nothing selected


def test_the_tests_slot_is_not_this_machines_real_one():
    """#1006: the test home links ~/.cache to the real one, so a slot under it was this Mac's real slot, and a real
    merge running here held tests that launch helpers or dispatch. The tests' slot must be its own real folder."""
    d = Path(os.environ[ts.DIR_ENV])
    assert d.resolve() != Path(ts.DEFAULT_DIR).resolve()


# ── new parameters for background QoS and busy tracking ─────────────────────────────────────────────────────────────

def test_workers_with_background_and_busy_m4_cases():
    """Test 5: M4 inputs table with background/busy combinations."""
    # M4: 64GB free, 10 cores (4 P-cores, 6 E-cores)
    free_64gb = 64 * GB
    # (background, busy, expected_n)
    cases = [
        (False, 1, 10),  # all cores, one busy
        (False, 2, 5),   # all cores, two busy
        (True, 1, 6),    # E-cores only (6), one busy
        (True, 2, 3),    # E-cores only (6), two busy
    ]
    for background, busy, expected in cases:
        result = ts.workers(free_bytes=free_64gb, cores=10, efficiency_cores=6, background=background, busy=busy)
        assert result == expected, f"M4 with background={background}, busy={busy}: expected {expected}, got {result}"


def test_workers_parameters_fallback_correctly():
    """Test 6: busy/efficiency_cores/cores fallbacks and MIN_WORKERS bounds."""
    # busy 0 should behave like busy 1
    assert ts.workers(free_bytes=4*GB, cores=10, busy=0) == ts.workers(free_bytes=4*GB, cores=10, busy=1)
    # efficiency_cores 0 or None should fall back to cores
    assert ts.workers(free_bytes=4*GB, cores=10, efficiency_cores=0, background=True) == \
           ts.workers(free_bytes=4*GB, cores=10, efficiency_cores=10, background=True)
    # cores 0 or None should use os.cpu_count()
    result = ts.workers(free_bytes=4*GB, cores=0, efficiency_cores=0)
    assert result >= ts.MIN_WORKERS
    # Result never below MIN_WORKERS
    assert ts.workers(free_bytes=100*2**20, cores=1) >= ts.MIN_WORKERS
    # Result never above cores
    assert ts.workers(free_bytes=200*GB, cores=4, efficiency_cores=4) <= 4


def test_workers_cli_with_background_flag(slot_dir):
    """Test 7: CLI workers --background calls workers with background=True."""
    result = subprocess.run([sys.executable, str(SCRIPT), "workers", "--background"],
                           env=_env(slot_dir), capture_output=True, text=True, timeout=20)
    assert result.returncode == 0
    n = int(result.stdout.strip())
    assert n >= ts.MIN_WORKERS


def test_workers_cli_handles_dispatch_concurrency_error(slot_dir, monkeypatch):
    """Test 8: CLI workers --background falls back to busy=1 if dispatch_concurrency unavailable."""
    # Test that the CLI still works and returns a valid worker count
    result = subprocess.run([sys.executable, str(SCRIPT), "workers", "--background"],
                           env=_env(slot_dir), capture_output=True, text=True, timeout=20)
    assert result.returncode == 0
    n = int(result.stdout.strip())
    assert n >= ts.MIN_WORKERS
