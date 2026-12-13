"""Integration tests for workflow scope guard across modules."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import conflict_repair  # noqa: E402
import mr_raiser  # noqa: E402
import workflow_scope_guard  # noqa: E402


def test_conflict_repair_returns_needs_workflow_scope_outcome(monkeypatch, tmp_path):
    """When conflict repair guard detects missing scope, repair returns needs_workflow_scope outcome."""
    # Create a fake worktree and repo
    wt = tmp_path / "worktree"
    wt.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()

    # Mock the workflow guard to raise NeedsWorkflowScope for workflow files
    guard_called = []

    def mock_guard(paths, **kwargs):
        guard_called.append(paths)
        if any(p.startswith(".github/workflows/") for p in paths):
            raise workflow_scope_guard.NeedsWorkflowScope("test: workflow scope missing")

    monkeypatch.setattr(workflow_scope_guard, "guard", mock_guard)

    # Mock _git to return workflow files in diff
    class FakeGit:
        def __call__(self, cwd, *args, **kwargs):
            result = MagicMock()
            result.returncode = 0
            result.stderr = ""
            # First call: check if rebasing is needed (would raise if conflict)
            if args[:3] == ("rebase", "--no-ff", "origin/main"):
                result.stdout = ""
                return result
            # Second call: get changed files for diff
            if args[:5] == ("diff", "--name-only", "origin/main", "HEAD"):
                result.stdout = ".github/workflows/test.yml\nREADME.md"
                return result
            # Other git calls
            result.stdout = ""
            return result

    monkeypatch.setattr(conflict_repair, "_git", FakeGit())

    # Mock run_tests to return success
    def mock_run_tests(repo, wt, changed):
        return True, []

    # Call repair with a scenario that touches workflows, passing mock_run_tests
    # Arguments: repo, head (branch), clone (worktree), base (base branch)
    outcome = conflict_repair.repair(str(repo), "test-branch", str(wt), "main", run_tests=mock_run_tests)

    # Verify the outcome
    assert outcome["outcome"] == "needs_workflow_scope"
    assert ".github/workflows/test.yml" in outcome["files"]
    assert len(guard_called) == 1


def test_workflow_guard_called_in_mr_push(monkeypatch, tmp_path):
    """MR raiser calls workflow guard before pushing."""
    wt = tmp_path / "worktree"
    wt.mkdir()

    guard_called = []

    def mock_guard(paths, **kwargs):
        guard_called.append(paths)

    monkeypatch.setattr(workflow_scope_guard, "guard", mock_guard)

    # Mock git operations
    def mock_run(cmd, **kwargs):
        result = MagicMock(spec=subprocess.CompletedProcess)
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        # Branch name
        if cmd[1:3] == ["branch", "--show-current"]:
            result.stdout = "pipeline/test-branch\n"
        # Staged files (empty, so no commit)
        elif cmd[1:3] == ["status", "--porcelain"]:
            result.stdout = ""
        # Changes from main
        elif "changes_in" in str(cmd):
            result.stdout = ""
        return result

    monkeypatch.setattr(subprocess, "run", mock_run)

    # Mock test_change_rule.changes_in to return workflow files
    def mock_changes_in(wt, base):
        return [{"path": ".github/workflows/test.yml"}, {"path": "README.md"}]

    import test_change_rule
    monkeypatch.setattr(test_change_rule, "changes_in", mock_changes_in)

    # Call _commit_and_push
    mr_raiser._commit_and_push(wt, "G-Eskayo/marvin#123")

    # Verify guard was called with the workflow file
    assert len(guard_called) == 1
    assert ".github/workflows/test.yml" in guard_called[0]


def test_needs_workflow_scope_exception_structure():
    """Verify NeedsWorkflowScope exception has expected structure."""
    exc = workflow_scope_guard.NeedsWorkflowScope("test message")
    assert str(exc) == "test message"
    assert isinstance(exc, Exception)
