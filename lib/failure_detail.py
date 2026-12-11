"""Why a run failed, and when (marvin#240).

describe(exc): the reason a command failed, from the end of its error output, never its argument list. On #161
(2026-10-07) the final `gh pr create` failed and the stage log recorded the first 300 characters of the command,
cut mid-body; gh's stderr, the actual reason, was nowhere.

StampedStream / stamp_stderr(): each line written to stderr starts with an ISO timestamp, so a job's launchd error
log (ticket-pipeline-error.log) can be matched to the failure it explains. Before, 8 "API rate limit already
exceeded" lines had no time at all.
"""
from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime

MAX_CHARS = 280        # fits the stage log's 300-character detail with its "Unhandled exception: " lead
TAIL_LINES = 4


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def _program(cmd) -> str:
    """The command's first two words (`gh pr`, `git commit`): enough to say what failed, never its arguments."""
    words = cmd.split() if isinstance(cmd, str) else [str(c) for c in (cmd or [])]
    if not words:
        return "command"
    head = [words[0].rsplit("/", 1)[-1][:40]]
    for w in words[1:1 + (2 if head == ["gh"] else 1)]:    # subcommands only: stop at the first flag or free text
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,19}", w):
            break
        head.append(w)
    return " ".join(head)


def _tail(text: str, room: int) -> str:
    lines = [l.rstrip() for l in text.strip().splitlines() if l.strip()]
    out = "\n".join(lines[-TAIL_LINES:])
    return out if len(out) <= room else "…" + out[-(room - 1):]


def describe(exc: BaseException) -> str:
    """One short reason for this exception, at most MAX_CHARS, ending where the real error usually is."""
    if isinstance(exc, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
        lead = f"`{_program(exc.cmd)}` " + (f"exit {exc.returncode}" if isinstance(exc, subprocess.CalledProcessError)
                                            else f"timed out after {exc.timeout:g}s")
        said = _text(exc.stderr).strip() or _text(exc.output).strip()
        if not said:
            return f"{lead}, no error output"[:MAX_CHARS]
        return f"{lead}: " + _tail(said, MAX_CHARS - len(lead) - 2)
    msg = _text(exc).strip()
    name = type(exc).__name__
    if not msg:
        return name
    return f"{name}: " + _tail(msg, MAX_CHARS - len(name) - 2)


class StampedStream:
    """Writes through to `stream`, putting an ISO timestamp at the start of every line."""

    _stamped = True

    def __init__(self, stream):
        self._stream = stream
        self._at_line_start = True

    def write(self, text: str) -> int:
        if not text:
            return 0
        out = []
        for part in text.splitlines(keepends=True):
            if self._at_line_start:
                out.append(datetime.now().astimezone().isoformat(timespec="seconds") + " ")
            out.append(part)
            self._at_line_start = part.endswith("\n")
        self._stream.write("".join(out))
        return len(text)

    def __getattr__(self, name):
        return getattr(self._stream, name)


def stamp_stderr() -> None:
    """Stamp this process's stderr lines, once, unless it's a terminal (a person reading it live)."""
    err = sys.stderr
    if getattr(err, "_stamped", False):
        return
    try:
        if err.isatty():
            return
    except (AttributeError, ValueError):
        pass
    sys.stderr = StampedStream(err)
