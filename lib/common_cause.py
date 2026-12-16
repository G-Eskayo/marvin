#!/usr/bin/env python3
"""Classify build failures by their root cause, fold identical roots for visibility.

A failure that is caused by the main branch being red (every build fails until main is fixed)
is grouped with other main-red failures, not shown as 15 separate tickets. The dashboard's
"what needs you" row shows the grouped root (main is red · 15 blocked) instead of a wall of
tickets, with the blocked parts visible underneath for detail (ADR 0084).

This module classifies failure details into root causes (MAIN_RED, MEMORY_PRESSURE,
MAC_UNREACHABLE, GH_AUTH_INVALID, etc.), identifies active roots from health checks,
reads the full set of current build failures, and folds identical roots for display.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dispatch_concurrency  # noqa: E402
import ticket_stages as ts  # noqa: E402
from marvin_launcher import _USAGE_LIMIT  # noqa: E402


# Pattern order: earlier patterns take precedence. MAIN_RED is checked first so a
# build that fails with "main is red" is not misclassified as something else.
# BUDGET_HARD_LINE comes last, so GitHub rate limits stay RATE_LIMITED. GATE_INFRA comes before TRANSIENT_NETWORK so gate
# timeouts don't shadow infrastructure failures.
_PATTERNS = [
    ("MAIN_RED", re.compile(r"MAIN_RED:", re.IGNORECASE | re.MULTILINE)),
    ("MEMORY_PRESSURE", re.compile(r"cannot allocate memory|unable to allocate memory", re.IGNORECASE)),
    # MAC_UNREACHABLE: a machine word (whole word) then unreachable/offline within ~40 chars on the same line, or exit
    # 255. A line that mentions GitHub is never a Mac being down: `ssh: connect to host github.com … unreachable` is a
    # network blip, classified TRANSIENT_NETWORK below (#1584 review: the old guard held only by distance).
    ("MAC_UNREACHABLE", re.compile(
        r"\bexit 255\b|"
        r"^(?![^\n]*github)[^\n]*?\b(?:ssh|dispatch|box|device|machine|mac-mini|macbook)\b[^\n]{0,40}?\b(?:offline|unreachable)\b|"
        r"(?:failed to|could not)\s+reach\s+(?:mac-mini|macbook)",
        re.IGNORECASE | re.MULTILINE
    )),
    ("GH_AUTH_INVALID", re.compile(
        r"bad credentials|http 401|authentication failed|could not read username|"
        r"requires authentication|token.*(invalid|expired)|invalid.*token",
        re.IGNORECASE
    )),
    ("NOT_MERGEABLE", re.compile(r"not mergeable|merge conflict|conflicts? must be resolved|cannot be merged", re.IGNORECASE)),
    ("BRANCH_PROTECTION", re.compile(r"protected branch|required status check|required review|branch protection|gh006|gh013", re.IGNORECASE)),
    # Wording only Claude uses ("hit your 5-hour limit", "usage limit", "resets 4pm"): budget even when the line also
    # says "rate limit". Generic rate-limit wording and 429 stay for RATE_LIMITED, with the full usage pattern last.
    ("BUDGET_HARD_LINE", re.compile(r"hit your [\w-]+ limit|session limit|usage limit|weekly limit|resets \d|credit-exhausted",
                                    re.IGNORECASE)),
    ("RATE_LIMITED", re.compile(r"rate limit|secondary rate|abuse detection", re.IGNORECASE)),
    ("GITHUB_OUTAGE", re.compile(r"internal server error|http 500|returned error: 50[0-4]", re.IGNORECASE)),
    ("GATE_INFRA", re.compile(
        r"did not finish within \d+ min|waiting for the test slot|no space left on device|"
        r"too many open files|cannot allocate memory|operation not permitted|"
        r"resource temporarily unavailable",
        re.IGNORECASE
    )),
    ("TRANSIENT_NETWORK", re.compile(
        r"econnreset|etimedout|enotfound|econnrefused|eai_again|socket hang up|"
        r"network|timed out|http 50[234]|bad gateway|service unavailable|gateway time-?out|"
        r"github[^\n]*unreachable|unreachable[^\n]*github",
        re.IGNORECASE
    )),
    # BUDGET_HARD_LINE last (design doc; #1584 review): _USAGE_LIMIT has rate.?limit and 429, so ahead of RATE_LIMITED
    # it took every GitHub rate limit. Claude API limits, imported from marvin_launcher._USAGE_LIMIT plus overloaded/quota/credit-exhausted
    ("BUDGET_HARD_LINE", re.compile(
        f"({_USAGE_LIMIT.pattern})|overloaded|quota|credit-exhausted",
        re.IGNORECASE | (re.MULTILINE if _USAGE_LIMIT.flags & re.MULTILINE else 0)
    )),
]


def classify(detail: str | None) -> str | None:
    """Classify a failure detail by its root cause. Returns the cause code or None if unclassified."""
    if not isinstance(detail, str) or not detail:
        return None
    for code, pattern in _PATTERNS:
        if pattern.search(detail):
            return code
    return None


def active_roots(now: datetime | None = None, health_path: Path | None = None, home: Path | None = None) -> list[dict]:
    """Active failure roots from health-status.json. Each root is a dict with code and label.

    Reads: main:green (MAIN_RED), machine:* (MAC_UNREACHABLE), memory:pressure (MEMORY_PRESSURE).
    Also includes BUDGET_HARD_LINE if plan is limited (via dispatch_concurrency.plan_limited).

    If the health file is missing or unreadable, returns [{"code": "unknown", ...}].
    """
    # Defer path resolution to call time so tests can monkeypatch HOME
    if health_path is None:
        health_path = Path.home() / ".claude" / "logs" / "health-status.json"
    if home is None:
        home = Path.home()
    now = now or datetime.now(timezone.utc)

    roots = []

    try:
        data = json.loads(health_path.read_text())
        checks = data.get("checks")
        if not isinstance(checks, list):
            return [{"code": "unknown", "label": "health checks unavailable", "detail": "could not read health-status.json"}]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return [{"code": "unknown", "label": "health checks unavailable", "detail": "could not read health-status.json"}]

    # Check main:green
    for check in checks:
        if not isinstance(check, dict):
            continue
        if check.get("id") == "main:green" and check.get("severity") == "red":
            roots.append({"code": "MAIN_RED", "label": "main branch is broken"})
            break

    # Check machine:* (unreachable machines)
    for check in checks:
        if not isinstance(check, dict):
            continue
        cid = check.get("id") or ""
        if cid.startswith("machine:") and check.get("severity") == "red":
            machine = cid.replace("machine:", "")
            roots.append({"code": "MAC_UNREACHABLE", "label": f"{machine} is offline"})

    # Check memory:pressure
    for check in checks:
        if not isinstance(check, dict):
            continue
        if check.get("id") == "memory:pressure" and check.get("severity") == "red":
            roots.append({"code": "MEMORY_PRESSURE", "label": "memory pressure high"})
            break

    # Check budget limit (gracefully degrade if plan_limited fails)
    try:
        if dispatch_concurrency.plan_limited(home=home, now=now):
            roots.append({"code": "BUDGET_HARD_LINE", "label": "API budget exhausted"})
    except Exception as e:
        # If plan_limited raises, record the error but don't crash
        # This prevents silent budget-limit detection failures
        roots.append({"code": "unknown", "label": "budget status unavailable", "detail": f"plan_limited failed: {type(e).__name__}"})

    return roots


def current_build_failures(stages_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    """Read current build failures from ticket stage files.

    Returns (failures, problems) where:
    - failures: list of dicts with stage, detail, key (repo, ticket), etc., one per ticket (latest event only)
    - problems: list of dicts describing corrupt/unreadable files

    Only reports a ticket as failing if its latest event has status="failed".
    """
    # Defer path resolution to call time so tests can monkeypatch HOME
    if stages_dir is None:
        stages_dir = Path.home() / ".claude" / "logs" / "ticket-stages"
    if not stages_dir.exists():
        return [], []

    failures = []
    problems = []

    for stage_file in sorted(stages_dir.glob("*.json")):
        # Parse the filename to get repo and ticket number
        key = ts.parse_stage_key(stage_file.stem)
        if key is None:
            problems.append({"file": stage_file.name, "reason": "unparseable filename"})
            continue

        try:
            events = json.loads(stage_file.read_text())
            if not isinstance(events, list):
                problems.append({"file": stage_file.name, "reason": "not a list of events"})
                continue

            # Take the latest event only; report as failure only if it's failed
            if events and isinstance(events[-1], dict) and events[-1].get("status") == "failed":
                latest = events[-1]
                # Attach repo/ticket identity for dashboard drill-down (key is a tuple (repo, ticket_number))
                latest["key"] = {"repo": key[0], "ticket_number": key[1]}
                failures.append(latest)
        except (OSError, ValueError, TypeError) as exc:
            problems.append({"file": stage_file.name, "reason": f"{type(exc).__name__}: {exc}"})

    return failures, problems


def fold(failures: list[dict]) -> list[dict]:
    """Group failures by their classified cause, sort by count descending.
    Unclassified failures (cause=None) stay as individual rows, never grouped.

    Returns list of dicts with keys: cause, count, builds (the grouped details).
    """
    by_cause: dict[str, list[dict]] = {}
    singletons: list[dict] = []

    for failure in failures:
        cause = classify(failure.get("detail", ""))
        if cause is None:
            # Unclassified stays as individual row
            singletons.append({
                "cause": "UNCLASSIFIED",
                "count": 1,
                "builds": [failure]
            })
        else:
            if cause not in by_cause:
                by_cause[cause] = []
            by_cause[cause].append(failure)

    # Grouped failures sorted by count descending, then by cause for stability
    grouped_rows = []
    for cause in sorted(by_cause.keys(), key=lambda c: (-len(by_cause[c]), c)):
        builds = by_cause[cause]
        grouped_rows.append({
            "cause": cause,
            "count": len(builds),
            "builds": builds
        })

    # Sort grouped by count desc, then append singletons
    grouped_rows.sort(key=lambda r: (-r["count"], r["cause"]))
    return grouped_rows + singletons


def status(stages_dir: Path | None = None, health_path: Path | None = None,
           home: Path | None = None, now: datetime | None = None) -> dict:
    """Full status: active roots, current failures, folded by cause.

    Returns dict with shape: {"generated_at", "rows", "active_roots", "problems"}

    All path parameters defer resolution to call time so tests can monkeypatch HOME.
    """
    # Defer path resolution to call time
    if stages_dir is None:
        stages_dir = Path.home() / ".claude" / "logs" / "ticket-stages"
    if health_path is None:
        health_path = Path.home() / ".claude" / "logs" / "health-status.json"
    if home is None:
        home = Path.home()
    now = now or datetime.now(timezone.utc)

    roots = active_roots(now=now, health_path=health_path, home=home)
    failures, problems = current_build_failures(stages_dir=stages_dir)
    rows = fold(failures)

    return {
        "generated_at": now.isoformat(),
        "rows": rows,
        "active_roots": roots,
        "problems": problems
    }


def main(argv: list[str]) -> int:
    """CLI entry point."""
    if argv == ["status"]:
        result = status()
        print(json.dumps(result))
        return 0
    print("Usage: common_cause.py status", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
