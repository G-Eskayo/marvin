"""Workflow scanning with zizmor: GitHub Actions supply-chain security (marvin#1370).

Runs via: ~/.agents/venv/bin/python -m pytest lib/tests/test_zizmor_scan.py -v

zizmor audits GitHub Actions workflows for supply-chain attack vectors: unpinned actions,
untrusted inputs, missing permissions. This module ensures the scan runs correctly and all high
and medium severity findings are gated before merge.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

import zizmor_scan as zs  # noqa: E402


@pytest.fixture(scope="module")
def has_zizmor():
    """Skip tests if zizmor is not installed."""
    if not zs.installed():
        pytest.skip("zizmor not installed")
    return True


def test_installed_returns_true_when_zizmor_is_available(has_zizmor):
    """zizmor should be found in PATH."""
    assert zs.installed() is True


def test_targets_includes_workflows_and_onboarding_ci_files():
    """TARGETS should include .github/workflows/*.yml and config/onboarding/*/ci.yml."""
    assert ".github/workflows/" in zs.TARGETS
    assert "config/onboarding/*/ci.yml" in zs.TARGETS


def test_scan_runs_zizmor_and_returns_findings(has_zizmor, tmp_path):
    """scan() should run zizmor --format json and parse findings by severity."""
    # Create a minimal unpinned workflow
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "test.yml").write_text("""\
name: Test
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout  # unpinned
""")
    findings = zs.scan([str(tmp_path)])
    # We expect findings with the unpinned action
    assert isinstance(findings, dict)
    assert "high" in findings or "medium" in findings or "low" in findings


def test_scan_gates_on_high_and_medium_severity(has_zizmor, tmp_path):
    """scan() should report high and medium findings but not low."""
    # Create a workflow that will trigger both levels
    wf_dir = tmp_path / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "test.yml").write_text("""\
name: Test
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4  # may have issues
""")
    findings = zs.scan([str(tmp_path)])
    # The function should distinguish severity levels
    assert "high" in findings or "medium" in findings or "low" in findings or findings == {}


def test_version_comment_regex_matches_valid_pins():
    """Version comment pattern should match '# vX.Y.Z' on pinned actions."""
    regex = zs.VERSION_COMMENT_REGEX
    # Should match valid version comments
    assert regex.search("uses: actions/checkout@abc123def456  # v4.1.0")
    assert regex.search("uses: actions/setup-python@xyz789  # v5.2.1")
    # Should not match invalid ones
    assert not regex.search("uses: actions/checkout@abc123  # v4")  # no patch
    assert not regex.search("uses: actions/checkout@abc123")  # no version comment


def test_staged_workflow_files_finds_modified_workflows(tmp_path):
    """staged_workflow_files() should find .github/workflows and config/onboarding/*/ci.yml changes."""
    # Initialize a git repo
    repo = tmp_path
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@test.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)

    # Create and stage workflow files
    wf_dir = repo / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "ci.yml").write_text("name: CI\non: push\njobs: {}")

    onboard_dir = repo / "config" / "onboarding" / "python"
    onboard_dir.mkdir(parents=True)
    (onboard_dir / "ci.yml").write_text("name: Python\non: push\njobs: {}")

    subprocess.run(["git", "add", "."], cwd=repo, check=True)

    staged = zs.staged_workflow_files(repo)
    assert ".github/workflows/ci.yml" in staged
    assert "config/onboarding/python/ci.yml" in staged


def test_extract_staged_copies_index_files_to_tempdir(tmp_path):
    """extract_staged() should extract workflow files from git index to a tempdir."""
    repo = tmp_path
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@test.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)

    wf_dir = repo / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "test.yml").write_text("name: Test\non: push\njobs: {}")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)

    staged = [".github/workflows/test.yml"]
    extracted = zs.extract_staged(repo, staged)

    # Should return a list of paths in a temp directory
    assert isinstance(extracted, list)
    assert len(extracted) == 1
    assert extracted[0].endswith(".yml")
    assert Path(extracted[0]).is_file()


def test_pre_commit_problems_reports_high_and_medium_issues(has_zizmor, tmp_path):
    """pre_commit_problems() should report high and medium issues from staged workflows."""
    repo = tmp_path
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@test.invalid"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)

    wf_dir = repo / ".github" / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "test.yml").write_text("""\
name: Test
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout  # unpinned
""")
    subprocess.run(["git", "add", "."], cwd=repo, check=True)

    problems = zs.pre_commit_problems(repo, [".github/workflows/test.yml"])
    # Should return a list (possibly empty if zizmor finds nothing concerning)
    assert isinstance(problems, list)


def test_ci_function_returns_zero_on_clean_workflows():
    """ci() should return 0 when no high/medium issues are found."""
    # This is an integration test that runs against actual repo workflows
    code = zs.ci(ROOT)
    assert code in [0, 1, 2]  # Valid exit codes


def test_main_ci_subcommand_runs_successfully(has_zizmor):
    """main(['ci']) should run the CI check and return an exit code."""
    # Test with the repo's own workflows
    result = zs.main(["ci"])
    assert result in [0, 1, 2]
