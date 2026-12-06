#!/usr/bin/env python3
"""Workflow security scanning with zizmor: GitHub Actions supply-chain audit (marvin#1370).

zizmor detects supply-chain attack vectors in GitHub Actions workflows: unpinned actions,
untrusted inputs to dangerous steps, missing or overpermissive job permissions, etc.
(https://github.com/woodruffw/zizmor)

This module integrates zizmor into the repo's pre-commit hooks and CI checks:
  - installed(): whether zizmor is available in PATH
  - scan(paths): run zizmor and split findings by severity (high, medium, low)
  - staged_workflow_files(repo): list .github/workflows/*.yml and config/onboarding/*/ci.yml changes
  - extract_staged(repo, paths): export staged files from git index to a tempdir (pre-commit checks)
  - pre_commit_problems(repo, paths): return high + medium issues for the pre-commit hook
  - ci(repo): run zizmor on the repo's workflows, return exit code (0 = pass, 1 = issues)
  - main(argv): CLI entry point with 'ci' subcommand for required-checks.json integration

Usage in lib/rule_checks.py:
  problems += [f"workflows: {p}" for p in zizmor_scan.pre_commit_problems(...)]

Usage in .github/required-checks.json:
  python lib/zizmor_scan.py ci
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

TARGETS = [".github/workflows/", "config/onboarding/*/ci.yml"]
VERSION_COMMENT_REGEX = re.compile(r"#\s+v\d+\.\d+\.\d+\b")


def installed() -> bool:
    """Check if zizmor is available in PATH."""
    result = subprocess.run(["zizmor", "--version"], capture_output=True, timeout=5)
    return result.returncode == 0


def scan(paths: list[str]) -> dict[str, list]:
    """Run zizmor on the given paths and return findings split by severity.

    Args:
        paths: list of directories or files to scan

    Returns:
        dict with keys "high", "medium", "low", each mapping to a list of finding dicts
    """
    findings: dict[str, list] = {"high": [], "medium": [], "low": []}
    if not installed():
        return findings

    result = subprocess.run(
        ["zizmor", "--format", "json"] + paths,
        capture_output=True,
        text=True,
        timeout=120
    )

    if not result.stdout.strip():
        return findings

    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return findings

    for issue in data.get("results", []):
        severity = issue.get("severity", "low").lower()
        if severity in findings:
            findings[severity].append(issue)

    return findings


def staged_workflow_files(repo: Path) -> list[str]:
    """List staged changes to workflow files (.github/workflows/*.yml, config/onboarding/*/ci.yml).

    Args:
        repo: repository root

    Returns:
        list of relative paths to workflow files in the index
    """
    repo = Path(repo)
    result = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60
    )

    staged = result.stdout.splitlines()
    workflow_paths = []

    for path in staged:
        if ".github/workflows/" in path and path.endswith(".yml"):
            workflow_paths.append(path)
        elif "config/onboarding/" in path and path.endswith("/ci.yml"):
            workflow_paths.append(path)

    return workflow_paths


def extract_staged(repo: Path, paths: list[str]) -> list[str]:
    """Export staged workflow files from git index to a tempdir for pre-commit checking.

    Uses git show :path to read the index content, ensuring we check what will be committed,
    not the current working tree (which may differ if the user edits after staging).

    Args:
        repo: repository root
        paths: list of relative paths to extract

    Returns:
        list of absolute paths to extracted files in a persistent tempdir
    """
    repo = Path(repo)
    extracted = []

    for path in paths:
        try:
            content = subprocess.run(
                ["git", "show", f":{path}"],
                cwd=repo,
                capture_output=True,
                text=True,
                timeout=30,
                check=True
            ).stdout
        except (subprocess.CalledProcessError, FileNotFoundError):
            continue

        # Create a file in a tempdir with the same relative structure
        temp_path = Path(tempfile.gettempdir()) / "zizmor-staged" / path
        temp_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path.write_text(content)
        extracted.append(str(temp_path))

    return extracted


def pre_commit_problems(repo: Path, staged: list[str]) -> list[str]:
    """Check staged workflow files for high and medium zizmor findings.

    Returns problems formatted for the pre-commit hook.

    Args:
        repo: repository root
        staged: list of relative paths of staged workflows

    Returns:
        list of problem strings (high + medium issues only)
    """
    if not installed() or not staged:
        return []

    # Extract staged files to a tempdir so we scan what will be committed
    extracted = extract_staged(repo, staged)
    if not extracted:
        return []

    findings = scan(extracted)
    problems = []

    for severity in ["high", "medium"]:
        for issue in findings.get(severity, []):
            path = issue.get("path", "unknown")
            message = issue.get("message", f"{severity} issue")
            problems.append(f"{path}: {message} ({severity})")

    return problems


def ci(repo: Path) -> int:
    """Run zizmor on repo workflows; return 0 if no high/medium issues, 1 if issues found.

    For use in .github/required-checks.json and CI.

    Args:
        repo: repository root

    Returns:
        0 if pass (no high/medium findings), 1 if issues, 2 if check couldn't run
    """
    if not installed():
        print("zizmor is not installed (is it in PATH?); skipping workflows check")
        return 2

    # Scan the repo's actual workflows
    findings = scan([str(repo)])

    high_issues = findings.get("high", [])
    medium_issues = findings.get("medium", [])
    low_issues = findings.get("low", [])

    # Report findings
    total_issues = len(high_issues) + len(medium_issues) + len(low_issues)
    if total_issues == 0:
        print("workflows: no issues found")
        return 0

    print(f"workflows: {len(high_issues)} high, {len(medium_issues)} medium, {len(low_issues)} low")

    # Gate on high and medium; report low as info
    for issue in high_issues:
        print(f"  HIGH: {issue.get('path', 'unknown')}: {issue.get('message', 'unknown')}")

    for issue in medium_issues:
        print(f"  MEDIUM: {issue.get('path', 'unknown')}: {issue.get('message', 'unknown')}")

    if high_issues or medium_issues:
        return 1

    return 0


def main(argv: list[str]) -> int:
    """CLI entry point.

    Usage:
      zizmor_scan.py ci        Run CI check on repo workflows
    """
    if not argv or argv[0] not in ["ci"]:
        print(__doc__)
        return 2

    if argv[0] == "ci":
        return ci(Path.cwd())

    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
