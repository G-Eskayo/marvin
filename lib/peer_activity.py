#!/usr/bin/env python3
"""Append-only outbox for cross-machine activity relay: ticket stages, job steps, skill runs.
Locked, capped at 2000, posted best-effort to localhost:7878/peer-activity.

Each event gets: machine (from machine_profile.registry_id), kind, payload, timestamp.
Best-effort POST: a failed delivery never breaks the outbox write, and an offline peer is not
retried until later (following mr_notification.py's pattern).

    publish(kind, payload)   - append event to ~/.claude/logs/activity.jsonl, POST to peer
"""
from __future__ import annotations

import fcntl
import json
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402

OUTBOX_DIR = Path.home() / ".claude" / "logs"
MAX_OUTBOX_SIZE = 2000
PEER_ACTIVITY_URL = "http://localhost:7878/peer-activity"
POST_TIMEOUT_S = 3


def DEFAULT_POST(url: str, body: dict, timeout_s: float = POST_TIMEOUT_S) -> None:
    """POST the event to the peer-activity webhook. Never raises."""
    try:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
        urllib.request.urlopen(req, timeout=timeout_s)
    except Exception:  # noqa: BLE001 -- best-effort post never breaks the producer
        pass


def publish(kind: str, payload: dict, outbox_dir: Path | None = None, post_fn=None) -> None:
    """Append event to the activity outbox, capped at MAX_OUTBOX_SIZE, and POST to peer.

    Best-effort: a failed POST never breaks the append. machine is added automatically.
    """
    if post_fn is None:
        post_fn = DEFAULT_POST
    outbox_dir = outbox_dir or OUTBOX_DIR
    outbox_file = outbox_dir / "activity.jsonl"
    lock_file = outbox_dir / ".activity.lock"

    event = {
        "kind": kind,
        "machine": machine_profile.registry_id(),
        "payload": payload,
        "at": datetime.now(timezone.utc).isoformat(),
    }

    # Write to outbox under lock
    try:
        outbox_dir.mkdir(parents=True, exist_ok=True)
        with open(lock_file, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                # Read existing lines
                if outbox_file.exists():
                    lines = outbox_file.read_text().strip().split("\n")
                    lines = [l for l in lines if l]  # filter empty lines
                else:
                    lines = []

                # Append new event
                lines.append(json.dumps(event))

                # Cap at MAX_OUTBOX_SIZE, keeping the newest ones
                if len(lines) > MAX_OUTBOX_SIZE:
                    lines = lines[-MAX_OUTBOX_SIZE:]

                # Write back
                outbox_file.write_text("\n".join(lines) + "\n")
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
    except Exception:  # noqa: BLE001 -- recording must never break
        pass

    # Best-effort POST to peer (never raises, never waits)
    try:
        post_fn(PEER_ACTIVITY_URL, event, timeout_s=POST_TIMEOUT_S)
    except Exception:  # noqa: BLE001
        pass
