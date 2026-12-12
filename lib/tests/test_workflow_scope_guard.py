"""Tests for workflow_scope_guard: guard against pushing workflow files without token scope."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import workflow_scope_guard  # noqa: E402


def test_workflow_prefix():
    """WORKFLOW_PREFIX should match GitHub Actions workflow paths."""
    assert workflow_scope_guard.WORKFLOW_PREFIX == ".github/workflows/"


def test_touches_workflows_detects_workflow_files():
    """Should return True when paths include workflow files."""
    paths = [".github/workflows/test.yml", "README.md"]
    assert workflow_scope_guard.touches_workflows(paths) is True


def test_touches_workflows_ignores_non_workflow_files():
    """Should return False when no paths are workflow files."""
    paths = ["README.md", ".github/actions/setup/action.yml", "src/main.py"]
    assert workflow_scope_guard.touches_workflows(paths) is False


def test_touches_workflows_empty_list():
    """Should return False for empty path list."""
    assert workflow_scope_guard.touches_workflows([]) is False


def test_needs_workflow_scope_exception_raised():
    """NeedsWorkflowScope should be an exception."""
    assert issubclass(workflow_scope_guard.NeedsWorkflowScope, Exception)


def test_guard_raises_on_workflow_files_without_scope():
    """Should raise NeedsWorkflowScope when workflow files touched without scope."""
    class FakeRun:
        def __call__(self, *a, **k):
            class Result:
                returncode = 0
                stderr = "Token scopes: 'repo'"
            return Result()

    paths = [".github/workflows/test.yml"]
    with pytest.raises(workflow_scope_guard.NeedsWorkflowScope):
        workflow_scope_guard.guard(paths, run=FakeRun())


def test_guard_allows_workflow_files_with_scope():
    """Should not raise when workflow files touched with scope."""
    class FakeRun:
        def __call__(self, *a, **k):
            class Result:
                returncode = 0
                stderr = "Token scopes: 'repo', 'workflow'"
            return Result()

    paths = [".github/workflows/test.yml"]
    # Should not raise
    workflow_scope_guard.guard(paths, run=FakeRun())


def test_guard_allows_non_workflow_files_without_scope():
    """Should not raise when no workflow files touched."""
    class FakeRun:
        def __call__(self, *a, **k):
            raise AssertionError("Should not call run")

    paths = ["README.md", "src/main.py"]
    # Should not raise or call run
    workflow_scope_guard.guard(paths, run=FakeRun())
