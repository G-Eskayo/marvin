#!/usr/bin/env python3
"""PreToolUse hook: ask the user before expensive operations when budget is tight (95%, 99%).

For Agent and Workflow tool use, check budget and ask if near the limit. Never deny (work
still runs if approved), never touches background jobs (they have their own gate).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HOME = Path.home()


def ask_at_usage(tool_name: str, params: dict | None) -> str | None:
    """Return 'ask' at 95% or 99%, else None. params unused; here for hook API."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import budget_governor

        state = budget_governor.governor_state(known_only=True)
        max_step = state.get("max_step", 0)
        max_state = state.get("max_state", "unknown")

        if max_step >= 4:  # hard line
            reason = f"API budget hit hard line ({max_state}). Queue this or run offline?"
            return reason
        elif max_step >= 3:  # soft line (not warn, that's 2)
            # This is actually mapped to soft but let's be conservative and ask at 95%
            reason = f"API budget near soft line ({max_state}). Run this expensive task?"
            return reason

        # At warn line (2), just warn but don't ask
        return None
    except Exception:
        return None


def main() -> int:
    """Hook entry point. Receives JSON tool call on stdin, outputs decision."""
    try:
        # Hooks receive tool name and params as JSON input
        input_data = json.loads(sys.stdin.read() or "{}")
        tool_name = input_data.get("tool", "")
        params = input_data.get("params", {})

        # Only ask for Agent and Workflow
        if tool_name not in ("Agent", "Workflow"):
            return 0

        reason = ask_at_usage(tool_name, params)
        if reason:
            print(f"ask: {reason}")
            return 0

        return 0
    except Exception:
        return 0  # never fail


if __name__ == "__main__":
    sys.exit(main())
