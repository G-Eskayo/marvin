#!/usr/bin/env python3
"""UserPromptSubmit hook: show budget notices once per session when soft or warn line is hit."""
from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path

HOME = Path.home()
SESSION_NOTICE_PATH = HOME / ".claude" / "logs" / "budget-session-notice.json"


def get_session_id() -> str:
    """Current Claude Code session ID from env or generated."""
    return os.environ.get("CLAUDE_CODE_SESSION_ID", str(uuid.uuid4()))


def has_shown_notice_this_session(session_id: str) -> bool:
    """Check if we've already shown a notice in this session."""
    try:
        state = json.loads(SESSION_NOTICE_PATH.read_text())
        return state.get("session_id") == session_id and state.get("shown", False)
    except (OSError, json.JSONDecodeError):
        return False


def mark_notice_shown(session_id: str) -> None:
    """Mark that we've shown a notice for this session."""
    SESSION_NOTICE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state = {"session_id": session_id, "shown": True}
    try:
        tmp = SESSION_NOTICE_PATH.with_stem(SESSION_NOTICE_PATH.stem + ".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(SESSION_NOTICE_PATH)
    except OSError:
        pass


def main() -> int:
    """Show a one-line notice at soft or warn line, never more than once per session."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import budget_governor

        session_id = get_session_id()
        if has_shown_notice_this_session(session_id):
            return 0  # already shown this session

        state = budget_governor.governor_state(known_only=True)
        max_step = state.get("max_step", 0)

        if max_step >= 2:  # warn or worse
            mark_notice_shown(session_id)
            max_state = state.get("max_state", "unknown")
            # Find which budget is the problem
            budgets = state.get("budgets", [])
            problem_names = [b["name"] for b in budgets if b["step"] >= max_step]
            problem_str = ", ".join(problem_names) if problem_names else "budget"
            print(f"⚠️  Budget {max_state}: {problem_str} at soft/warn line. Run a large task at your own cost.", file=sys.stderr)
    except Exception:
        pass  # never fail the user's input

    return 0


if __name__ == "__main__":
    sys.exit(main())
