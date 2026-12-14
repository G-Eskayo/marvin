#!/usr/bin/env python3
"""Pickup holds: skip a ready-for-agent ticket if it overlaps with an open PR or claimed issue (PRD #1676).

A ticket waiting for an open PR or claimed issue on the same files shouldn't be dispatched — it would
race the other work. This module detects that conflict and holds the ticket, re-checking every scan
(no timer, fresh each time).

Skipped entirely: main-red and owner-decisions tickets (they already have priority, never held).
Unknown files: ticket footprint can't be read — returns filesUnknown: True, letting the board mark it.

    pickup_check.py report <owner/repo>        # JSON on stdout: {<n>: {waitsFor: ..., reason: ...}, ...}
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

import footprint
import sandbox_orchestration
import main_red
import owner_decisions


class HoldReason(NamedTuple):
    waitsFor: dict  # {repo: ..., pr: ... | ticket: ...}
    reason: str


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cached_open_prs(repo: str, feed_path: Path | None = None, now: datetime | None = None) -> list[dict]:
    """Open PRs from the cached feed, raising OSError if missing/malformed/stale (like purpose_metrics.conflicting_prs).

    Each PR is {number, headRefName, files}, enough for footprint checks. The feed is written by the merge server
    and refreshed ~hourly; older than FEED_MAX_AGE_H is stale (raises).
    """
    import purpose_metrics
    path = purpose_metrics.FEED_PATH if feed_path is None else Path(feed_path)
    now = now or _now()
    try:
        feed = json.loads(path.read_text())
    except FileNotFoundError as exc:
        raise OSError(f"no PR cache (github-feed) at {path}: the merge server writes it") from exc
    except (OSError, ValueError) as exc:
        raise OSError(f"can't read {path.name}: {exc}") from exc

    if not isinstance(feed, dict) or not isinstance(feed.get("repos"), dict):
        raise OSError(f"can't read {path.name}: not a feed")

    entry = feed["repos"].get(repo)
    if not isinstance(entry, dict) or not isinstance(entry.get("prs"), dict):
        raise OSError(f"no PR list for {repo} in {path.name}")

    prs_data = entry["prs"]
    at = prs_data.get("at")
    if not isinstance(at, (int, float)):
        raise OSError(f"no timestamp for {repo} PRs in {path.name}")

    cut_ms = (now - timedelta(hours=purpose_metrics.FEED_MAX_AGE_H)).timestamp() * 1000
    if at < cut_ms:
        raise OSError(f"{path.name} is stale for {repo} (older than {purpose_metrics.FEED_MAX_AGE_H} h)")

    value = prs_data.get("value")
    if not isinstance(value, list):
        raise OSError(f"invalid PR list for {repo} in {path.name}")

    return [p for p in value if isinstance(p, dict)]


def held_for(
    ticket: dict,
    issues: list[dict] | None = None,
    repo: str | None = None,
    feed_path: Path | None = None,
    now: datetime | None = None,
    rules: list[dict] | None = None,
) -> HoldReason | None:
    """Why a ticket is held (if at all), or None if it's clear to dispatch.

    Skips entirely if the ticket carries main_red.LABEL or owner_decisions.FOLLOWUP_LABEL.
    Returns None if the ticket's footprint is unknown (can't check for conflicts).
    Checks overlap against every cached open PR and every claimed:* issue in the issues list.
    Returns HoldReason with waitsFor={repo, pr|ticket} and a human-readable reason, or None.
    """
    if issues is None:
        issues = []

    names = {l.get("name") if isinstance(l, dict) else l for l in ticket.get("labels", []) if l}
    if main_red.LABEL in names or owner_decisions.FOLLOWUP_LABEL in names:
        return None

    ticket_fp = footprint.ticket_footprint(ticket.get("body", ""))
    if ticket_fp.unknown:
        return None

    if not repo:
        import instance
        repo = instance.engine_repo()

    exclude_branch = sandbox_orchestration._branch_for(f"{repo}#{ticket['number']}")

    try:
        open_prs = _cached_open_prs(repo, feed_path, now)
    except OSError:
        return None

    for pr in open_prs:
        pr_branch = pr.get("headRefName", "")
        if pr_branch == exclude_branch:
            continue

        pr_fp = footprint.pr_footprint(pr)
        overlap_paths = footprint.overlap(ticket_fp, pr_fp, rules)
        if overlap_paths:
            return HoldReason(
                waitsFor={"repo": repo, "pr": pr["number"]},
                reason=f"waits for PR #{pr['number']} ({', '.join(overlap_paths[:2])}{'...' if len(overlap_paths) > 2 else ''})",
            )

    for issue in issues:
        issue_names = {l.get("name") if isinstance(l, dict) else l for l in issue.get("labels", []) if l}
        claimed_match = None
        for name in issue_names:
            if name.startswith("claimed:"):
                claimed_match = name
                break

        if not claimed_match:
            continue

        if issue["number"] == ticket["number"]:
            continue

        issue_fp = footprint.ticket_footprint(issue.get("body", ""))
        if issue_fp.unknown:
            continue

        overlap_paths = footprint.overlap(ticket_fp, issue_fp, rules)
        if overlap_paths:
            return HoldReason(
                waitsFor={"repo": repo, "ticket": issue["number"]},
                reason=f"waits for #{issue['number']} ({', '.join(overlap_paths[:2])}{'...' if len(overlap_paths) > 2 else ''})",
            )

    return None


def report(
    repo: str,
    issues: list[dict] | None = None,
    feed_path: Path | None = None,
    now: datetime | None = None,
) -> dict:
    """{"<n>": {"waitsFor": ..., "reason": ...} | {"filesUnknown": True}} for ready-for-agent tickets that are held or unknown.

    If issues is not provided, fetches them from GitHub. If the feed can't be read, returns empty dict
    (the scan must degrade gracefully, never stall).
    """
    import ticket_pipeline as tp
    import ticket_policy

    if issues is None:
        issues = tp._open_issues(repo) or []
        if not issues:
            return {}

    out = {}

    try:
        import generated_paths
        rules = generated_paths.rules_for(repo)
    except Exception:
        rules = []

    for issue in issues:
        names = set(ticket_policy.label_names(issue))
        if "ready-for-agent" not in names:
            continue

        # Check if the ticket's footprint is unknown (can't determine holds without file info)
        ticket_fp = footprint.ticket_footprint(issue.get("body", ""))
        if ticket_fp.unknown:
            out[str(issue["number"])] = {"filesUnknown": True}
            continue

        hold = held_for(issue, issues, repo, feed_path, now, rules)
        if hold:
            out[str(issue["number"])] = {"waitsFor": hold.waitsFor, "reason": hold.reason}

    return out


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "report":
        sys.exit("usage: pickup_check.py report <owner/repo>")
    repo = sys.argv[2]
    result = report(repo)
    print(json.dumps(result))
