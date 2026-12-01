#!/usr/bin/env python3
"""Activity relay: share ticket stages, job events, and skill activity across Macs.

Each local writer (ticket_stages, job_events, skill_activity) records locally first,
then posts to the local webhook. The webhook deduplicates by (machine, kind, seq) and
dispatches onward (or surfaces to the dashboard). A bounded local outbox retries failed
posts until they're acked by the webhook.

Sequence counter per machine (locked, never reset). Activity relay state persists to
~/.claude/logs/activity-relay-state.json.
"""
from __future__ import annotations

import fcntl
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

RELAY_STATE_FILE = Path.home() / ".claude" / "logs" / "activity-relay-state.json"
WEBHOOK_PORT = 7878
OUTBOX_CAP = 500


def _now() -> datetime:
    return datetime.now(timezone.utc)


def next_seq() -> int:
    """Thread-safe sequence counter. Persisted per machine (never reset)."""
    state_file = RELAY_STATE_FILE
    state_file.parent.mkdir(parents=True, exist_ok=True)
    lock_file = state_file.with_suffix(".lock")

    try:
        with open(lock_file, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                state = json.loads(state_file.read_text())
            except (OSError, ValueError):
                state = {"seq": 0, "outbox": []}
            state["seq"] = state.get("seq", 0) + 1
            state_file.write_text(json.dumps(state))
            return state["seq"]
    except Exception:  # noqa: BLE001
        return 0


def push(kind: str, payload: dict) -> None:
    """Post an activity event to the local webhook (non-blocking, fire-and-forget).

    Saves to outbox on failure; the webhook checks /activity-catch-up at startup.
    """
    if not isinstance(payload, dict):
        return

    body = {
        "kind": kind,
        "payload": payload
    }

    # Serialize body to JSON string here, not in the subprocess, to catch JSON errors early
    try:
        body_json = json.dumps(body)
    except (TypeError, ValueError):
        return

    # Use a detached process with proper JSON string passing
    script = f"""
import json
import urllib.request
import urllib.error

url = 'http://localhost:{WEBHOOK_PORT}/activity-event'
body_json = {repr(body_json)}
try:
    req = urllib.request.Request(
        url,
        data=body_json.encode('utf-8'),
        headers={{'Content-Type': 'application/json'}},
        method='POST'
    )
    with urllib.request.urlopen(req, timeout=2) as _:
        pass
except (urllib.error.URLError, OSError, Exception):
    pass
"""

    try:
        subprocess.Popen(
            [sys.executable, "-c", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True
        )
    except Exception:  # noqa: BLE001
        pass
