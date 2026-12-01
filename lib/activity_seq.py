#!/usr/bin/env python3
"""Per-machine outgoing sequence counter for activity events (ADR 0083).

Each event emitted by this machine (ticket stages, job runs, skill activity)
is tagged with {machine, seq}. The receiver uses these to deduplicate and order
events across concurrent writers and to detect gaps (triggers a catch-up pull
from that machine's peer).

One shared counter file, locked for atomic increment. Both Python and Node
allocate from the same counter, so both languages' events stay globally ordered.
"""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path

SEQ_DIR = Path.home() / ".agents" / "var" / "activity-seq"
SEQ_FILE = SEQ_DIR / "counter.json"


def next_seq() -> int:
    """Atomically allocate the next sequence number for this machine's events."""
    SEQ_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = SEQ_DIR / ".counter.lock"
    with open(lock_path, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if SEQ_FILE.exists():
                state = json.loads(SEQ_FILE.read_text())
                seq = state.get("current", 0) + 1
            else:
                seq = 1
            state = {"current": seq}
            tmp = SEQ_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(state))
            os.replace(tmp, SEQ_FILE)
            return seq
        except Exception:
            return 0
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
