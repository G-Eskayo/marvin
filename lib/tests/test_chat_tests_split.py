"""Tests for chat_tests_split.py (marvin#1077)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat_tests_split as cts  # noqa: E402


def test_find_repo_root_walks_up_to_git_directory(tmp_path):
    """find_repo_root finds .git by walking up."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    (repo / "sub" / "dir").mkdir(parents=True)

    result = cts.find_repo_root(repo / "sub" / "dir")
    assert result == repo


def test_find_repo_root_returns_none_when_not_in_a_git_repo(tmp_path):
    """find_repo_root returns None when no .git is found."""
    not_a_repo = tmp_path / "not_a_repo"
    not_a_repo.mkdir()
    result = cts.find_repo_root(not_a_repo)
    assert result is None


def test_find_repo_root_uses_cwd_by_default(monkeypatch, tmp_path):
    """find_repo_root uses cwd when start is None."""
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()

    monkeypatch.chdir(repo)
    result = cts.find_repo_root()
    assert result == repo


def test_filter_test_checks_filters_to_test_shaped_checks():
    """filter_test_checks extracts checks with where=both and test parsers."""
    all_checks = [
        {"id": "pytest-tests", "name": "Pytest", "cwd": ".", "command": ["pytest"], "parser": "pytest", "where": "both"},
        {"id": "vitest", "name": "Vitest", "cwd": ".", "command": ["vitest"], "parser": "vitest", "where": "both"},
        {"id": "exit-code", "name": "Rules", "cwd": ".", "command": ["sh"], "parser": "exit-code", "where": "both"},
        {"id": "ci-only", "name": "CI Only", "cwd": ".", "command": ["sh"], "parser": "pytest", "where": "ci"},
        {"id": "swift", "name": "Swift", "cwd": ".", "command": ["swift"], "parser": "swift-test", "where": "both"},
        {"id": "xcode", "name": "Xcode", "cwd": ".", "command": ["xcodebuild"], "parser": "xcodebuild", "where": "both"},
    ]

    result = cts.filter_test_checks(all_checks)

    assert len(result) == 4
    assert result[0]["id"] == "pytest-tests"
    assert result[1]["id"] == "vitest"
    assert result[2]["id"] == "swift"
    assert result[3]["id"] == "xcode"
    # Excluded: exit-code (not a test parser) and ci-only (where != both)
    assert all(c["id"] != "exit-code" for c in result)
    assert all(c["id"] != "ci-only" for c in result)


def test_run_checks_returns_zero_when_no_required_checks(tmp_path):
    """run_checks returns 0 when no required checks exist."""
    repo = tmp_path / "repo"
    repo.mkdir()

    # No .github directory, so no required-checks.json
    result = cts.run_checks(0, None, repo)
    assert result == 0


def test_run_checks_returns_zero_when_no_test_checks(tmp_path):
    """run_checks returns 0 when no test-shaped checks exist."""
    repo = tmp_path / "repo"
    repo.mkdir()

    checks_json = repo / ".github" / "required-checks.json"
    checks_json.parent.mkdir(parents=True)
    checks_json.write_text("""{
      "checks": [
        {"id": "rules", "name": "Rules", "cwd": ".", "command": ["sh"], "parser": "exit-code", "where": "both"}
      ]
    }""")

    result = cts.run_checks(0, None, repo)
    assert result == 0


# ── review findings (marvin#1077 draft) ──

def test_run_checks_runs_only_the_test_shaped_checks(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".github").mkdir(parents=True)
    runner = repo / ".github" / "run-check.sh"
    runner.write_text("#!/bin/sh\n")
    runner.chmod(0o755)
    checks = [{"id": "pytest-tests", "name": "Pytest", "parser": "pytest", "where": "both"},
              {"id": "rules", "name": "Rules", "parser": "exit-code", "where": "both"},
              {"id": "vitest", "name": "Vitest", "parser": "vitest", "where": "both"}]
    monkeypatch.setattr(cts.rc, "load", lambda r: checks)
    ran = []
    class R:
        def __init__(self, code): self.returncode = code
    monkeypatch.setattr(cts.subprocess, "run", lambda cmd, cwd=None: ran.append(cmd[-1]) or R(1 if cmd[-1] == "vitest" else 0))
    assert cts.run_checks(0, None, repo) == 1
    assert ran == ["pytest-tests", "vitest"]


@pytest.mark.parametrize("case", ["no-repo", "no-checks"])
def test_every_early_exit_still_hands_the_pane_to_a_shell(tmp_path, monkeypatch, capsys, case):
    monkeypatch.chdir(tmp_path)
    if case == "no-checks":
        (tmp_path / ".git").mkdir()
        monkeypatch.setattr(cts.rc, "load", lambda r: [{"id": "rules", "parser": "exit-code", "where": "both"}])
    else:
        monkeypatch.setattr(cts, "find_repo_root", lambda start=None: None)
    shells = []
    cts.main(shell=lambda: shells.append(1) or 0)
    assert shells == [1]
    assert capsys.readouterr().out.strip()
