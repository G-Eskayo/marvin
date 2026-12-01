"""Tests for check_rerun.py (detecting and rerunnning no-runner failures).
    ~/.agents/venv/bin/python -m pytest lib/tests/test_check_rerun.py -v
"""
from __future__ import annotations
import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_rerun as cr  # noqa: E402


def test_no_runner_message_matches():
    """Test 6: Annotation message 'The job was not acquired by Runner' is classified no_runner."""
    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = json.dumps([{"message": "The job was not acquired by Runner of type hosted even after multiple attempts"}])
        result.stderr = ""
        return result

    classification = cr.classify_check("o/r", "tests", "https://github.com/o/r/actions/runs/123/job/456", fake_gh)
    assert classification == "no_runner"


def test_cancelled_by_github_matches():
    """Test 7a: Annotation 'This check was cancelled by GitHub' is classified no_runner."""
    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = json.dumps([{"message": "This check was cancelled by GitHub"}])
        result.stderr = ""
        return result

    classification = cr.classify_check("o/r", "tests", "https://github.com/o/r/actions/runs/123/job/456", fake_gh)
    assert classification == "no_runner"


def test_cancelled_by_person_is_real_failure():
    """Test 7b: 'This check was cancelled' by a person (not GitHub) is real_failure."""
    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = json.dumps([{"message": "This check was cancelled by alice"}])
        result.stderr = ""
        return result

    classification = cr.classify_check("o/r", "tests", "https://github.com/o/r/actions/runs/123/job/456", fake_gh)
    assert classification == "real_failure"


def test_annotations_404_means_real_failure():
    """Test 8: gh api returns 404 (not found) means real_failure."""
    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 1
        result.stderr = "not found"
        result.stdout = ""
        return result

    classification = cr.classify_check("o/r", "tests", "https://github.com/o/r/actions/runs/123/job/456", fake_gh)
    assert classification == "real_failure"


def test_empty_annotations_means_real_failure():
    """Test 9: Empty annotations list (logs still processing) means real_failure."""
    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = json.dumps([])
        result.stderr = ""
        return result

    classification = cr.classify_check("o/r", "tests", "https://github.com/o/r/actions/runs/123/job/456", fake_gh)
    assert classification == "real_failure"


def test_capacity_warning_plus_real_failure_is_real_failure():
    """Test 10: pytest failure + runner capacity warning → real_failure (capacity warning alone doesn't flip it)."""
    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = json.dumps([
            {"message": "FAILED tests/test_something.py::test_foo"},
            {"message": "Runner capacity exceeded"}
        ])
        result.stderr = ""
        return result

    classification = cr.classify_check("o/r", "tests", "https://github.com/o/r/actions/runs/123/job/456", fake_gh)
    assert classification == "real_failure"


def test_missing_details_url_is_real_failure():
    """Test 11: detailsUrl missing or malformed → real_failure, no crash."""
    # StatusContext entry (no detailsUrl)
    classification = cr.classify_check("o/r", "tests", "", MagicMock())
    assert classification == "real_failure"

    # Malformed URL (no /job/)
    classification = cr.classify_check("o/r", "tests", "https://example.com/something", MagicMock())
    assert classification == "real_failure"


def test_state_load_save_corruption_handling(tmp_path):
    """Test 20: Corrupt JSON state file fails closed, allows one more rerun."""
    state_file = tmp_path / "state.json"
    state_file.write_text("{ invalid json }")

    state = cr._load(state_file)
    assert state == {}

    # Save and load works after corruption
    cr._save({"key": "value"}, state_file)
    state2 = cr._load(state_file)
    assert state2 == {"key": "value"}


