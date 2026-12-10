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


def test_follow_handles_missing_file_gracefully(tmp_path):
    """follow times out gracefully if file never appears."""
    transcript = tmp_path / "never_appears.jsonl"
    lines = list(hpt.follow(transcript, max_wait=0.1))
    assert len(lines) == 0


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


# ── review findings (marvin#1077 draft) ──

def _follow_in_thread(path, status_fn, **kw):
    import threading
    lines = []
    t = threading.Thread(target=lambda: lines.extend(hpt.follow(path, status_fn, **kw)), daemon=True)
    t.start()
    return t, lines


def test_a_line_flushed_in_two_parts_comes_through_once_and_whole(tmp_path):
    transcript = tmp_path / "t.jsonl"
    first = json.dumps({"event": "tool_use", "tool": "Read"}) + "\n"
    result = json.dumps({"event": "result"})
    transcript.write_text(first + result[:7])                       # the result line is half written
    t, lines = _follow_in_thread(transcript, lambda: "running", poll_interval=0.01, max_wait=1.0)
    time.sleep(0.15)
    with open(transcript, "a") as f:
        f.write(result[7:] + "\n")                                 # ...and finished in a second flush
    t.join(timeout=2)
    assert not t.is_alive()
    assert lines == ["💬 Read", "✅ done"]


def test_a_long_silence_never_stops_a_running_helper(tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(json.dumps({"event": "tool_use", "tool": "Bash"}) + "\n")
    t, lines = _follow_in_thread(transcript, lambda: "running", poll_interval=0.001, max_wait=1.0)
    time.sleep(0.6)                                                # hundreds of empty polls: the old code gave up at 100
    assert t.is_alive(), "follow stopped during a quiet stretch while the helper was still running"
    with open(transcript, "a") as f:
        f.write(json.dumps({"event": "result"}) + "\n")
    t.join(timeout=2)
    assert lines[-1] == "✅ done"


def test_follow_stops_when_the_run_ends_and_keeps_what_was_written_before(tmp_path):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(json.dumps({"event": "tool_use", "tool": "A"}) + "\n")
    status = {"v": "running"}
    t, lines = _follow_in_thread(transcript, lambda: status["v"], poll_interval=0.02, max_wait=1.0)
    time.sleep(0.1)
    with open(transcript, "a") as f:
        f.write(json.dumps({"event": "tool_use", "tool": "B"}) + "\n")
    status["v"] = "done"                                           # ended right after its last write
    t.join(timeout=2)
    assert not t.is_alive()
    assert lines == ["💬 A", "💬 B"]


def test_main_hands_the_pane_to_a_shell_after_the_run(tmp_path, capsys):
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(json.dumps({"event": "result"}) + "\n")
    shells = []
    assert hpt.main([str(transcript)], shell=lambda: shells.append(1) or 0) == 0
    assert shells == [1] and "✅" in capsys.readouterr().out


def test_main_hands_off_even_when_the_transcript_never_appears(tmp_path, capsys):
    shells = []
    hpt.main([str(tmp_path / "never.jsonl")], shell=lambda: shells.append(1) or 0, max_wait=0.05)
    assert shells == [1]
    assert capsys.readouterr().out.strip(), "says why there's nothing to show"
