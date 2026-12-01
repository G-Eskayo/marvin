#!/usr/bin/env python3
"""Catch-up pull for activity events from reconnected peers (ADR 0083).

Triggered by peer_care on "peer came back" events (tailscale-back, im-back, expect-back).
One bounded GET per peer per reconnect, applying events through the same apply logic
as the receiver-side push handler.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

try:
    import urllib.request
    import urllib.error
except ImportError:
    urllib = None  # type: ignore

sys.path.insert(0, str(Path(__file__).resolve().parent))
import activity_watermarks  # noqa: E402
import ticket_stages  # noqa: E402


def _apply_event(event: dict) -> bool:
    """Apply one event to the appropriate local store. Return True if applied."""
    if not isinstance(event, dict) or not event.get("machine"):
        return False

    kind = event.get("kind", "")

    if kind == "ticket-stage":
        try:
            ticket_num = event.get("ticket_number")
            repo = event.get("repo")
            if not ticket_num:
                return False
            # Use ticket_stages' internal write function (which has locking)
            ticket_stages._write_stage_event(ticket_num, event.get("data", {}), repo)
            return True
        except Exception:
            return False

    elif kind == "job-event":
        try:
            import os
            from pathlib import Path as P
            import fcntl
            job = event.get("job")
            machine = event.get("machine")
            if not job:
                return False
            jobs_dir = P.home() / ".claude" / "logs" / "jobs"
            jobs_dir.mkdir(parents=True, exist_ok=True)
            file = jobs_dir / f"{job}.{machine}.json"
            lock_path = jobs_dir / f".{job}.{machine}.lock"
            with open(lock_path, "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    try:
                        doc = json.loads(file.read_text())
                    except (OSError, ValueError):
                        doc = {"job": job, "label": event.get("label", job), "runs": []}
                    runs = doc.get("runs", [])
                    runs.append(event.get("data", {}))
                    doc["runs"] = runs[-20:]  # keep last 20
                    tmp = file.with_suffix(".tmp")
                    tmp.write_text(json.dumps(doc))
                    os.replace(tmp, file)
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
            return True
        except Exception:
            return False

    elif kind == "map-line":
        try:
            import os
            from pathlib import Path as P
            import fcntl
            activity_path = P.home() / ".agents" / "brain-map" / "activity.jsonl"
            activity_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path = activity_path.parent / ".activity.lock"
            with open(lock_path, "w") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                try:
                    lines = []
                    if activity_path.exists():
                        lines = activity_path.read_text(encoding="utf-8").splitlines()
                    lines.append(json.dumps(event.get("data", {})))
                    lines = lines[-500:]  # MAX_LINES
                    tmp = activity_path.with_suffix(".tmp")
                    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                    os.replace(tmp, activity_path)
                finally:
                    fcntl.flock(lock, fcntl.LOCK_UN)
            return True
        except Exception:
            return False

    return False


def catchup_from_peer(peer_host: str, timeout_s: float = 10) -> int:
    """Pull and apply events from a peer since our last watermark. Return count applied."""
    if not urllib:
        return 0

    try:
        # Get the watermark for this peer
        watermark = activity_watermarks.get_watermark(peer_host)
        url = f"http://{peer_host}:7878/activity-events?since={watermark}"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            result = json.loads(resp.read().decode("utf-8"))
            events = result.get("events", [])
            applied = 0
            for event in events:
                if _apply_event(event):
                    # Update watermark after each successful apply
                    seq = event.get("seq")
                    if seq:
                        activity_watermarks.update_watermark(event.get("machine"), seq)
                        applied += 1
            return applied
    except Exception:
        return 0
