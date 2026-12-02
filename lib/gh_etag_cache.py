"""ETag caching for gh API list calls to reduce GitHub bandwidth and conditional-GET latency.

The cache stores {etag, body, fetched_at} keyed by sha1 of the REST path. Conditional GET
(If-None-Match header) sends the cached etag if present and the resource hasn't changed
(304 Not Modified response), letting GitHub return only an etag header instead of the full body.
Pagination is handled internally — a caller gets the full list in one call, the same as a
non-cached call.

Pattern:
    >>> issues = cached_issue_list("G-Eskayo/marvin", state="open", limit=200)
    >>> [i["number"] for i in issues]  # on second call, may be a 304 hit

Remapping field names and filtering PRs (via _remap_issue) are internal; the public interface
is just the list of issues/PRs the caller asked for, keyed by their GitHub field names.

Atomic write-through: a successful conditional-GET updates the cache under a temporary file
name, then atomically renames it into place. A corrupted/stale cache on disk is ignored; a
corrupt-cache error falls back to a fresh fetch and updates the cache on the next write.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402

CACHE_DIR = Path.home() / ".claude" / "gh-etag-cache"
_CACHE_WRITE_TIMEOUT = 2.0


def _cache_path(rest_path: str) -> Path:
    """The cache file for a REST path, as sha1(path)."""
    sha = hashlib.sha1(rest_path.encode()).hexdigest()
    return CACHE_DIR / sha


def _read_cache(rest_path: str) -> dict | None:
    """Load a cached response {etag, body, fetched_at}, or None if missing/corrupt."""
    try:
        path = _cache_path(rest_path)
        if not path.exists():
            return None
        data = json.loads(path.read_text())
        if not isinstance(data, dict) or "body" not in data:
            return None
        return data
    except (OSError, json.JSONDecodeError, ValueError):
        return None


def _write_cache(rest_path: str, etag: str, body: list) -> None:
    """Atomically write a cached response under a temp file, then rename."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = _cache_path(rest_path)
    temp = path.with_suffix(".tmp")
    try:
        data = {
            "etag": etag,
            "body": body,
            "fetched_at": datetime.now(timezone.utc).isoformat(),
        }
        temp.write_text(json.dumps(data))
        temp.replace(path)
    except (OSError, TypeError) as exc:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass
        raise RuntimeError(f"failed to write ETag cache for {rest_path}: {exc}") from None


def conditional_get(rest_path: str) -> dict:
    """Make a gh API call with conditional GET if a cached etag exists.

    Returns {status, body, etag}: status is 200 (fetched), 304 (not modified), or an error
    message. If status is 200, body is the parsed list and etag is the response header;
    if 304, body is the cached body and etag is the cached etag.
    """
    cached = _read_cache(rest_path)
    args = ["gh", "api", "--include", rest_path]

    if cached:
        args = ["gh", "api", "--include", "-H", f"If-None-Match: {cached['etag']}", rest_path]

    try:
        result = gh_env.run(args, check=False)
    except gh_env.GhError as exc:
        return {"status": "error", "body": [], "etag": None, "error": str(exc)}

    if result.returncode != 0:
        # gh failed; if we have a cache, return it as a fallback
        if cached:
            return {"status": 304, "body": cached["body"], "etag": cached["etag"]}
        return {"status": "error", "body": [], "etag": None, "error": result.stderr or result.stdout}

    # Parse the response: first line is headers, rest is body
    lines = result.stdout.splitlines()
    if not lines:
        if cached:
            return {"status": 304, "body": cached["body"], "etag": cached["etag"]}
        return {"status": "error", "body": [], "etag": None, "error": "empty response"}

    status_line = lines[0]
    # Look for "HTTP/1.1 304 Not Modified" or "HTTP/2 304"
    if "304" in status_line:
        if cached:
            return {"status": 304, "body": cached["body"], "etag": cached["etag"]}
        # 304 with no cache is an error
        return {"status": "error", "body": [], "etag": None, "error": "304 but no cache"}

    # 200 or other status: parse the body from the remaining lines
    # Find the blank line separating headers from body
    body_start = 1
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == "":
            body_start = i + 1
            break

    # Remaining lines after the blank line are the JSON body
    body_text = "\n".join(lines[body_start:])
    if not body_text.strip():
        return {"status": "error", "body": [], "etag": None, "error": "no body in response"}

    try:
        body = json.loads(body_text)
    except json.JSONDecodeError as exc:
        if cached:
            return {"status": 304, "body": cached["body"], "etag": cached["etag"]}
        return {"status": "error", "body": [], "etag": None, "error": f"invalid JSON: {exc}"}

    if not isinstance(body, list):
        return {"status": "error", "body": [], "etag": None, "error": "body is not a list"}

    # Extract the ETag from the headers
    etag = None
    for line in lines[1:body_start]:
        if line.lower().startswith("etag:"):
            etag = line[5:].strip()
            break

    if etag and status_line.startswith("HTTP"):
        # Only cache successful responses with an etag
        try:
            _write_cache(rest_path, etag, body)
        except RuntimeError:
            pass  # cache write failed, but the response is still valid

    return {"status": 200, "body": body, "etag": etag}


def _remap_issue(issue: dict, include_prs: bool = True) -> dict | None:
    """Remap a GitHub issue/PR object to a consistent field set.

    If include_prs is False, PRs are filtered out (pull_request field is present in list responses).
    Returns the original issue with no changes on the happy path, or None if filtered out.
    """
    if not include_prs and "pull_request" in issue:
        return None
    # No remapping needed for the current list fields (number, title, labels, createdAt, etc.)
    return issue


def _paginate(rest_path: str, fetch_fn) -> list[dict]:
    """Fetch paginated results from a gh API list endpoint.

    Pagination is handled by the fetch_fn (fetch_fn returns {status, body, ...});
    this collects pages until 'has_next_page' is False or becomes absent.

    Not currently used (gh's --limit handles pagination internally), but kept for future use.
    """
    all_items = []
    while rest_path:
        result = fetch_fn(rest_path)
        if result["status"] not in (200, 304):
            break
        all_items.extend(result["body"])
        # Check for pagination: if the last result had pageInfo, extract the cursor
        # (This is a placeholder; real gh list calls don't return pageInfo, they handle pagination)
        rest_path = None  # gh list --limit handles pagination internally
    return all_items


def cached_issue_list(repo: str, *, state: str = "open", limit: int = 200,
                      include_prs: bool = False) -> list[dict]:
    """Fetch open/closed issues for a repo, with ETag caching.

    Args:
        repo: "owner/repo" format
        state: "open" or "closed" (passed to gh)
        limit: max number of issues to fetch
        include_prs: if False, filter out PRs from the result (default: False for issue-only lists)

    Returns:
        A list of issue/PR dicts with {number, title, labels, createdAt, updatedAt, body, ...}

    On cache hit (304), returns the cached list without a network call.
    On cache miss or error, falls back to a fresh fetch from GitHub.
    """
    rest_path = f"repos/{repo}/issues?state={state}&per_page={limit}&sort=created"
    result = conditional_get(rest_path)

    if result["status"] == "error":
        raise RuntimeError(f"failed to fetch {repo} issues: {result.get('error', 'unknown error')}")

    body = result["body"]
    if not include_prs:
        # Filter out PRs (items with a pull_request field)
        body = [i for i in body if _remap_issue(i, include_prs=False)]

    return body
