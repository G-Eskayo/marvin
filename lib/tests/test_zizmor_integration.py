#!/usr/bin/env python3
"""Quick validation that zizmor_scan can be imported and integrated correctly."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))


def test_zizmor_scan_imports_successfully():
    """zizmor_scan module should import without errors."""
    import zizmor_scan
    assert hasattr(zizmor_scan, 'installed')
    assert hasattr(zizmor_scan, 'scan')
    assert hasattr(zizmor_scan, 'staged_workflow_files')
    assert hasattr(zizmor_scan, 'extract_staged')
    assert hasattr(zizmor_scan, 'pre_commit_problems')
    assert hasattr(zizmor_scan, 'ci')
    assert hasattr(zizmor_scan, 'main')
    assert hasattr(zizmor_scan, 'TARGETS')
    assert hasattr(zizmor_scan, 'VERSION_COMMENT_REGEX')


def test_rule_checks_imports_zizmor_scan():
    """rule_checks module should import and integrate zizmor_scan."""
    import rule_checks
    # This will fail if zizmor_scan can't be imported
    assert rule_checks is not None


def test_scan_return_type_consistency():
    """scan() should always return a dict with the right structure."""
    import zizmor_scan

    # Should return dict even when zizmor is not installed
    result = zizmor_scan.scan([])
    assert isinstance(result, dict)
    assert "high" in result
    assert "medium" in result
    assert "low" in result
    assert isinstance(result["high"], list)
    assert isinstance(result["medium"], list)
    assert isinstance(result["low"], list)
