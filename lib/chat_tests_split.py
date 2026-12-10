#!/usr/bin/env python3
"""Split a pane to run this repo's tests, streaming output to it (marvin#1077).

Given the process's own cwd, finds the git repo root, loads the required checks, filters to
test-shaped ones ("pytest", "vitest", "swift-test", "xcodebuild" parsers, not "exit-code"),
and runs each via `.github/run-check.sh <id>` with output streamed live to the pane.
Ends by handing the pane to an interactive shell (same convention as helper_tab.wrapper_script).

Usage:
  python lib/chat_tests_split.py

Environment:
  - WEZTERM_PANE: the pane to run in
  - WEZTERM_UNIX_SOCKET: the WezTerm socket
  - PWD: the current working directory (used to find the repo root)
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[0]))
import required_checks as rc  # noqa: E402


def find_repo_root(start: Path | None = None) -> Path | None:
    """Walk up from start until we find a .git directory; return None if not in a git repo."""
    current = start or Path.cwd()
    while current != current.parent:
        if (current / ".git").exists():
            return current
        current = current.parent
    return None


def filter_test_checks(checks: list[dict]) -> list[dict]:
    """Filter checks to test-shaped ones: where='both' and parser in test parsers."""
    test_parsers = {"pytest", "vitest", "swift-test", "xcodebuild"}
    return [c for c in checks if c.get("where") == "both" and c.get("parser") in test_parsers]


def run_checks(pane: int, socket: str | None, repo: Path) -> int:
    """Run each test-shaped check and return 0 on all pass, 1 on any failure."""
    checks = rc.load(repo)
    if not checks:
        print("No required checks found")
        return 0

    test_checks = filter_test_checks(checks)

    if not test_checks:
        print("No test-shaped checks found")
        return 0

    runner = repo / ".github" / "run-check.sh"
    if not runner.exists():
        print(f"Cannot find {runner}")
        return 1

    all_passed = True
    for check in test_checks:
        check_id = check.get("id", "?")
        check_name = check.get("name", check_id)
        print(f"\n{'=' * 60}")
        print(f"Running: {check_name}")
        print(f"{'=' * 60}\n")

        cmd = [str(runner), check_id]
        try:
            result = subprocess.run(cmd, cwd=repo)
            if result.returncode != 0:
                all_passed = False
                print(f"\n✗ {check_name} failed")
            else:
                print(f"\n✓ {check_name} passed")
        except OSError as e:
            print(f"\n✗ {check_name} error: {e}")
            all_passed = False

    return 0 if all_passed else 1


def _interactive_shell() -> int:
    print("\nType 'exit' to close this pane.", flush=True)
    return subprocess.run([os.environ.get("SHELL") or "zsh", "-l"]).returncode


def main(shell=_interactive_shell) -> int:
    """Run the repo's test checks, then hand the pane to a shell. Every path ends in the shell, so a message is never
    lost to a pane that closes at once (design test 1)."""
    repo = find_repo_root()
    if not repo:
        print("Not in a git repository: nothing to test here.")
    else:
        try:
            test_checks = filter_test_checks(rc.load(repo))
        except Exception as exc:  # noqa: BLE001 -- say why, then still hand over the pane
            test_checks = None
            print(f"Couldn't read this repo's checks: {exc}")
        if test_checks == []:
            print("No test-shaped checks found in .github/required-checks.json.")
        elif test_checks:
            run_checks(0, None, repo)
    return shell()


if __name__ == "__main__":
    sys.exit(main())
