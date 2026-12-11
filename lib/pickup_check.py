#!/usr/bin/env python3
"""Pickup holds: a ticket is held if its changes would conflict with open work (marvin#1677, PRD #1676).

A ready ticket can be picked up for work unless:
  - An open PR overlaps its footprint (the PR will conflict when the ticket lands)
  - A claimed:* issue touches the same files (another ticket's work is in flight on them)

Both checks use footprints (paths a ticket expects to change, paths a PR/issue actually changes).
Held tickets appear in the blocked column with a reason (waitsFor: PR/ticket).

    pickup_check.py report <owner/repo>        # JSON on stdout
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))


class HoldReason(NamedTuple):
    waitsFor: dict  # {repo, pr} or {repo, ticket}
    reason: str


def _cached_open_prs(repo: str, feed_path: Path | None = None, now=None) -> list[dict] | None:
    """Open PRs from the github-feed cache for one repo, or None with a clear error.

    Raises OSError with a user-facing message on:
      - Missing cache file (merge server hasn't written it yet)
      - Stale cache (older than 26 hours; daily brief uses same threshold)
      - Malformed JSON
    Returns None internally (swallowed by held_for) so a cache failure doesn't block dispatch."""
    import purpose_metrics
    path = feed_path or purpose_metrics.FEED_PATH

    try:
        feed = json.loads(path.read_text())
    except FileNotFoundError:
        raise OSError(f"no PR cache (github-feed) at {path}: the merge server writes it")
    except (OSError, ValueError) as e:
        raise OSError(f"can't read {path.name}: {e}")

    if not isinstance(feed, dict) or not isinstance(feed.get("repos"), dict):
        raise OSError(f"malformed feed: not a {{'repos': {{...}}}}")

    if repo not in feed.get("repos", {}):
        return []  # repo not in feed yet, treat as no PRs

    entry = feed["repos"][repo]
    prs = entry.get("prs") if isinstance(entry, dict) else None

    if not isinstance(prs, dict) or not isinstance(prs.get("value"), list):
        return None  # repo entry exists but no PR list yet

    if now is None:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)

    from datetime import timedelta
    at_ms = prs.get("at")
    if not isinstance(at_ms, (int, float)):
        raise OSError(f"feed has no timestamp for {repo}")

    cut_ms = (now - timedelta(hours=26)).timestamp() * 1000
    if at_ms < cut_ms:
        raise OSError(f"PR cache for {repo} is stale ({(now.timestamp() * 1000 - at_ms) / 1000 / 3600:.1f}h old)")

    return [p for p in prs.get("value", []) if isinstance(p, dict)]


def _branch_for(repo: str, n: int) -> str:
    """The branch a ticket's pipeline dispatch builds on."""
    return f"pipeline/{repo.lower()}#{n}"


