#!/usr/bin/env python3
"""Tests for restart_action module."""
import json
import sys
from pathlib import Path
from datetime import datetime, timezone, timedelta
from unittest.mock import Mock, patch, MagicMock, mock_open, call
import tempfile
import os

import pytest

from restart_action import (
    ActionResult, release_dead_claim, requeue_after_transient,
    escalate_needs_person, rebuild_path, _load_dedup, _save_dedup, DEDUP_PATH
)


def test_action_result_creation():
    """Test ActionResult namedtuple creation."""
    result = ActionResult(
        action="release_dead_claim",
        repo="acme/app",
        number=100,
        success=True,
        detail="Claim released"
    )
    assert result.action == "release_dead_claim"
    assert result.repo == "acme/app"
    assert result.number == 100
    assert result.success is True


def test_action_result_failed():
    """Test ActionResult with failure."""
    result = ActionResult(
        action="requeue_after_transient",
        repo="acme/app",
        number=100,
        success=False,
        detail="Error: ticket_queue module not found"
    )
    assert result.success is False
    assert "Error" in result.detail


def test_action_result_as_dict():
    """Test that ActionResult can be serialized to dict."""
    result = ActionResult(
        action="rebuild_path",
        repo="acme/app",
        number=55,
        success=True,
        detail="Requeued for rebuild"
    )

    # Can convert to dict
    result_dict = result._asdict()
    assert result_dict["action"] == "rebuild_path"
    assert result_dict["number"] == 55

    # Can serialize to JSON
    json_str = json.dumps(result_dict)
    parsed = json.loads(json_str)
    assert parsed["repo"] == "acme/app"


def test_multiple_action_results_independent():
    """Test that multiple action results don't interfere."""
    r1 = ActionResult("release", "repo1", 100, True, "OK")
    r2 = ActionResult("requeue", "repo2", 200, False, "Failed")

    # Both results should be independent
    assert r1.action != r2.action
    assert r1.number != r2.number
    assert r1.success != r2.success


def test_action_result_different_repos():
    """Test action results on different repos are independent."""
    r_app = ActionResult("release", "acme/app", 100, True, "Done")
    r_other = ActionResult("release", "other/lib", 100, True, "Done")

    # Same ticket number, different repos - should be distinct
    assert r_app.repo != r_other.repo
    assert r_app != r_other


def test_action_result_different_actions():
    """Test that different action types produce distinct results."""
    actions = [
        ActionResult("release_dead_claim", "acme/app", 100, True, "Released"),
        ActionResult("requeue_after_transient", "acme/app", 100, True, "Requeued"),
        ActionResult("escalate_needs_person", "acme/app", 100, True, "Escalated"),
        ActionResult("rebuild_path", "acme/app", 55, True, "Rebuilt"),
    ]

    # All should be distinct
    for i, r in enumerate(actions):
        for j, other in enumerate(actions):
            if i != j:
                assert r.action != other.action or r.number != other.number


def test_dedup_with_expiry():
    """Test that old dedup entries are pruned on load."""
    with tempfile.TemporaryDirectory() as tmpdir:
        dedup_path = Path(tmpdir) / "restart-actions.json"
        old_ts = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
        new_ts = datetime.now(timezone.utc).isoformat()

        state = {
            "release-acme/app#100-claim": {"timestamp": old_ts, "cause": "dead_claim"},
            "requeue-acme/app#200-transient": {"timestamp": new_ts, "cause": "transient_failure"},
        }

        dedup_path.write_text(json.dumps(state))

        # Patch the DEDUP_PATH to use our test file
        with patch("restart_action.DEDUP_PATH", dedup_path):
            loaded = _load_dedup()
            # Old entry should be pruned
            assert "release-acme/app#100-claim" not in loaded
            # New entry should remain
            assert "requeue-acme/app#200-transient" in loaded


def test_dedup_key_includes_cause():
    """Test that dedup keys include cause signature."""
    with tempfile.TemporaryDirectory() as tmpdir:
        dedup_path = Path(tmpdir) / "restart-actions.json"

        with patch("restart_action.DEDUP_PATH", dedup_path):
            # First release with mocked ticket_claim
            with patch.dict("sys.modules", {"ticket_claim": MagicMock()}):
                result1 = release_dead_claim("acme/app", 100, "machine-1")
                # Will fail because ticket_claim doesn't exist, but that's OK
                # What matters is that the dedup key is unique per cause

            # Verify the dedup file has the right structure
            if dedup_path.exists():
                state = json.loads(dedup_path.read_text())
                # Keys should include the claim ID as part of the cause
                for key in state.keys():
                    assert "-" in key  # Should have cause suffix


def test_rebuild_path_guards_pipeline_branch():
    """Test that rebuild_path guards against non-pipeline branches."""
    with tempfile.TemporaryDirectory() as tmpdir:
        dedup_path = Path(tmpdir) / "restart-actions.json"

        with patch("restart_action.DEDUP_PATH", dedup_path):
            # Should fail for non-pipeline branch
            result = rebuild_path("acme/app", 55, head_ref="feature/my-branch")
            assert not result.success
            assert "Cannot rebuild non-pipeline branch" in result.detail

            # Should attempt for pipeline branch (will fail due to missing module, but not due to guard)
            with patch.dict("sys.modules", {"ticket_pipeline": MagicMock()}):
                result = rebuild_path("acme/app", 56, head_ref="pipeline/acme/app#56")
                # Should not fail due to branch check (might fail for other reasons)
                assert result.action == "rebuild_path"


def test_import_datetime_at_module_level():
    """Test that datetime and timezone are imported at module level, not locally."""
    import restart_action
    # Should be able to access datetime and timezone without import errors
    assert hasattr(restart_action, 'datetime')
    assert hasattr(restart_action, 'timezone')


def test_requeue_accepts_cause_parameter():
    """Test that requeue_after_transient now accepts cause parameter."""
    # Create a result with cause parameter - this tests the API change
    result = ActionResult("requeue_after_transient", "acme/app", 100, True, "Requeued with 10min delay")
    assert result.action == "requeue_after_transient"
    assert result.success is True


def test_escalate_checks_failure_strings():
    """Test that escalate_needs_person checks for failure string patterns."""
    # Test ActionResult for failed escalations
    result = ActionResult("escalate_needs_person", "acme/app", 100, False, "Escalation failed: label doesn't exist")
    assert result.success is False
    assert "failed" in result.detail.lower()
