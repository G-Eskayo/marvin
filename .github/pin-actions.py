#!/usr/bin/env python3
"""Pin GitHub Actions to commit SHAs instead of mutable tags.

Fetches the current commit SHA for each action@version tag and updates all workflow
files to use the pinned commit instead of the tag. This prevents surprise behavior
when a new major version is released on an existing tag.

Usage:
    python .github/pin-actions.py --fetch    # Show what would be pinned
    python .github/pin-actions.py --apply    # Apply pinning to all workflows
"""
import json
import re
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Dict, Tuple


def fetch_sha_for_tag(owner: str, repo: str, tag: str) -> str | None:
    """Fetch the commit SHA for a GitHub Actions tag."""
    url = f"https://api.github.com/repos/{owner}/{repo}/git/refs/tags/{tag}"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            data = json.loads(response.read().decode())
            if data.get("object", {}).get("sha"):
                return data["object"]["sha"]
    except Exception as e:
        print(f"Failed to fetch {url}: {e}", file=sys.stderr)
    return None


def discover_actions_in_file(path: Path) -> set[Tuple[str, str, str]]:
    """Find all 'uses: owner/repo@tag' in a workflow file."""
    actions = set()
    try:
        content = path.read_text()
        # Match 'uses: owner/repo@tag' pattern
        for match in re.finditer(r'uses:\s+([a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+)@([a-zA-Z0-9_.\-]+)', content):
            repo_part, tag = match.groups()
            owner, repo = repo_part.split('/')
            # Only pin GitHub's official actions for now
            if owner == "actions":
                actions.add((owner, repo, tag))
    except Exception as e:
        print(f"Error reading {path}: {e}", file=sys.stderr)
    return actions


def find_all_workflows(root: Path) -> list[Path]:
    """Find all workflow YAML files."""
    workflows = []

    # GitHub workflows
    for f in (root / ".github" / "workflows").glob("*.yml"):
        workflows.append(f)
    for f in (root / ".github" / "workflows").glob("*.yaml"):
        workflows.append(f)

    # Onboarding templates
    for f in (root / "config" / "onboarding").glob("*/ci.yml"):
        workflows.append(f)

    return sorted(workflows)


def build_pinning_map(root: Path) -> Dict[str, str]:
    """Discover all action tags used and fetch their current SHAs."""
    actions = set()

    for workflow in find_all_workflows(root):
        actions.update(discover_actions_in_file(workflow))

    pinning = {}
    for owner, repo, tag in sorted(actions):
        spec = f"{owner}/{repo}@{tag}"
        sha = fetch_sha_for_tag(owner, repo, tag)
        if sha:
            pinning[spec] = sha
            print(f"✓ {spec} → {sha[:12]}...")
        else:
            print(f"✗ Could not fetch {spec}", file=sys.stderr)

    return pinning


def apply_pinning(root: Path, pinning: Dict[str, str]) -> None:
    """Apply SHA pinning to all workflows."""
    if not pinning:
        print("No actions to pin", file=sys.stderr)
        return

    for workflow in find_all_workflows(root):
        content = workflow.read_text()
        modified = False

        for spec, sha in pinning.items():
            # Find 'uses: owner/repo@tag' and replace with 'uses: owner/repo@sha # tag'
            pattern = rf'(uses:\s+{re.escape(spec)})(\s+#)?'
            if re.search(pattern, content):
                # Extract tag from spec
                parts = spec.rsplit('@', 1)
                tag = parts[1]
                replacement = rf'uses: {parts[0]}@{sha} # {tag}\g<2>'
                content = re.sub(pattern, replacement, content)
                modified = True

        if modified:
            workflow.write_text(content)
            print(f"Pinned {workflow}")


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parent.parent

    if "--fetch" in argv or not argv:
        print("Discovering actions to pin...")
        pinning = build_pinning_map(root)
        print(f"\nFound {len(pinning)} actions to pin")
        return 0

    if "--apply" in argv:
        print("Fetching current SHAs...")
        pinning = build_pinning_map(root)
        print(f"\nApplying pinning to {len(find_all_workflows(root))} workflows...")
        apply_pinning(root, pinning)
        print("Done!")
        return 0

    print(f"Usage: {argv[0]} [--fetch|--apply]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
