#!/usr/bin/env python3
"""The environment for a gh call made outside an interactive login (marvin#866).

In an ssh or launchd shell the macOS keychain is locked, so `gh` has no login and answers `HTTP 401: Requires
authentication`. The builders' wrapper (task_dispatch._build_wrapper_script) has long exported GH_TOKEN from
~/.claude/.gh-token for this; the disk cleanup never did, so after every merge each worktree was kept as "could not
check GitHub" (31 on the Mac mini, 90 on the MacBook, 2026-10-30) and the disk filled.

    env()                 os.environ plus GH_TOKEN from the token file when it exists and isn't empty; an explicit
                          GH_TOKEN is never overridden, and with no file the environment is returned unchanged.
    run(args, check=...)  subprocess.run with that env; a failure raises GhError with a plain reason: no token at all,
                          GitHub refusing the saved token (expired or revoked), or gh's own message.

    mark_background()     tag this process's gh calls as background for the gh gate (bin/gh, priority_of) unless the
                          caller already chose: MARVIN_GH_PRIORITY=interactive or background is kept, anything else
                          (unset, empty, junk) becomes background. Children inherit it. Called first under
                          `if __name__ == "__main__"` in the scan, queue and status scripts, never at import, so a
                          click path that imports them stays interactive (marvin#1463: on 2026-12-02 the Mini's scan
                          made 577 "interactive" calls in 10 min and skipped the gate's spacing and 20% reserve).
    background_env(base)  a copy of `base` (default os.environ) with the same rule applied, for subprocess env=.

The token itself is never logged, printed or put in a reason: anything gh echoes back is redacted.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

DEFAULT_TOKEN_FILE = Path.home() / ".claude" / ".gh-token"
TOKEN_FILE = DEFAULT_TOKEN_FILE   # the seam tests point at a temp file (lib/tests/conftest.py)
DEFAULT_TIMEOUT_S = 60
_REFUSED = ("401", "bad credentials", "requires authentication", "authentication failed")


PRIORITY_VAR = "MARVIN_GH_PRIORITY"
_PRIORITIES = ("background", "interactive")


def mark_background(environ: dict | None = None) -> str:
    """Set MARVIN_GH_PRIORITY=background unless an explicit, valid choice is already there; return the value."""
    e = os.environ if environ is None else environ
    if e.get(PRIORITY_VAR) not in _PRIORITIES:
        e[PRIORITY_VAR] = "background"
    return e[PRIORITY_VAR]


def background_env(base: dict | None = None) -> dict:
    """A copy of `base` (default os.environ) marked background by the same rule; `base` is never changed."""
    e = dict(os.environ if base is None else base)
    mark_background(e)
    return e


class GhError(RuntimeError):
    """A gh call that failed, with a reason a person can act on (never the token)."""


def _read_token(token_file: Path | None) -> str:
    try:
        return Path(token_file or TOKEN_FILE).read_text().strip()
    except (OSError, UnicodeDecodeError):
        return ""


def env(token_file: Path | None = None, base: dict | None = None) -> dict:
    e = dict(os.environ if base is None else base)
    if e.get("GH_TOKEN"):
        return e
    tok = _read_token(token_file)
    if tok:
        e["GH_TOKEN"] = tok
    return e


def _redact(text: str, e: dict) -> str:
    tok = e.get("GH_TOKEN")
    return text.replace(tok, "[token]") if tok else text


def explain(stderr: str, e: dict) -> str:
    """Why a gh call failed, in plain words, for a log line or a "kept" reason."""
    said = _redact(" ".join(str(stderr or "").split()), e)[:200] or "no output"
    if not e.get("GH_TOKEN"):
        return (f"no GitHub token for this shell (the keychain is locked outside an interactive login and "
                f"~/.claude/.gh-token is missing or empty), so nothing was checked: {said}")
    if any(k in said.lower() for k in _REFUSED):
        return (f"GitHub refused the saved token (GH_TOKEN / ~/.claude/.gh-token; expired or revoked?), so nothing "
                f"was checked; replace the token: {said}")
    return said


def run(args: list[str], *, check: bool = True, timeout: float = DEFAULT_TIMEOUT_S,
        token_file: Path | None = None) -> subprocess.CompletedProcess:
    e = env(token_file)
    try:
        r = subprocess.run(args, capture_output=True, text=True, env=e, timeout=timeout)
    except FileNotFoundError as exc:
        raise GhError(f"gh is not installed or not on PATH ({args[0]}): {exc.strerror}") from None
    except subprocess.TimeoutExpired:
        raise GhError(f"gh did not answer within {int(timeout)} s") from None
    if check and r.returncode != 0:
        raise GhError(explain(r.stderr or r.stdout, e))
    if r.returncode != 0:
        r.stderr = _redact(r.stderr or "", e)
    return r


def has_workflow_scope(auth_status: str | None = None, run=subprocess.run) -> bool:
    """Check if gh token has workflow scope. Returns False if scope is missing or unparseable.

    Checks both stdout and stderr since gh 2.40+ prints to stdout.
    Parses lines like "  - Token scopes: 'repo', 'workflow'" and strips the leading "- ".
    Uses the shared pipeline token when no auth_status is provided.
    """
    try:
        if auth_status is None:
            # Use gh_env.run() to get the shared pipeline token environment
            e = env()
            result = run(
                ["gh", "auth", "status"],
                capture_output=True, text=True, timeout=DEFAULT_TIMEOUT_S, env=e
            )
            # Check both stdout and stderr; gh 2.40+ prints to stdout
            auth_status = (result.stdout or "") + (result.stderr or "")
        if not auth_status:
            return False
        for line in auth_status.split("\n"):
            # Strip leading whitespace and "- " prefix (from gh 2.40+ output format)
            stripped_line = line.strip()
            if stripped_line.startswith("- "):
                stripped_line = stripped_line[2:].strip()
            if stripped_line.startswith("Token scopes:"):
                scopes_part = stripped_line.split(":", 1)[1].strip().strip("'\"")
                scopes = [s.strip().strip("'\"") for s in scopes_part.split(",")]
                return "workflow" in scopes
        return False
    except Exception:
        return False
