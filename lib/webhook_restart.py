#!/usr/bin/env python3
"""Restart the webhook-server node process when its code changes.

The webhook-server (launchd job com.marvin.dashboard-webhook) is a long-running
node process that directly imports from ../electron/main. When #258 moved
portfolio.js, the webhook-server's already-loaded module graph kept the stale
path until a manual launchctl kickstart -k force-restart. Health (health_checks.py)
reports the staleness; this runs from the 30-minute code-sync cycle and fixes it
so nobody has to notice.

Conservative on purpose: waits for a fresh change to settle, backs off after an
attempt so a failed restart can't loop. `decide` is pure; `main` gathers facts.
Respects merge-in-flight: won't restart the webhook while a merge is running,
to avoid interrupting webhook's own merge-gate logic.
"""
from __future__ import annotations
import fcntl
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

HOME = Path.home()
LAUNCHD_LABEL = "com.marvin.dashboard-webhook"
ATTEMPT_FILE = HOME / ".claude" / "logs" / "webhook-restart-attempt"
DEFERRED_RETRY_FILE = HOME / ".claude" / "logs" / "webhook-restart-deferred"
LOG_FILE = HOME / ".claude" / "logs" / "webhook-restart.log"
MERGE_INFLIGHT_FILE = HOME / ".claude" / "logs" / "merge-inflight.json"
RUN_LOCK_NAME = ".webhook-restart-lock"

# Only these go into the webhook server's concerns. dashboard/src and
# dashboard/electron/preload are for the Electron app only.
WEBHOOK_SOURCE_PATHS = ("dashboard/webhook-server", "dashboard/electron/main")

SETTLE_SECONDS = 60              # let a fresh change settle before restarting
BACKOFF_SECONDS = 6 * 3600       # minimum gap between attempts
RUN_LOCK_WAIT_S = 2.0            # max seconds to wait for lock (non-blocking short wait)


def _merge_in_flight() -> bool:
    """Read merge-inflight.json: non-empty dict -> True, {} -> False, missing/unreadable -> False.
    Malformed/unreadable files fail-closed (True, don't restart) to avoid cutting off a live merge."""
    try:
        if not MERGE_INFLIGHT_FILE.exists():
            return False
        content = MERGE_INFLIGHT_FILE.read_text()
        data = json.loads(content)
        # Must be a non-empty dict; {} is idle, missing/invalid defaults to False
        return bool(data) if isinstance(data, dict) else False
    except (json.JSONDecodeError, OSError, ValueError):
        # Fail-closed: on doubt, don't restart (assume a merge is in flight)
        return True


@contextmanager
def _lock(repo: Path, wait_s: float):
    """Non-blocking flock (like code_sync._run_lock): yield True if acquired, False after wait_s timeout."""
    gitdir = repo / ".git"
    if not gitdir.exists():
        yield True
        return
    lock_file = gitdir / RUN_LOCK_NAME
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        deadline = time.monotonic() + wait_s
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(0.05)
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def decide(*, server_start_ts, webhook_commit_ts, last_attempt_ts, now, merge_in_flight=False) -> tuple[str, str]:
    """('restart' | 'skip' | 'wait', reason)."""
    if webhook_commit_ts is None:
        return "skip", "no webhook commit to compare against"
    if last_attempt_ts is not None and now - last_attempt_ts < BACKOFF_SECONDS:
        return "skip", "backing off after a recent restart attempt"
    if server_start_ts is None:
        return "restart", "webhook server is not running"
    if server_start_ts >= webhook_commit_ts:
        return "skip", "server is current"
    if now - webhook_commit_ts < SETTLE_SECONDS:
        return "skip", "latest webhook change is too fresh -- letting it settle"
    if merge_in_flight:
        return "wait", "merge in flight — deferring restart until it completes"
    behind = now - server_start_ts
    return "restart", f"server started {behind / 3600:.0f}h ago, {(webhook_commit_ts - server_start_ts) / 3600:.0f}h behind the latest code change"


def _mtime(path: Path):
    try:
        return int(path.stat().st_mtime)
    except OSError:
        return None


def _record_deferred_retry(now: int, retry_in_seconds: int) -> None:
    """Record when to retry if this check is deferred. Called when decide() returns 'skip' or 'wait'."""
    DEFERRED_RETRY_FILE.parent.mkdir(parents=True, exist_ok=True)
    retry_at = now + retry_in_seconds
    DEFERRED_RETRY_FILE.write_text(str(retry_at))


