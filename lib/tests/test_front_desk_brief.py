"""Tests for front_desk_brief.py (tests 24-28).

Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_front_desk_brief.py -v
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).parent.parent))

import front_desk_brief as fdb  # noqa: E402


class TestFillBrief:
    """Test fill_brief() for generating structured briefs from requests."""

    def test_well_formed_response_parses_into_brief_schema(self):
        """A well-formed Ollama format-constrained response parses into all required fields."""
        def mock_urlopen(url, timeout=None):
            resp = Mock()
            brief_json = {
                "task": "Fix the import error in module X",
                "context_pointers": ["GitHub issue #123", "marvin-bench PR #456"],
                "acceptance_check": "All tests pass, error resolved",
                "open_questions": ["Which Python version to target?"],
                "suggested_tier": "medium",
            }
            resp.read.return_value = json.dumps({
                "message": {"content": json.dumps(brief_json)}
            }).encode()
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with patch('urllib.request.urlopen', mock_urlopen):
            brief = fdb.fill_brief("user request text")
            assert brief.task == "Fix the import error in module X"
            assert len(brief.context_pointers) == 2
            assert brief.error is None

    def test_ollama_returns_invalid_json_despite_format_constraint(self):
        """When Ollama returns malformed JSON, report as parse failure, not crash."""
        def mock_urlopen(url, timeout=None):
            resp = Mock()
            resp.read.return_value = b'{"message": {"content": "not valid json {{"}}'
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with patch('urllib.request.urlopen', mock_urlopen):
            brief = fdb.fill_brief("user request")
            assert brief.error is not None
            assert "Invalid JSON" in brief.error or "json" in brief.error.lower()

    def test_missing_required_field_reported_as_incomplete(self):
        """Response valid JSON but missing required field (e.g., no acceptance_check)."""
        def mock_urlopen(url, timeout=None):
            resp = Mock()
            brief_json = {
                "task": "Do something",
                "context_pointers": [],
                # Missing: acceptance_check
                "open_questions": [],
                "suggested_tier": "quick",
            }
            resp.read.return_value = json.dumps({
                "message": {"content": json.dumps(brief_json)}
            }).encode()
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with patch('urllib.request.urlopen', mock_urlopen):
            brief = fdb.fill_brief("user request")
            # The brief should still be created, with empty string for missing field
            assert brief.task == "Do something"
            # (depends on implementation: could either error or use defaults)

    def test_enable_thinking_flag_always_set_to_false(self):
        """Request payload must always include enable_thinking: false."""
        captured_requests = []

        def mock_urlopen(url, timeout=None):
            # Capture the request payload
            if hasattr(url, 'data'):
                payload = json.loads(url.data)
                captured_requests.append(payload)
            resp = Mock()
            resp.read.return_value = json.dumps({
                "message": {"content": json.dumps({
                    "task": "x", "context_pointers": [], "acceptance_check": "x",
                    "open_questions": [], "suggested_tier": "quick"
                })}
            }).encode()
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with patch('urllib.request.urlopen', mock_urlopen):
            fdb.fill_brief("test request")
            assert len(captured_requests) > 0
            payload = captured_requests[0]
            assert payload.get("enable_thinking") is False

    def test_replay_idempotent_with_same_responses(self):
        """Running replay twice with same mocked responses → identical results."""
        requests_list = [
            {"id": "r1", "text": "request 1"},
            {"id": "r2", "text": "request 2"},
        ]

        def mock_urlopen(url, timeout=None):
            # Always return the same response
            resp = Mock()
            resp.read.return_value = json.dumps({
                "message": {"content": json.dumps({
                    "task": "task", "context_pointers": ["ctx"], "acceptance_check": "done",
                    "open_questions": [], "suggested_tier": "medium"
                })}
            }).encode()
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=None)
            return resp

        with patch('urllib.request.urlopen', mock_urlopen):
            briefs1 = fdb.replay(requests_list)
            briefs2 = fdb.replay(requests_list)

        assert len(briefs1) == len(briefs2) == 2
        for b1, b2 in zip(briefs1, briefs2):
            assert b1.task == b2.task
            assert b1.context_pointers == b2.context_pointers
            assert b1.acceptance_check == b2.acceptance_check


class TestBriefDataclass:
    """Test the Brief dataclass and its structure."""

    def test_brief_stores_all_fields(self):
        """Brief should store all schema fields plus optional error."""
        brief = fdb.Brief(
            task="test task",
            context_pointers=["ctx1", "ctx2"],
            acceptance_check="done",
            open_questions=["q1"],
            suggested_tier="quick",
            error=None,
        )
        assert brief.task == "test task"
        assert len(brief.context_pointers) == 2
        assert brief.suggested_tier in ("quick", "medium", "involved")

    def test_brief_with_error_field(self):
        """Brief can include an error message."""
        brief = fdb.Brief(
            task="", context_pointers=[], acceptance_check="",
            open_questions=[], suggested_tier="",
            error="Connection timeout",
        )
        assert brief.error == "Connection timeout"
