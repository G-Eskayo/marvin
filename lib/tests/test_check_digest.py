"""Tests for session_start_report._check_digest() function (tests 21-25)."""
from datetime import datetime, timezone
from pathlib import Path

import pytest

import session_start_report as ssr


@pytest.fixture
def digest_dir(tmp_path):
    """Create a temporary digest directory."""
    return tmp_path / "digests"


def _now_str() -> str:
    """Return today's date as YYYY-MM-DD."""
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")


def test_check_digest_returns_none_when_file_missing(digest_dir):
    """_check_digest() returns None when today's digest file doesn't exist."""
    result = ssr._check_digest("test digest", digest_dir)
    assert result is None


def test_check_digest_returns_label_and_filename_when_ready(digest_dir):
    """_check_digest() returns a 'ready' message with label and filename."""
    today = _now_str()
    digest_file = digest_dir / f"{today}.md"
    digest_file.parent.mkdir(parents=True, exist_ok=True)
    digest_file.write_text("# Digest\n\nContent here.")

    result = ssr._check_digest("today's digest", digest_file.parent)
    assert result is not None
    assert "today's digest ready" in result
    assert today in result


def test_check_digest_extracts_quoted_note_from_file(digest_dir):
    """_check_digest() extracts text from *note* markers in the file."""
    today = _now_str()
    digest_file = digest_dir / f"{today}.md"
    digest_file.parent.mkdir(parents=True, exist_ok=True)
    digest_file.write_text("# Digest\n\n*Found 3 items*\n\nMore content.")

    result = ssr._check_digest("digest", digest_file.parent)
    assert result is not None
    assert "Found 3 items" in result


def test_check_digest_returns_quarantine_message_when_marked(digest_dir):
    """_check_digest() returns a quarantine message when _QUARANTINE_MARKER is present."""
    today = _now_str()
    digest_file = digest_dir / f"{today}.md"
    digest_file.parent.mkdir(parents=True, exist_ok=True)
    digest_file.write_text(f"# Digest\n\n{ssr._QUARANTINE_MARKER}\n\nQuarantined content.")

    result = ssr._check_digest("today's digest", digest_file.parent)
    assert result is not None
    assert "held back (quarantined)" in result
    assert "~/.claude/quarantine.md" in result


def test_check_digest_returns_none_on_read_error(digest_dir, monkeypatch):
    """_check_digest() returns None when the file can't be read (OSError/UnicodeDecodeError)."""
    today = _now_str()
    digest_file = digest_dir / f"{today}.md"
    digest_file.parent.mkdir(parents=True, exist_ok=True)
    digest_file.write_text("content")

    # Mock read_text to raise OSError
    orig_read_text = Path.read_text
    def mock_read_text(self, *args, **kwargs):
        if str(self) == str(digest_file):
            raise OSError("permission denied")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", mock_read_text)
    result = ssr._check_digest("digest", digest_file.parent)
    assert result is None
