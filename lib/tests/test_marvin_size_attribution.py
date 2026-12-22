"""Tests for marvin_size_attribution.py (attribution of disk changes via sweep/sync logs).
Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_marvin_size_attribution.py -v"""
from __future__ import annotations

from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(LIB))

import marvin_size_attribution as msa  # noqa: E402


@pytest.fixture
def sweep_log(tmp_path):
    return tmp_path / "mr-pipeline-sweep.md"


@pytest.fixture
def sync_log(tmp_path):
    return tmp_path / "sync-log.md"


def test_dated_sections_parses_markdown_headers(sweep_log):
    """_dated_sections extracts ## date sections from markdown."""
    sweep_log.write_text("""
## 2026-12-10T10:30:00+00:00 cleanup sweep run
- Removed worktree: pipeline-123
- Cleaned up logs

## 2026-12-11T10:30:00+00:00 cleanup sweep run
- Removed worktree: pipeline-456
""")

    sections = msa._dated_sections(sweep_log)

    assert "2026-12-10" in sections
    assert "2026-12-11" in sections
    assert any("Removed worktree: pipeline-123" in line for line in sections["2026-12-10"])
    assert any("Removed worktree: pipeline-456" in line for line in sections["2026-12-11"])


def test_dated_sections_returns_empty_for_missing_file():
    """_dated_sections returns empty dict for missing file."""
    result = msa._dated_sections(Path("/nonexistent/log.md"))
    assert result == {}


def test_dated_sections_handles_malformed_headers(sweep_log):
    """_dated_sections skips malformed headers gracefully."""
    sweep_log.write_text("""
## 2026-12-10 valid header
- item 1

## malformed header with no date
- item 2

## 2026-12-11 another valid
- item 3
""")

    sections = msa._dated_sections(sweep_log)

    assert "2026-12-10" in sections
    assert "2026-12-11" in sections
    # Malformed header's content should be lost or attached to previous day
    assert len(sections) >= 2


def test_day_attribution_finds_worktrees_clones_in_sweep_log(sweep_log, monkeypatch):
    """day_attribution finds worktrees_clones changes in sweep log."""
    sweep_log.write_text("""
## 2026-12-10 cleanup sweep run
- Removed worktree: pipeline-123
- Removed worktree: pipeline-456 (5 GB freed)
""")
    monkeypatch.setattr(msa, "SWEEP_LOG", sweep_log)

    result = msa.day_attribution("worktrees_clones", "2026-12-10")

    assert result.get("job") == "cleanup-sweep"
    assert "detail" in result
    assert any("Removed worktree" in d for d in result["detail"])


def test_day_attribution_finds_transcripts_in_sweep_log(sweep_log, monkeypatch):
    """day_attribution finds transcript compression in sweep log."""
    sweep_log.write_text("""
## 2026-12-10 cleanup sweep run
- Compressed 3 cold transcript(s) in /path/to/projects (2 GB freed)
""")
    monkeypatch.setattr(msa, "SWEEP_LOG", sweep_log)

    result = msa.day_attribution("transcripts", "2026-12-10")

    assert result.get("job") == "cleanup-sweep"
    assert "detail" in result


def test_day_attribution_returns_unattributed_when_no_match(sweep_log, monkeypatch):
    """day_attribution returns unattributed when no matching pattern found."""
    sweep_log.write_text("""
## 2026-12-10 cleanup sweep run
- Some other action
""")
    monkeypatch.setattr(msa, "SWEEP_LOG", sweep_log)

    result = msa.day_attribution("worktrees_clones", "2026-12-10")

    assert result == {"unattributed": True}


def test_day_attribution_returns_unattributed_for_missing_date(sweep_log, monkeypatch):
    """day_attribution returns unattributed when date not found."""
    sweep_log.write_text("""
## 2026-12-10 cleanup sweep run
- Removed worktree: pipeline-123
""")
    monkeypatch.setattr(msa, "SWEEP_LOG", sweep_log)

    result = msa.day_attribution("worktrees_clones", "2026-12-20")

    assert result == {"unattributed": True}


def test_day_attribution_finds_sync_repo_in_sync_log(sync_log, monkeypatch):
    """day_attribution finds sync_repo changes in sync log."""
    sync_log.write_text("""
## 2026-12-10 code sync
- push: 500 commits (10 MB)
- pull: 200 commits (5 MB)
""")
    monkeypatch.setattr(msa, "SYNC_LOG", sync_log)

    result = msa.day_attribution("sync_repo", "2026-12-10")

    assert result.get("job") == "code-sync"
    assert "detail" in result


def test_day_attribution_ignores_unknown_parts():
    """day_attribution returns unattributed for unknown parts."""
    result = msa.day_attribution("unknown_part", "2026-12-10")

    assert result == {"unattributed": True}


def test_attribution_patterns_covers_all_logged_parts():
    """ATTRIBUTION_PATTERNS includes all parts that may appear in sweep/sync logs."""
    # At minimum, should include the main tracked parts
    assert "worktrees_clones" in msa.ATTRIBUTION_PATTERNS
    assert "transcripts" in msa.ATTRIBUTION_PATTERNS
    assert "sync_repo" in msa.ATTRIBUTION_PATTERNS


def test_dated_sections_keeps_every_line_of_a_section_in_order_and_drops_blank_ones(tmp_path):
    log = tmp_path / "sweep.md"
    log.write_text("preamble before any section\n## 2026-12-10T01:00:00+00:00 run\n- one\n\n- two\n## 2026-12-10 again\n"
                   "- three\n## not a date\n- four\n")
    assert msa._dated_sections(log) == {"2026-12-10": ["- one", "- two", "- three", "## not a date", "- four"]}
