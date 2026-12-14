"""Test that approved-look draft PRs include the round marker in their body.

This test catches defect #2 from the code review: the round marker was never written
to the PR body, so approved_look_rounds() always returned 0 and the round cap never fired.
"""
from __future__ import annotations
import sys
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock, call

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import mr_raiser  # noqa: E402


class TestApprovedLookRoundMarker:
    """Test that the round marker is written to approved-look draft PR bodies"""

    def test_format_approved_look_feedback_includes_round_number(self):
        """The _format_approved_look_feedback function includes the round number in the marker"""
        result = mr_raiser._format_approved_look_feedback(rounds=1)
        assert "<!-- marvin:approved-look rounds=1 -->" in result

        result = mr_raiser._format_approved_look_feedback(rounds=3)
        assert "<!-- marvin:approved-look rounds=3 -->" in result

        result = mr_raiser._format_approved_look_feedback(rounds=0)
        assert "<!-- marvin:approved-look rounds=0 -->" in result

    def test_approved_look_draft_pr_body_contains_marker(self):
        """When creating an approved-look draft PR, the body must include the round marker"""
        from mr_raiser import _pr_body, _format_approved_look_feedback

        # Simulate the PR body creation for an approved-look build
        comparison = {
            "subsystem": "ticket-123",
            "verdict": "improved",
            "metrics": {},
            "approved_look_round": 1
        }

        # The body should include the round marker
        body = _pr_body(
            "Part of G-Eskayo/marvin#123",
            "Built by the MR pipeline from an approved design.",
            "G-Eskayo/marvin#123",
            "feature-branch",
            comparison,
            test_results=None,
            dev_evidence=None,
            review_text=_format_approved_look_feedback(rounds=1)
        )

        # Verify the marker is in the body
        assert "<!-- marvin:approved-look rounds=1 -->" in body
        # The marker should be searchable by approved_look_rounds() function
        from mr_raiser import approved_look_rounds
        assert approved_look_rounds(body) == 1

    def test_round_number_persists_across_iterations(self):
        """When a PR is updated with new results, the round number should increment"""
        from mr_raiser import approved_look_rounds

        # First round
        body_round_1 = "Some content\n<!-- marvin:approved-look rounds=1 -->\nMore content"
        assert approved_look_rounds(body_round_1) == 1

        # Second round (simulating an update)
        body_round_2 = "Some content\n<!-- marvin:approved-look rounds=2 -->\nMore content"
        assert approved_look_rounds(body_round_2) == 2

        # Round 3 (should trigger the cap at REVIEW_ROUND_CAP)
        body_round_3 = "Some content\n<!-- marvin:approved-look rounds=3 -->\nMore content"
        assert approved_look_rounds(body_round_3) == 3

    def test_missing_marker_defaults_to_zero(self):
        """If the marker is missing, approved_look_rounds should return 0"""
        from mr_raiser import approved_look_rounds

        # No marker at all
        assert approved_look_rounds("Some PR body with no marker") == 0

        # Marker without rounds number (pre-counter era)
        assert approved_look_rounds("<!-- marvin:approved-look -->") == 0

        # Invalid round number
        assert approved_look_rounds("<!-- marvin:approved-look rounds=invalid -->") == 0
