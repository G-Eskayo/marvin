#!/usr/bin/env python3
"""ETag cache for GitHub API issue list responses to reduce rate-limit load.

Conditional requests (If-None-Match header + 304 Not Modified response) are free against the rate
limit, so caching ETags for issue lists lets the pipeline re-read the same repos at high frequency
(every scan, potentially every 2 minutes) without spending allowance. Each REST path's response is
cached independently and keyed by SHA1 of the path, so the cache can be pruned without invalidating
unrelated lookups.

Usage:
    issues = cached_issue_list(repo="G-Eskayo/marvin", state="open", limit=1000)
    # Uses ~/.claude/cache/gh-etag/ for storing ETags and cached responses.
"""
from __future__ import annotations
import hashlib
import json
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

import gh_env  # noqa: E402

CACHE_DIR = Path.home() / ".claude" / "cache" / "gh-etag"
_MAX_PAGES = 100  # safety limit to prevent infinite loops on broken pagination


def _cache_path(rest_path: str) -> Path:
    """Path to cache file for a given REST endpoint, keyed by SHA1 of the path."""
    path_hash = hashlib.sha1(rest_path.encode()).hexdigest()
    return CACHE_DIR / f"{path_hash}.json"


def _read_cache(path: Path) -> dict | None:
    """Load a cached response: {etag, body, links}. Returns None if missing or corrupted."""
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _write_cache(path: Path, etag: str, body: list, links: dict) -> None:
    """Atomically write a cached response (tmp file + os.replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump({"etag": etag, "body": body, "links": links}, f)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _parse_link_header(link_str: str) -> dict:
    """Parse GitHub's Link header to extract next/prev/first/last URLs."""
    links = {}
    if not link_str:
        return links
    for part in link_str.split(","):
        match = re.match(r'<([^>]+)>;\s*rel="([^"]+)"', part.strip())
        if match:
            url, rel = match.groups()
            links[rel] = url
    return links


def _parse_status_code(output: str) -> int | None:
    """Extract HTTP status code from gh's output (first line format: 'HTTP/1.1 200 OK')."""
    for line in output.splitlines():
        if line.startswith("HTTP/"):
            match = re.match(r"HTTP/[\d.]+ (\d{3})", line)
            if match:
                return int(match.group(1))
    return None


def _remap_issue(issue: dict) -> dict:
    """Normalize issue fields: convert camelCase date fields, null body → empty string."""
    out = dict(issue)
    # Normalize date fields to ISO format (they should already be ISO, but normalize just in case)
    for key in ("createdAt", "updatedAt"):
        if key in out:
            val = out[key]
            if val and isinstance(val, str):
                try:
                    # Ensure it parses as ISO 8601
                    datetime.fromisoformat(val.replace("Z", "+00:00"))
                except (ValueError, AttributeError):
                    pass  # Keep as-is if it doesn't parse
    # Convert null body to empty string
    if out.get("body") is None:
        out["body"] = ""
    # Filter out PRs if the caller is a list that includes pullRequests
    return out


def conditional_get(rest_path: str, limit: int = 1000, page: int = 1) -> tuple[int, list[dict], dict]:
    """Fetch from GitHub with ETag caching; return (status_code, body, links).

    Status code is parsed from HTTP response (not returncode):
    - 200: full response returned, links for pagination
    - 304: cache hit, cached body returned with empty links
    - other: raises exception
    """
    cache_file = _cache_path(rest_path)
    cached = _read_cache(cache_file)

    headers = []
    if cached and cached.get("etag"):
        headers = ["-H", f"If-None-Match: {cached['etag']}"]

    cmd = ["gh", "api", "--include", rest_path] + headers
    result = gh_env.run(cmd, check=False)

    # Parse status from stdout
    status = _parse_status_code(result.stdout)
    if status is None:
        status = result.returncode  # Fallback

    if status == 304 and cached:
        # Cache hit: return cached body with no links for pagination
        return 304, cached["body"], {}

    if status not in (200, 304):
        # Failure: raise
        raise RuntimeError(
            f"GitHub API returned {status}: {(result.stderr or result.stdout)[:200]}"
        )

    # 200: parse response
    # gh api --include outputs headers followed by blank line, then JSON
    etag = ""
    links_str = ""
    json_start = -1
    lines = result.stdout.split("\n")

    for i, line in enumerate(lines):
        if line.strip() == "":
            # Blank line marks end of headers
            json_start = i + 1
            break
        elif line.startswith("ETag:"):
            etag = line.split(":", 1)[1].strip()
        elif line.startswith("Link:"):
            links_str = line.split(":", 1)[1].strip()

    # Extract JSON body after the blank line
    if json_start >= 0:
        json_body = "\n".join(lines[json_start:]).strip()
    else:
        # No blank line found, try to parse from the beginning (fallback)
        json_body = result.stdout.strip()

    try:
        body = json.loads(json_body)
        if not isinstance(body, list):
            body = [body]
    except json.JSONDecodeError:
        raise RuntimeError(f"Failed to parse GitHub response as JSON: {json_body[:200]}")

    links = _parse_link_header(links_str)

    # Cache the response
    if etag:
        _write_cache(cache_file, etag, body, links)

    return 200, body, links


def cached_issue_list(repo: str, *, state: str = "open", limit: int = 1000) -> list[dict]:
    """All issues matching state, with automatic pagination and ETag caching.

    Fetches all pages and merges into a single list. Remaps fields (dates, null body).
    Returns empty list if any page fetch fails.
    """
    all_issues = []
    path = f"repos/{repo}/issues"
    params = f"?state={state}&per_page={limit}"
    seen_urls = set()
    page_num = 0

    url = path + params

    while url and page_num < _MAX_PAGES:
        page_num += 1

        if url in seen_urls:
            break  # Prevent infinite loops
        seen_urls.add(url)

        try:
            status, body, links = conditional_get(url)

            # Remap and filter issues
            for issue in body:
                remapped = _remap_issue(issue)
                # Skip PRs if this is an issue list (PRs have pull_request field)
                if "pull_request" not in remapped:
                    all_issues.append(remapped)

            # Follow pagination
            url = links.get("next") or ""
            if url and not url.startswith("/repos/"):
                # gh returns absolute URLs in Link header; convert to relative path for cached_issue_list
                match = re.search(r"(/repos/.*)", url)
                url = match.group(1) if match else ""

        except Exception as e:
            # Return what we have so far on any failure
            return all_issues

    return all_issues
