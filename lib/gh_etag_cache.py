#!/usr/bin/env python3
"""ETag-based conditional caching for GitHub API list requests.

Each page of results is cached independently with its ETag; `conditional_get` sends the ETag
with an If-None-Match header, so a 304 (Not Modified) response saves the API quota. Real pagination
via Link: rel="next" headers; each page cached by sha1(full REST path including page=).

Public API:
  - cached_issue_list(repo, *, state, limit) — paginated list of issues/PRs with field remapping
  - conditional_get(rest_path) — lowest-level conditional fetch; returns (body, link_header)
Shared with tests:
  - _remap_issue() — translates created_at → createdAt, etc.; filters PRs from lists
  - CACHE_DIR — where cached pages live (~/.claude/cache/gh-etag/)
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402


CACHE_DIR = Path.home() / ".claude" / "cache" / "gh-etag"


def _cache_path(rest_path: str) -> Path:
    """Path to the cache file for a REST endpoint (sha1 of the full path)."""
    sha = hashlib.sha1(rest_path.encode()).hexdigest()
    return CACHE_DIR / f"{sha}.json"


def _read_cache(path: Path) -> dict | None:
    """Read cached response (etag, body, fetched_at), or None if missing/corrupt."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _write_cache(path: Path, etag: str, body: list, fetched_at: str) -> None:
    """Atomically write cache file (etag, body, fetched_at)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    cache_data = {"etag": etag, "body": body, "fetched_at": fetched_at}
    # Write to temp file first, then atomically rename
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(cache_data), encoding="utf-8")
    tmp_path.replace(path)


def conditional_get(rest_path: str) -> tuple[list, str]:
    """Fetch from GitHub with ETag caching; return (parsed JSON body, Link header or empty).

    Sends If-None-Match header if cached; returns 200 body or cached body on 304.
    Raises on non-200/304; never falls back to stale cache on network failure.

    Returns: (body, link_header) where link_header is the Link: rel="next" value or "".
    """
    cache_path = _cache_path(rest_path)
    cached = _read_cache(cache_path)

    cmd = ["gh", "api", "--include", rest_path]
    if cached:
        cmd.extend(["-H", f"If-None-Match: {cached['etag']}"])

    result = gh_env.run(cmd, check=False)

    if result.returncode != 0:
        raise RuntimeError(f"gh api failed: {result.stderr[:200]}")

    # Parse status from the included headers. gh outputs: HTTP/1.1 200 OK or HTTP/1.1 304 Not Modified
    lines = result.stdout.split("\n")
    status_line = lines[0] if lines else ""
    status_code = None
    if match := re.search(r"HTTP/[\d.]+ (\d+)", status_line):
        status_code = int(match.group(1))

    if status_code == 304:
        # Not modified; return cached body
        return (cached["body"] if cached else [], "")
    elif status_code == 200:
        # Got new data; find the JSON body after headers
        body_start = 0
        link_header = ""
        for i, line in enumerate(lines):
            if line.lower().startswith("link:"):
                link_header = line.split(":", 1)[1].strip()
            if line.strip() == "":
                body_start = i + 1
                break
        body_json = "\n".join(lines[body_start:]).strip()
        if not body_json:
            body = []
        else:
            body = json.loads(body_json)

        # Extract ETag from response headers
        etag = ""
        for line in lines[1:body_start]:
            if line.lower().startswith("etag:"):
                etag = line.split(":", 1)[1].strip()
                break

        if etag:
            fetched_at = datetime.utcnow().isoformat() + "Z"
            _write_cache(cache_path, etag, body, fetched_at)

        return (body, link_header)
    else:
        raise RuntimeError(f"gh api returned unexpected status {status_code}: {result.stderr[:200]}")


def _remap_issue(issue: dict) -> dict | None:
    """Translate GitHub JSON field names to camelCase; filter PRs; convert null body to empty string.

    Returns None to indicate this issue should be filtered out (e.g., a PR).
    """
    # Filter out PRs (GitHub includes pull_request or pullRequest field for PRs)
    if "pull_request" in issue or "pullRequest" in issue:
        return None

    remapped = {}
    for key, value in issue.items():
        if key == "createdAt":
            remapped["createdAt"] = value
        elif key == "updatedAt":
            remapped["updatedAt"] = value
        elif key == "created_at":
            remapped["createdAt"] = value
        elif key == "updated_at":
            remapped["updatedAt"] = value
        elif key == "body":
            remapped["body"] = value if value is not None else ""
        else:
            remapped[key] = value

    return remapped


def _extract_next_link(link_header: str) -> str:
    """Extract the rel="next" URL from a Link header.

    Format: <url>; rel="next", <url2>; rel="last", ...
    Returns the URL with rel="next", or empty string if not found.
    """
    if not link_header:
        return ""

    # Look for rel="next"
    for link in link_header.split(","):
        if 'rel="next"' in link or "rel='next'" in link:
            # Extract the URL between < and >
            match = re.search(r"<([^>]+)>", link)
            if match:
                return match.group(1)

    return ""


def cached_issue_list(repo: str, *, state: str = "open", limit: int = 200) -> list[dict]:
    """Paginated list of issues from repo, with ETag caching per page.

    Args:
        repo: GitHub repo (e.g., "G-Eskayo/marvin")
        state: "open", "closed", "all" (default: "open")
        limit: max total issues to return (default: 200)

    Returns:
        List of issue dicts with translated field names (createdAt, updatedAt, body → "")
    """
    all_issues = []
    rest_path = f"repos/{repo}/issues?state={state}&per_page=100"

    while len(all_issues) < limit:
        try:
            issues, link_header = conditional_get(rest_path)
        except RuntimeError as e:
            raise RuntimeError(f"Failed to fetch {repo} issues: {e}") from e

        if not issues:
            break

        # Remap and filter
        remapped = []
        for issue in issues:
            mapped = _remap_issue(issue)
            if mapped:
                remapped.append(mapped)

        all_issues.extend(remapped)

        # Check for next link
        next_url = _extract_next_link(link_header)
        if not next_url:
            break

        # Extract the path from the full URL (e.g., "repos/..." from "https://api.github.com/repos/...")
        if next_url.startswith("https://api.github.com/"):
            rest_path = next_url[len("https://api.github.com/"):]
        elif next_url.startswith("https://"):
            # Fallback: try to extract after /repos/
            match = re.search(r"/repos/", next_url)
            if match:
                rest_path = next_url[match.start() + 1:]
            else:
                break
        else:
            rest_path = next_url

    return all_issues[:limit]
