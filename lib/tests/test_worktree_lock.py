"""Tests for worktree_lock.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_worktree_lock.py -v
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

import worktree_lock as wl  # noqa: E402


def _make_repo(tmp_path: Path) -> Path:
    """Create a minimal git repo with a .git directory."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    return repo


# ── Test 1: Two real subprocesses contend for the same lock ──

def test_two_subprocesses_contend_one_gets_lock_other_named(tmp_path):
    """Two processes both trying to acquire the same lock → exactly one succeeds, the other gets holder info."""
    repo = _make_repo(tmp_path)

    script_code = f"""
import os
import sys
sys.path.insert(0, {str(LIB)!r})
import worktree_lock as wl
held, holder = next(wl.acquire({str(repo)!r}, "ticket-1", {{"pid": os.getpid(), "ticket": "TICKET-1", "helper": "executor", "host": "mini"}}, wait_s=0))
print("HELD" if held else "NOT_HELD")
if holder:
    print(f"HOLDER_PID:{{holder.get('pid')}}")
sys.stdout.flush()
import time; time.sleep(2)
"""

    # Start first subprocess with a 2-second hold
    p1 = subprocess.Popen([sys.executable, "-c", script_code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.2)  # Let p1 acquire the lock

    # Start second subprocess, should fail immediately
    p2_out = subprocess.check_output([sys.executable, "-c", script_code], text=True, timeout=5)

    # Collect first subprocess's output
    p1_out, p1_err = p1.communicate(timeout=5)

    # p1 should have HELD, p2 should have NOT_HELD with holder info
    assert "HELD" in p1_out, f"p1 should have held the lock: {p1_out}"
    assert "NOT_HELD" in p2_out, f"p2 should not have held the lock: {p2_out}"
    assert "HOLDER_PID:" in p2_out, f"p2 should know who holds the lock: {p2_out}"


# ── Test 2: Stale lock (dead process) is taken over immediately ──

def test_stale_lock_from_dead_process_is_reclaimed_immediately(tmp_path):
    """A process dies holding the lock (SIGKILL, no cleanup) → fresh acquire() gets it without waiting."""
    repo = _make_repo(tmp_path)

    script_code = f"""
import os
import sys
sys.path.insert(0, {str(LIB)!r})
import worktree_lock as wl
with wl.acquire({str(repo)!r}, "ticket-1", {{"pid": os.getpid(), "ticket": "TICKET-1", "helper": "executor", "host": "mini"}}, wait_s=600) as (held, holder):
    if held:
        print("ACQUIRED")
        sys.stdout.flush()
        import time; time.sleep(600)
"""

    # Start subprocess and let it acquire the lock
    p = subprocess.Popen([sys.executable, "-c", script_code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.5)  # Let it acquire
    output = p.stdout.readline()
    assert output.strip() == "ACQUIRED", f"Process should have acquired lock, got: {output}"

    # Kill it without cleanup
    p.kill()
    p.wait()

    # Now a fresh acquire should succeed immediately (no timeout needed)
    start = time.time()
    with wl.acquire(repo, "ticket-1", {"pid": os.getpid(), "ticket": "TICKET-1", "helper": "sweep", "host": "mini"}, wait_s=0) as (held, holder):
        elapsed = time.time() - start
        assert held, "Fresh acquire should succeed after dead process"
        assert elapsed < 0.5, f"Should not need to wait: took {elapsed}s"


# ── Test 3: Empty lock file doesn't crash ──

def test_empty_lock_file_is_treated_as_free(tmp_path):
    """An empty lock file (zero bytes) → holder() returns None, acquire() succeeds."""
    repo = _make_repo(tmp_path)
    lock_file = wl._lock_path(repo, "ticket-1")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file.touch()  # Create empty file

    # holder() should return None
    h = wl.holder(repo, "ticket-1")
    assert h is None

    # acquire() should succeed
    with wl.acquire(repo, "ticket-1", {"pid": os.getpid(), "ticket": "T1", "helper": "test", "host": "mini"}, wait_s=0) as (held, holder):
        assert held


# ── Test 4: Corrupt lock file doesn't crash ──

def test_corrupt_lock_file_marked_unparseable_acquire_still_works(tmp_path):
    """A lock file with garbage bytes → holder() returns {unparseable: True, ...}, acquire() gets the lock."""
    repo = _make_repo(tmp_path)
    lock_file = wl._lock_path(repo, "ticket-1")
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file.write_text("garbage bytes that aren't JSON {{{")

    # holder() should not crash, should report unparseable
    h = wl.holder(repo, "ticket-1")
    assert h is not None
    assert h.get("unparseable")

    # But the lock is still free (no live lock), so acquire succeeds
    with wl.acquire(repo, "ticket-1", {"pid": os.getpid(), "ticket": "T1", "helper": "test", "host": "mini"}, wait_s=0) as (held, holder):
        assert held


# ── Test 7: Lock file never shows up as "uncommitted edits" ──

def test_lock_file_outside_worktree_not_in_git_status(tmp_path):
    """After acquire() writes lock content, git status --porcelain is empty (lock lives outside the working tree)."""
    repo = _make_repo(tmp_path)

    # Create a worktree for ticket-1
    branch = "ticket/1-test"
    subprocess.run(["git", "checkout", "-q", "-b", branch], cwd=repo, check=True)
    worktree_path = tmp_path / "worktree"
    subprocess.run(["git", "worktree", "add", "-b", f"{branch}-wt", str(worktree_path)], cwd=repo, check=True)

    # Acquire lock in the worktree
    with wl.acquire(repo, branch, {"pid": os.getpid(), "ticket": "TICKET-1", "helper": "test", "host": "mini"}) as (held, _):
        assert held

        # git status in worktree should be empty
        result = subprocess.run(["git", "status", "--porcelain"], cwd=worktree_path, capture_output=True, text=True)
        assert not result.stdout.strip(), f"git status should be empty, got: {result.stdout}"


# ── Test 8: Lock acquired before worktree exists ──

def test_lock_acquired_before_worktree_created(tmp_path):
    """acquire() works even before git worktree add is called (lets it block racing dispatches)."""
    repo = _make_repo(tmp_path)
    branch = "ticket/1-test"

    # Acquire without the worktree existing yet
    with wl.acquire(repo, branch, {"pid": os.getpid(), "ticket": "TICKET-1", "helper": "executor", "host": "mini"}) as (held, holder):
        assert held

        # holder() reflects that it's held
        h = wl.holder(repo, branch)
        assert h is not None
        assert h["ticket"] == "TICKET-1"

        # Second acquire attempt should fail
        with wl.acquire(repo, branch, {"pid": os.getpid(), "ticket": "TICKET-1b", "helper": "executor", "host": "mini"}, wait_s=0) as (held2, holder2):
            assert not held2
            assert holder2["ticket"] == "TICKET-1"


# ── Test 9: Permission error is caught and re-raised clearly ──

def test_permission_error_on_lock_dir_not_writable(tmp_path):
    """Lock directory not writable → acquire() raises a clear error, not hanging."""
    repo = _make_repo(tmp_path)
    lock_dir = repo / ".git" / "marvin-worktree-locks"
    lock_dir.mkdir(parents=True, exist_ok=True)

    # Make it read-only
    os.chmod(lock_dir, 0o444)

    try:
        with pytest.raises(RuntimeError, match="cannot create lock"):
            # Try to acquire, should fail on mkdir or open
            with wl.acquire(repo, "ticket-1", {"pid": os.getpid(), "ticket": "T1", "helper": "test", "host": "mini"}) as (held, holder):
                pass
    finally:
        os.chmod(lock_dir, 0o755)