def _get_deferred_retry_time() -> int | None:
    """Get the deferred retry timestamp if one is recorded, None if not set or expired."""
    try:
        if not DEFERRED_RETRY_FILE.exists():
            return None
        retry_at = int(DEFERRED_RETRY_FILE.read_text().strip())
        return retry_at if retry_at > 0 else None
    except (ValueError, OSError):
        return None


def _clear_deferred_retry() -> None:
    """Clear the deferred retry marker after it fires or when a successful action is taken."""
    try:
        DEFERRED_RETRY_FILE.unlink(missing_ok=True)
    except OSError:
        pass


def _facts(now: int) -> dict:
    # Get newest commit touching webhook paths
    newest = subprocess.run(["git", "-C", str(HOME / ".agents"), "log", "-1", "--format=%ct", "--", *WEBHOOK_SOURCE_PATHS],
                            capture_output=True, text=True).stdout.strip()

    # Get webhook server start time via launchctl list and ps
    server_start_ts = None
    try:
        launchctl_output = subprocess.run(["launchctl", "list"], capture_output=True, text=True).stdout
        for line in launchctl_output.splitlines():
            parts = line.split()
            if len(parts) >= 3 and LAUNCHD_LABEL in parts[2]:
                pid_str = parts[0]
                if pid_str.isdigit():
                    pid = int(pid_str)
                    ps_output = subprocess.run(["ps", "-o", "etimes=", "-p", str(pid)],
                                              capture_output=True, text=True).stdout.strip()
                    if ps_output and ps_output.isdigit():
                        elapsed_secs = int(ps_output)
                        server_start_ts = now - elapsed_secs
                break
    except (subprocess.SubprocessError, ValueError, OSError):
        pass

    return dict(server_start_ts=server_start_ts, webhook_commit_ts=int(newest) if newest.isdigit() else None,
                last_attempt_ts=_mtime(ATTEMPT_FILE), now=now, merge_in_flight=_merge_in_flight())


def main() -> None:
    import code_sync
    import job_events
    with job_events.job_run("webhook-restart", "Webhook server restart check") as run:
        now = int(time.time())
        # Pull code_sync before gather facts, non-blocking: failure doesn't abort the check
        try:
            code_sync.pull(code_sync.DEFAULT_REPO, now)
        except Exception as exc:
            print(f"[webhook-restart] code_sync.pull failed (non-fatal): {exc}", file=sys.stderr)

        # Acquire lock for the decide+act critical section; skip if held elsewhere (non-blocking)
        with _lock(code_sync.DEFAULT_REPO, RUN_LOCK_WAIT_S) as held:
            if not held:
                print(f"[webhook-restart] skipped — lock held elsewhere (waited {RUN_LOCK_WAIT_S:.1f} s)", file=sys.stderr)
                run.summary("skipped — lock held")
                return

            run.step("Checking", "is the webhook server behind the code?")
            action, reason = decide(**_facts(now))
            print(f"[webhook-restart] {action}: {reason}", file=sys.stderr)
            run.step("Decision", f"{action}: {reason}")
            run.summary(f"{action}: {reason}")

            if action == "skip":
                # Only record deferred retry if we're deferring due to a fresh change that needs to settle.
                # Other skip reasons (backing off, no webhook commit, server current) don't warrant a retry.
                if "settle" in reason:
                    _record_deferred_retry(now, SETTLE_SECONDS)
                return
            if action == "wait":
                # For merge-in-flight defers, schedule a retry after SETTLE_SECONDS to check if it's completed
                _record_deferred_retry(now, SETTLE_SECONDS)
                return

            # At this point, action == "restart"
            _clear_deferred_retry()  # Clear any deferred retry since we're acting now
            ATTEMPT_FILE.parent.mkdir(parents=True, exist_ok=True)
            ATTEMPT_FILE.write_text(str(now))  # recorded BEFORE restarting so a failure still backs off
            uid = os.getuid()
            run.step("Restarting", f"launchctl kickstart -k gui/{uid}/{LAUNCHD_LABEL}")
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a") as log:
                subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid}/{LAUNCHD_LABEL}"],
                              stdout=log, stderr=log)


if __name__ == "__main__":
    main()
