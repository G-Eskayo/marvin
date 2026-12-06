#!/usr/bin/env python3
"""ETag conditional reads for GitHub issue lists (marvin#1501): an unchanged list costs nothing against the limit.

Each page of `GET repos/{repo}/issues` is saved under ~/.claude/cache/gh-etag/ with its ETag and its Link header. The
next read of that page sends `If-None-Match: <etag>`; GitHub answers 304 Not Modified, which it doesn't count, and the
saved page is used. Every read still runs `gh` (through the gh gate, bin/gh), so gh-calls.jsonl sees each one, and the
gate marks the free ones `"status": 304`.

    cached_issue_list(repo, *, state, limit)   every open (or closed/all) issue, PRs left out, in the shape
                                               `gh issue list --json number,title,labels,createdAt,updatedAt,body` gives
    conditional_get(rest_path, transform)      one page: (body, link header). transform shapes a fresh 200 body before
                                               it is saved, so the saved copy is small and a 304 returns the same shape
    GhListError                                any failure: carries .returncode and .stderr (the gate's exit 75 and
                                               "API rate limit" included) so a caller can tell a deferral from a 502

Rules that keep this honest:
  - A failure always raises. It never returns the saved copy as if GitHub had said "unchanged", and never returns part
    of a list, so a gate deferral or a 502 can't read as "no ready tickets" (marvin#1458).
  - The real gh exits 1 on a 304 (like any status above 299) and prints `gh: HTTP 304`; the status line it prints with
    --include is what decides, not the exit code.
  - A missing, corrupt or hand-edited cache file is a cache miss: a plain read, logged, and the file is rewritten.
  - Writes go to a unique temp file in the same folder, then os.replace, so two processes reading the same list at
    once never leave a torn file. A cache that can't be written is logged; the fresh list is still returned.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402

CACHE_DIR = Path.home() / ".claude" / "cache" / "gh-etag"   # tests point this at a temp folder (lib/tests/conftest.py)
CACHE_VERSION = 1   # bump when the saved shape changes: an older file then reads as a miss, never as the wrong shape
PER_PAGE = 100      # GitHub's REST maximum
LOG_PREFIX = "[gh-etag]"


class GhListError(RuntimeError):
    """A list read that failed. returncode/stderr mirror a CompletedProcess so ticket_pipeline._rate_deferred works."""

    def __init__(self, message: str, returncode: int | None = None, stderr: str = ""):
        super().__init__(message)
        self.returncode = returncode
        self.stderr = stderr or message


def _log(msg: str) -> None:
    print(f"{LOG_PREFIX} {msg}", file=sys.stderr)


def _cache_path(rest_path: str, kind: str = "raw") -> Path:
    key = f"v{CACHE_VERSION}|{kind}|{rest_path}"
    return CACHE_DIR / f"{hashlib.sha1(key.encode()).hexdigest()}.json"


def _read_cache(path: Path) -> dict | None:
    """The saved page, or None when it's missing or not a page this version wrote (logged as a plain read)."""
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        _log(f"no cached copy of {path.name}: plain read")
        return None
    except (OSError, UnicodeDecodeError) as e:
        _log(f"cached copy {path.name} unreadable ({e}): plain read")
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if not (isinstance(data, dict) and data.get("v") == CACHE_VERSION and isinstance(data.get("etag"), str)
            and data["etag"] and isinstance(data.get("body"), list) and isinstance(data.get("link", ""), str)):
        _log(f"cached copy {path.name} unreadable (corrupt or from another version): plain read")
        return None
    return data


def _write_cache(path: Path, etag: str, body: list, fetched_at: str, link: str = "") -> None:
    """Save atomically: a unique temp file in the same folder, then os.replace. Never raises; a failure is logged."""
    tmp = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.stem}.", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"v": CACHE_VERSION, "etag": etag, "link": link, "fetched_at": fetched_at, "body": body}, f)
        os.replace(tmp, path)
        tmp = None
    except OSError as e:
        _log(f"couldn't save {path.name} ({e}); the next read is a plain one")
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _parse_included(out: str) -> tuple[int | None, dict[str, str], str]:
    """`gh api --include` output -> (status, headers with lower-case names, body). Header names are case-insensitive."""
    text = (out or "").replace("\r\n", "\n")
    head, sep, body = text.partition("\n\n")
    lines = head.split("\n")
    m = re.match(r"HTTP/\S+\s+(\d{3})\b", lines[0].strip()) if lines else None
    if not m:  # no status line: gh printed nothing useful
        return None, {}, text
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, colon, value = line.partition(":")
        if colon:
            headers[name.strip().lower()] = value.strip()
    return int(m.group(1)), headers, body


def _next_path(link: str) -> str:
    """The rel="next" URL of a Link header, as a path `gh api` takes (`repositories/1/issues?...&page=2`), or ""."""
    for part in (link or "").split(","):
        url = re.search(r"<([^>]+)>", part)
        if url and re.search(r';\s*rel="?next"?', part, re.IGNORECASE):
            u = urlsplit(url.group(1))
            path = u.path.lstrip("/")
            if path.startswith("api/v3/"):  # GitHub Enterprise
                path = path[len("api/v3/"):]
            return f"{path}?{u.query}" if u.query else path
    return ""


