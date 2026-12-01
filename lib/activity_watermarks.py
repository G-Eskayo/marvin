#!/usr/bin/env python3
"""Receiver-side watermark tracking for activity events (ADR 0083).

Each machine tracks the highest sequence number it has applied for every
other machine's events. This allows:
1. Dedup: reject events with seq <= watermark[origin]
2. Gap detection: a missing seq triggers a catch-up pull
3. Ordering: apply only new events (seq > watermark[origin])

One shared state file, locked for atomic read-modify-write.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

WATERMARKS_PATH = Path.home() / ".claude" / "logs" / "activity-watermarks.json"


def load_watermarks() -> dict[str, int]:
    """Load the current watermarks, or empty dict if file doesn't exist."""
    if not WATERMARKS_PATH.exists():
        return {}
    try:
        return json.loads(WATERMARKS_PATH.read_text())
    except (OSError, ValueError):
        return {}


def save_watermarks(watermarks: dict[str, int]) -> None:
    """Atomically save watermarks under a lock."""
    WATERMARKS_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_path = WATERMARKS_PATH.parent / ".watermarks.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            tmp = WATERMARKS_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(watermarks))
            os.replace(tmp, WATERMARKS_PATH)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def update_watermark(machine: str, seq: int) -> None:
    """Update the watermark for a machine to its latest applied sequence."""
    watermarks = load_watermarks()
    current = watermarks.get(machine, 0)
    if seq > current:
        watermarks[machine] = seq
        save_watermarks(watermarks)


def get_watermark(machine: str) -> int:
    """Get the latest sequence number applied for a machine, or 0 if none."""
    return load_watermarks().get(machine, 0)
