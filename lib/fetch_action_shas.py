#!/usr/bin/env python3
"""Fetch commit SHAs for GitHub Actions tags by querying GitHub's API."""
import json
import sys
import urllib.request
import urllib.error


def get_sha_for_tag(owner: str, repo: str, tag: str) -> str | None:
    """Query GitHub API to get the commit SHA for a tag."""
    # GitHub API endpoint for tag objects
    url = f"https://api.github.com/repos/{owner}/{repo}/git/refs/tags/{tag}"

    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            data = json.loads(response.read().decode())
            if "object" in data and "sha" in data["object"]:
                return data["object"]["sha"]
    except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, Exception) as e:
        print(f"Error fetching {url}: {e}", file=sys.stderr)

    return None


def main():
    """Fetch SHAs for common GitHub Actions."""
    actions = [
        ("actions", "checkout", "v4"),
        ("actions", "setup-python", "v5"),
        ("actions", "setup-node", "v4"),
        ("actions", "upload-artifact", "v4"),
        ("actions", "upload-pages-artifact", "v3"),
        ("actions", "deploy-pages", "v4"),
    ]

    results = {}
    for owner, repo, tag in actions:
        sha = get_sha_for_tag(owner, repo, tag)
        if sha:
            results[f"{owner}/{repo}@{tag}"] = sha
            print(f"{owner}/{repo}@{tag} → {sha[:12]}")
        else:
            print(f"Failed to fetch {owner}/{repo}@{tag}", file=sys.stderr)

    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
