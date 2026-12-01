#!/usr/bin/env python3
"""Worktree locks prevent concurrent modifications to the same ticket's worktree.

A lock file at <repo_path>/.git/marvin-worktree-locks/<branch-slug>.lock is held
via flock(2) on an os.open()d file descriptor. This prevents both:
  - Two dispatches of the same ticket racing on git worktree creation
  - The ticket executor racing with cleanup_sweep's removal/backup machinery

The lock file lives in .git (not in the working tree itself) to avoid showing up
as an uncommitted edit, which would trigger the same backup machinery it's guarding against.

Lock content is written only after the flock succeeds, so the file's presence and
the kernel's lock state stay synchronized -- a stale (dead-process-held) lock is
reclaimed immediately with no timeout needed.
"""
from __future__ import annotations
import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402


def _branch_slug(branch: str) -> str:
    """Sanitize branch name for use in a filename: replace /, #, etc. with hyphens."""
    slug = re.sub(r"[^a-zA-Z0-9_.-]", "-", branch)
    return slug


def _lock_path(repo_path: Path, branch: str) -> Path:
    """Path to the lock file for this (repo, branch) pair."""
    gitdir = Path(repo_path) / ".git"
    lock_dir = gitdir / "marvin-worktree-locks"
    slug = _branch_slug(branch)
    return lock_dir / f"{slug}.lock"


def _write_lock_content(fd: int, who: dict) -> None:
    """Write lock holder info to the file descriptor. Called only after flock succeeds."""
    content = json.dumps({
        "pid": who.get("pid"),
        "ticket": who.get("ticket"),
        "helper": who.get("helper"),
        "host": who.get("host"),
        "started_at": time.time(),
    })
    os.lseek(fd, 0, os.SEEK_SET)
    os.ftruncate(fd, 0)
    os.write(fd, content.encode())


def _read_lock_content(fd: int) -> dict:
    """Read and parse lock holder info. Returns {"unparseable": True, ...} on parse error."""
    try:
        os.lseek(fd, 0, os.SEEK_SET)
        content = os.read(fd, 65536).decode("utf-8", errors="replace")
        if not content.strip():
            return {}
        return json.loads(content)
    except (json.JSONDecodeError, ValueError, OSError):
        return {"unparseable": True, "raw": content[:200] if content else ""}


class _LockContext:
    """A lock context that can be used both as a context manager and as an iterator."""

    def __init__(self, repo_path: Path, branch: str, who: dict, wait_s: float):
        self.repo_path = repo_path
        self.branch = branch
        self.who = who
        self.wait_s = wait_s
        self.fd = None
        self.held = None
        self.holder = None
        self._initialized = False

    def _acquire(self) -> tuple[bool, dict | None]:
        """Perform the actual lock acquisition logic. Returns (held, holder)."""
        if self._initialized:
            return self.held, self.holder

        lock_file = _lock_path(self.repo_path, self.branch)

        try:
            lock_file.parent.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise RuntimeError(f"cannot create lock directory {lock_file.parent}: {e}")

        try:
            self.fd = os.open(str(lock_file), os.O_RDWR | os.O_CREAT, 0o644)
        except OSError as e:
            raise RuntimeError(f"cannot create lock file {lock_file}: {e}")

        deadline = time.monotonic() + self.wait_s
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    holder_info = _read_lock_content(self.fd)
                    self.held = False
                    self.holder = holder_info
                    self._initialized = True
                    return False, holder_info
                time.sleep(0.01)

        _write_lock_content(self.fd, self.who)
        self.held = True
        self.holder = None
        self._initialized = True
        return True, None

    def __enter__(self):
        self._acquire()
        return self.held, self.holder

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self.held and self.fd is not None:
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        if self.fd is not None:
            os.close(self.fd)
        return False

    def __iter__(self):
        return self

    def __next__(self):
        if self._initialized:
            raise StopIteration
        self._acquire()
        return self.held, self.holder


def acquire(repo_path: Path, branch: str, who: dict, wait_s: float = 0.0):
    """
    Lock acquisition that works both as a context manager and as an iterator.

    Returns (held, holder):
    - held=True: lock acquired, write operations safe
    - held=False: lock already held elsewhere; holder dict names the holder (or None if unreadable)

    `who` should include: {"pid": int, "ticket": str, "helper": str, "host": str}

    After `wait_s` seconds of waiting, returns (False, holder_info) without acquiring.

    Usage:
        held, holder = next(acquire(...))  # iterator pattern
        # or
        with acquire(...) as (held, holder):  # context manager pattern
            ...
    """
    return _LockContext(repo_path, branch, who, wait_s)


def holder(repo_path: Path, branch: str) -> dict | None:
    """
    Peek at lock holder info without acquiring the lock.

    Returns the holder dict (with pid, ticket, helper, host, started_at) if held by another process,
    or {"unparseable": True, ...} if the lock file is corrupt. Returns None if the lock is free and readable.
    Never blocks; returns immediately.

    If the lock file is unreadable or corrupt, still tries the lock check first
    (a live hold by another process always takes precedence over unparseable content).
    """
    lock_file = _lock_path(repo_path, branch)

    if not lock_file.exists():
        return None

    try:
        fd = os.open(str(lock_file), os.O_RDONLY)
    except OSError:
        return None

    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # We got the lock → no one else holds it, but check if file is corrupt
            fcntl.flock(fd, fcntl.LOCK_UN)
            content = _read_lock_content(fd)
            # Return unparseable info if corrupt, None if empty/readable
            return content if content.get("unparseable") else None
        except BlockingIOError:
            # Someone else holds it; return their info
            return _read_lock_content(fd)
    finally:
        os.close(fd)
