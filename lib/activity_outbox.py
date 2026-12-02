#!/usr/bin/env python3
"""Per-machine activity outbox: append-only log of events (stage changes, job runs) to relay to peers.
Each event gets a monotonic seq per machine, enabling deduplication at the relay layer.

Each envelope is: {kind, machine, payload, seq, timestamp}
kind is "stage" or "run" (others may be added).
seq is monotonic per machine (1, 2, 3, ...).

    outbox.append(kind, machine, payload) -> envelope
    outbox.since(seq) -> list[envelope]
    outbox.append and since are lock-protected.

Stored in ~/.claude/logs/activity-outbox.jsonl, bounded and trimmed like error_log.
"""
from __future__ import annotations

import fcntl
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402
import error_log  # noqa: E402

PATH = Path.home() / ".claude" / "logs" / "activity-outbox.jsonl"
KEEP_LINES = 5000  # more than error_log's 2000 since activity can be high-volume


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _lock_path() -> Path:
    return PATH.with_suffix(".lock")


def _seq_sidecar_path() -> Path:
    """Get sidecar path; must be a function so monkeypatching PATH takes effect."""
    return PATH.with_suffix(".seqs")


def _read_seqs() -> dict:
    """Read the sidecar {machine: max_seq} map, or {} if missing/corrupted."""
    try:
        sidecar = _seq_sidecar_path()
        if sidecar.exists():
            return json.loads(sidecar.read_text())
    except (OSError, ValueError):
        pass
    return {}


def _write_seqs(seqs: dict) -> None:
    """Atomically write the sidecar {machine: max_seq} map."""
    try:
        sidecar = _seq_sidecar_path()
        tmp = sidecar.with_suffix(".tmp")
        tmp.write_text(json.dumps(seqs))
        os.replace(tmp, sidecar)
    except (OSError, ValueError):
        pass


def append(kind: str, machine: str, payload: dict) -> dict:
    """Append one activity envelope with a new seq number, return the envelope."""
    machine = machine or machine_profile.registry_id()
    PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_path = _lock_path()
    envelope = None
    try:
        with open(lock_path, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            # Read sidecar to find next seq for this machine (O(1) instead of O(n) file scan)
            seqs = _read_seqs()
            max_seq = seqs.get(machine, 0)
            new_seq = max_seq + 1
            # Create the new envelope
            envelope = {
                "kind": kind,
                "machine": machine,
                "payload": payload,
                "seq": new_seq,
                "timestamp": _now().isoformat(),
            }
            # Append to file
            with open(PATH, "a") as f:
                f.write(json.dumps(envelope) + "\n")
                f.flush()
            # Update sidecar atomically
            seqs[machine] = new_seq
            _write_seqs(seqs)
            # Trim if needed
            _trim()
    except Exception as e:  # noqa: BLE001
        try:
            error_log.record("activity_outbox:append", f"Failed to append {kind}", raw=str(e))
        except Exception:  # noqa: BLE001
            pass
    return envelope


def since(seq: int, machine: str | None = None, limit: int | None = None) -> list[dict]:
    """Return envelopes with seq > the given value. If machine is specified, only for that machine.
    If limit is specified, return at most that many envelopes (most recent first after sorting)."""
    machine = machine or machine_profile.registry_id()
    result = []
    try:
        if PATH.exists():
            with open(PATH, "r") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        env = json.loads(line)
                        if env.get("seq", 0) > seq and env.get("machine") == machine:
                            result.append(env)
                    except (json.JSONDecodeError, TypeError):
                        continue
    except OSError:
        pass
    result = sorted(result, key=lambda e: e.get("seq", 0))
    if limit and len(result) > limit:
        result = result[:limit]
    return result


def _trim() -> None:
    """Trim the outbox if it grows too large."""
    try:
        lines = []
        if PATH.exists():
            with open(PATH, "r") as f:
                lines = [line for line in f if line.strip()]
        if len(lines) > int(KEEP_LINES * 1.25):
            # Keep the latest KEEP_LINES
            lines = lines[-KEEP_LINES:]
            with open(PATH, "w") as f:
                f.writelines(lines)
    except Exception:  # noqa: BLE001
        pass


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Activity outbox management")
    subparsers = parser.add_subparsers(dest="command")
    since_parser = subparsers.add_parser("since", help="Get envelopes since seq")
    since_parser.add_argument("--since", type=int, default=0, help="Starting seq (exclusive)")
    since_parser.add_argument("--machine", help="Filter by machine")
    since_parser.add_argument("--limit", type=int, default=None, help="Max envelopes to return (prevents oversized responses)")
    args = parser.parse_args()
    if args.command == "since":
        machine = args.machine or machine_profile.registry_id()
        envelopes = since(args.since, machine, limit=args.limit)
        for env in envelopes:
            print(json.dumps(env))
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
