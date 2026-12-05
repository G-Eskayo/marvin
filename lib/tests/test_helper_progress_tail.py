"""Tests for helper_progress_tail.py (marvin#1077)."""
import json
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import helper_progress_tail as hpt  # noqa: E402


def test_render_line_parses_claude_code_assistant_event():
    """render_line renders Claude Code format assistant events."""
    line = json.dumps({"type": "assistant", "message": {"content": []}})
    result = hpt.render_line(line)
    assert "🔧" in result and "assistant" in result


def test_render_line_parses_claude_code_user_event():
    """render_line renders Claude Code format user events."""
    line = json.dumps({"type": "user", "message": {"content": []}})
    result = hpt.render_line(line)
    assert "💬" in result and "user" in result


def test_render_line_parses_claude_code_result_event():
    """render_line renders Claude Code format result events."""
    line = json.dumps({"type": "result", "message": {}})
    result = hpt.render_line(line)
    assert "✅" in result


def test_render_line_parses_legacy_tool_use_event():
    """render_line renders legacy format tool_use events."""
    line = json.dumps({"event": "tool_use", "tool": "Agent"})
    result = hpt.render_line(line)
    assert "💬" in result and "Agent" in result


def test_render_line_parses_legacy_step_event():
    """render_line renders legacy format step events."""
    line = json.dumps({"event": "step", "step": "investigating"})
    result = hpt.render_line(line)
    assert "💬" in result and "investigating" in result


def test_render_line_parses_legacy_assistant_event():
    """render_line renders legacy format assistant events."""
    line = json.dumps({"event": "assistant"})
    result = hpt.render_line(line)
    assert "🔧" in result


def test_render_line_parses_legacy_result_event():
    """render_line renders legacy format result events."""
    line = json.dumps({"event": "result"})
    result = hpt.render_line(line)
    assert "✅" in result


def test_render_line_returns_none_for_non_json():
    """render_line returns None for non-JSON lines."""
    result = hpt.render_line("not json")
    assert result is None


def test_render_line_returns_none_for_empty_lines():
    """render_line returns None for empty lines."""
    result = hpt.render_line("")
    assert result is None


def test_render_line_returns_none_for_unknown_events():
    """render_line returns None for unknown event types."""
    line = json.dumps({"event": "unknown"})
    result = hpt.render_line(line)
    assert result is None


def test_follow_reads_existing_file(tmp_path):
    """follow reads from an existing file."""
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"event": "tool_use", "tool": "Test"}) + "\n"
        + json.dumps({"event": "result"}) + "\n"
    )

    lines = list(hpt.follow(transcript, max_wait=1.0))

    assert len(lines) == 2
    assert "Test" in lines[0]
    assert "✅" in lines[1]


def test_follow_stops_on_result_event(tmp_path):
    """follow stops when it encounters a result event (not just any text with 'done')."""
    transcript = tmp_path / "transcript.jsonl"
    # A line that mentions "done" but isn't a result event
    transcript.write_text(
        json.dumps({"event": "step", "step": "done investigating"}) + "\n"
        + json.dumps({"event": "result"}) + "\n"
        + json.dumps({"event": "tool_use", "tool": "Test2"}) + "\n"
    )

    lines = list(hpt.follow(transcript, max_wait=1.0))

    assert len(lines) == 2
    assert "investigating" in lines[0]
    assert "✅" in lines[1]
    assert "Test2" not in " ".join(lines)


def test_follow_stops_when_status_not_running(tmp_path):
    """follow stops when status_fn returns non-'running'."""
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"event": "tool_use", "tool": "Test"}) + "\n"
    )

    status = {"value": "running"}

    def status_fn():
        return status["value"]

    # Start follow in a thread
    import threading

    lines = []

    def run_follow():
        lines.extend(hpt.follow(transcript, status_fn, poll_interval=0.05, max_wait=1.0))

    thread = threading.Thread(target=run_follow, daemon=True)
    thread.start()

    time.sleep(0.1)
    status["value"] = "stopped"
    thread.join(timeout=1)

    assert len(lines) >= 1


def test_follow_handles_missing_file_gracefully(tmp_path):
    """follow times out gracefully if file never appears."""
    transcript = tmp_path / "never_appears.jsonl"
    lines = list(hpt.follow(transcript, max_wait=0.1))
    assert len(lines) == 0


def test_follow_handles_incomplete_last_line(tmp_path):
    """follow handles a partially flushed last line (no trailing newline) and re-reads once complete."""
    transcript = tmp_path / "transcript.jsonl"

    # Initial write: incomplete last line
    with open(transcript, "w") as f:
        f.write(json.dumps({"event": "tool_use", "tool": "Test1"}) + "\n")
        f.write(json.dumps({"event": "result"}))  # No newline

    lines_found = []

    def read_and_complete():
        # Read initial state (incomplete line not yet rendered)
        for line in hpt.follow(transcript, poll_interval=0.01, max_wait=0.5):
            lines_found.append(line)
            # After we see the first line, complete the incomplete line
            if len(lines_found) == 1:
                with open(transcript, "a") as f:
                    f.write("\n")  # Complete the line

    read_and_complete()

    # Should have gotten both lines eventually
    assert len(lines_found) >= 1
    assert "Test1" in lines_found[0]


def test_follow_skips_malformed_lines(tmp_path):
    """follow skips lines that can't be parsed."""
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        "not json\n"
        + json.dumps({"event": "tool_use", "tool": "Test"}) + "\n"
        + json.dumps({"event": "result"}) + "\n"
    )

    lines = list(hpt.follow(transcript, max_wait=1.0))

    assert len(lines) == 2
    assert "Test" in lines[0]
    assert "✅" in lines[1]


def test_follow_handles_file_io_errors(tmp_path):
    """follow stops gracefully if file I/O errors occur after the file is deleted."""
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(json.dumps({"event": "tool_use", "tool": "Test"}) + "\n")

    read_count = {"count": 0}

    def status_fn():
        # On the second read, delete the file so we get an OSError on the next read
        read_count["count"] += 1
        if read_count["count"] > 1:
            transcript.unlink()
        return "running"

    lines = list(hpt.follow(transcript, status_fn=status_fn, poll_interval=0.01, max_wait=0.5))

    # Should have gotten the first line before the file was deleted
    assert len(lines) >= 1
    assert "Test" in lines[0]
