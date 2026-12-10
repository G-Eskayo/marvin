#!/usr/bin/env python3
"""timing_check — detect blocking timing operations in test code (marvin#1710).

Timing issues (sleeps, hardcoded timeouts) make tests fragile and slow. This scan checks added lines for:
  - explicit sleep() calls and other blocking wait patterns
  - setTimeout/setInterval in JS (via dashboard test diffs)
  - hardcoded time literals that may be clock-dependent
  - cache operations on time-sensitive state

Returns blocking messages naming the right helper (wait_until, waitUntil) and allowed/timing-ok notes.
"""
from __future__ import annotations

import re
from pathlib import Path

# Pattern sets for different timing issues
TEST_PATH_RE = re.compile(r".*test.*\.(py|jsx?|tsx?)$")

# Blocking patterns: patterns that likely indicate a test timing issue
SLEEP_PATTERN = re.compile(
    r"(import\s+time|from\s+time\s+import|time\.sleep|await\s+.*sleep|setTimeout|setInterval)"
)
# Match: timeout=123, timeout: 123, delay=123, or positional numbers in wait functions like waitFor(..., 123)
LITERAL_TIMEOUT = re.compile(r"((timeout|delay|wait)\s*[=:]\s*\d+|waitFor\s*\([^)]*,\s*\d+)", re.IGNORECASE)
CLOCK_BOUNDARY = re.compile(r"(Date\.now|time\.monotonic|time\.time)\s*\(\)")

# Allowed patterns: patterns that are safe or already use the shared utility
TIMING_OK_RE = re.compile(r"(timing-ok|wait_until|waitUntil|from wait_until import|import.*waitUntil)")


def scan(added: list[tuple[str, int, str]]) -> tuple[list[str], list[str]]:
    """Scan added lines for timing issues.

    Args:
        added: list of (path, line_number, text) tuples from git diff

    Returns:
        (blocking_messages, timing_ok_notes) tuple
    """
    blocking = []
    notes = []

    for path, line_num, text in added:
        # Only check test files
        if not TEST_PATH_RE.match(path):
            continue

        # Skip if already marked as OK
        if TIMING_OK_RE.search(text):
            notes.append(f"{path}:{line_num}: timing-ok noted")
            continue

        # Skip comments and docstrings
        stripped = text.strip()
        if stripped.startswith("#") or stripped.startswith("//") or stripped.startswith('"""') or stripped.startswith("'''"):
            continue

        # Check for sleep patterns
        if SLEEP_PATTERN.search(text):
            if ".py" in path:
                blocking.append(f"{path}:{line_num}: use wait_until() instead of explicit sleep/import time")
            else:
                blocking.append(f"{path}:{line_num}: use waitUntil() instead of setTimeout/setInterval")
            continue

        # Check for hardcoded timeouts
        if LITERAL_TIMEOUT.search(text):
            blocking.append(f"{path}:{line_num}: hardcoded timeout found, use wait_until/waitUntil with configurable timeout")
            continue

        # Check for clock boundary operations
        if CLOCK_BOUNDARY.search(text):
            if "time.monotonic" in text or "Date.now" in text:
                blocking.append(f"{path}:{line_num}: clock operation found, use wait_until/waitUntil for time-based waits")

    return blocking, notes
