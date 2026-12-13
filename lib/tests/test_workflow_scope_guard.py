"""Test workflow_scope_guard: prevent pushes when token lacks workflow scope."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workflow_scope_guard as wsg  # noqa: E402
import gh_env  # noqa: E402


class FakeRun:
    """Mock gh_env.run for testing."""
    def __init__(self, auth_status: str):
        self.auth_status = auth_status

    def __call__(self, args, **kwargs):
        if args[0:3] == ["gh", "auth", "status"]:
            class FakeResult:
                returncode = 0
                stderr = self.auth_status
            return FakeResult()
        raise ValueError(f"unexpected command: {args}")


def test_touches_workflows_empty():
    """Empty path list touches no workflows."""
    assert wsg.touches_workflows([]) == []


def test_touches_workflows_non_workflow_paths():
    """Non-workflow paths don't match."""
    paths = ["lib/foo.py", "config/bar.json", "README.md"]
    assert wsg.touches_workflows(paths) == []


def test_touches_workflows_matching_workflow_paths():
    """Workflow paths under .github/workflows/ are matched case-insensitively."""
    paths = [
        "lib/foo.py",
        ".github/workflows/test.yml",
        ".github/workflows/deploy.yaml",
        "README.md",
    ]
    matched = wsg.touches_workflows(paths)
    assert ".github/workflows/test.yml" in matched
    assert ".github/workflows/deploy.yaml" in matched
    assert len(matched) == 2


def test_touches_workflows_case_insensitive():
    """Workflow path matching is case-insensitive."""
    paths = [".GitHub/Workflows/test.yml", ".GITHUB/WORKFLOWS/deploy.yaml"]
    matched = wsg.touches_workflows(paths)
    assert len(matched) == 2


def test_guard_no_workflow_files_returns_immediately():
    """guard() returns immediately if no workflow files touched, never calls gh."""
    run_called = False

    def mock_run(*args, **kwargs):
        nonlocal run_called
        run_called = True
        raise AssertionError("should not be called")

    paths = ["lib/foo.py", "config/bar.json"]
    wsg.guard(paths, run=mock_run)
    assert not run_called


def test_guard_workflow_files_no_scope_raises():
    """guard() raises NeedsWorkflowScope if workflow files touched and token has no scope."""
    auth_status = "Token scopes: repo, read:org"
    run = FakeRun(auth_status)
    paths = [".github/workflows/test.yml", "lib/foo.py"]

    with pytest.raises(wsg.NeedsWorkflowScope) as exc_info:
        wsg.guard(paths, run=run)

    assert ".github/workflows/test.yml" in exc_info.value.matched_paths
    assert "workflow" in str(exc_info.value).lower()


def test_guard_workflow_files_with_scope_returns():
    """guard() returns if workflow files touched and token has workflow scope."""
    auth_status = "Token scopes: repo, workflow, read:org"
    run = FakeRun(auth_status)
    paths = [".github/workflows/test.yml", "lib/foo.py"]

    wsg.guard(paths, run=run)  # should not raise


def test_guard_workflow_files_indented_scope_line():
    """guard() tolerates indented 'Token scopes:' line (from some gh versions)."""
    auth_status = "  - Token scopes: repo, workflow, read:org"
    run = FakeRun(auth_status)
    paths = [".github/workflows/test.yml"]

    wsg.guard(paths, run=run)  # should not raise


def test_needs_workflow_scope_exception_contains_matched_paths():
    """NeedsWorkflowScope exception stores matched paths and formats them in message."""
    matched = [".github/workflows/test.yml", ".github/workflows/deploy.yaml"]
    exc = wsg.NeedsWorkflowScope(matched)

    assert exc.matched_paths == matched
    assert ".github/workflows/test.yml" in str(exc)
    assert ".github/workflows/deploy.yaml" in str(exc)
    assert "workflow" in str(exc).lower()
