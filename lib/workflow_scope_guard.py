#!/usr/bin/env python3
"""Guard against pushing to .github/workflows/** without the workflow GitHub token scope.

Conflict repair and direct pushes can touch workflow files; they need the token scope to push successfully.
If the scope is missing, raise NeedsWorkflowScope so the caller can hand the PR to a person.
"""
from __future__ import annotations

import subprocess

WORKFLOW_PREFIX = ".github/workflows/"


class NeedsWorkflowScope(Exception):
    """Raised when paths touch workflows but the token lacks workflow scope."""


def touches_workflows(paths: list[str]) -> bool:
    """Check if any path is a workflow file (matches .github/workflows/**)."""
    return any(p.startswith(WORKFLOW_PREFIX) for p in paths)


def guard(paths: list[str], *, run=subprocess.run) -> None:
    """Raise NeedsWorkflowScope if paths touch workflows but token lacks scope.

    Import gh_env inside to avoid circular dependency on gh_auth_status.
    """
    if not touches_workflows(paths):
        return

    import gh_env
    if not gh_env.has_workflow_scope(run=run):
        raise NeedsWorkflowScope(
            f"These paths touch workflow files but the GitHub token lacks the workflow scope: {', '.join(p for p in paths if p.startswith(WORKFLOW_PREFIX))}"
        )
