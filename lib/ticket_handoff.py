#!/usr/bin/env python3
"""Common hand-off logic for parking tickets in needs-info (extracted from run_ticket._park_stuck_ticket).

This module provides a reusable function for handing off tickets to a person with a headline, reason,
and optional findings. Used by both run_ticket.py and ticket_pipeline.py."""

from __future__ import annotations
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402
import ticket_policy  # noqa: E402
import mr_notification  # noqa: E402
import ticket_pipeline as tp  # noqa: E402


MAX_PARK_FINDINGS = 15


def hand_off_to_needs_you(issue_number: int, headline: str, reason: str = "", findings: list[str] | tuple = (),
                           repo: str = "G-Eskayo/marvin", label: str | None = None) -> None:
    """Hand off a ticket to a person: add needs-info, drop ready-for-agent + claimed:*, post comment, notify.

    This is the common logic from run_ticket._park_stuck_ticket, extracted to be reused by ticket_pipeline
    when a conflicted PR touches workflows or similar cases need a person's decision."""
    label = label or tp._label_for_device(machine_profile.registry_id())
    subprocess.run(
        ["gh", "issue", "edit", str(issue_number), "--repo", repo, "--add-label", "needs-info"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    subprocess.run(
        ["gh", "issue", "edit", str(issue_number), "--repo", repo,
         "--remove-label", "ready-for-agent",
         "--remove-label", f"claimed:{label}"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    shown = list(findings)[:MAX_PARK_FINDINGS]
    more = len(findings) - len(shown)
    lines = [headline, "",
             f"**Why it's stuck:** {(reason or 'no reason was recorded')[:500]}"]
    if shown:
        lines += ["", "**Must-fix findings the builder could not clear:**", *[f"- {f}" for f in shown]]
        if more:
            lines.append(f"- ... and {more} more")
    lines += ["", "**What it needs:** re-scope or split it, answer what's unclear, or build it by hand. "
              "To send it back to the pipeline, remove `needs-info` and add `ready-for-agent`.", ticket_policy.HANDOFF_MARKER]
    subprocess.run(
        ["gh", "issue", "comment", str(issue_number), "--repo", repo, "--body", "\n".join(lines)],
        capture_output=True, text=True, timeout=15, check=False,
    )
    try:
        mr_notification.notify_needs_you(f"{repo.split('/')[-1]}#{issue_number}", reason or "handed off",
                                         f"https://github.com/{repo}/issues/{issue_number}")
    except Exception as exc:  # noqa: BLE001
        print(f"[ticket_handoff] needs-you notification failed: {exc}", file=sys.stderr)
