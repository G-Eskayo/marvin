#!/usr/bin/env python3
"""Common cause classifier for build failures (ADR 0084).

Collects failed builds across all repos and classifies their failures by root cause,
so trends and systemic issues surface without manual investigation. The classifier
uses patterns from failure.js RULES plus new patterns identified during pipeline
analysis (MAIN_RED, MAC_UNREACHABLE, MEMORY_PRESSURE, BUDGET_HARD_LINE).

Usage:
    common_cause.py status                # JSON summary of current failures grouped by cause
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ticket_stages as ts  # noqa: E402


# ── Classification patterns, ported from failure.js RULES ────────────────────────────────────────────────────────
# IMPORTANT: MAIN_RED must be checked first since it's an explicit tag written by the system,
# not a pattern inferred from failure text. Order matters: specific patterns before general ones.
# BUDGET_HARD_LINE must come AFTER RATE_LIMITED, GATE_INFRA, and TRANSIENT_NETWORK to avoid
# shadowing failures like "plan step failed: rate limit exceeded" (should be RATE_LIMITED, not BUDGET_HARD_LINE).

PATTERNS = [
    ("MAIN_RED", re.compile(r"^MAIN_RED:", re.I)),
    ("MEMORY_PRESSURE", re.compile(r"memory.?pressure", re.I)),
    ("MAC_UNREACHABLE", re.compile(r"unreachable", re.I)),
    ("GH_AUTH_INVALID", re.compile(r"bad credentials|http 401|authentication failed|could not read username|requires authentication|token.*(invalid|expired)|invalid.*token", re.I)),
    ("NOT_MERGEABLE", re.compile(r"not mergeable|merge conflict|conflicts? must be resolved|cannot be merged", re.I)),
    ("BRANCH_PROTECTION", re.compile(r"protected branch|required status check|required review|branch protection|gh006|gh013", re.I)),
    ("RATE_LIMITED", re.compile(r"rate limit|secondary rate|abuse detection", re.I)),
    ("GITHUB_OUTAGE", re.compile(r"internal server error|http 50[0-4]|returned error: 50[0-4]", re.I)),
    ("GATE_INFRA", re.compile(r"GATE_INFRA:|did not finish within \d+ min|has no test command|missing script|database is locked|unable to attach db|no space left on device|could not resolve host|operation not permitted|resource temporarily unavailable|too many open files|cannot allocate memory", re.I)),
    ("TRANSIENT_NETWORK", re.compile(r"econnreset|etimedout|enotfound|econnrefused|eai_again|socket hang up|network|timed out|http 50[234]|bad gateway|service unavailable|gateway time-?out", re.I)),
    ("BUDGET_HARD_LINE", re.compile(r"plan[\s'].*?usage|plan[\s].*?limit|plan.?limit|credit-exhausted", re.I)),
]


def classify(detail: str) -> str | None:
    """Classify a failure detail text to its root cause code, or None if unclassified.

    Returns the first matching pattern's code, or None when no pattern matches.
    Text is searched case-insensitively. The order matters: check more specific
    patterns first, then more general ones.
    """
    text = str(detail or "").strip()
    for code, pattern in PATTERNS:
        if pattern.search(text):
            return code
    return None


# ── Active root causes from health status ────────────────────────────────────────────────────────────────────────────

def active_roots(now: datetime | None = None, health_path: Path | None = None, billing_path: Path | None = None, home: Path | None = None) -> list[dict]:
    """Current root causes affecting the pipeline right now, from health-status.json
    and dispatch_concurrency state. Each row is {"code", "state", "detail"}.

    "unknown" on any unreadable dependency. Informational only: not used for
    per-failure classification, so test 2/8 stays true by construction.
    """
    now = now or datetime.now(timezone.utc)
    home = home or Path.home()
    roots = []

    # Read health-status.json if available
    health_path = health_path or home / ".claude" / "logs" / "health-status.json"
    if health_path.exists():
        try:
            data = json.loads(health_path.read_text())
            if not isinstance(data, dict):
                roots.append({"code": "unknown", "state": "unreadable", "detail": f"health-status.json top level is not a dict"})
            else:
                checks = data.get("checks", [])
                if not isinstance(checks, list):
                    roots.append({"code": "unknown", "state": "unreadable", "detail": f"health-status.json checks is not a list"})
                else:
                    # Look for red checks that might indicate root causes
                    for check in checks:
                        if not isinstance(check, dict):
                            roots.append({"code": "unknown", "state": "unreadable", "detail": "health-status.json contains non-dict check"})
                            continue
                        if check.get("severity") == "red":
                            check_id = check.get("id", "")
                            detail = check.get("detail", "")
                            if "main:green" in check_id:
                                roots.append({"code": "MAIN_RED", "state": "red", "detail": detail or "main is broken"})
                            elif "memory:pressure" in check_id:
                                roots.append({"code": "MEMORY_PRESSURE", "state": "red", "detail": detail or "memory pressure high"})
                            elif "machine:" in check_id:
                                roots.append({"code": "MAC_UNREACHABLE", "state": "red", "detail": detail or f"machine {check_id} unreachable"})
        except (OSError, ValueError, json.JSONDecodeError, AttributeError, TypeError) as e:
            roots.append({"code": "unknown", "state": "unreadable", "detail": f"health-status.json: {type(e).__name__}"})

    # Check plan limit state via dispatch_concurrency
    try:
        import dispatch_concurrency  # noqa: PLC0415
        if dispatch_concurrency.plan_limited(home=home, now=now):
            roots.append({"code": "BUDGET_HARD_LINE", "state": "limited", "detail": "plan usage limit active"})
    except Exception as e:
        roots.append({"code": "unknown", "state": "unreadable", "detail": f"dispatch_concurrency: {type(e).__name__}"})

    # Read billing_path if provided (monitors plan limit state)
    if billing_path:
        if billing_path.exists():
            try:
                # Read billing log, last line should indicate current state
                lines = [line.strip() for line in billing_path.read_text().splitlines() if line.strip()]
                if lines:
                    last = json.loads(lines[-1])
                    if last.get("mode") == "hard_line":
                        roots.append({"code": "BUDGET_HARD_LINE", "state": "limited", "detail": last.get("why", "plan limit reached")})
            except (OSError, ValueError, json.JSONDecodeError, AttributeError, TypeError) as e:
                roots.append({"code": "unknown", "state": "unreadable", "detail": f"billing_path: {type(e).__name__}"})

    return roots


# ── Current failed builds across all repos ───────────────────────────────────────────────────────────────────────────

def current_build_failures(stages_dir: Path | None = None) -> tuple[list[dict], list[dict]]:
    """Over every tracked ticket in every repo, the ones whose latest stage event
    is status == "failed". Each row is {"repo", "number", "title", "machine", "detail", "since"}.

    Returns (failures, problems): failures are the failed tickets, problems are corrupt files.
    """
    stages_dir = stages_dir or ts.STAGES_DIR
    if not stages_dir.exists():
        return [], []

    failures = []
    problems = []

    for stage_file in stages_dir.glob("*.json"):
        # Parse the ticket key to get repo and number early, so we can report problems with context
        parsed = ts.parse_stage_key(stage_file.stem)
        if not parsed:
            problems.append({
                "file": stage_file.name,
                "issue": "unparseable stage key",
            })
            continue

        repo, number = parsed

        try:
            events = json.loads(stage_file.read_text())
        except (OSError, ValueError, json.JSONDecodeError) as e:
            problems.append({
                "file": stage_file.name,
                "repo": repo,
                "number": number,
                "issue": f"corrupt JSON: {type(e).__name__}",
            })
            continue

        if not isinstance(events, list):
            problems.append({
                "file": stage_file.name,
                "repo": repo,
                "number": number,
                "issue": "top level is not a list",
            })
            continue

        if not events:
            # Empty event list: not an error, just no history yet
            continue

        # Find the LATEST event (not the latest failed)
        latest = events[-1]
        if not isinstance(latest, dict):
            problems.append({
                "file": stage_file.name,
                "repo": repo,
                "number": number,
                "issue": "latest event is not a dict",
            })
            continue

        # Only include if the latest event is a failure
        if latest.get("status") != "failed":
            continue

        # Build the failure record
        failures.append({
            "repo": repo,
            "number": number,
            "title": latest.get("title") or f"{repo}#{number}",
            "machine": latest.get("machine", "unknown"),
            "detail": latest.get("detail", ""),
            "since": latest.get("timestamp", ""),
        })

    return failures, problems


# ── Fold failures by cause ────────────────────────────────────────────────────────────────────────────────────────────

def fold(failures: list[dict]) -> list[dict]:
    """Group failures by classified cause code into summary rows.

    Each row is {"cause", "count", "builds": [...]}, sorted by count descending
    then cause ascending. Unclassified failures stay as singleton rows.
    """
    # Classify each failure and build a map
    by_cause = {}
    for failure in failures:
        cause = classify(failure.get("detail", ""))
        if cause not in by_cause:
            by_cause[cause] = []
        by_cause[cause].append(failure)

    # Build output rows: group classified ones, singleton rows for unclassified
    rows = []
    for cause, builds in by_cause.items():
        if cause is None:
            # Unclassified: each failure gets its own row
            for build in builds:
                rows.append({
                    "cause": None,
                    "count": 1,
                    "builds": [build],
                })
        else:
            # Classified: group all failures with the same cause
            rows.append({
                "cause": cause,
                "count": len(builds),
                "builds": builds,
            })

    # Sort: by count descending, then by cause (None sorts last)
    def sort_key(row):
        cause = row["cause"]
        return (-row["count"], cause or "~")  # ~ sorts after all strings

    rows.sort(key=sort_key)
    return rows


# ── Full status report ────────────────────────────────────────────────────────────────────────────────────────────────

def status(stages_dir: Path | None = None, health_path: Path | None = None, billing_path: Path | None = None, home: Path | None = None, now: datetime | None = None) -> dict:
    """Tie together all the above: classification, active roots, and folding.

    Returns {"generated_at", "rows": [...], "active_roots": [...], "problems": [...]}.
    Shape matches loops.py::status() for consistency in the dashboard.
    """
    now = now or datetime.now(timezone.utc)

    # Collect failures and active roots
    failures, file_problems = current_build_failures(stages_dir=stages_dir)
    active = active_roots(now=now, health_path=health_path, billing_path=billing_path, home=home)

    # Fold into cause groups
    rows = fold(failures)

    # Collect all problems: file corruption issues + unreadable dependencies
    problems = file_problems.copy()
    for root in active:
        if root.get("code") == "unknown":
            problems.append({
                "issue": root.get("detail", "unknown"),
            })

    return {
        "generated_at": now.isoformat(),
        "rows": rows,
        "active_roots": active,
        "problems": problems,
    }


# ── CLI ──────────────────────────────────────────────────────────────────────────────────────────────────────────────

def main(argv: list[str]) -> int:
    """CLI entry point: common_cause.py status"""
    if argv == ["status"]:
        print(json.dumps(status()))
        return 0
    print("usage: common_cause.py status", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
