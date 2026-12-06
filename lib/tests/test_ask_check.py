"""Tests for ask_check.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_ask_check.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import ask_check  # noqa: E402


class TestBodyCall:
    """Tests for _body_call parsing."""

    def test_detects_bare_add_label_needs_info(self):
        argv = ["issue", "edit", "123", "--add-label", "needs-info"]
        call = ask_check._body_call(argv)
        assert call is not None
        assert call["is_add_label_needs_info"] is True
        assert call["issue_number"] == "123"

    def test_detects_add_label_with_equals(self):
        argv = ["issue", "edit", "456", "--add-label=needs-info"]
        call = ask_check._body_call(argv)
        assert call is not None
        assert call["is_add_label_needs_info"] is True

    def test_detects_comma_separated_needs_info(self):
        """Bug fix: comma-separated labels like --add-label needs-info,bug should be detected."""
        argv = ["issue", "edit", "789", "--add-label", "needs-info,bug"]
        call = ask_check._body_call(argv)
        assert call is not None
        assert call["is_add_label_needs_info"] is True

    def test_detects_comma_separated_with_equals(self):
        """Bug fix: comma-separated with equals like --add-label=needs-info,bug."""
        argv = ["issue", "edit", "789", "--add-label=needs-info,bug"]
        call = ask_check._body_call(argv)
        assert call is not None
        assert call["is_add_label_needs_info"] is True

    def test_ignores_other_labels(self):
        argv = ["issue", "edit", "123", "--add-label", "bug"]
        call = ask_check._body_call(argv)
        assert call is None

    def test_extracts_issue_number(self):
        argv = ["issue", "edit", "999", "--add-label", "needs-info"]
        call = ask_check._body_call(argv)
        assert call["issue_number"] == "999"

    def test_extracts_repo_bare_flag(self):
        argv = ["issue", "edit", "123", "--repo", "G-Eskayo/marvin", "--add-label", "needs-info"]
        call = ask_check._body_call(argv)
        assert call["repo"] == "G-Eskayo/marvin"

    def test_extracts_repo_short_flag(self):
        argv = ["issue", "edit", "123", "-R", "G-Eskayo/clarity", "--add-label", "needs-info"]
        call = ask_check._body_call(argv)
        assert call["repo"] == "G-Eskayo/clarity"

    def test_extracts_repo_with_equals(self):
        argv = ["issue", "edit", "123", "--repo=G-Eskayo/test", "--add-label", "needs-info"]
        call = ask_check._body_call(argv)
        assert call["repo"] == "G-Eskayo/test"

    def test_body_call_with_body_returns_none(self):
        """When body is provided, _body_call returns None (no gate needed)."""
        argv = ["issue", "edit", "123", "--add-label", "needs-info", "--body", "Here is the question"]
        call = ask_check._body_call(argv)
        assert call is None

    def test_body_call_with_body_file_returns_none(self):
        argv = ["issue", "edit", "123", "--add-label", "needs-info", "--body-file", "/path/to/file"]
        call = ask_check._body_call(argv)
        assert call is None

    def test_body_call_without_body_returns_call(self):
        argv = ["issue", "edit", "123", "--add-label", "needs-info"]
        call = ask_check._body_call(argv)
        assert call is not None


class TestGate:
    """Tests for the gate function."""

    def test_gate_allows_with_body(self):
        """When body is provided, gate allows it through."""
        argv = ["issue", "edit", "123", "--add-label", "needs-info", "--body", "What is unclear"]
        result = ask_check.gate(argv, lambda m: None, lambda e: None)
        assert result is None

    def test_gate_refuses_without_body_when_ticket_has_questions(self):
        """Bug fix: gate should refuse when ticket has questions and no body is provided."""
        argv = ["issue", "edit", "123", "--add-label", "needs-info"]

        def fake_ask(args):
            # Simulate a ticket with open questions in ask_quality format
            return {
                "body": "## What we still need\n- something\n"
            }

        says = []
        def capture_say(msg):
            says.append(msg)

        result = ask_check.gate(argv, capture_say, lambda e: None, ask=fake_ask)

        # Should refuse (return 1) when questions exist
        assert result == 1
        assert any("NEEDS_ASK_BODY" in s for s in says)

    def test_gate_allows_without_body_when_ticket_has_no_questions(self):
        """When ticket body has no unanswered questions, gate allows needs-info without a body."""
        argv = ["issue", "edit", "123", "--add-label", "needs-info"]

        def fake_ask(args):
            # Simulate a ticket with no open questions
            return {
                "body": "## What we still need\n- tbd\n- n/a\n"  # generic fillers, not real questions
            }

        result = ask_check.gate(argv, lambda m: None, lambda e: None, ask=fake_ask)

        # Should allow (return None) when no real questions exist
        assert result is None

    def test_gate_allows_with_override(self):
        """MARVIN_ASK_OK override allows the call through."""
        argv = ["issue", "edit", "123", "--add-label", "needs-info"]

        def fake_ask(args):
            return {"body": "## What we still need\n- something\n"}

        env = {"MARVIN_ASK_OK": "testing"}
        logs = []

        result = ask_check.gate(argv, lambda m: None, lambda e: logs.append(e), env=env, ask=fake_ask)

        # Should allow with override
        assert result is None
        assert any("ask_override" in str(e) for e in logs)

    def test_gate_fetches_with_issue_number_and_repo(self):
        """Bug fix: gate should fetch the issue using the correct issue number and repo."""
        argv = ["issue", "edit", "456", "--repo", "G-Eskayo/test", "--add-label", "needs-info"]

        fetched_args = []
        def fake_ask(args):
            fetched_args.append(args)
            return {"body": "## What we still need\n- tbd\n"}

        ask_check.gate(argv, lambda m: None, lambda e: None, ask=fake_ask)

        # Should have fetched with the issue number and repo
        assert len(fetched_args) > 0
        args = fetched_args[0]
        assert "456" in args or args.count("456") > 0 or any(str(x) == "456" for x in args)
        assert "G-Eskayo/test" in args


class TestFiller:
    """Tests for generic filler detection in ask_quality."""

    def test_filler_patterns_not_counted_as_questions(self):
        """Bug fix: generic fillers (tbd, n/a, -) should not count as real questions."""
        import ticket_policy

        body = "## What we still need\n- tbd\n- n/a\n- none\n- ---\n"
        questions = ticket_policy.ask_quality(body)

        # Generic fillers should not create questions
        assert len(questions) == 0

    def test_real_questions_still_counted(self):
        """Real questions (non-filler) should still be counted."""
        import ticket_policy

        body = "## What we still need\n- Please provide context\n- tbd\n- More details needed\n"
        questions = ticket_policy.ask_quality(body)

        # Real questions should be counted, fillers ignored
        assert len(questions) >= 2  # "Please provide context" and "More details needed"
        assert any("Please provide context" in q for q in questions)
        assert any("More details needed" in q for q in questions)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
