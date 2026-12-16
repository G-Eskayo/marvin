#!/usr/bin/env python3
"""Spec recheck: pre-dispatch check for superseded tickets (ADR 0086).

Before dispatching a ticket, check whether its spec has become stale (not updated in N days)
or superseded by another open ticket. A superseded verdict hands the ticket to a person:
the builder can't decide which is the real goal. A stale spec that isn't superseded is
treated as still valid (no precheck): a person can send it back when they learn it's not.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ticket_policy  # noqa: E402

RECHECK_DAYS = 30  # ticket specs older than this are eligible for a recheck
_VERDICT_CACHE: dict = {}  # cache of verdicts per (ticket_number, updatedAt) to avoid re-judging in the same scan


def clear_cache() -> None:
    """Clear the verdict cache (called between scans)."""
    _VERDICT_CACHE.clear()


def is_stale(ticket: dict, now: datetime | None = None, days: int = RECHECK_DAYS) -> bool:
    """Is this ticket's spec stale (not updated in days)? Used to decide whether a recheck is needed."""
    now = now or datetime.now(timezone.utc)
    updated = ticket_policy._parse(ticket.get("updatedAt"))
    if updated is None:
        return False
    age = (now - updated).days
    return age >= days


def _default_judge(prompt: str) -> str:
    """Call a Judge (Haiku, no tools, no special mode) to evaluate whether a ticket is superseded."""
    import marvin_launcher
    result = marvin_launcher.launch("judge", prompt, model="claude-haiku-4-5-20251001", tools="",
                                    permission_mode=None, timeout=180)
    return result.text.strip() if result.exit_code == 0 else f"(Judge failed: {result.stderr[:200]})"


def check(ticket: dict, candidates: list[dict], judge: Callable[[str], str] = _default_judge) -> dict | None:
    """Pre-dispatch check: is this ticket superseded by another open ticket? Returns a dict with
    'verdict' (str: 'supersede' or 'proceed') and 'reason' (str), or None if the check can't run
    (falls open: a failure never blocks dispatch). Called from ticket_pipeline._dispatch_one.
    Caches verdicts per (ticket_number, updatedAt) to avoid re-judging in the same scan."""
    if not isinstance(ticket, dict) or not isinstance(candidates, list):
        return None
    if not ticket.get("body") or not ticket.get("title"):
        return None
    if not candidates:
        return None
    # Check cache first (keyed by ticket number and updatedAt to handle re-opened specs)
    cache_key = (ticket.get("number"), ticket.get("updatedAt"))
    if cache_key in _VERDICT_CACHE:
        return _VERDICT_CACHE[cache_key]
    try:
        candidates_text = "\n".join(
            f"- #{c['number']}: {c['title']}\n  {(c.get('body') or '')[:200]}"
            for c in candidates[:5] if isinstance(c, dict) and c.get("number") and c.get("title")
        )
        if not candidates_text:
            return None
        prompt = (
            f"You are deciding whether ticket #{ticket['number']} ('{ticket['title']}') is superseded "
            f"by another open ticket. If its goal is covered by another ticket already in progress or "
            f"higher priority, it is superseded. Answer only: SUPERSEDE: <ticket#> (reason in one line) or "
            f"PROCEED (reason in one line).\n\n"
            f"Ticket {ticket['number']}:\n{ticket['title']}\n{(ticket.get('body') or '')[:300]}\n\n"
            f"Other candidates:\n{candidates_text}"
        )
        verdict_text = judge(prompt)
        if verdict_text.upper().startswith("SUPERSEDE"):
            reason = verdict_text.split(":", 1)[1].strip() if ":" in verdict_text else "superseded by another"
            result = {"verdict": "supersede", "reason": reason[:200]}
        elif verdict_text.upper().startswith("PROCEED"):
            reason = verdict_text.split(":", 1)[1].strip() if ":" in verdict_text else "not superseded"
            result = {"verdict": "proceed", "reason": reason[:200]}
        else:
            return None  # unreadable response: fail open
        # Cache the verdict for this scan
        _VERDICT_CACHE[cache_key] = result
        return result
    except Exception:  # noqa: BLE001 -- any failure falls open: dispatch proceeds
        return None