def test_one_rerun_per_sha(tmp_path):
    """Test 12-13: First scan reruns no-runner check; second scan with same job_id doesn't rerun again.

    When a rerun is requested and the job_id stays the same, we report still_no_runner (the rerun
    request hasn't been processed by GitHub yet). Once a new job_id appears, that means a new
    attempt started and failed.
    """
    state_file = tmp_path / "state.json"

    call_count = {"rerun": 0}

    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        elif isinstance(args, list) and "rerun" in args:
            call_count["rerun"] += 1
        return result

    # First scan: job_id 456 is failing with no_runner
    pr1 = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }

    # First scan: should rerun
    result1 = cr.attempt("o/r", pr1, [], fake_gh, state_file)
    assert result1["tests"]["classification"] == "no_runner"
    assert result1["tests"]["rerun"] == "requested"
    first_call_count = call_count["rerun"]

    # Second scan with same job_id: should not rerun again, but should mark as still_no_runner
    result2 = cr.attempt("o/r", pr1, [], fake_gh, state_file)
    assert result2["tests"]["classification"] == "no_runner"
    assert result2["tests"]["rerun"] == "still_no_runner"
    # Should not make another rerun call
    assert call_count["rerun"] == first_call_count

    # Third scan with new job_id (GitHub started a new attempt): rerun request was processed,
    # but the new attempt also found no runner
    pr2 = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/789"}  # Different job_id
        ]
    }
    result3 = cr.attempt("o/r", pr2, [], fake_gh, state_file)
    assert result3["tests"]["classification"] == "no_runner"
    assert result3["tests"]["rerun"] == "still_no_runner"


def test_rerun_refused_no_retry(tmp_path):
    """Test 15: gh run rerun exits non-zero; state records rerun_refused, no retry on next scan."""
    state_file = tmp_path / "state.json"

    call_count = {"rerun": 0}

    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        elif isinstance(args, list) and "rerun" in args:
            call_count["rerun"] += 1
            result.returncode = 1
            result.stderr = "API rate limit exceeded"
        return result

    pr = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }

    # First scan: rerun should be refused
    result1 = cr.attempt("o/r", pr, [], fake_gh, state_file)
    assert result1["tests"]["rerun"] == "refused"
    assert "reason" in result1["tests"]
    first_call_count = call_count["rerun"]

    # Second scan: should not retry the rerun
    result2 = cr.attempt("o/r", pr, [], fake_gh, state_file)
    assert result2["tests"]["rerun"] == "refused"
    assert call_count["rerun"] == first_call_count  # No additional rerun call


def test_new_sha_resets_state(tmp_path):
    """Test 16: New commit (new sha) after no-runner episode; fresh no-runner gets own rerun."""
    state_file = tmp_path / "state.json"

    call_count = {"rerun": 0}

    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        elif isinstance(args, list) and "rerun" in args:
            call_count["rerun"] += 1
        return result

    pr1 = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }

    # First sha
    result1 = cr.attempt("o/r", pr1, [], fake_gh, state_file)
    assert result1["tests"]["rerun"] == "requested"
    assert call_count["rerun"] == 1

    # Different sha
    pr2 = {**pr1, "headRefOid": "def456", "statusCheckRollup": [
        {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
         "detailsUrl": "https://github.com/o/r/actions/runs/790/job/457"}
    ]}
    result2 = cr.attempt("o/r", pr2, [], fake_gh, state_file)
    assert result2["tests"]["rerun"] == "requested"
    assert call_count["rerun"] == 2


def test_different_prs_same_sha_each_get_rerun(tmp_path):
    """Test 17: Two PRs with same commit sha (cherry-pick); each gets its own rerun."""
    state_file = tmp_path / "state.json"

    call_count = {"rerun": 0}

    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        elif isinstance(args, list) and "rerun" in args:
            call_count["rerun"] += 1
        return result

    shared_sha = "abc123"
    pr1 = {
        "number": 10,
        "headRefOid": shared_sha,
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }
    pr2 = {
        "number": 11,
        "headRefOid": shared_sha,
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/790/job/457"}
        ]
    }

    result1 = cr.attempt("o/r", pr1, [], fake_gh, state_file)
    assert result1["tests"]["rerun"] == "requested"
    assert call_count["rerun"] == 1

    result2 = cr.attempt("o/r", pr2, [], fake_gh, state_file)
    assert result2["tests"]["rerun"] == "requested"
    assert call_count["rerun"] == 2


