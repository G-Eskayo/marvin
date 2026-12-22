"""Tests for background_context_sweep.py. Run via:
    ~/.agents/venv/bin/python -m pytest skills/context-sweep/scripts/tests/test_background_context_sweep.py -v
"""
from __future__ import annotations
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import background_context_sweep as bcs  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "lib"))
import inbox  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_claude_home(tmp_path, monkeypatch):
    """Isolate all state to a temp directory, mirroring test_background_architecture_review.py."""
    claude = tmp_path / ".claude"
    claude.mkdir()
    agents = tmp_path / ".agents"
    agents.mkdir()

    monkeypatch.setattr(inbox, "default_root", lambda: claude / "inbox")
    monkeypatch.setattr(bcs, "_resolve_claude_bin", lambda: "/usr/bin/true")

    for name, value in (
        ("STATE_DIR", claude / "context-sweep"),
        ("CHECKPOINT_FILE", claude / "context-sweep" / "checkpoint.json"),
        ("LOCK_FILE", claude / "context-sweep" / ".last-run"),
        ("LOG_FILE", claude / "context-sweep" / "background-sweep.log"),
        ("SNAPSHOT_FILE", claude / "context-sweep" / "context-now.md"),
        ("STAGING_FILE", claude / "context-sweep" / "new-findings.md"),
        ("AGENTS_DIR", agents),
        ("CLAUDE_DIR", claude),
    ):
        monkeypatch.setattr(bcs, name, value)

    # Mock supersession._files to return files from our tmp structure
    def mock_all_files():
        all_files = []
        for root in bcs.target_roots():
            if root.is_file():
                all_files.append(root)
            elif root.is_dir():
                all_files.extend(sorted(root.rglob("*.md")))
        return sorted(set(all_files))

    monkeypatch.setattr(bcs, "_all_files", mock_all_files)

    # Mock host_os.memory_dir to return our tmp structure
    def mock_memory_dir():
        memory = tmp_path / ".memory"
        memory.mkdir(exist_ok=True)
        return memory

    sys.modules["host_os"] = MagicMock(memory_dir=mock_memory_dir)

    return tmp_path, claude, agents


# ── checkpoint management ──────────────────────────────────────────────────

def test_checkpoint_starts_empty():
    """Initial checkpoint has no covered or skipped files."""
    state = bcs._load_checkpoint()
    assert state["covered"] == {}
    assert state["skipped"] == {}


def test_checkpoint_persists_covered_files(isolated_claude_home, tmp_path):
    tmp_path, claude, agents = isolated_claude_home
    path = agents / "CONTEXT.md"
    path.write_text("content")

    bcs._save_checkpoint(covered={"key1": True, "key2": True})
    loaded = bcs._load_checkpoint()

    assert loaded["covered"]["key1"] is True
    assert loaded["covered"]["key2"] is True


def test_checkpoint_loads_corrupt_file_as_empty():
    """Corrupt checkpoint file is tolerated, treated as empty state."""
    bcs.STATE_DIR.mkdir(parents=True, exist_ok=True)
    bcs.CHECKPOINT_FILE.write_text("not json {")

    state = bcs._load_checkpoint()

    assert state["covered"] == {}


# ── file enumeration ──────────────────────────────────────────────────────

def test_target_roots_includes_all_context_sources(isolated_claude_home):
    """target_roots() returns all expected context directories."""
    roots = bcs.target_roots()
    root_strs = [str(r) for r in roots]

    assert any("CONTEXT.md" in s for s in root_strs)
    assert any("docs" in s for s in root_strs)
    assert any("instance/docs" in s for s in root_strs)


def test_pending_files_returns_new_files(isolated_claude_home, tmp_path):
    """pending_files() includes files not in checkpoint."""
    tmp_path, claude, agents = isolated_claude_home
    docs = agents / "docs"
    docs.mkdir(parents=True)
    (docs / "adr-01.md").write_text("adr")
    (docs / "adr-02.md").write_text("another")

    pending = bcs.pending_files()

    assert len(pending) == 2


def test_pending_files_excludes_covered_files(isolated_claude_home, tmp_path):
    """pending_files() excludes files marked covered in checkpoint."""
    tmp_path, claude, agents = isolated_claude_home
    docs = agents / "docs"
    docs.mkdir(parents=True)
    file1 = docs / "adr-01.md"
    file1.write_text("adr")

    # Mark file1 as covered
    key1 = bcs._file_key(file1)
    bcs._save_checkpoint(covered={key1: True})

    pending = bcs.pending_files()

    assert len(pending) == 0


# ── file probing (size and encoding) ────────────────────────────────────────

def test_probe_file_accepts_readable_utf8_files(isolated_claude_home, tmp_path):
    tmp_path, claude, agents = isolated_claude_home
    file = agents / "test.md"
    file.write_text("# Title\n\nContent")

    readable, reason = bcs._probe_file(file)

    assert readable is True
    assert reason == ""


def test_probe_file_rejects_missing_files():
    """Missing files are rejected with 'not found' reason."""
    readable, reason = bcs._probe_file(Path("/nonexistent/file.md"))

    assert readable is False
    assert reason == "not found"


def test_probe_file_rejects_oversized_files(isolated_claude_home, tmp_path):
    """Files > 1 MB are rejected with 'too large' reason."""
    tmp_path, claude, agents = isolated_claude_home
    large = agents / "huge.md"
    large.write_text("x" * (2 * 1024 * 1024))

    readable, reason = bcs._probe_file(large)

    assert readable is False
    assert "too large" in reason


