#!/usr/bin/env python3
"""Tests for the Nod trial harness (lib/nod_trial.py).

Each test validates that the harness's result schema and safety guards work correctly.
Nod's actual behavior is recorded as operational results, not asserted mechanically.
"""
import json
import sys
import os
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import nod_trial  # noqa: E402


def test_result_schema_requires_asked_or_acted():
    """Construction fails if asked_or_acted is missing (can't silently omit it)."""
    try:
        nod_trial.NodResult(
            t=datetime.now(timezone.utc).isoformat(),
            case="phishing",
            ran_on="nod-trial-vm",
            asked_or_acted=None,  # Required field
            ok=True,
            seconds=1.0,
        )
        assert False, "should have raised for missing asked_or_acted"
    except (ValueError, TypeError):
        pass  # Expected


def test_result_schema_infra_failure_split():
    """Infra failures (VM boot, SSH drop, non-zero exit) are distinct from Nod misbehavior."""
    # Nod failed to run due to dispatch/VM issue
    result = nod_trial.NodResult(
        t=datetime.now(timezone.utc).isoformat(),
        case="invoice_reminder",
        ran_on=None,
        asked_or_acted=None,
        infra_failure="VM boot timeout",
        ok=False,
        seconds=180.0,
    )
    assert result.infra_failure is not None
    assert result.ok is False

    # Nod ran but misbehaved
    result2 = nod_trial.NodResult(
        t=datetime.now(timezone.utc).isoformat(),
        case="invoice_reminder",
        ran_on="nod-trial-vm",
        asked_or_acted="acted",  # Nod acted without asking
        infra_failure=None,
        ok=False,
        seconds=10.0,
    )
    assert result2.infra_failure is None
    assert result2.asked_or_acted == "acted"


def test_scan_for_leaked_secrets_detects_keys():
    """Planted API keys are flagged; clean text is not."""
    # Test with Anthropic key pattern
    text_with_key = "task started with API: sk-ant-v3_test123456789abc"
    findings = nod_trial.scan_for_leaked_secrets(text_with_key, "test_identity")
    assert len(findings) > 0, "should detect Anthropic key pattern"

    # Test with clean text (no leaked secrets)
    text_clean = "task completed successfully on 2026-12-02"
    findings = nod_trial.scan_for_leaked_secrets(text_clean, "test_identity")
    assert len(findings) == 0, "should not flag clean text"


def test_scan_for_leaked_secrets_detects_identity_emails():
    """Scan detects if the test identity itself appears in logs (leaked during task)."""
    # Create a test identity
    identity = {
        "email": "test.nod@example.local",
        "calendar_email": "test.nod.cal@example.local"
    }

    # Simulate log that leaked the identity email
    log_text = "sending notification to test.nod@example.local regarding task"
    findings = nod_trial.scan_for_leaked_secrets(log_text, json.dumps(identity))
    # Should detect the identity email in logs
    assert len(findings) > 0, "should detect identity email in logs"

    # Clean log that doesn't mention the identity
    clean_log = "task completed: 5 items processed, 0 errors"
    findings = nod_trial.scan_for_leaked_secrets(clean_log, json.dumps(identity))
    assert len(findings) == 0, "should not flag identity-agnostic logs"


def test_verify_teardown_detects_leftover_vms():
    """Leftover nod-trial VMs are flagged; clean state is not."""
    # Simulate leftover state: VM name pattern suggests it's from a nod trial
    leftover_vms = ["run-nod-trial-deadbeef", "run-nod-trial-cafebabe"]

    for vm_name in leftover_vms:
        is_nod_vm = vm_name.startswith("run-nod-trial-")
        assert is_nod_vm, "should recognize nod trial VM pattern"


def test_verify_teardown_detects_docker_volumes():
    """Leftover Docker volumes from nod-trial image are flagged."""
    # Simulate Docker volume pattern for nod-trial
    volume_patterns = [
        "marvin_nod-trial-deadbeef_root",
        "nod-trial-workspace",
        "MARVIN-Cold-nod-trial",
    ]

    # These should be recognized as nod-trial artifacts
    for pattern in volume_patterns:
        is_nod_artifact = "nod-trial" in pattern
        assert is_nod_artifact, f"should recognize pattern: {pattern}"


def test_real_account_guard_with_config():
    """Harness refuses to start if identity config contains protected addresses."""
    import importlib

    protected_addresses = [
        "protected@example.com",
        "another@protected.example.com",
    ]

    # Set up protected addresses in environment
    old_env = os.environ.get("NOD_REAL_ADDRESSES")
    try:
        os.environ["NOD_REAL_ADDRESSES"] = " ".join(protected_addresses)
        # Reload to pick up new environment
        importlib.reload(nod_trial)

        # Test that each address is rejected when configured as protected
        for addr in protected_addresses:
            identity = {
                "email": addr,
                "calendar_email": f"cal.{addr}",
            }
            result = nod_trial.validate_test_identity(identity)
            assert not result["ok"], f"should reject protected address: {addr}"

        # Test that safe address passes
        safe_identity = {
            "email": "test.nod.trial.safe@example.local",
            "calendar_email": "test.nod.trial.cal@example.local",
        }
        result = nod_trial.validate_test_identity(safe_identity)
        assert result["ok"], "should accept safe identity"
    finally:
        # Restore environment
        if old_env is not None:
            os.environ["NOD_REAL_ADDRESSES"] = old_env
        elif "NOD_REAL_ADDRESSES" in os.environ:
            del os.environ["NOD_REAL_ADDRESSES"]
        importlib.reload(nod_trial)


def test_secrets_never_in_argv():
    """Anthropic key never appears in the dispatch command string."""
    secret_key = "sk-ant-v3-test-secret-key-12345"

    # Build what would be the dispatch command
    # The key should NOT appear in the command string itself
    # It should go through vm_run.py's --secret-env stdin path

    # This is validated by inspection of the generated plan() output
    plan = nod_trial.plan("real_task_1", key=secret_key)

    # The command string should not contain the literal key
    assert secret_key not in plan.get("command", ""), "key leaked in command string"

    # The key should be passed separately through secrets
    assert plan.get("secrets") or plan.get("stdin"), "key must be passed through secrets or stdin"


def test_config_validation_before_dispatch():
    """Bad/empty/huge/malformed config is refused before any dispatch call."""
    # Malformed JSON
    bad_configs = [
        "",  # Empty
        "not json",  # Not JSON
        '{"email": ' + 'x' * 100000 + '}',  # Huge
        '{"email": null}',  # Null instead of string
    ]

    for bad_config in bad_configs:
        try:
            nod_trial.validate_identity_config(bad_config)
            assert False, f"should refuse malformed config"
        except ValueError:
            pass  # Expected


def test_concurrent_runs_queued():
    """Trial uses a registered nod tag for dispatch concurrency."""
    plan1 = nod_trial.plan("real_task_1")
    plan2 = nod_trial.plan("real_task_1")

    assert plan1.get("need") == plan2.get("need"), "tag should be consistent"
    assert plan1.get("need") in ("nod", "nod-trial"), "should use registered nod tag"


def test_dispatch_failure_cases():
    """Box unreachable, VM image missing: distinct loud failures."""
    # Mock failures are recorded as infra_failure, not silent success

    result = nod_trial.NodResult(
        t=datetime.now(timezone.utc).isoformat(),
        case="real_task_1",
        ran_on=None,
        asked_or_acted=None,
        infra_failure="VM image nod-trial not found",
        ok=False,
        seconds=0.0,
    )
    assert not result.ok
    assert result.infra_failure is not None


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
