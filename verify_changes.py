#!/usr/bin/env python3
"""Quick verification that the changes work correctly."""
import sys
import json
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import lib.dispatch_concurrency as dc

def test_unknown_top_level_key():
    """Verify unknown top-level keys are rejected."""
    clean, problems = dc.validate({"parallel": True, "unknown_key": 123})
    assert "unknown_key is not a known setting" in problems, f"Expected problem not found. Got: {problems}"
    print("✓ test_unknown_top_level_key PASSED")

def test_unknown_box_builds_key():
    """Verify unknown box_builds keys are rejected."""
    clean, problems = dc.validate({"box_builds": {"slots": 1, "unknown_box_key": 999}})
    assert "box_builds.unknown_box_key is not a known setting" in problems, f"Expected problem not found. Got: {problems}"
    assert clean["box_builds"]["slots"] == 1
    print("✓ test_unknown_box_builds_key PASSED")

def test_unknown_guards_key():
    """Verify unknown guards keys are rejected."""
    clean, problems = dc.validate({"guards": {"min_disk_gb": 20, "unknown_guard": 50}})
    assert "guards.unknown_guard is not a known setting" in problems, f"Expected problem not found. Got: {problems}"
    assert clean["guards"]["min_disk_gb"] == 20
    print("✓ test_unknown_guards_key PASSED")

def test_save_with_unknown_key():
    """Verify save() refuses unknown keys."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        p = Path(tmp_dir) / "d.json"
        try:
            dc.save({"parallel": True, "unknown_field": 123}, p)
            assert False, "Should have raised ValueError"
        except ValueError as e:
            assert "unknown_field is not a known setting" in str(e)
            assert not p.exists(), "File should not have been created"
            print("✓ test_save_with_unknown_key PASSED")

def test_lock_path_exists():
    """Verify _LOCK_PATH constant exists."""
    assert hasattr(dc, '_LOCK_PATH'), "_LOCK_PATH constant not found"
    expected = Path.home() / ".claude" / "dispatch" / "dispatch-set.lock"
    assert dc._LOCK_PATH == expected, f"Expected {expected}, got {dc._LOCK_PATH}"
    print("✓ test_lock_path_exists PASSED")

def test_guard_keys_exists():
    """Verify _GUARD_KEYS constant exists."""
    assert hasattr(dc, '_GUARD_KEYS'), "_GUARD_KEYS constant not found"
    assert dc._GUARD_KEYS == {"min_disk_gb": 10_000, "min_github_budget_pct": 100}
    print("✓ test_guard_keys_exists PASSED")

def test_top_level_keys_exists():
    """Verify _TOP_LEVEL_KEYS constant exists."""
    assert hasattr(dc, '_TOP_LEVEL_KEYS'), "_TOP_LEVEL_KEYS constant not found"
    expected_keys = ("parallel", "max_total", "max_per_project", "machine_slots", "credit_slots", "guards", "box_builds")
    assert dc._TOP_LEVEL_KEYS == expected_keys, f"Expected {expected_keys}, got {dc._TOP_LEVEL_KEYS}"
    print("✓ test_top_level_keys_exists PASSED")

def test_fcntl_imported():
    """Verify fcntl is imported."""
    import inspect
    source = inspect.getsource(dc)
    assert "import fcntl" in source, "fcntl not imported"
    print("✓ test_fcntl_imported PASSED")

def test_valid_config_still_works():
    """Verify that valid configs still work."""
    valid_config = {
        "parallel": True,
        "max_total": 3,
        "machine_slots": {"mac-mini-1": 2},
        "guards": {"min_disk_gb": 20}
    }
    clean, problems = dc.validate(valid_config)
    assert len(problems) == 0, f"Valid config should have no problems: {problems}"
    assert clean["parallel"] is True
    assert clean["max_total"] == 3
    print("✓ test_valid_config_still_works PASSED")

def test_shipped_config_loads():
    """Verify the shipped config still validates."""
    config_path = Path(__file__).resolve().parent / "config" / "dispatch.json"
    if config_path.exists():
        raw = json.loads(config_path.read_text())
        clean, problems = dc.validate(raw)
        assert len(problems) == 0, f"Shipped config has problems: {problems}"
        print("✓ test_shipped_config_loads PASSED")
    else:
        print("⊘ test_shipped_config_loads SKIPPED (config file not found)")

if __name__ == "__main__":
    try:
        test_unknown_top_level_key()
        test_unknown_box_builds_key()
        test_unknown_guards_key()
        test_save_with_unknown_key()
        test_lock_path_exists()
        test_guard_keys_exists()
        test_top_level_keys_exists()
        test_fcntl_imported()
        test_valid_config_still_works()
        test_shipped_config_loads()
        print("\n✅ All verification tests PASSED!")
        sys.exit(0)
    except Exception as e:
        print(f"\n❌ Verification FAILED: {e}", file=sys.stderr)
        import traceback
        traceback.print_exc()
        sys.exit(1)
