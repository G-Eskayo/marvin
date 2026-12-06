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

# Only these go into the webhook server's concerns. dashboard/src and
# dashboard/electron/preload are for the Electron app only.
WEBHOOK_SOURCE_PATHS = ("dashboard/webhook-server", "dashboard/electron/main")

SETTLE_SECONDS = 60              # let a fresh change settle before restarting
BACKOFF_SECONDS = 6 * 3600       # minimum gap between attempts


def decide(*, server_start_ts, webhook_commit_ts, last_attempt_ts, now) -> tuple[str, str]:
    """('restart' | 'skip', reason)."""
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
                last_attempt_ts=_mtime(ATTEMPT_FILE), now=now)


def main(argv: list[str] | None = None) -> None:
    import argparse
    argparse.ArgumentParser(description="Restart the webhook server when it is behind its code.").parse_args(argv)
    import job_events
    with job_events.job_run("webhook-restart", "Webhook server restart check") as run:
        now = int(time.time())
        run.step("Checking", "is the webhook server behind the code?")
        action, reason = decide(**_facts(now))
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


if __name__ == "__main__":
    main()
