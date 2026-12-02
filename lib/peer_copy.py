#!/usr/bin/env python3
"""peer_copy.py: Fetch a stamped copy from the producer Mac when our own is stale.

Port of dashboard/electron/main/peer_copy.js's fetchCopyFrom/read pattern.
Used by lib/github_feed.py when local feed is stale and this Mac isn't the producer.
"""
from __future__ import annotations

import json
import http.client
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TIMEOUT_S = 2
MAX_BYTES = 2 * 1024 * 1024

UTC = timezone.utc


def fetch_copy_from(host: str, name: str, port: int = 7878, timeout_s: float = TIMEOUT_S) -> dict | None:
    """HTTP GET /copy/<name> from producer, or None on any error (timeout, 404, parse error)."""
    try:
        conn = http.client.HTTPConnection(host, port, timeout=timeout_s)
        conn.request("GET", f"/copy/{name}")
        res = conn.getresponse()

        if res.status != 200:
            res.read()  # drain the response
            conn.close()
            return None

        body = b""
        while len(body) < MAX_BYTES:
            chunk = res.read(8192)
            if not chunk:
                break
            body += chunk

        conn.close()

        if len(body) > MAX_BYTES:
            return None

        return json.loads(body.decode("utf-8"))
    except (socket.timeout, ConnectionError, json.JSONDecodeError, OSError):
        return None


def read_peer_copy(
    name: str,
    local_path: Path,
    is_producer_fn=None,
    producer_host_fn=None,
    fetch_copy_fn=None,
    now_fn=None,
    default_tolerance_s: int = 600
) -> dict:
    """
    Read the best copy (ours or producer's), preferring producer when ours is stale.
    Returns a dict with:
      - value: the data, or None if missing/unreadable
      - from: "local" | "producer"
      - age_s: age in seconds, or None if unknown
      - stale: boolean
      - missing: boolean
      - producer_unreachable: boolean (if producer unreachable but local is stale)
    """
    import stamped

    if is_producer_fn is None:
        is_producer_fn = lambda: False
    if producer_host_fn is None:
        producer_host_fn = lambda: None
    if fetch_copy_fn is None:
        fetch_copy_fn = fetch_copy_from
    if now_fn is None:
        now_fn = lambda: datetime.now(UTC)

    local = stamped.read(local_path, now=now_fn(), default_tolerance_s=default_tolerance_s)
    local_dict = {
        "value": local.value,
        "from": "local",
        "age_s": local.age_s,
        "stale": local.stale,
        "missing": local.missing,
        "producer_unreachable": False,
    }

    # If not stale or we're the producer, use local
    if not local.stale or is_producer_fn():
        return local_dict

    # Try to get producer's copy
    host = producer_host_fn()
    if not host:
        return {**local_dict, "producer_unreachable": True}

    peer_data = fetch_copy_fn(host, name)
    if not peer_data or not isinstance(peer_data, dict):
        return {**local_dict, "producer_unreachable": True}

    peer = stamped.from_data(peer_data, now=now_fn(), default_tolerance_s=default_tolerance_s)
    if peer.missing or peer.age_s is None:
        return {**local_dict, "producer_unreachable": True}

    # Use producer's if it's fresher
    peer_dict = {
        "value": peer.value,
        "from": "producer",
        "age_s": peer.age_s,
        "stale": peer.stale,
        "missing": peer.missing,
        "producer_unreachable": False,
    }

    # Return the fresher copy
    if peer.age_s <= (local.age_s or float("inf")):
        return peer_dict

    return {**local_dict, "producer_older": True}
