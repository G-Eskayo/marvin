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
    """Follow a transcript file, yielding rendered lines until result or status changes.

    Waits up to max_wait seconds for the file to appear. Yields rendered lines as the file grows.
    Stops when a 'result' event renders or status_fn() returns something other than 'running'.

    Handles incomplete lines (no trailing newline) by tracking them and re-reading once complete.
    """
    path = Path(path)
    deadline = time.time() + max_wait

    while time.time() < deadline:
        if path.exists():
            break
        time.sleep(poll_interval)
    else:
        return

    offset = 0
    no_data_cycles = 0
    partial_line = ""

    while True:
        if status_fn() != "running":
            break

        try:
            with open(path) as f:
                f.seek(offset)
                lines = f.readlines()
                new_offset = f.tell()
        except OSError as e:
            # Real file I/O errors (permissions, file deleted) should end the follow
            return

        if not lines:
            # No new data: check for giving up after a long pause
            no_data_cycles += 1
            # Allow up to 10 seconds of silence (100 cycles * 0.1s) before giving up
            if no_data_cycles > 100:
                break
            time.sleep(poll_interval)
            continue

        no_data_cycles = 0

        # Process lines, tracking incomplete final line
        for i, line in enumerate(lines):
            is_last = (i == len(lines) - 1)

            # If it's the last line and has no newline, it's incomplete: save it for next read
            if is_last and line and not line.endswith("\n"):
                partial_line = line
                # Don't advance offset past this incomplete line
                # Seek back to where this line started
                offset = new_offset - len(line.encode("utf-8"))
                break

            # This line is complete (either not last, or ends with newline)
            if partial_line:
                # Prepend the saved partial line
                line = partial_line + line
                partial_line = ""

            rendered = render_line(line.rstrip("\n"))
            if rendered:
                yield rendered
                # Stop only on explicit result event, not on any text containing "done"
                if data := _parse_event(line.rstrip("\n")):
                    if data.get("type") == "result" or data.get("event") == "result":
                        return

            offset = new_offset

        time.sleep(poll_interval)


def main(argv: list[str]) -> int:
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

    for line in follow(transcript_path, status_fn=status_fn):
        print(line)

    # Pane closes cleanly when follow() completes
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
