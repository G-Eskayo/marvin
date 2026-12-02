#!/usr/bin/env python3
"""Bidirectional activity relay for cross-machine sync of ticket stages and job runs.
Activities are synced via HTTP to peer machines at :7878/activity-event (push) and
:7878/activity-events?since=N (pull), with disk-persisted per-peer backoff on failure
(like code_sync.py's episode tracking).

CLI entry points (called by the Node webhook and SessionStart hook):
  activity_relay.py apply-remote - read JSON from stdin, apply to local state
  activity_relay.py catch-up [--peer X] - fetch and apply from peers

The push() function is called by ticket_stages and job_events, best-effort (never
breaks the pipeline). apply_remote_event() / apply_remote_run() are the target
functions that ingest remote state.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import activity_outbox  # noqa: E402
import machine_profile  # noqa: E402
import error_log  # noqa: E402
import ticket_stages  # noqa: E402
import job_events  # noqa: E402

BACKOFF_DIR = Path.home() / ".claude" / "logs" / "activity-relay-backoff"
TIMEOUT_S = 5
MAX_BACKOFF_HOURS = 24


def create_envelope(kind: str, payload: dict, machine: str | None = None) -> dict:
    """Create an activity envelope for pushing to peers."""
    machine = machine or machine_profile.registry_id()
    return activity_outbox.append(kind, machine, payload)


def push(envelope: dict) -> None:
    """Push an activity envelope to all remote Macs, best-effort (failures are logged but not fatal)."""
    if not envelope:
        return
    try:
        for peer_id, peer_info in machine_profile.remote_macs().items():
            _push_to_peer(peer_id, peer_info, envelope)
    except Exception as e:  # noqa: BLE001
        try:
            error_log.record("activity_relay:push", "Failed to push activity", raw=str(e))
        except Exception:  # noqa: BLE001
            pass


def _push_to_peer(peer_id: str, peer_info: dict, envelope: dict) -> None:
    """Push one envelope to a specific peer, with per-peer backoff on failure."""
    if not _can_retry_peer(peer_id):
        return
    peer_host = peer_info.get("tailscale_name") or peer_info.get("hostname")
    if not peer_host:
        return
    url = f"http://{peer_host}:7878/activity-event"
    try:
        req = Request(url, data=json.dumps(envelope).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=TIMEOUT_S) as resp:
            if resp.status == 200:
                _clear_backoff(peer_id)
                return
    except URLError:
        pass
    except Exception as e:  # noqa: BLE001
        try:
            error_log.record("activity_relay:push", f"Push to {peer_id} failed", raw=str(e))
        except Exception:  # noqa: BLE001
            pass
    _record_backoff(peer_id)


def _can_retry_peer(peer_id: str) -> bool:
    """Check if the peer's backoff has expired."""
    backoff_file = BACKOFF_DIR / peer_id
    if not backoff_file.exists():
        return True
    try:
        backoff_until = datetime.fromisoformat(backoff_file.read_text().strip())
        if datetime.now(timezone.utc) < backoff_until:
            return False
    except (OSError, ValueError):
        pass
    _clear_backoff(peer_id)
    return True


def _record_backoff(peer_id: str) -> None:
    """Record a failure for this peer (exponential backoff up to 24 hours)."""
    BACKOFF_DIR.mkdir(parents=True, exist_ok=True)
    backoff_file = BACKOFF_DIR / peer_id
    # Start at 1 min, double each time, cap at 24 hours
    delay_s = 60
    if backoff_file.exists():
        try:
            last_until = datetime.fromisoformat(backoff_file.read_text().strip())
            age = (datetime.now(timezone.utc) - last_until).total_seconds()
            if age < 0:  # still in backoff
                delay_s = min(int(-age * 2), MAX_BACKOFF_HOURS * 3600)
        except (OSError, ValueError):
            pass
    backoff_until = datetime.now(timezone.utc) + timedelta(seconds=delay_s)
    backoff_file.write_text(backoff_until.isoformat())