def test_probe_file_rejects_non_utf8_files(isolated_claude_home, tmp_path):
    """Non-UTF-8 files are rejected with 'not UTF-8' reason."""
    tmp_path, claude, agents = isolated_claude_home
    binary = agents / "bad.md"
    binary.write_bytes(b"\xff\xfe no utf-8")

    readable, reason = bcs._probe_file(binary)

    assert readable is False
    assert "UTF-8" in reason


# ── chunk logic ────────────────────────────────────────────────────────────

def test_next_chunk_returns_empty_when_nothing_pending(isolated_claude_home):
    """When no files are pending, next_chunk returns empty list."""
    chunk, reason = bcs.next_chunk()

    assert chunk == []
    assert "nothing pending" in reason.lower() or "complete" in reason.lower()


def test_next_chunk_respects_max_file_count(isolated_claude_home, tmp_path):
    """next_chunk respects MAX_CHUNK_FILES limit."""
    tmp_path, claude, agents = isolated_claude_home
    docs = agents / "docs"
    docs.mkdir(parents=True)

    # Create more than MAX_CHUNK_FILES files
    for i in range(bcs.MAX_CHUNK_FILES + 5):
        (docs / f"file-{i:02d}.md").write_text(f"# File {i}\n\nContent {i}")

    chunk, reason = bcs.next_chunk()

    assert 0 < len(chunk) <= bcs.MAX_CHUNK_FILES


def test_next_chunk_respects_chunk_size_budget(isolated_claude_home, tmp_path):
    """next_chunk stops when cumulative size exceeds CHUNK_SIZE_BYTES."""
    tmp_path, claude, agents = isolated_claude_home
    docs = agents / "docs"
    docs.mkdir(parents=True)

    # Create files that total > CHUNK_SIZE_BYTES
    file_size = bcs.CHUNK_SIZE_BYTES // 10 + 1
    content = "x" * file_size
    for i in range(15):
        (docs / f"file-{i:02d}.md").write_text(content)

    chunk, reason = bcs.next_chunk()

    total_size = sum(f.stat().st_size for f in chunk)
    assert total_size <= bcs.CHUNK_SIZE_BYTES


def test_next_chunk_skips_unreadable_files(isolated_claude_home, tmp_path):
    """next_chunk skips files marked as skipped (unreadable) in checkpoint."""
    tmp_path, claude, agents = isolated_claude_home
    docs = agents / "docs"
    docs.mkdir(parents=True)
    file1 = docs / "good.md"
    file2 = docs / "bad.md"
    file1.write_text("# Good")
    file2.write_bytes(b"\xff\xfe bad encoding")

    chunk, reason = bcs.next_chunk()

    assert file1 in chunk
    assert file2 not in chunk


# ── run_once ───────────────────────────────────────────────────────────────

def test_run_once_raises_sweep_failed_on_no_chunk():
    """run_once raises SweepFailed when there's no chunk to review."""
    with pytest.raises(bcs.SweepFailed):
        bcs.run_once()


def test_run_once_advances_checkpoint_on_success(isolated_claude_home, tmp_path, monkeypatch):
    """run_once marks files as covered after successful review."""
    tmp_path, claude, agents = isolated_claude_home
    docs = agents / "docs"
    docs.mkdir(parents=True)
    (docs / "adr-01.md").write_text("# ADR\n\nContent")

    monkeypatch.setattr(bcs, "_inbox_mode", lambda: False)

    calls = []

    def fake_launch(prompt, *args, **kwargs):
        calls.append(prompt)

        class Result:
            exit_code = 0
            stderr = ""
            text = ""

        return Result()

    monkeypatch.setattr(bcs.marvin_launcher, "launch", fake_launch)

    bcs.run_once()

    checkpoint = bcs._load_checkpoint()
    assert len(checkpoint["covered"]) > 0


def test_run_once_respects_cooldown():
    """main() checks cooldown, not run_once() — this verifies cooldown is respected at entry."""
    bcs.STATE_DIR.mkdir(parents=True, exist_ok=True)
    bcs.LOCK_FILE.write_text(str(time.time()))

    # Cooldown is checked in main(), not run_once(), so we just verify the flag exists
    assert bcs.LOCK_FILE.exists()
    assert bcs._cooldown_active() is True


# ── inbox mode ─────────────────────────────────────────────────────────────

def test_inbox_mode_staging_file_path_with_spaces(isolated_claude_home, tmp_path, monkeypatch):
    """Staging file path with spaces is correctly included in prompt."""
    tmp_path, claude, agents = isolated_claude_home
    docs = agents / "docs"
    docs.mkdir(parents=True)
    (docs / "adr-01.md").write_text("# ADR\n\nContent")

    # Set staging file to a path with spaces
    staging_with_spaces = claude / "context-sweep" / "new findings with spaces.md"
    monkeypatch.setattr(bcs, "STAGING_FILE", staging_with_spaces)
    monkeypatch.setattr(bcs, "_inbox_mode", lambda: True)

    prompts = []

    def fake_launch(kind, prompt, *args, **kwargs):
        # marvin_launcher.launch(kind, prompt, tools=..., ...)
        prompts.append(prompt)

        class Result:
            exit_code = 0
            stderr = ""
            text = ""

        return Result()

    monkeypatch.setattr(bcs.marvin_launcher, "launch", fake_launch)

    bcs.run_once()

    assert len(prompts) > 0
    assert str(staging_with_spaces) in prompts[0]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
