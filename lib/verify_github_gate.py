#!/usr/bin/env python3
"""Verify GitHub gate performance: replay gh-calls.jsonl and check for over-budget callers and refusals."""
import json
import sys
from pathlib import Path
from datetime import datetime, timedelta

LOGS_DIR = Path.home() / ".claude" / "logs"
GH_CALLS_LOG = LOGS_DIR / "gh-calls.jsonl"


def analyze_calls(log_path: Path, duration_minutes: int = 30) -> dict:
    """Analyze gh calls for the given duration."""
    if not log_path.exists():
        return {"error": "log file not found", "path": str(log_path)}

    calls = []
    try:
        for line in log_path.read_text().splitlines():
            if line.strip():
                calls.append(json.loads(line))
    except Exception as e:
        return {"error": f"failed to read log: {e}"}

    if not calls:
        return {"error": "no calls in log"}

    # Filter to recent calls within the duration
    now_ms = datetime.now().timestamp() * 1000
    cutoff_ms = now_ms - (duration_minutes * 60 * 1000)
    recent_calls = [c for c in calls if c.get("t", 0) * 1000 >= cutoff_ms]

    # Analyze
    total_calls = len(recent_calls)
    refusals = [c for c in recent_calls if c.get("refused")]
    secondary_limit_refusals = [c for c in refusals if c.get("refused") == "burst"]
    over_budget_callers = [c for c in recent_calls if c.get("over_budget")]

    # Per-caller stats
    callers = {}
    for c in recent_calls:
        caller = c.get("caller", "unknown")
        if caller not in callers:
            callers[caller] = {"count": 0, "refusals": 0, "over_budget": 0}
        callers[caller]["count"] += 1
        if c.get("refused"):
            callers[caller]["refusals"] += 1
        if c.get("over_budget"):
            callers[caller]["over_budget"] += 1

    return {
        "duration_minutes": duration_minutes,
        "total_calls": total_calls,
        "calls_within_cutoff": total_calls,
        "refusals": len(refusals),
        "secondary_limit_refusals": len(secondary_limit_refusals),
        "over_budget_callers": len(over_budget_callers),
        "per_caller": callers,
        "verdict": {
            "under_500_calls": total_calls < 500,
            "no_secondary_limit_refusals": len(secondary_limit_refusals) == 0,
            "passed": total_calls < 500 and len(secondary_limit_refusals) == 0
        }
    }


if __name__ == "__main__":
    duration = int(sys.argv[1]) if len(sys.argv) > 1 else 30
    result = analyze_calls(GH_CALLS_LOG, duration)
    print(json.dumps(result, indent=2))
    if result.get("verdict", {}).get("passed"):
        print("\n✓ Verification passed: <500 calls and 0 secondary-limit refusals")
        sys.exit(0)
    else:
        print("\n✗ Verification failed")
        if not result.get("verdict", {}).get("under_500_calls"):
            print(f"  - {result.get('total_calls', 0)} calls >= 500 limit")
        if not result.get("verdict", {}).get("no_secondary_limit_refusals"):
            print(f"  - {result.get('secondary_limit_refusals', 0)} secondary-limit refusals (burst)")
        sys.exit(1)