def conditional_get(rest_path: str, transform: Callable[[list], list] | None = None) -> tuple[list, str]:
    """One page: (body, Link header). Sends If-None-Match when a copy is saved; a 304 returns that copy and its Link
    header (so paging carries on past page 1). Anything other than 200/304 raises GhListError and leaves the copy."""
    kind = getattr(transform, "__name__", "raw") if transform else "raw"
    path = _cache_path(rest_path, kind)
    cached = _read_cache(path)
    cmd = ["gh", "api", "--include", rest_path]
    if cached:
        cmd += ["-H", f"If-None-Match: {cached['etag']}"]
    try:
        r = gh_env.run(cmd, check=False)
    except gh_env.GhError as e:
        raise GhListError(f"gh api {rest_path}: {e}") from None
    status, headers, body_text = _parse_included(r.stdout)
    err = (r.stderr or "").strip()
    if status is None and r.returncode != 0 and re.search(r"\bHTTP 304\b", err):
        status = 304
    if status == 304:
        if cached:
            return cached["body"], cached.get("link", "")
        raise GhListError(f"gh api {rest_path}: 304 with no saved copy", r.returncode, err)
    if status != 200:
        said = err.splitlines()[-1] if err else f"exit {r.returncode}"
        raise GhListError(f"gh api {rest_path} failed (HTTP {status or '?'}, exit {r.returncode}): {said}",
                          r.returncode, err)
    try:
        body = json.loads(body_text)
    except ValueError as e:
        raise GhListError(f"gh api {rest_path}: the answer isn't JSON ({e})", r.returncode, err) from None
    if not isinstance(body, list):
        raise GhListError(f"gh api {rest_path}: expected a list, got {type(body).__name__}", r.returncode, err)
    if transform:
        body = transform(body)
    link = headers.get("link", "")
    etag = headers.get("etag", "")
    if etag:
        _write_cache(path, etag, body, datetime.now(timezone.utc).isoformat(), link)
    return body, link


def _remap_issue(issue: dict) -> dict | None:
    """A REST issue -> what `gh issue list --json number,title,labels,createdAt,updatedAt,body` gives; None for a PR.
    These are the only fields ticket_pipeline, ticket_queue, rework_status and ticket_policy read."""
    if "pull_request" in issue:  # REST's /issues list includes pull requests; `gh issue list` doesn't
        return None
    return {
        "number": issue.get("number"),
        "title": issue.get("title") or "",
        "labels": [{"name": l.get("name", "")} if isinstance(l, dict) else {"name": str(l)}
                   for l in issue.get("labels") or []],
        "createdAt": issue.get("created_at"),
        "updatedAt": issue.get("updated_at"),
        "body": issue.get("body") or "",
    }


def issues_only(page: list) -> list:
    """A REST issues page shaped for callers (see _remap_issue): what gets saved and what a 304 returns."""
    return [m for m in (_remap_issue(i) for i in page if isinstance(i, dict)) if m is not None]


def _remap_pr(pr: dict) -> dict | None:
    """A REST PR -> what `gh pr list --json number,title,labels,createdAt,updatedAt` gives (no body for PRs)."""
    return {
        "number": pr.get("number"),
        "title": pr.get("title") or "",
        "labels": [{"name": l.get("name", "")} if isinstance(l, dict) else {"name": str(l)}
                   for l in pr.get("labels") or []],
        "createdAt": pr.get("created_at"),
        "updatedAt": pr.get("updated_at"),
    }


def prs_only(page: list) -> list:
    """A REST PRs page shaped for callers (see _remap_pr): what gets saved and what a 304 returns."""
    return [m for m in (_remap_pr(p) for p in page if isinstance(p, dict)) if m is not None]


def cached_issue_list(repo: str, *, state: str = "open", limit: int = 200) -> list[dict]:
    """Every issue of `repo` in `state` (PRs left out), at most `limit`, newest first like `gh issue list`. One
    conditional read per page of 100; raises GhListError on any failure, never a partial list."""
    out: list[dict] = []
    rest_path = f"repos/{repo}/issues?state={state}&per_page={PER_PAGE}"
    seen: set[str] = set()
    while rest_path and rest_path not in seen and len(out) < limit:
        seen.add(rest_path)
        page, link = conditional_get(rest_path, issues_only)
        out.extend(page)
        rest_path = _next_path(link)
    return out[:limit]


def cached_pr_list(repo: str, *, state: str = "open", limit: int = 200) -> list[dict]:
    """Every PR of `repo` in `state`, at most `limit`, newest first like `gh pr list`. One conditional read per page
    of 100; raises GhListError on any failure, never a partial list."""
    out: list[dict] = []
    rest_path = f"repos/{repo}/pulls?state={state}&per_page={PER_PAGE}"
    seen: set[str] = set()
    while rest_path and rest_path not in seen and len(out) < limit:
        seen.add(rest_path)
        page, link = conditional_get(rest_path, prs_only)
        out.extend(page)
        rest_path = _next_path(link)
    return out[:limit]
