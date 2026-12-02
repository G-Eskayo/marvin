#!/usr/bin/env python3
"""Tests for budget_notice_hook.py"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import budget_notice_hook


class TestSessionNotice:
    def test_get_session_id_from_env(self) -> None:
        """Should use CLAUDE_CODE_SESSION_ID env var if set."""
        import os
        original = os.environ.get("CLAUDE_CODE_SESSION_ID")
        try:
            os.environ["CLAUDE_CODE_SESSION_ID"] = "test-session-123"
            session_id = budget_notice_hook.get_session_id()
            assert session_id == "test-session-123"
        finally:
            if original:
                os.environ["CLAUDE_CODE_SESSION_ID"] = original
            else:
                os.environ.pop("CLAUDE_CODE_SESSION_ID", None)

    def test_get_session_id_generates_uuid(self) -> None:
        """Should generate a UUID if env var not set."""
        import os
        os.environ.pop("CLAUDE_CODE_SESSION_ID", None)
        session_id = budget_notice_hook.get_session_id()
        assert len(session_id) > 0
        # Should be a valid UUID format
        assert "-" in session_id

    def test_has_shown_notice_missing_file(self) -> None:
        """Should return False if state file doesn't exist."""
        with tempfile.TemporaryDirectory() as tmp:
            notice_path = Path(tmp) / "notice.json"
            original_path = budget_notice_hook.SESSION_NOTICE_PATH
            try:
                budget_notice_hook.SESSION_NOTICE_PATH = notice_path
                result = budget_notice_hook.has_shown_notice_this_session("test-session")
                assert result is False
            finally:
                budget_notice_hook.SESSION_NOTICE_PATH = original_path

    def test_mark_and_check_notice(self) -> None:
        """Should be able to mark and check notice status."""
        with tempfile.TemporaryDirectory() as tmp:
            notice_path = Path(tmp) / "notice.json"
            original_path = budget_notice_hook.SESSION_NOTICE_PATH
            try:
                budget_notice_hook.SESSION_NOTICE_PATH = notice_path
                budget_notice_hook.SESSION_NOTICE_PATH.parent.mkdir(parents=True, exist_ok=True)

                session_id = "test-session-456"

                # Initially not shown
                assert not budget_notice_hook.has_shown_notice_this_session(session_id)

                # Mark as shown
                budget_notice_hook.mark_notice_shown(session_id)

                # Now should be shown
                assert budget_notice_hook.has_shown_notice_this_session(session_id)
            finally:
                budget_notice_hook.SESSION_NOTICE_PATH = original_path

    def test_main_returns_zero(self) -> None:
        """main() should always return 0 (never fail)."""
        result = budget_notice_hook.main()
        assert result == 0


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
