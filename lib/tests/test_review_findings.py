"""Tests for review-findings ticket handling. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_review_findings.py -v
"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import mr_raiser  # noqa: E402
import sandbox_orchestration as so  # noqa: E402
import metrics_registry as mr  # noqa: E402


@pytest.fixture(autouse=True)
def stub_machine_profile(monkeypatch):
    """Stub machine_profile.registry_id to prevent hermetic tests from shelling out."""
    monkeypatch.setattr(mr_raiser.machine_profile, "registry_id", lambda: "test-machine")


@pytest.fixture(autouse=True)
def stub_ticket_title(monkeypatch):
    """No test reaches the real GitHub for a ticket title."""
    monkeypatch.setattr(mr_raiser, "_ticket_title", lambda ref: None)


@pytest.fixture
def metrics_dir(tmp_path, monkeypatch):
    d = tmp_path / "metrics"
    monkeypatch.setattr(mr, "METRICS_DIR", d)
    return d


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    """A git repo with origin remote, main branch, and worktrees root."""
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
    (repo / "README.md").write_text("hello\n")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)
    subprocess.run(["git", "branch", "-M", "main"], cwd=repo, check=True)
    subprocess.run(["git", "remote", "add", "origin", str(origin)], cwd=repo, check=True)
    subprocess.run(["git", "push", "-q", "origin", "main"], cwd=repo, check=True)

    worktrees_root = tmp_path / "worktrees-root"
    monkeypatch.setattr(so, "WORKTREES_ROOT", worktrees_root)
    return repo


# ── parse_open_findings / _format_open_findings ──────────────────────────────

def test_parse_open_findings_empty_body():
    """Empty PR body yields no findings."""
    assert mr_raiser.parse_open_findings("") == []
    assert mr_raiser.parse_open_findings(None) == []


def test_parse_open_findings_no_block():
    """PR body with no hidden block yields no findings."""
    body = "Some PR description\nwith content but no findings block"
    assert mr_raiser.parse_open_findings(body) == []


def test_parse_open_findings_single_finding():
    """Extract a single finding from the hidden block."""
    body = """Some description

<!-- marvin:review-findings -->
- improve test coverage for error paths
<!-- /marvin:review-findings -->
"""
    findings = mr_raiser.parse_open_findings(body)
    assert findings == ["improve test coverage for error paths"]


def test_parse_open_findings_multiple_findings():
    """Extract multiple findings from the hidden block."""
    body = """PR description here

<!-- marvin:review-findings -->
- fix error handling in retry logic
- add logging for debugging
- handle edge case when list is empty
<!-- /marvin:review-findings -->
"""
    findings = mr_raiser.parse_open_findings(body)
    assert findings == [
        "fix error handling in retry logic",
        "add logging for debugging",
        "handle edge case when list is empty",
    ]


def test_parse_open_findings_ignores_empty_lines():
    """Empty lines in the findings block are ignored."""
    body = """<!-- marvin:review-findings -->
- first finding

- second finding

<!-- /marvin:review-findings -->"""
    findings = mr_raiser.parse_open_findings(body)
    assert findings == ["first finding", "second finding"]


def test_format_open_findings_includes_display_text():
    """Formatted findings include the warning text."""
    findings = ["fix error handling", "add logging"]
    output = mr_raiser._format_open_findings(findings)
    assert "⚠ **Not ready to merge" in output
    assert "fix error handling" in output
    assert "add logging" in output


def test_format_open_findings_includes_hidden_block():
    """Formatted findings include the hidden HTML comment block."""
    findings = ["finding one", "finding two"]
    output = mr_raiser._format_open_findings(findings)
    assert "<!-- marvin:review-findings rounds=0 -->" in output   # the marker carries the round count since PR #1558's fixes
    assert "<!-- /marvin:review-findings -->" in output
    # Verify the block can be parsed back out
    parsed = mr_raiser.parse_open_findings(output)
    assert set(parsed) == set(findings)


def test_format_open_findings_empty_list():
    """Formatting an empty list of findings produces valid output."""
    output = mr_raiser._format_open_findings([])
    assert "<!-- marvin:review-findings rounds=0 -->" in output
    assert mr_raiser.parse_open_findings(output) == []


# ── execute_review_findings_ticket ───────────────────────────────────────────

def _noop_executor(worktree_path, ticket_ref, feedback):
    """No-op executor that doesn't modify the worktree."""
    return "done"


def _metric(value, higher_is_better=True):
    return {"value": value, "higher_is_better": higher_is_better}


def test_execute_review_findings_ticket_requires_existing_branch(git_repo, metrics_dir):
    """Creating a worktree from a non-existent branch returns error."""
    result = so.execute_review_findings_ticket(
        "G-Eskayo/marvin#1234", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        findings=["fix something"],
        executor=_noop_executor,
        repo_path=git_repo,
    )
    assert result["passing"] is False
    assert result["worktree_path"] is None
    assert result["branch_unavailable"] is True
    assert "could not fetch" in result["explanation"].lower() or "branch" in result["explanation"].lower()