def test_gate_covered_checks_never_rerun(tmp_path):
    """Test 18: Gate-covered check is excluded from attempt logic."""
    state_file = tmp_path / "state.json"

    call_count = {"gh": 0}

    def fake_gh(args, **kwargs):
        call_count["gh"] += 1
        result = MagicMock()
        result.returncode = 0
        result.stdout = json.dumps([])
        result.stderr = ""
        return result

    pr = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "Python tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }

    gate_covers = ["Python tests"]
    result = cr.attempt("o/r", pr, gate_covers, fake_gh, state_file)

    # Gate-covered check should not appear in result
    assert "Python tests" not in result
    # No gh calls should have happened (gate-covered skipped before annotations fetch)
    assert call_count["gh"] == 0


def test_missing_headrefoid_or_rollup(tmp_path):
    """Test 19: Missing headRefOid, statusCheckRollup, or number; returns cleanly."""
    state_file = tmp_path / "state.json"

    def fake_gh(args, **kwargs):
        raise AssertionError("Should not call gh")

    # Missing headRefOid
    result1 = cr.attempt("o/r", {"number": 10, "statusCheckRollup": []}, [], fake_gh, state_file)
    assert result1 == {}

    # Missing statusCheckRollup
    result2 = cr.attempt("o/r", {"number": 10, "headRefOid": "abc"}, [], fake_gh, state_file)
    assert result2 == {}

    # Missing number
    result3 = cr.attempt("o/r", {"headRefOid": "abc", "statusCheckRollup": []}, [], fake_gh, state_file)
    assert result3 == {}


def test_no_shell_injection_in_arguments(tmp_path):
    """Test 27: gh commands use subprocess argv lists, not shell-interpreted strings."""
    state_file = tmp_path / "state.json"
    pwned_file = tmp_path / "pwned"

    executed_commands = []

    def fake_gh(args, **kwargs):
        executed_commands.append(args)
        # Verify it's a list, not a string
        assert isinstance(args, list), f"Expected list, got {type(args)}: {args}"

        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        return result

    pr = {
        "number": 10,
        "headRefOid": "abc$(touch " + str(pwned_file) + ")def",
        "statusCheckRollup": [
            {"name": "tests$(touch " + str(pwned_file) + ")", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789$(touch " + str(pwned_file) + ")/job/456"}
        ]
    }

    # Should not raise or execute anything malicious
    result = cr.attempt("o/r", pr, [], fake_gh, state_file)

    # Verify no files were created (command injection would have created this)
    assert not pwned_file.exists(), "Shell injection payload was executed!"

    # Verify all commands were passed as lists (argv), not strings
    assert len(executed_commands) > 0, "No commands were executed"
    for cmd in executed_commands:
        assert isinstance(cmd, list), f"Command was not a list: {cmd}"


def test_many_checks_bounded_api_calls(tmp_path):
    """Test 29: Many passing checks don't cause unbounded gh api calls."""
    state_file = tmp_path / "state.json"

    call_count = {"annotations": 0, "rerun": 0}

    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            call_count["annotations"] += 1
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        elif isinstance(args, list) and "rerun" in args:
            call_count["rerun"] += 1
        return result

    # Many passing checks
    rollup = [
        {"name": f"pass{i}", "status": "COMPLETED", "conclusion": "SUCCESS"}
        for i in range(100)
    ]
    # One failing check
    rollup.append({
        "name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
        "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"
    })

    pr = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": rollup
    }

    result = cr.attempt("o/r", pr, [], fake_gh, state_file)

    # Should only call annotations once (for the one failing check)
    assert call_count["annotations"] == 1
    assert "tests" in result


