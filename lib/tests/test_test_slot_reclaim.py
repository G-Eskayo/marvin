"""Tests for reclaiming the test slot from an orphaned run (marvin#1770). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_test_slot_reclaim.py -v

2026-12-14: a pipeline worker's `pytest lib/tests/` lost its worker and held the Mac mini's slot for 11 hours; every
merge gate waited, timed out after 40 minutes and was retried. These try to break the fix: a holder whose session is
gone is stopped (with its children) when a merge is waiting and it is old enough; a live session's run, a merge's own
hold, a young run and a reused pid are never touched.
"""
from __future__ import annotations
import json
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


def _env(slot_dir, **extra):
    env = {k: v for k, v in os.environ.items() if k != ts.HELD_ENV}
    return {**env, ts.DIR_ENV: str(slot_dir), **extra}


def _wait_for(pred, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:   # test-side wait for a real process to reach a state, bounded
        if pred():
            return True
        time.sleep(0.05)
    return False


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie still answers kill(0); ask ps whether it's really running
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


# ── the decision, on a fake process table ───────────────────────────────────────────────────────────────────────────

NOW = 1_000_000.0


def table(rows):
    """rows: pid -> (ppid, comm, started_at). Returns the reader ts.reclaim_decision expects."""
    return lambda pid: (lambda r: None if r is None else {"pid": pid, "ppid": r[0], "comm": r[1], "started": r[2]})(rows.get(pid))


def decide(holder, rows, age_s=600, now=NOW):
    return ts.reclaim_decision(holder, read_proc=table(rows), now=now, orphan_age_s=age_s)


def test_an_old_holder_with_no_live_session_above_it_is_reclaimed():
    # The 12-14 case: pytest <- zsh <- launchd, the claude worker that started it gone.
    rows = {300: (200, "Python", NOW - 40_000), 200: (1, "zsh", NOW - 40_010), 1: (0, "launchd", 0)}
    d = decide({"pid": 300, "what": "pytest lib/tests/", "merge": False, "since": NOW - 40_000}, rows)
    assert d["reclaim"] is True
    assert "no live session" in d["why"]


def test_a_run_under_a_live_claude_or_terminal_is_never_reclaimed_however_old():
    for top in ("claude", "/Users/x/.local/bin/claude", "wezterm-gui", "tmux: server", "sshd", "login"):
        rows = {300: (200, "Python", NOW - 90_000), 200: (150, "zsh", NOW - 90_000), 150: (1, top, NOW - 90_000), 1: (0, "launchd", 0)}
        d = decide({"pid": 300, "what": "pytest", "merge": False, "since": NOW - 90_000}, rows)
        assert d["reclaim"] is False, top
        assert "live session" in d["why"]


def test_a_young_orphan_is_not_reclaimed_yet_and_says_when_it_will_be():
    rows = {300: (1, "Python", NOW - 100)}
    d = decide({"pid": 300, "what": "pytest", "merge": False, "since": NOW - 100}, rows, age_s=600)
    assert d["reclaim"] is False
    assert d["recheck_in_s"] == pytest.approx(500, abs=1)


def test_a_merge_s_own_hold_is_never_reclaimed():
    rows = {300: (1, "Python", NOW - 90_000)}
    assert decide({"pid": 300, "what": "merge gate", "merge": True, "since": NOW - 90_000}, rows)["reclaim"] is False


def test_a_reused_pid_is_not_killed():
    # holder.json says pid 300 took the slot 11 h ago, but the process now called 300 started a minute ago.
    rows = {300: (1, "Python", NOW - 60)}
    d = decide({"pid": 300, "what": "pytest", "merge": False, "since": NOW - 40_000}, rows)
    assert d["reclaim"] is False
    assert "pid" in d["why"]


def test_a_gone_or_unreadable_holder_is_left_alone():
    assert decide({"pid": 300, "what": "pytest", "merge": False, "since": NOW - 40_000}, {})["reclaim"] is False
    for junk in (None, {}, {"pid": "x"}, {"pid": 0}, {"pid": os.getpid(), "since": "soon"}, ["nope"]):
        assert decide(junk, {300: (1, "Python", 0)})["reclaim"] is False


def test_this_process_and_its_own_ancestors_are_never_reclaimed():
    me = os.getpid()
    d = ts.reclaim_decision({"pid": me, "what": "x", "merge": False, "since": time.time() - 90_000},
                            now=time.time(), orphan_age_s=1)
    assert d["reclaim"] is False


def test_the_orphan_age_has_a_safe_default_and_an_override(monkeypatch):
    monkeypatch.delenv(ts.ORPHAN_AGE_ENV, raising=False)
    assert ts.orphan_age_s() >= 40 * 60          # never shorter than the merge gate's own limit
    monkeypatch.setenv(ts.ORPHAN_AGE_ENV, "2")
    assert ts.orphan_age_s() == 2
    monkeypatch.setenv(ts.ORPHAN_AGE_ENV, "soon")
    assert ts.orphan_age_s() >= 40 * 60


# ── for real: processes and locks ───────────────────────────────────────────────────────────────────────────────────

def _orphan_holder(slot_dir, tmp_path, what="orphan pytest"):
    """A run that holds the slot, started through a shell that exits at once: its parent becomes init, as on 12-14.
    Its child (a sleep, standing in for xdist workers) inherits the lock's file."""
    pidfile = tmp_path / "holder.pid"
    child = tmp_path / "child.pid"
    inner = f"{sys.executable} {SCRIPT} run --what '{what}' -- /bin/sh -c 'echo $$ > {child}; exec sleep 60'"
    subprocess.run(["/bin/sh", "-c", f"({inner}) > /dev/null 2>&1 & echo $! > {pidfile}"], env=_env(slot_dir), check=True)
    assert _wait_for(lambda: (ts.holder(slot_dir) or {}).get("what") == what and child.exists())
    return ts.holder(slot_dir)["pid"], int(child.read_text())


def test_a_waiting_merge_reclaims_the_slot_from_an_old_orphan_and_logs_it(slot_dir, tmp_path):
    holder_pid, child_pid = _orphan_holder(slot_dir, tmp_path)
    time.sleep(1.2)   # old enough for a 1 s orphan age
    out = tmp_path / "merged"
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(SCRIPT), "run", "--merge", "--what", "merge gate", "--",
                        "/bin/sh", "-c", f"echo ok > {out}"], env=_env(slot_dir, **{ts.ORPHAN_AGE_ENV: "1"}),
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert out.read_text().strip() == "ok"
    assert time.monotonic() - t0 < 15
    assert _wait_for(lambda: not _alive(holder_pid) and not _alive(child_pid))
    rec = [json.loads(l) for l in (slot_dir / ts.RECLAIM_LOG).read_text().splitlines()]
    assert rec[-1]["pid"] == holder_pid
    assert rec[-1]["what"] == "orphan pytest"
    assert rec[-1]["age_s"] >= 1
    assert "reclaimed the test slot" in r.stderr


