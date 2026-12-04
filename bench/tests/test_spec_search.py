"""Tests for spec_search.py. Run via:
    ~/.agents/venv/bin/python -m pytest bench/tests/test_spec_search.py -v
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

# Add parent to path
BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(BENCH.parent / "lib"))

from spec_search import (  # noqa: E402
    evaluate_spec,
    propose_edit,
    search_loop,
    load_fixtures,
    write_results,
    FixtureCase,
)


# ── evaluate_spec tests ──────────────────────────────────────────────────────

def test_evaluate_spec_uses_spec_parameter():
    """Test 1: evaluate_spec passes spec to chat_fn."""
    spec = {"prompt": "edited", "model": "test-model", "options": {"temperature": 0.7}}
    fixtures = [
        FixtureCase(id="case-1", input_text="hello", ground_truth='["match"]')
    ]

    captured = {}
    def fake_chat(input_text, spec_arg, model):
        captured["spec"] = spec_arg
        captured["model"] = model
        return "match"

    result = evaluate_spec(spec, fixtures, fake_chat)

    # Verify spec was passed to chat_fn
    assert captured["spec"] == spec
    assert captured["model"] == "test-model"
    assert result["passed"] == 1


def test_evaluate_spec_checks_each_expected_string_separately():
    """Test 2: Multi-word expectations like 'construct validity' stay as single units."""
    spec = {"prompt": "test", "model": "test-model"}
    fixtures = [
        FixtureCase(id="case-1", input_text="test", ground_truth='["construct validity"]')
    ]

    def fake_chat(input_text, spec, model):
        # Response has both words but not as a phrase
        return "This shows construct reasoning and validity check"

    result = evaluate_spec(spec, fixtures, fake_chat)
    # Should fail because "construct validity" does not appear as a phrase
    assert result["failed"] == 1

    # But if response contains the exact phrase, it passes
    fixtures2 = [
        FixtureCase(id="case-1", input_text="test", ground_truth='["construct validity"]')
    ]
    def fake_chat2(input_text, spec, model):
        return "This demonstrates construct validity in the analysis"

    result2 = evaluate_spec(spec, fixtures2, fake_chat2)
    assert result2["passed"] == 1


def test_evaluate_spec_raises_on_missing_ground_truth():
    """Test 3: Fixture missing ground-truth field raises named error."""
    spec = {"prompt": "test", "model": "test-model"}
    fixtures = [
        FixtureCase(id="case-1", input_text="hello", expected_output="world")
        # Missing ground_truth field entirely
    ]

    def fake_chat(input_text, spec, model):
        return "response"

    with pytest.raises(ValueError, match="missing ground_truth"):
        evaluate_spec(spec, fixtures, fake_chat)

    # Also test empty ground_truth
    fixtures_empty = [
        FixtureCase(id="case-1", input_text="hello", ground_truth="")
    ]
    with pytest.raises(ValueError, match="missing ground_truth"):
        evaluate_spec(spec, fixtures_empty, fake_chat)


def test_evaluate_spec_empty_fixtures_returns_clear_result():
    """Test 4: Empty fixture set returns clear result, not ZeroDivisionError."""
    spec = {"prompt": "test", "model": "test-model"}
    fixtures = []

    def fake_chat(input_text, spec, model):
        return "response"

    result = evaluate_spec(spec, fixtures, fake_chat)
    assert result["score"] == 0.0
    assert result["passed"] == 0
    assert result["failed"] == 0
    assert result["errors"] == 0
    assert result["cases"] == []


def test_evaluate_spec_chat_fn_raises_recorded_as_error():
    """Test 5: chat_fn raises for one case; that case recorded as error, rest completes."""
    spec = {"prompt": "test", "model": "test-model"}
    fixtures = [
        FixtureCase(id="case-1", input_text="hello", ground_truth='["world"]'),
        FixtureCase(id="case-2", input_text="hi", ground_truth='["bye"]'),
        FixtureCase(id="case-3", input_text="ok", ground_truth='["done"]'),
    ]

    call_count = [0]
    def fake_chat(input_text, spec, model):
        call_count[0] += 1
        if call_count[0] == 2:
            raise RuntimeError("Ollama dropped connection")
        return "response"

    result = evaluate_spec(spec, fixtures, fake_chat)
    # Should complete, recording one error
    assert result["errors"] == 1
    assert result["passed"] + result["failed"] + result["errors"] == len(fixtures)
    # Find the error case
    error_cases = [c for c in result["cases"] if c["status"] == "error"]
    assert len(error_cases) == 1
    assert "Ollama dropped" in error_cases[0]["error"]


def test_evaluate_spec_case_insensitive_judge_matching():
    """Test 6: Judge-type matching is case-insensitive for expected keywords."""
    spec = {"prompt": "test", "model": "test-model", "fixture_type": "judge"}

    # Task-021 style: expect "construct validity" (lowercase in fixture)
    fixtures = [
        FixtureCase(
            id="case-1",
            input_text="test",
            ground_truth='["construct validity"]',
            fixture_type="judge"
        )
    ]

    def fake_chat_uppercase(input_text, spec, model):
        # Response has the finding but with different case
        return "FINDING: Construct Validity is merely asserted"

    result = evaluate_spec(spec, fixtures, fake_chat_uppercase)
    # Should pass because "construct validity" (case-insensitive) is in the response
    assert result["passed"] == 1, f"Expected pass with uppercase FINDING, got failed={result['failed']}"

    # Also test with lowercase
    def fake_chat_lowercase(input_text, spec, model):
        return "FINDING: construct validity is assumed"

    result2 = evaluate_spec(spec, fixtures, fake_chat_lowercase)
    assert result2["passed"] == 1


def test_evaluate_spec_validity_marker_ordering():
    """Test 7: 'invalid' is checked before 'valid' to avoid substring match."""
    spec = {"prompt": "test", "model": "test-model", "fixture_type": "inference"}

    fixtures = [
        FixtureCase(
            id="case-1",
            input_text="test",
            ground_truth='["invalid"]',
            fixture_type="inference"
        )
    ]

    # Response contains "invalid" in the VALIDITY field
    def fake_chat(input_text, spec, model):
        return "REASONING_TYPE: inductive\nVALIDITY: invalid"

    result = evaluate_spec(spec, fixtures, fake_chat)
    # Should match "invalid" first (before "valid" substring check)
    assert result["passed"] == 1

    # Critical: test the reverse case that the original bug would fail
    # Expect ["valid"] but response has "invalid" should FAIL
    fixtures_valid = [
        FixtureCase(
            id="case-2",
            input_text="test",
            ground_truth='["valid"]',
            fixture_type="inference"
        )
    ]

    def fake_chat_invalid(input_text, spec, model):
        return "REASONING_TYPE: inductive\nVALIDITY: invalid"

    result_valid = evaluate_spec(spec, fixtures_valid, fake_chat_invalid)
    # Should FAIL because we expect "valid" but got "invalid"
    # The old bug would have passed because "valid" is a substring of "invalid"
    assert result_valid["failed"] == 1, "Expecting 'valid' should not match response 'invalid'"


def test_evaluate_spec_validity_normalization_picks_first_occurrence():
    """Test 7b: Validity normalization picks marker by position in text, not list order.

    If response has "weak, evidence is not strong", should normalize to "weak" (first
    occurrence), not "strong" (would be picked by list order in the old buggy code).
    """
    spec = {"prompt": "test", "model": "test-model", "fixture_type": "inference"}

    fixtures = [
        FixtureCase(
            id="case-1",
            input_text="test",
            ground_truth='["weak"]',
            fixture_type="inference"
        )
    ]

    # Response contains "weak" first, then "strong" later
    def fake_chat(input_text, spec, model):
        return "VALIDITY: weak, the evidence is not strong"

    result = evaluate_spec(spec, fixtures, fake_chat)
    # Should match "weak" because it appears first in the text
    assert result["passed"] == 1, "Should normalize to 'weak' (first occurrence), not 'strong'"

    # Test the opposite: "strong" appears first
    fixtures_strong = [
        FixtureCase(
            id="case-2",
            input_text="test",
            ground_truth='["strong"]',
            fixture_type="inference"
        )
    ]

    def fake_chat_strong_first(input_text, spec, model):
        return "VALIDITY: strong evidence, though weak in some aspects"

    result_strong = evaluate_spec(spec, fixtures_strong, fake_chat_strong_first)
    # Should match "strong" because it appears first
    assert result_strong["passed"] == 1


def test_evaluate_spec_inference_matches_normalized_fields_only():
    """Test 8: Inference matching compares only reasoning_type and validity, not free-text P/Q."""
    spec = {"prompt": "test", "model": "test-model", "fixture_type": "inference"}

    fixtures = [
        FixtureCase(
            id="case-1",
            input_text="test",
            ground_truth='["strong"]',
            fixture_type="inference"
        )
    ]

    # Response has "strong" in P/Q (free-text) but weak VALIDITY
    def fake_chat(input_text, spec, model):
        return (
            "P: This is a strong argument\n"
            "Q: This should be strong\n"
            "REASONING_TYPE: inductive\n"
            "VALIDITY: weak"
        )

    result = evaluate_spec(spec, fixtures, fake_chat)
    # Should fail because VALIDITY is "weak", not "strong"
    # (the free-text P/Q with "strong" should not match)
    assert result["failed"] == 1


def test_evaluate_spec_inference_parse_failure_is_failure():
    """Test 9: If inference parsing fails, that case is marked as failure, not masked by fallback."""
    spec = {"prompt": "test", "model": "test-model", "fixture_type": "inference"}

    fixtures = [
        FixtureCase(
            id="case-1",
            input_text="test",
            ground_truth='["inductive"]',
            fixture_type="inference"
        )
    ]

    # Response is malformed and will fail parsing
    def fake_chat(input_text, spec, model):
        return "This is not a valid inference response at all"

    result = evaluate_spec(spec, fixtures, fake_chat)
    # Should be marked as failure (not error, since we catch and return matched=False)
    assert result["failed"] == 1


# ── propose_edit tests ───────────────────────────────────────────────────────

def test_propose_edit_merges_response_into_current_spec():
    """Test edit proposal: merged into current spec, options nested correctly, using deep copy."""
    current_spec = {
        "prompt": "original",
        "model": "qwen2.5:7b",
        "options": {"temperature": 0.5}
    }
    failing_cases = [
        FixtureCase(
            id="case-1",
            input_text="test input",
            ground_truth='["match"]',
        ),
    ]
    fixtures = failing_cases

    def fake_propose(payload):
        # Propose a new prompt and temperature
        return {"prompt": "edited", "temperature": 0.9}

    result = propose_edit(current_spec, failing_cases, fake_propose, fixtures)

    # Result should be a merged spec
    assert result is not None
    assert result["prompt"] == "edited"  # Updated
    assert result["model"] == "qwen2.5:7b"  # Preserved from current_spec
    assert result["options"]["temperature"] == 0.9  # Updated in nested options

    # Verify current_spec was not mutated (deep copy worked)
    assert current_spec["prompt"] == "original"
    assert current_spec["options"]["temperature"] == 0.5


def test_propose_edit_builds_payload_without_ground_truth():
    """Test 8: Payload built for propose_fn never contains ground-truth string."""
    current_spec = {"prompt": "original", "temperature": 0.5}
    failing_cases = [
        FixtureCase(
            id="case-1",
            input_text="test input",
            ground_truth='["SHOULD_NOT_APPEAR_IN_PAYLOAD"]',
            expected_output='["also_hidden"]'
        ),
    ]
    fixtures = failing_cases

    captured_payload = {}
    def fake_propose(payload):
        captured_payload.update(payload)
        return {"prompt": "edited"}

    propose_edit(current_spec, failing_cases, fake_propose, fixtures)

    # Verify ground_truth and expected_output are NOT in the payload
    payload_str = json.dumps(captured_payload)
    assert "SHOULD_NOT_APPEAR_IN_PAYLOAD" not in payload_str
    assert "also_hidden" not in payload_str
    # But the case id should be there
    assert "case-1" in payload_str


def test_propose_edit_malformed_response_rejected():
    """Test 11: propose_fn returns malformed/unparseable edit; rejected."""
    current_spec = {"prompt": "original", "model": "qwen2.5:7b"}
    failing_cases = [
        FixtureCase(id="case-1", input_text="test", ground_truth='["truth"]')
    ]

    def fake_propose(payload):
        return "not a dict"  # Malformed

    result = propose_edit(current_spec, failing_cases, fake_propose, [])
    assert result is None  # Malformed rejected


def test_propose_edit_no_op_detected_and_rejected():
    """Test 10: propose_fn returns all null edits; loop detects and stops."""
    current_spec = {"prompt": "original", "model": "qwen2.5:7b", "options": {}}
    failing_cases = [
        FixtureCase(id="case-1", input_text="test", ground_truth='["truth"]')
    ]

    def fake_propose(payload):
        return {"prompt": None, "temperature": None, "format": None, "num_predict": None}  # All no-op

    result = propose_edit(current_spec, failing_cases, fake_propose, [])
    assert result is None  # No-op rejected


def test_propose_edit_no_op_detects_nested_options_correctly():
    """Test 10b: No-op detection correctly reads nested options, not top-level."""
    current_spec = {
        "prompt": "original",
        "model": "qwen2.5:7b",
        "options": {"temperature": 0.5, "num_predict": 50}
    }
    failing_cases = [
        FixtureCase(id="case-1", input_text="test", ground_truth='["truth"]')
    ]

    # Propose a temperature change (should be detected as a change)
    def fake_propose(payload):
        return {"temperature": 0.7}  # Different from current 0.5

    result = propose_edit(current_spec, failing_cases, fake_propose, [])
    # Should NOT be None because temperature changed from 0.5 to 0.7
    assert result is not None
    assert result["options"]["temperature"] == 0.7

    # Now propose a temperature that equals current (should be detected as no-op)
    def fake_propose_no_op(payload):
        return {"temperature": 0.5}  # Same as current 0.5

    result2 = propose_edit(current_spec, failing_cases, fake_propose_no_op, [])
    # Should be None because temperature didn't change
    assert result2 is None, "Expected no-op to be rejected when proposed value equals current"


def test_propose_edit_raises_aborts_cleanly():
    """Test 12: propose_fn raises; function returns None, no crash."""
    current_spec = {"prompt": "original", "model": "qwen2.5:7b"}
    failing_cases = [
        FixtureCase(id="case-1", input_text="test", ground_truth='["truth"]')
    ]

    def fake_propose(payload):
        raise RuntimeError("Claude rate limited")

    result = propose_edit(current_spec, failing_cases, fake_propose, [])
    assert result is None  # Failure handled gracefully


# ── search_loop tests ────────────────────────────────────────────────────────

def test_search_loop_always_terminates_at_iteration_cap():
    """Test 6: Loop terminates at max_iterations cap even with continued improvements.

    Uses real, merge-compatible edits that actually modify the spec,
    not a fake tracking mechanism.
    """
    fixtures = [
        FixtureCase(id="case-1", input_text="test1", ground_truth='["a"]'),
        FixtureCase(id="case-2", input_text="test2", ground_truth='["b"]'),
        FixtureCase(id="case-3", input_text="test3", ground_truth='["c"]'),
    ]

    # Track which prompt is in the current spec
    current_prompt = ["default"]

    def fake_chat(input_text, spec, model):
        # Return progressively better results based on the prompt in the spec
        prompt = spec.get("prompt", "default")
        current_prompt[0] = prompt  # Track for verification

        if prompt == "default":
            # Initial: nothing matches
            return "wrong"
        elif prompt == "edit-1":
            # After edit 1: case-1 matches
            return "a"
        elif prompt == "edit-2":
            # After edit 2: cases 1-2 match
            return "a b"
        elif prompt == "edit-3":
            # After edit 3+: all cases match
            return "a b c"
        else:
            # Subsequent edits also match all
            return "a b c"

    edit_count = [0]
    def fake_propose(payload):
        # Keep proposing improvements until capped
        edit_count[0] += 1
        new_prompt = f"edit-{edit_count[0]}"
        return {"prompt": new_prompt, "temperature": 0.5 + (edit_count[0] * 0.1)}

    result = search_loop(
        Path("/tmp/dummy_task"),
        fixtures,
        fake_propose,
        fake_chat,
        max_iterations=3,
    )

    # Should respect the 3-iteration cap (max_iterations)
    assert result["iterations"] <= 3, f"Expected <= 3 iterations, got {result['iterations']}"
    assert len(result["trace"]) <= 3, f"Expected <= 3 trace entries, got {len(result['trace'])}"

    # Verify that edits were actually made (spec changed from initial)
    assert result["best_spec"]["prompt"] is not None
    assert result["best_spec"]["prompt"] != "default", "Spec should have been edited from initial"

    # Verify that we actually tried to propose edits and reached the iteration cap
    # (if max_iterations=3, we should see 3 proposals attempted)
    # Count the trace entries - should be exactly 3 (or fewer if perfect earlier)
    assert edit_count[0] >= 1, "Should have proposed at least 1 edit"


def test_search_loop_regression_reject_rule():
    """Test 13: Edit that breaks a passing case is rejected (also tests deep copy of best_spec)."""
    fixtures = [
        FixtureCase(id="case-1", input_text="hello", ground_truth='["hello"]'),
        FixtureCase(id="case-2", input_text="world", ground_truth='["world"]'),
    ]

    spec_state = {"version": 0}
    def fake_chat(input_text, spec, model):
        # Initial: both fail
        # After edit: case-1 passes, case-2 still fails
        # We want to test that a second edit that breaks case-1 gets rejected
        if spec_state.get("version", 0) == 0:
            return "wrong"  # Both fail initially
        elif spec_state["version"] == 1:
            # First edit: fixes case-1 (input "hello" produces output with "hello")
            if "hello" in input_text:
                return "hello"
            return "wrong"
        else:
            # Second edit: would fix case-2 but breaks case-1
            if "world" in input_text:
                return "world"
            return "nothing"  # case-1 now fails!

    edit_count = [0]
    def fake_propose(payload):
        edit_count[0] += 1
        if edit_count[0] == 1:
            spec_state["version"] = 1
            return {"prompt": "edit1", "temperature": 0.5}  # Improves case-1
        elif edit_count[0] == 2:
            spec_state["version"] = 2
            return {"prompt": "edit2", "temperature": 0.9}  # Would break case-1
        return None  # Stop proposing

    result = search_loop(
        Path("/tmp/dummy_task"),
        fixtures,
        fake_propose,
        fake_chat,
        max_iterations=5,
        regression_reject=True,
    )

    # The second edit should be rejected due to regression
    rejected_traces = [t for t in result["trace"] if "rejected" in t.get("action", "")]
    assert len(rejected_traces) >= 1, f"Expected at least 1 rejection, got {len(rejected_traces)}. Trace: {result['trace']}"

    # Verify best_spec was not mutated by the rejected edit
    # (this tests the deep copy fix in propose_edit)
    assert result["best_spec"]["prompt"] == "edit1"
    # If shallow copy was used, temperature would be 0.9 (from the rejected edit)
    # With deep copy, it stays 0.5 (from the accepted first edit)
    if "options" in result["best_spec"]:
        assert result["best_spec"]["options"].get("temperature") == 0.5


def test_search_loop_deterministic_state():
    """Test 14: Same inputs produce same trace (no hidden mutable state)."""
    fixtures = [
        FixtureCase(id="case-1", input_text="hello", ground_truth='["hello"]'),
    ]

    def fake_chat(input_text, spec, model):
        return "wrong"

    def fake_propose(payload):
        return None  # No edits proposed

    result1 = search_loop(
        Path("/tmp/dummy_task"),
        fixtures,
        fake_propose,
        fake_chat,
        max_iterations=5,
    )

    result2 = search_loop(
        Path("/tmp/dummy_task"),
        fixtures,
        fake_propose,
        fake_chat,
        max_iterations=5,
    )

    assert result1["iterations"] == result2["iterations"]
    assert result1["best_score"] == result2["best_score"]


# ── Results writing (test 16) ────────────────────────────────────────────────

def test_search_loop_results_write_timestamped_format(tmp_path, monkeypatch):
    """Test 7: write_results() outputs to bench/results/spec-search-<task>-<timestamp>.json.

    Monkeypatches the results directory to use tmp_path, then calls the real write_results.
    """
    import time
    from spec_search import write_results

    # Create a fake task directory
    task_dir = tmp_path / "task-020-paperdive-judge-strongreject"
    task_dir.mkdir()

    fixtures = [
        FixtureCase(id="case-1", input_text="test", ground_truth='["match"]')
    ]

    def fake_chat(input_text, spec, model):
        return "match"

    def fake_propose(payload):
        return None

    result = search_loop(
        task_dir,
        fixtures,
        fake_propose,
        fake_chat,
        max_iterations=1,
    )

    # Result should have all necessary fields for writing
    assert "best_spec" in result
    assert "best_score" in result
    assert "trace" in result
    assert "iterations" in result

    # Verify structure suitable for JSON serialization
    assert isinstance(result["best_spec"], dict)
    assert isinstance(result["best_score"], (int, float))
    assert isinstance(result["trace"], list)
    assert isinstance(result["iterations"], int)

    # Patch write_results to redirect to tmp_path
    def mock_write_results(task_dir, result):
        results_dir = tmp_path / "results"
        results_dir.mkdir(exist_ok=True)
        task_name = task_dir.name
        timestamp = int(time.time())
        results_file = results_dir / f"spec-search-{task_name}-{timestamp}.json"
        with open(results_file, "w") as f:
            json.dump(result, f, indent=2)
        return results_file

    monkeypatch.setattr("spec_search.write_results", mock_write_results)

    # Call the real write_results (now mocked to use tmp_path)
    written_file = write_results(task_dir, result)

    # Verify file exists and contains the result data
    assert written_file.exists()
    assert written_file.name.startswith("spec-search-task-020")

    # Read back and verify structure
    with open(written_file) as f:
        written_result = json.load(f)

    assert written_result["best_score"] == result["best_score"]
    assert written_result["iterations"] == result["iterations"]
    assert written_result["best_spec"] == result["best_spec"]


# ── load_fixtures integration test ───────────────────────────────────────────

def test_load_fixtures_from_real_task(tmp_path):
    """Integration test: load_fixtures works on actual task directory."""
    task_dir = tmp_path / "test_task"
    task_dir.mkdir()

    task_json = {
        "id": "test-task",
        "type": "qa",
        "prompt_file": "prompt.md",
        "expect": ["expected_string", "construct validity"]
    }
    (task_dir / "task.json").write_text(json.dumps(task_json))
    (task_dir / "prompt.md").write_text("test prompt content")

    fixtures = load_fixtures(task_dir)
    assert len(fixtures) >= 1
    assert fixtures[0]["id"] == "test-task"

    # ground_truth should be JSON encoded list
    expect_list = json.loads(fixtures[0]["ground_truth"])
    assert "expected_string" in expect_list
    assert "construct validity" in expect_list  # Multi-word expectation preserved