def test_rerun_includes_repo_flag(tmp_path):
    """Test: gh run rerun call includes -R repo flag for non-MARVIN repos."""
    state_file = tmp_path / "state.json"

    executed_commands = []

    def fake_gh(args, **kwargs):
        executed_commands.append(args)
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        return result

    pr = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }

    result = cr.attempt("custom/repo", pr, [], fake_gh, state_file)

    # Find the rerun command
    rerun_cmd = None
    for cmd in executed_commands:
        if isinstance(cmd, list) and "rerun" in cmd:
            rerun_cmd = cmd
            break

    assert rerun_cmd is not None, "No rerun command found"
    # Verify -R repo flag is present
    assert "-R" in rerun_cmd, f"Missing -R flag in: {rerun_cmd}"
    assert "custom/repo" in rerun_cmd, f"Missing repo name in: {rerun_cmd}"


def test_rerun_handles_timeout_exception(tmp_path):
    """Test: timeout or OSError during rerun is caught and recorded as rerun_refused."""
    state_file = tmp_path / "state.json"

    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        elif isinstance(args, list) and "rerun" in args:
            raise subprocess.TimeoutExpired("gh", 10)
        return result

    pr = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }

    result = cr.attempt("o/r", pr, [], fake_gh, state_file)

    # Should record as refused, not crash
    assert result["tests"]["rerun"] == "refused"
    assert "reason" in result["tests"]


def test_classify_check_with_subprocess_run(tmp_path):
    """Test that classify_check accepts subprocess.run directly (not wrapped)."""
    # This verifies that when ticket_pipeline.py passes subprocess.run instead of a wrapper,
    # classify_check can call it correctly as a callable with the subprocess signature.

    executed_commands = []
    original_run = subprocess.run

    def mock_run(args, **kwargs):
        executed_commands.append(args)
        result = MagicMock()
        result.returncode = 0
        result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        result.stderr = ""
        return result

    # Simulate passing subprocess.run directly to classify_check
    classification = cr.classify_check("o/r", "tests", "https://github.com/o/r/actions/runs/123/job/456", mock_run)

    assert classification == "no_runner"
    # Verify subprocess.run was called with the right signature
    assert len(executed_commands) == 1
    assert executed_commands[0][0] == "gh"
    assert "api" in executed_commands[0]


def test_job_id_changed_marks_new_attempt(tmp_path):
    """Test that when job_id changes after rerun request, it marks the new attempt as still_no_runner."""
    state_file = tmp_path / "state.json"

    def fake_gh(args, **kwargs):
        result = MagicMock()
        result.returncode = 0
        result.stdout = ""
        result.stderr = ""
        if isinstance(args, list) and "annotations" in str(args):
            result.stdout = json.dumps([{"message": "The job was not acquired by Runner"}])
        elif isinstance(args, list) and "rerun" in args:
            pass  # Rerun succeeds
        return result

    # First scan: job 456 fails with no_runner, we request rerun
    pr1 = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/456"}
        ]
    }

    result1 = cr.attempt("o/r", pr1, [], fake_gh, state_file)
    assert result1["tests"]["rerun"] == "requested"

    # Second scan: same job 456, still no_runner (rerun not processed yet)
    result2 = cr.attempt("o/r", pr1, [], fake_gh, state_file)
    assert result2["tests"]["rerun"] == "still_no_runner"

    # Third scan: job_id changed to 789 (GitHub processed the rerun), new attempt also no_runner
    pr2 = {
        "number": 10,
        "headRefOid": "abc123",
        "statusCheckRollup": [
            {"name": "tests", "status": "COMPLETED", "conclusion": "FAILURE",
             "detailsUrl": "https://github.com/o/r/actions/runs/789/job/789"}
        ]
    }

    result3 = cr.attempt("o/r", pr2, [], fake_gh, state_file)
    assert result3["tests"]["rerun"] == "still_no_runner"

    # Verify the stored state has the new job_id
    state = cr._load(state_file)
    assert state.get("o/r#10/abc123/tests", {}).get("job_id") == "789"