def test_a_merge_waits_for_a_young_orphan_to_come_of_age_then_reclaims_it(slot_dir, tmp_path):
    holder_pid, _ = _orphan_holder(slot_dir, tmp_path)
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, str(SCRIPT), "run", "--merge", "--what", "merge gate", "--", "true"],
                       env=_env(slot_dir, **{ts.ORPHAN_AGE_ENV: "3"}), capture_output=True, text=True, timeout=30)
    took = time.monotonic() - t0
    assert r.returncode == 0, r.stderr
    assert 1.0 <= took < 15          # it waited for the orphan to reach 3 s, it didn't spin or give up
    assert _wait_for(lambda: not _alive(holder_pid))


def test_a_helper_run_never_reclaims_only_a_merge_does(slot_dir, tmp_path):
    holder_pid, _ = _orphan_holder(slot_dir, tmp_path)
    time.sleep(1.2)
    p = subprocess.Popen([sys.executable, str(SCRIPT), "run", "--what", "helper", "--", "true"],
                         env=_env(slot_dir, **{ts.ORPHAN_AGE_ENV: "1"}))
    try:
        time.sleep(2)
        assert p.poll() is None          # still waiting
        assert _alive(holder_pid)
    finally:
        p.kill()
        os.kill(holder_pid, 15)
