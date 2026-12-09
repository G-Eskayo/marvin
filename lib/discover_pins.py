#!/usr/bin/env python3
"""Discover and apply GitHub Actions commit SHA pinning.

This module queries GitHub's public API to discover the current commit SHA for
each action@version tag, then applies pinning to all workflow files.

Can be used as a module or run directly:
    python lib/discover_pins.py          # Fetch and show what would change
    python lib/discover_pins.py --apply  # Apply to files
    python lib/discover_pins.py --show   # Show JSON output
"""
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict


class GitHubAPIClient:
    """Simple GitHub API client using stdlib only."""

    def __init__(self, timeout: int = 10):
        self.timeout = timeout
        self.cache = {}

    def get_ref_sha(self, owner: str, repo: str, tag: str) -> str | None:
        """Get commit SHA for a tag reference."""
        cache_key = f"{owner}/{repo}@{tag}"
        if cache_key in self.cache:
            return self.cache[cache_key]

        url = f"https://api.github.com/repos/{owner}/{repo}/git/refs/tags/{tag}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                data = json.loads(response.read().decode('utf-8'))
                if data.get("object", {}).get("sha"):
                    sha = data["object"]["sha"]
                    self.cache[cache_key] = sha
                    return sha
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, Exception) as e:
            print(f"Failed to fetch {url}: {e}", file=sys.stderr)

        return None

    def get_release(self, owner: str, repo: str, tag: str) -> Dict | None:
        """Get release information for a tag."""
        url = f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as response:
                return json.loads(response.read().decode('utf-8'))
        except Exception as e:
            print(f"Failed to fetch release {tag}: {e}", file=sys.stderr)
        return None


def discover_actions(root_path: Path) -> Dict[str, str]:
    """Find all actions used in workflows."""
    actions = {}

    # GitHub workflows
    for f in (root_path / ".github" / "workflows").glob("*.yml"):
        content = f.read_text(errors='replace')
        for match in re.finditer(r'uses:\s+([a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+)@([a-zA-Z0-9_.\-]+)', content):
            repo_part, tag = match.groups()
            owner, repo = repo_part.split('/')
            if owner == "actions":  # Focus on GitHub's official actions
                actions[f"{owner}/{repo}@{tag}"] = None

    # Onboarding templates
    for f in (root_path / "config" / "onboarding").glob("*/ci.yml"):
        content = f.read_text(errors='replace')
        for match in re.finditer(r'uses:\s+([a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+)@([a-zA-Z0-9_.\-]+)', content):
            repo_part, tag = match.groups()
            owner, repo = repo_part.split('/')
            if owner == "actions":
                actions[f"{owner}/{repo}@{tag}"] = None

    return actions


def fetch_all_shas(actions: Dict[str, str]) -> Dict[str, str]:
    """Fetch commit SHAs for all discovered actions."""
    client = GitHubAPIClient()
    result = {}

    for spec in sorted(actions.keys()):
        parts = spec.rsplit('@', 1)
        if len(parts) != 2:
            continue

        repo_part, tag = parts
        owner, repo = repo_part.split('/')

        sha = client.get_ref_sha(owner, repo, tag)
        if sha:
            result[spec] = sha
            print(f"✓ {spec:35s} → {sha[:12]}...")
        else:
            print(f"✗ {spec:35s} (failed)", file=sys.stderr)
            result[spec] = "TODO_FETCH_FAILED"

    return result


def apply_pinning_to_file(path: Path, pinning: Dict[str, str]) -> bool:
    """Apply SHA pinning to a workflow file."""
    content = path.read_text()
    original = content

    for spec, sha in pinning.items():
        if sha == "TODO_FETCH_FAILED":
            continue

        # Pattern: 'uses: owner/repo@tag' (possibly with existing SHA)
        repo_part = spec.rsplit('@', 1)[0]
        tag = spec.rsplit('@', 1)[1]

        # Remove any existing SHA and comment, replace with new SHA and comment
        pattern = rf'(uses:\s+{re.escape(repo_part)})@([a-f0-9]{{40}}|[a-zA-Z0-9_.\-]+)(\s*#.*)?'
        replacement = rf'\1@{sha} # {tag}'

        content = re.sub(pattern, replacement, content)

    if content != original:
        path.write_text(content)
        return True
    return False


def main(argv: list[str]) -> int:
    """Main entry point."""
    root = Path(__file__).resolve().parents[1].parent

    print("Discovering actions to pin...")
    actions = discover_actions(root)

    if not actions:
        print("No actions found to pin")
        return 0

    print(f"Found {len(actions)} action(s) to pin")
    print("\nFetching commit SHAs from GitHub API...")
    pinning = fetch_all_shas(actions)

    if "--show" in argv:
        print(json.dumps(pinning, indent=2))
        return 0

    if "--apply" in argv:
        print(f"\nApplying pinning to workflow files...")
        modified = 0
        for f in (root / ".github" / "workflows").glob("*.yml"):
            if apply_pinning_to_file(f, pinning):
                print(f"  Modified {f.relative_to(root)}")
                modified += 1

        for f in (root / "config" / "onboarding").glob("*/ci.yml"):
            if apply_pinning_to_file(f, pinning):
                print(f"  Modified {f.relative_to(root)}")
                modified += 1

        print(f"\nModified {modified} file(s)")

        # Save results to file
        output_file = root / ".github" / "action-shas.json"
        output_file.write_text(json.dumps({
            "_readme": "Discovered action SHAs on 2026-12-06",
            "actions": pinning
        }, indent=2))
        print(f"Saved to {output_file.relative_to(root)}")

        return 0

    print("\nResults (would apply with --apply):")
    print(json.dumps(pinning, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
