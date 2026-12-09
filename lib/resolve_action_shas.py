#!/usr/bin/env python3
"""Resolve GitHub Actions to their commit SHAs for pinning.

Queries GitHub's API to find the commit SHA for each action@version tag.
Used to pin all 'uses:' lines to commit SHAs instead of mutable tags.

Usage:
    python lib/resolve_action_shas.py actions/checkout@v4 actions/setup-python@v5 ...
"""
import json
import re
import subprocess
import sys
from pathlib import Path

try:
    import requests
except ImportError:
    print("requests library not found, trying subprocess approach with gh CLI", file=sys.stderr)
    requests = None


def resolve_via_gh(owner: str, repo: str, tag: str) -> str | None:
    """Resolve a tag to a commit SHA using the gh CLI."""
    try:
        result = subprocess.run(
            ["gh", "api", f"repos/{owner}/{repo}/git/refs/tags/{tag}", "--jq", ".object.sha"],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except Exception as e:
        print(f"Error using gh CLI: {e}", file=sys.stderr)
    return None


def resolve_via_https(owner: str, repo: str, tag: str) -> str | None:
    """Resolve a tag to a commit SHA via HTTPS API without authentication."""
    if not requests:
        return None
    try:
        url = f"https://api.github.com/repos/{owner}/{repo}/git/refs/tags/{tag}"
        resp = requests.get(url, timeout=10)
        if resp.status_code == 200:
            data = resp.json()
            if "object" in data and "sha" in data["object"]:
                return data["object"]["sha"]
    except Exception as e:
        print(f"Error querying GitHub API: {e}", file=sys.stderr)
    return None


def parse_action(spec: str) -> tuple[str, str, str] | None:
    """Parse 'owner/repo@tag' into (owner, repo, tag)."""
    match = re.match(r"^([a-zA-Z0-9_-]+)/([a-zA-Z0-9_-]+)@(.+)$", spec)
    if match:
        return match.groups()
    return None


def main(argv: list[str]) -> int:
    if not argv:
        print("Usage: python resolve_action_shas.py actions/checkout@v4 actions/setup-python@v5 ...", file=sys.stderr)
        return 2

    for spec in argv:
        parts = parse_action(spec)
        if not parts:
            print(f"Invalid spec: {spec}", file=sys.stderr)
            return 1

        owner, repo, tag = parts

        # Try gh CLI first, then HTTPS
        sha = resolve_via_gh(owner, repo, tag)
        if not sha:
            sha = resolve_via_https(owner, repo, tag)

        if sha:
            print(f"{spec} → {owner}/{repo}@{sha[:7]}...  # {tag}")
        else:
            print(f"Could not resolve: {spec}", file=sys.stderr)
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
