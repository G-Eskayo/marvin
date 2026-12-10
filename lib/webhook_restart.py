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
"""
from __future__ import annotations
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from real_home_guard import real_home

HOME = Path.home()
LAUNCHD_LABEL = "com.marvin.dashboard-webhook"
ATTEMPT_FILE = HOME / ".claude" / "logs" / "webhook-restart-attempt"
LOG_FILE = HOME / ".claude" / "logs" / "webhook-restart.log"
MERGE_INFLIGHT_FILE = HOME / ".claude" / "logs" / "merge-inflight.json"
LOCK_FILE = HOME / ".claude" / "logs" / "webhook-restart.lock"

# Only these go into the webhook server's concerns. dashboard/src and
# dashboard/electron/preload are for the Electron app only.
WEBHOOK_SOURCE_PATHS = ("dashboard/webhook-server", "dashboard/electron/main")

SETTLE_SECONDS = 60              # let a fresh change settle before restarting
BACKOFF_SECONDS = 6 * 3600       # minimum gap between attempts
# A merge-inflight entry older than this is a leftover (a crash, a failed resume), not a merge: the longest gate run
# (Python tests 30 min + dashboard 20 min + rebase and retries) is well under it. #998 review.
MERGE_INFLIGHT_STALE_SECONDS = 3 * 3600


def decide(*, server_start_ts, webhook_commit_ts, last_attempt_ts, merge_inflight, merge_ending=False, now) -> tuple[str, str]:
    """('restart' | 'skip', reason)."""
    if webhook_commit_ts is None:
        return "skip", "no webhook commit to compare against"
    if last_attempt_ts is not None and now - last_attempt_ts < BACKOFF_SECONDS:
        return "skip", "backing off after a recent restart attempt"
    if server_start_ts is None:
        return "restart", "webhook server is not running"   # a dead server is merging nothing (#998 review)
    if merge_inflight:
        return "skip", "a merge is in flight; waiting for it to end"
    if server_start_ts >= webhook_commit_ts:
        return "skip", "server is current"
    if not merge_ending and now - webhook_commit_ts < SETTLE_SECONDS:
        return "skip", "latest webhook change is too fresh -- letting it settle"
    behind = now - server_start_ts
    return "restart", f"server started {behind / 3600:.0f}h ago, {(webhook_commit_ts - server_start_ts) / 3600:.0f}h behind the latest code change"


# macOS ps has `etime` ([[dd-]hh:]mm:ss), not Linux's `etimes` (seconds): asking for etimes fails, which made the
# server always look "not running" and every check decide to restart it (ticket 1573).
PS_ELAPSED_ARGS = ("-o", "etime=")


def parse_etime(text: str) -> int | None:
    text = (text or "").strip()
    days, _, rest = text.rpartition("-")
    parts = rest.split(":")
    if not 2 <= len(parts) <= 3 or not all(x.isdigit() for x in parts) or (days and not days.isdigit()):
        return None
    secs = 0
    for x in parts:
        secs = secs * 60 + int(x)
    return secs + (int(days) * 86400 if days else 0)


def _restart_allowed() -> tuple[bool, str]:
    """Only the real account, outside the merge gate, may restart the real server. A test run points HOME at a temp
    copy that links ~/.agents through: there the backoff file lands in the copy (so nothing backs off) while
    launchctl still reaches the real job."""
    if os.environ.get("MARVIN_MERGE_GATE"):
        return False, "running inside the merge gate"
    if Path(os.environ.get("HOME", "")).resolve() != real_home().resolve():
        return False, "HOME is not the account's real home (a test run)"
    return True, ""


def _mtime(path: Path):
    try:
        return int(path.stat().st_mtime)
    except OSError:
        return None


def _merge_inflight(now: float | None = None) -> bool:
    """Is a merge in flight? merge-inflight.json lists one entry per running merge (merge_progress.js); only an entry
    younger than MERGE_INFLIGHT_STALE_SECONDS counts (by its startedAt, in ms, or else the file's mtime), so a
    leftover entry can never block restarts forever."""
    now = time.time() if now is None else now
    try:
        if not MERGE_INFLIGHT_FILE.exists():
            return False
        content = MERGE_INFLIGHT_FILE.read_text()
        data = json.loads(content) if content else {}
        if not isinstance(data, dict):
            return False
        file_ts = MERGE_INFLIGHT_FILE.stat().st_mtime
        for entry in data.values():
            started = entry.get("startedAt") if isinstance(entry, dict) else None
            ts = started / 1000 if isinstance(started, (int, float)) and started > 0 else file_ts
            if now - ts < MERGE_INFLIGHT_STALE_SECONDS:
                return True
        return False
    except (OSError, json.JSONDecodeError, ValueError):
        return False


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
                    elapsed = parse_etime(subprocess.run(["ps", *PS_ELAPSED_ARGS, "-p", str(pid)],
                                                         capture_output=True, text=True).stdout)
                    if elapsed is not None:
                        server_start_ts = now - elapsed
                break
    except (subprocess.SubprocessError, ValueError, OSError):
        pass

    return dict(server_start_ts=server_start_ts, webhook_commit_ts=int(newest) if newest.isdigit() else None,
                last_attempt_ts=_mtime(ATTEMPT_FILE), merge_inflight=_merge_inflight(), now=now)


def main(argv: list[str] | None = None) -> None:
    import argparse
    import code_sync

    parser = argparse.ArgumentParser(description="Restart the webhook server when it is behind its code.")
    parser.add_argument("--status-json", action="store_true", help="Output JSON status for Health checks")
    parser.add_argument("--merge-ending", action="store_true", help="Triggered by a merge ending (skip settle window)")
    args = parser.parse_args(argv)

    if args.status_json:
        # Status-json mode: gather facts about the server and merge-inflight state
        # for Health monitoring, without taking any action
        now = int(time.time())
        facts = _facts(now)
        output = {
            "server_start_ts": facts["server_start_ts"],
            "webhook_commit_ts": facts["webhook_commit_ts"],
            "merge_inflight": facts["merge_inflight"],
            "now": now
        }
        print(json.dumps(output))
        return

    # Normal operation: check and potentially restart
    lock_fd = None
    try:
        LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
        lock_fd = os.open(str(LOCK_FILE), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("[webhook-restart] skipped — another check is already running", file=sys.stderr)
            return

        import job_events
        with job_events.job_run("webhook-restart", "Webhook server restart check") as run:
            now = int(time.time())
            run.step("Checking", "is the webhook server behind the code?")

            # Pull fresh code first, wrapped narrowly so decide() always runs
            try:
                run.step("Syncing", "pulling fresh code from ~/.agents")
                code_sync.pull(HOME / ".agents")
            except Exception as e:
                run.step("Sync warning", f"pull failed: {type(e).__name__}: {e}; proceeding anyway")

            facts = _facts(now)
            action, reason = decide(**facts, merge_ending=args.merge_ending)
            print(f"[webhook-restart] {action}: {reason}", file=sys.stderr)
            run.step("Decision", f"{action}: {reason}")
            run.summary(f"{action}: {reason}")
            if action != "restart":
                return
            allowed, why = _restart_allowed()
            if not allowed:
                print(f"[webhook-restart] not restarting: {why}", file=sys.stderr)
                run.summary(f"would restart ({reason}), but {why}")
                return
            ATTEMPT_FILE.parent.mkdir(parents=True, exist_ok=True)
            ATTEMPT_FILE.write_text(str(now))  # recorded BEFORE restarting so a failure still backs off
            uid = os.getuid()
            run.step("Restarting", f"launchctl kickstart -k gui/{uid}/{LAUNCHD_LABEL}")
            LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
            with LOG_FILE.open("a") as log:
                subprocess.run(["launchctl", "kickstart", "-k", f"gui/{uid}/{LAUNCHD_LABEL}"],
                              stdout=log, stderr=log)
    finally:
        if lock_fd is not None:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except Exception:
                pass
            try:
                os.close(lock_fd)
            except Exception:
                pass

if __name__ == "__main__":
    main()
