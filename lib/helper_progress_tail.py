#!/usr/bin/env python3
"""Follow a helper's transcript file and render progress lines (marvin#1077).

Waits for a transcript file to appear, then yields rendered lines as it grows.
Stops when a "result" line is found or status_fn() says the run is no longer "running".

Rendered lines follow the convention:
  💬 for tool_use/step lines
  🔧 for assistant messages
  ✅ for result lines

Usage:
  python lib/helper_progress_tail.py <transcript_path> <job_doc_path>

Environment:
  WEZTERM_PANE and WEZTERM_UNIX_SOCKET for WezTerm integration.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Callable, Generator


def _parse_event(raw: str) -> dict | None:
    """Parse a JSONL line to a dict, or None if unparseable."""
    if not raw.strip():
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (json.JSONDecodeError, ValueError):
        return None


def render_line(raw: str) -> str | None:
    """Parse a JSONL line and render it as a single-line status (or None if unparseable/non-status).

    Handles Claude Code transcript format: {"type": "assistant"|"user"|..., "message": {...}}
    and old format with top-level "event" field.
    Returns None for lines that aren't status-worthy (non-JSON, non-status events).
    """
    if not raw.strip():
        return None

    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    # Claude Code format: type + message with content array
    msg_type = data.get("type")
    if msg_type == "assistant":
        return "🔧 assistant"
    elif msg_type == "user":
        return "💬 user"
    elif msg_type == "result":
        return "✅ result"

    # Legacy format with top-level event field
    event = data.get("event")
    if event == "tool_use":
        tool = data.get("tool", "?")
        return f"💬 {tool}"
    elif event == "step":
        step = data.get("step", "?")
        return f"💬 {step}"
    elif event == "assistant":
        return "🔧 thinking"
    elif event == "result":
        return "✅ done"

    return None


def follow(
    path: Path | str,
    status_fn: Callable[[], str] = lambda: "running",
    poll_interval: float = 0.1,
    max_wait: float = 60.0,
) -> Generator[str, None, None]:
    """Follow a transcript file, yielding rendered lines until a result line or the run ends.

    Waits up to max_wait seconds for the file to appear. A quiet stretch never stops it: a helper can be silent for
    minutes inside a long tool call, so only status_fn (the run log) or a result line ends the follow. When the run
    ends, whatever was written up to then is still read and shown.

    Reads bytes from an offset and keeps an unfinished last line in a buffer, never re-reading it: a line flushed in
    two parts comes through once and whole."""
    path = Path(path)
    deadline = time.time() + max_wait
    while not path.exists():
        if time.time() >= deadline:
            return
        time.sleep(poll_interval)

    offset = 0
    buf = b""
    while True:
        ended = status_fn() != "running"      # read once more after the end, so the last writes are shown
        try:
            with open(path, "rb") as f:
                f.seek(offset)
                chunk = f.read()
        except OSError:
            return
        offset += len(chunk)
        buf += chunk
        *complete, buf = buf.split(b"\n")
        for raw in complete:
            line = raw.decode("utf-8", errors="replace")
            rendered = render_line(line)
            if rendered:
                yield rendered
            data = _parse_event(line)
            if data and (data.get("type") == "result" or data.get("event") == "result"):
                return
        if ended:
            return
        if not chunk:
            time.sleep(poll_interval)


def _interactive_shell() -> int:
    """Hand the pane to a login shell, so its last lines stay readable (same as helper_tab's wrapper)."""
    import os
    import subprocess
    print("\nType 'exit' to close this pane.", flush=True)
    return subprocess.run([os.environ.get("SHELL") or "zsh", "-l"]).returncode


def main(argv: list[str], shell: Callable[[], int] = _interactive_shell, max_wait: float = 60.0) -> int:
    """CLI entry point: follow a transcript until the helper completes.

    If a job_doc_path is provided, use it to check the helper's status and stop tailing
    when the run is no longer "running" (passed, failed, or stale).
    """
    if len(argv) < 1:
        print("Usage: helper_progress_tail.py <transcript_path> [job_doc_path]")
        return 1

    transcript_path = Path(argv[0])
    job_doc_path = Path(argv[1]) if len(argv) > 1 else None

    # Build status function that checks the job doc if available
    def status_fn():
        if not job_doc_path or not job_doc_path.exists():
            return "running"
        try:
            doc = json.loads(job_doc_path.read_text())
            run = (doc.get("runs") or [{}])[-1]
            status = run.get("status", "running")
            # Map to the expected "running" state; anything else stops the follow
            return "running" if status == "running" else "done"
        except (OSError, ValueError):
            return "running"

    shown = 0
    for line in follow(transcript_path, status_fn=status_fn, max_wait=max_wait):
        print(line, flush=True)
        shown += 1
    if not shown:
        print(f"Nothing to show yet: {transcript_path} {'has no progress lines' if transcript_path.exists() else 'never appeared'}.")
    shell()   # the pane stays open with its last lines on screen until it's closed
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
