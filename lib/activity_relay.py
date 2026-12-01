#!/usr/bin/env python3
"""Push activity events to peer machines for cross-machine sync (ADR 0083).

Generalized version of merge_stage_relay: per-peer serialized queue with quiet backoff.
Each emitter (ticket_stages, job_events, skill_activity) calls push() after recording
a local event; the relay fires to every peer async (best-effort, never blocks the emitter).
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

try:
    import urllib.request
except ImportError:
    urllib = None  # type: ignore

RELAY_TIMEOUT_S = 2
PEER_QUIET_S = 60


def _get_peer_hosts() -> list[dict]:
    """Get all registered peer Tailscale hostnames. Mirrors device_identity.js::peerHosts().
    Decision box-trust (ADR 0083): exclude mac-mini-2012 (untrusted code, ADR 0082)."""
    try:
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import machine_profile
        my_id = machine_profile.registry_id()
        registry = machine_profile._load_registry()
        peers = []
        for device_id, info in registry.items():
            # Exclude self and the untrusted box (mac-mini-2012, ADR 0082)
            if device_id == my_id or device_id == "mac-mini-2012":
                continue
            if info and info.get("tailscale_hostname"):
                peers.append({"id": device_id, "host": info["tailscale_hostname"]})
        return peers
    except Exception:
        return []


@dataclass
class _PeerLine:
    tail: float = 0  # when the last post completes
    quiet_until: float = 0  # skip sending until this time


class _Relay:
    def __init__(self, peers: Callable[[], list[dict]] | None = None, timeout_s: float = RELAY_TIMEOUT_S):
        self.peers = peers or _get_peer_hosts
        self.timeout_s = timeout_s
        self.lines = {}  # host -> _PeerLine
        self.lock = threading.Lock()

    def _send(self, host: str, event: dict) -> bool:
        """POST one event to a peer; return True if sent, False if failed."""
        if not urllib:
            return False
        try:
            url = f"http://{host}:7878/activity-push"
            body = json.dumps({"event": event}).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                return result.get("ok", False)
        except Exception:
            return False

    def push(self, event: dict) -> None:
        """Push an event to every peer, best-effort, non-blocking."""
        if not event:
            return

        def _relay():
            now = time.time()
            try:
                peer_list = self.peers() or []
            except Exception:
                peer_list = []

            with self.lock:
                for peer in peer_list:
                    host = peer.get("host")
                    if not host:
                        continue
                    line = self.lines.get(host) or _PeerLine()
                    self.lines[host] = line
                    if line.quiet_until > now:
                        continue
                    if self._send(host, event):
                        line.tail = now
                    else:
                        line.quiet_until = now + PEER_QUIET_S

        # Start relay in a background thread so it never blocks the caller
        t = threading.Thread(target=_relay, daemon=True)
        t.start()


_relay_instance: _Relay | None = None


def set_peers(peers: Callable[[], list[dict]]) -> None:
    """Set the peer discovery function. Call once at startup."""
    global _relay_instance
    _relay_instance = _Relay(peers)


def push(event: dict) -> None:
    """Push an event to all peers."""
    global _relay_instance
    if _relay_instance is None:
        _relay_instance = _Relay()  # lazy init with default peers
    _relay_instance.push(event)
