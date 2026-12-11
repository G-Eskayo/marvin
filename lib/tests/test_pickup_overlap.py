"""Pickup overlap detection (PRD #1676, marvin#1677): when a ready ticket overlaps open work.
    ~/.agents/venv/bin/python -m pytest lib/tests/test_pickup_overlap.py -v
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import pickup_overlap as po


AGENTS = Path(__file__).resolve().parents[2]


def _issue(number: int, body: str = "", labels: list[str] | None = None) -> dict:
    return {
        "number": number,
        "title": f"Ticket {number}",
        "body": body,
        "labels": [{"name": l} for l in (labels or [])],
        "state": "OPEN"
    }


def _pr(number: int, files: list[str] | None = None) -> dict:
    return {
        "number": number,
        "title": f"PR {number}",
        "headRefName": f"feature-{number}",
        "files": [{"path": f} for f in (files or [])]
    }


def _ready_ticket(number: int, files_section: str = "") -> dict:
    body = "## Task and purpose\n- **Task:** x\n"
    if files_section:
        body += f"\n## Files\n{files_section}\n"
    body += "\n## Acceptance criteria\n- [ ] y\n"
    return _issue(number, body=body, labels=["ready-for-agent"])


# ── test 1–3: unknown or missing footprints ──────────────────────────────────

def test_1_no_facts_returns_empty():
    """facts is None → {}."""
    result = po.holds([_ready_ticket(1, "- lib/a.py")], None, None, "owner/repo", None)
    assert result == {}


def test_2_unknown_footprint_marked_but_ticket_held():
    """A ticket with no Files section gets heldBy: unknown-footprint."""
    facts = {"prs": [], "branches": []}
    result = po.holds([_ready_ticket(1, "")], None, facts, "owner/repo", None)
    assert result.get(1, {}).get("heldBy", {}).get("kind") == "unknown-footprint"


def test_3_empty_ready_list_returns_empty():
    """Empty ready list → {}."""
    result = po.holds([], None, {"prs": [], "branches": []}, "owner/repo", None)
    assert result == {}


# ── test 4–6: overlap with open PRs ──────────────────────────────────────────

def test_4_detects_overlap_with_open_pr():
    """Ready ticket overlaps open PR → heldBy: open-pr."""
    facts = {"prs": [_pr(10, ["lib/a.py", "lib/b.py"])], "branches": []}
    ready = [_ready_ticket(1, "- lib/a.py\n- lib/c.py")]
    result = po.holds(ready, None, facts, "owner/repo", None)
    held = result.get(1, {}).get("heldBy", {})
    assert held.get("kind") == "open-pr"
    assert held.get("number") == 10
    assert "lib/a.py" in held.get("files", [])


def test_5_no_overlap_no_hold():
    """Ready ticket does not overlap open PR → no hold."""
    facts = {"prs": [_pr(10, ["lib/x.py"])], "branches": []}
    ready = [_ready_ticket(1, "- lib/a.py")]
    result = po.holds(ready, None, facts, "owner/repo", None)
    assert 1 not in result


def test_6_picks_lowest_numbered_overlap():
    """Multiple overlaps: picks the lowest-numbered PR."""
    facts = {"prs": [_pr(15, ["lib/a.py"]), _pr(10, ["lib/a.py"])], "branches": []}
    ready = [_ready_ticket(1, "- lib/a.py")]
    result = po.holds(ready, None, facts, "owner/repo", None)
    held = result.get(1, {}).get("heldBy", {})
    assert held.get("number") == 10


# ── test 7–8: overlap with claimed tickets ───────────────────────────────────

def test_7_no_clone_skips_claimed_ticket_check():
    """Without a clone, claimed tickets can't be checked (need git diff)."""
    facts = {
        "prs": [],
        "branches": ["origin/pipeline/owner/repo#2"]
    }
    issues = [
        _ready_ticket(1, "- lib/a.py"),
        _issue(2, labels=["claimed:agent"])
    ]
    result = po.holds([issues[0]], issues, facts, "owner/repo", None)
    assert 1 not in result


def test_8_claimed_without_branch_in_facts_not_checked():
    """Claimed ticket not in branches_in_facts → no overlap check."""
    facts = {"prs": [], "branches": []}
    issues = [
        _ready_ticket(1, "- lib/a.py"),
        _issue(2, labels=["claimed:agent"])
    ]
    result = po.holds([issues[0]], issues, facts, "owner/repo", None)
    assert 1 not in result


# ── test 9–10: PR footprint edge cases ────────────────────────────────────────

def test_9_pr_with_empty_files_no_overlap():
    """PR with no files → no overlap."""
    facts = {"prs": [_pr(10, [])], "branches": []}
    ready = [_ready_ticket(1, "- lib/a.py")]
    result = po.holds(ready, None, facts, "owner/repo", None)
    assert 1 not in result


def test_10_multiple_overlapping_prs_prefers_lower():
    """Multiple overlapping open PRs → prefers the lowest-numbered."""
    facts = {
        "prs": [
            _pr(20, ["lib/x.py"]),
            _pr(15, ["lib/a.py"]),
            _pr(10, ["lib/a.py", "lib/b.py"])
        ],
        "branches": []
    }
    ready = [_ready_ticket(1, "- lib/a.py")]
    result = po.holds(ready, None, facts, "owner/repo", None)
    held = result.get(1, {}).get("heldBy", {})
    assert held.get("number") == 10


# ── test 11–12: glob patterns ────────────────────────────────────────────────

def test_11_ticket_with_glob_overlaps_specific_file():
    """Ticket with glob (lib/*.py) overlaps PR with specific file (lib/a.py)."""
    facts = {"prs": [_pr(10, ["lib/a.py"])], "branches": []}
    ready = [_ready_ticket(1, "- lib/*.py")]
    result = po.holds(ready, None, facts, "owner/repo", None)
    held = result.get(1, {}).get("heldBy", {})
    assert held.get("number") == 10


def test_12_folder_in_ticket_overlaps_pr_file_in_folder():
    """Ticket with folder (lib/) overlaps PR file in that folder (lib/a.py)."""
    facts = {"prs": [_pr(10, ["lib/a.py"])], "branches": []}
    ready = [_ready_ticket(1, "- lib/")]
    result = po.holds(ready, None, facts, "owner/repo", None)
    held = result.get(1, {}).get("heldBy", {})
    assert held.get("number") == 10


# ── test 13–14: main function and CLI ────────────────────────────────────────

def test_13_report_function_calls_pipeline():
    """report() function uses ticket_pipeline to fetch facts (integration test)."""
    result = po.report("owner/repo")
    assert isinstance(result, dict)


def test_14_hold_check_with_multiple_ready_tickets():
    """Multiple ready tickets, only some overlap."""
    facts = {
        "prs": [_pr(10, ["lib/a.py"])],
        "branches": []
    }
    ready = [
        _ready_ticket(1, "- lib/a.py"),
        _ready_ticket(2, "- lib/x.py")
    ]
    result = po.holds(ready, None, facts, "owner/repo", None)
    assert 1 in result
    assert 2 not in result