def _clear_backoff(peer_id: str) -> None:
    """Clear the backoff record for this peer (success)."""
    backoff_file = BACKOFF_DIR / peer_id
    if backoff_file.exists():
        try:
            backoff_file.unlink()
        except OSError:
            pass


def apply_remote(envelope: dict) -> bool:
    """Apply a remote machine's activity envelope to local state. Dispatches by kind."""
    if not envelope or not isinstance(envelope, dict):
        return False
    kind = envelope.get("kind")
    payload = envelope.get("payload")
    if not kind or not payload:
        return False
    try:
        if kind == "stage":
            # Payload is {event, ticket_number, repo}
            event = payload.get("event")
            ticket_number = payload.get("ticket_number")
            repo = payload.get("repo")
            if not event or ticket_number is None:
                return False
            return ticket_stages.apply_remote_event(ticket_number, repo, event)
        elif kind == "run":
            # Payload is {run_record, job}
            run_record = payload.get("run_record")
            job = payload.get("job")
            if not run_record or not job:
                return False
            return job_events.apply_remote_run(job, run_record)
    except Exception as e:  # noqa: BLE001
        try:
            error_log.record("activity_relay:apply", f"Failed to apply {kind}", raw=str(e))
        except Exception:  # noqa: BLE001
            pass
    return False


def catch_up(peer_id: str | None = None) -> None:
    """Fetch activities from remote Macs and apply them locally. Called at session start."""
    peers = {peer_id: machine_profile.remote_macs()[peer_id]} if peer_id else machine_profile.remote_macs()
    for pid, peer_info in peers.items():
        _catch_up_from_peer(pid, peer_info)


def _catch_up_from_peer(peer_id: str, peer_info: dict) -> None:
    """Fetch and apply activities from one peer."""
    peer_host = peer_info.get("tailscale_name") or peer_info.get("hostname")
    if not peer_host:
        return
    # Read the last seq we received from this peer
    received_file = BACKOFF_DIR / f"received-{peer_id}"
    last_seq = 0
    if received_file.exists():
        try:
            last_seq = int(received_file.read_text().strip())
        except (OSError, ValueError):
            pass
    # Fetch activities since that seq
    url = f"http://{peer_host}:7878/activity-events?since={last_seq}&machine={peer_id}"
    try:
        req = Request(url)
        with urlopen(req, timeout=TIMEOUT_S) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                envelopes = data.get("envelopes", [])
                # Track highest seq we saw (even if not applied) to avoid stuck cursor loops
                max_seq_in_page = last_seq
                for envelope in envelopes:
                    seq = envelope.get("seq")
                    if seq:
                        max_seq_in_page = max(max_seq_in_page, seq)
                    # Apply if not duplicate; duplicates return False but are not failures
                    apply_remote(envelope)
                # Advance cursor to at least the highest seq in this page (avoid infinite loops on duplicates)
                if envelopes and max_seq_in_page > last_seq:
                    BACKOFF_DIR.mkdir(parents=True, exist_ok=True)
                    received_file.write_text(str(max_seq_in_page))
                _clear_backoff(peer_id)
    except URLError:
        pass
    except Exception as e:  # noqa: BLE001
        try:
            error_log.record("activity_relay:catch_up", f"Catch-up from {peer_id} failed", raw=str(e))
        except Exception:  # noqa: BLE001
            pass
        _record_backoff(peer_id)


def main():
    parser = argparse.ArgumentParser(description="Activity relay for cross-machine sync")
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("apply-remote", help="Apply a remote activity from stdin (JSON)")
    catch_up_parser = subparsers.add_parser("catch-up", help="Fetch and apply activities from peers")
    catch_up_parser.add_argument("--peer", help="Specific peer to catch up from")
    args = parser.parse_args()
    if args.command == "apply-remote":
        try:
            envelope = json.loads(sys.stdin.read())
            apply_remote(envelope)
        except (json.JSONDecodeError, OSError) as e:
            print(f"Error reading or parsing input: {e}", file=sys.stderr)
            sys.exit(1)
    elif args.command == "catch-up":
        catch_up(args.peer)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