def held_for(ticket: dict, issues: list[dict] | None = None, repo: str | None = None,
             feed_path: Path | None = None, now=None) -> HoldReason | None:
    """The first hold reason if ticket is held by open work, else None.

    Checks:
      1. Any open PR that overlaps the ticket's footprint
      2. Any claimed:* issue that overlaps the ticket's footprint

    Returns HoldReason with waitsFor and reason on match, None if clear.
    On cache failure, returns None (hold nothing, dispatch as before)."""
    import footprint
    import generated_paths

    if repo is None:
        import instance
        repo = instance.engine_repo()

    n = ticket.get("number")
    if not isinstance(n, int):
        return None

    # Get the ticket's footprint
    try:
        ticket_fp = footprint.ticket_footprint(ticket.get("body", ""))
    except Exception:
        return None

    if ticket_fp.unknown:
        # Can't determine footprint, so we can't check for conflicts
        return None

    # Get generated paths rules for this repo (optional, failure doesn't block)
    try:
        rules = generated_paths.rules_for(repo)
    except Exception:
        rules = None

    # Check open PRs for overlap (skip if feed_path not available)
    prs = None
    if feed_path is not None:
        try:
            prs = _cached_open_prs(repo, feed_path, now)
        except OSError:
            # Cache problem; don't hold anything, let dispatch proceed
            return None

        if prs is None:
            # Repo not in cache yet
            prs = []
    else:
        prs = []

    for pr in prs:
        if not isinstance(pr, dict):
            continue

        pr_num = pr.get("number")
        if not isinstance(pr_num, int):
            continue

        # Don't block on a ticket's own pipeline branch PR
        head = pr.get("headRefName", "")
        if head == _branch_for(repo, n):
            continue

        # Get PR footprint from cached files list
        pr_files = pr.get("files")
        if isinstance(pr_files, list):
            pr_fp = footprint.Footprint(
                {f["path"] if isinstance(f, dict) else str(f)
                 for f in pr_files if f}
            )
        else:
            # PR has no files list in cache; skip the check
            continue

        # Check for overlap
        shared = footprint.overlap(ticket_fp, pr_fp, rules)
        if shared:
            return HoldReason(
                waitsFor={"repo": repo, "pr": pr_num},
                reason=f"open PR #{pr_num} touches {shared[0]}"
            )

    # Check claimed issues for overlap
    if issues is None:
        issues = []

    for issue in issues:
        if not isinstance(issue, dict):
            continue

        # Only check claimed:* labels
        claimed_labels = [
            lbl.get("name") for lbl in issue.get("labels", [])
            if isinstance(lbl, dict) and lbl.get("name", "").startswith("claimed:")
        ]
        if not claimed_labels:
            continue

        issue_num = issue.get("number")
        if not isinstance(issue_num, int) or issue_num == n:
            continue

        # Get the claimed issue's footprint
        try:
            issue_fp = footprint.ticket_footprint(issue.get("body", ""))
        except Exception:
            continue

        if issue_fp.unknown:
            continue

        # Check for overlap
        shared = footprint.overlap(ticket_fp, issue_fp, rules)
        if shared:
            return HoldReason(
                waitsFor={"repo": repo, "ticket": issue_num},
                reason=f"ticket #{issue_num} (claimed) touches {shared[0]}"
            )

    return None


def report(repo: str, issues: list[dict] | None = None, feed_path: Path | None = None,
           now=None) -> dict:
    """{"<n>": {"waitsFor": {...}, "reason": "..."}} for ready tickets that are held.

    Also includes {"<n>": {"filesUnknown": true}} for ready tickets whose footprint can't be read."""
    if issues is None:
        import gh_etag_cache
        try:
            issues = gh_etag_cache.cached_issue_list(repo, state="open", limit=1000)
        except Exception:
            return {}

    import ticket_policy

    out = {}

    for issue in issues:
        if not isinstance(issue, dict):
            continue

        n = issue.get("number")
        if not isinstance(n, int):
            continue

        # Only check ready-for-agent tickets
        names = set(ticket_policy.label_names(issue))
        if "ready-for-agent" not in names:
            continue

        # Skip if already claimed or held
        if names & {"claimed:mac-mini", "claimed:macbook-pro", "hold", "held", "pinned"}:
            continue

        # Check for hold
        import footprint
        try:
            ticket_fp = footprint.ticket_footprint(issue.get("body", ""))
        except Exception:
            ticket_fp = footprint.Footprint(unknown=True)

        if ticket_fp.unknown:
            out[str(n)] = {"filesUnknown": True}
            continue

        hold = held_for(issue, issues, repo, feed_path, now)
        if hold:
            out[str(n)] = {
                "waitsFor": hold.waitsFor,
                "reason": hold.reason
            }

    return out


if __name__ == "__main__":
    import sys
    if len(sys.argv) != 3 or sys.argv[1] != "report":
        sys.exit("usage: pickup_check.py report <owner/repo>")

    repo = sys.argv[2]
    result = report(repo)
    print(json.dumps(result))
