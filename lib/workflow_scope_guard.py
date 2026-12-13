#!/usr/bin/env python3
"""Guard to prevent pushes to main when the GitHub token lacks workflow scope.

Workflow scope is required to modify .github/workflows/ files, since they can run arbitrary code.
The gate (bin/gh) prevents unauthorized pushes, but the pipeline itself needs to know up front
so it can hand the ticket back with an explanation, rather than failing at push time.

    touches_workflows(paths)         bool: True if any path matches .github/workflows/
    NeedsWorkflowScope               exception: raised when guard detects a workflow-file push without scope
    guard(paths, *, run=...)         raises NeedsWorkflowScope if any path is under .github/workflows/ and
                                     the token lacks workflow scope; returns immediately otherwise
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402


WORKFLOW_PREFIX = ".github/workflows/"


def touches_workflows(paths: list[str]) -> list[str]:
    """Return the subset of paths that are under .github/workflows/, case-insensitive."""
    return [p for p in paths if p.lower().startswith(WORKFLOW_PREFIX.lower())]


class NeedsWorkflowScope(Exception):
    """The token lacks workflow scope, and the commit touches .github/workflows/."""
    def __init__(self, matched_paths: list[str]):
        self.matched_paths = matched_paths
        super().__init__(
            f"Cannot push: GitHub token lacks 'workflow' scope, but the commit modifies workflow files: "
            f"{', '.join(matched_paths)}"
        )


def guard(paths: list[str], *, run=gh_env.run) -> None:
    """Raise NeedsWorkflowScope if any path is under .github/workflows/ and the token lacks workflow scope.

    Returns immediately if no workflow files are touched, never calling gh."""
    matched = touches_workflows(paths)
    if not matched:
        return
    if not gh_env.has_workflow_scope(run=run):
        raise NeedsWorkflowScope(matched)