def test_execute_review_findings_ticket_guard_against_dirty_worktree(git_repo, metrics_dir, monkeypatch):
    """If a worktree already exists and has uncommitted changes, error out."""
    # First, create a branch with the right name (pipeline/ticket-ref format)
    subprocess.run(["git", "checkout", "-q", "-b", "pipeline/g-eskayo/marvin#1"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "pipeline/g-eskayo/marvin#1"], cwd=git_repo, check=True)

    # Now manually create a worktree directory with uncommitted changes
    # The worktree path replaces / and # with -
    worktrees_root = git_repo.parent / "worktrees-root"
    worktrees_root.mkdir(exist_ok=True)
    worktree_path = worktrees_root / "pipeline-g-eskayo-marvin-1"
    worktree_path.mkdir(exist_ok=True)
    (worktree_path / ".git").mkdir(exist_ok=True)

    # Create a fake git directory
    subprocess.run(["git", "init"], cwd=worktree_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=worktree_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=worktree_path, check=True, capture_output=True)
    (worktree_path / "file.txt").write_text("uncommitted")

    result = so.execute_review_findings_ticket(
        "G-Eskayo/marvin#1", "test-subsystem",
        measure=lambda wt: {"accuracy": _metric(0.9)},
        findings=["fix something"],
        executor=_noop_executor,
        repo_path=git_repo,
    )
    assert result["worktree_path"] is None
    assert result["branch_unavailable"] is True
    assert "uncommitted changes" in result["explanation"].lower()


# ── two findings fixed, one remaining ────────────────────────────────────────

def test_parse_open_findings_handles_whitespace():
    """Findings with leading/trailing whitespace are trimmed."""
    body = """<!-- marvin:review-findings -->
-   finding with extra spaces
-finding without leading space
  - finding with leading dash-space
<!-- /marvin:review-findings -->"""
    findings = mr_raiser.parse_open_findings(body)
    # First should be trimmed
    assert "finding with extra spaces" in findings[0]
    # Second should not parse (no "- " prefix)
    # Third should parse
    assert len(findings) == 2


def test_format_open_findings_round_trip():
    """Findings can be formatted and then parsed back."""
    original = ["error handling needs work", "add more test coverage", "document the API"]
    formatted = mr_raiser._format_open_findings(original)
    parsed = mr_raiser.parse_open_findings(formatted)
    assert set(parsed) == set(original)


# ── conflict detection / main moved under draft ──────────────────────────────

def test_create_worktree_from_branch_success(git_repo, metrics_dir):
    """Successfully create a worktree from an existing remote branch."""
    # Create and push a branch with the pipeline/ prefix
    # The branch name follows: pipeline/{ticket_ref.lower()}
    subprocess.run(["git", "checkout", "-q", "-b", "pipeline/g-eskayo/marvin#1"], cwd=git_repo, check=True)
    (git_repo / "new_file.txt").write_text("content")
    subprocess.run(["git", "add", "."], cwd=git_repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "test commit"], cwd=git_repo, check=True)
    subprocess.run(["git", "push", "-q", "-u", "origin", "pipeline/g-eskayo/marvin#1"], cwd=git_repo, check=True)

    # Switch back to main so the branch is not checked out
    subprocess.run(["git", "checkout", "-q", "main"], cwd=git_repo, check=True)

    # Now create a worktree from that branch
    worktree_path, error = so._create_worktree_from_branch(git_repo, "G-Eskayo/marvin#1", "main")
    assert error is None, f"Expected no error but got: {error}"
    assert worktree_path is not None
    assert worktree_path.exists()
    assert (worktree_path / "new_file.txt").read_text() == "content"


def test_create_worktree_from_branch_fails_for_missing_branch(git_repo, metrics_dir):
    """Creating worktree from non-existent branch returns error."""
    worktree_path, error = so._create_worktree_from_branch(git_repo, "G-Eskayo/marvin#9999", "main")
    assert worktree_path is None
    assert error is not None
    assert "fetch" in error.lower() or "branch" in error.lower()


# ── closed ticket handling ────────────────────────────────────────────────────

def test_parse_open_findings_vague_finding():
    """A vague finding like 'weak tests' can be parsed."""
    body = """<!-- marvin:review-findings -->
- weak tests for error paths
- improve logging
<!-- /marvin:review-findings -->"""
    findings = mr_raiser.parse_open_findings(body)
    assert any("weak tests" in f for f in findings)
    assert any("logging" in f for f in findings)


# ── review_blocked_findings extraction ───────────────────────────────────────

def test_review_blocked_findings_from_execution_result():
    """Extract findings from an execution result with review-blocked verdict."""
    result = {
        "passing": False,
        "final_comparison": {
            "verdict": "code review found must-fix issues",
            "fix_these": [
                "improve error handling",
                "add test coverage",
            ],
        },
    }
    findings = mr_raiser.review_blocked_findings(result)
    assert findings == ["improve error handling", "add test coverage"]


def test_review_blocked_findings_empty_when_passing():
    """No findings extracted when the result is passing."""
    result = {
        "passing": True,
        "final_comparison": {
            "verdict": "improved",
            "fix_these": ["some finding"],
        },
    }
    findings = mr_raiser.review_blocked_findings(result)
    assert findings == []


def test_review_blocked_findings_empty_when_different_verdict():
    """No findings extracted when verdict is not review-blocked."""
    result = {
        "passing": False,
        "final_comparison": {
            "verdict": "regressed",
            "fix_these": ["some finding"],
        },
    }
    findings = mr_raiser.review_blocked_findings(result)
    assert findings == []


def test_review_blocked_findings_strips_whitespace():
    """Findings are stripped of leading/trailing whitespace."""
    result = {
        "passing": False,
        "final_comparison": {
            "verdict": "code review found must-fix issues",
            "fix_these": [
                "  finding with spaces  ",
                "\tfinding with tabs\t",
            ],
        },
    }
    findings = mr_raiser.review_blocked_findings(result)
    assert findings == ["finding with spaces", "finding with tabs"]


def test_review_blocked_findings_filters_empty_strings():
    """Empty strings in fix_these are filtered out."""
    result = {
        "passing": False,
        "final_comparison": {
            "verdict": "code review found must-fix issues",
            "fix_these": [
                "valid finding",
                "",
                "   ",
                "another finding",
            ],
        },
    }
    findings = mr_raiser.review_blocked_findings(result)
    assert findings == ["valid finding", "another finding"]
