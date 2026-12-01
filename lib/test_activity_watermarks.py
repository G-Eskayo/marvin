#!/usr/bin/env python3
"""Tests for activity_watermarks (ADR 0083): receiver-side dedup and gap detection."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def test_watermark_tracking():
    """Watermarks track the highest seq applied per machine."""
    import activity_watermarks

    orig_path = activity_watermarks.WATERMARKS_PATH
    with tempfile.TemporaryDirectory() as tmpdir:
        activity_watermarks.WATERMARKS_PATH = Path(tmpdir) / "watermarks.json"

        # Initial watermark is 0
        assert activity_watermarks.get_watermark("machine-1") == 0

        # Update watermark
        activity_watermarks.update_watermark("machine-1", 5)
        assert activity_watermarks.get_watermark("machine-1") == 5

        # Only update if higher
        activity_watermarks.update_watermark("machine-1", 3)
        assert activity_watermarks.get_watermark("machine-1") == 5, "Lower seq should not update"

        # Update to higher
        activity_watermarks.update_watermark("machine-1", 10)
        assert activity_watermarks.get_watermark("machine-1") == 10

        # Independent machines
        activity_watermarks.update_watermark("machine-2", 7)
        assert activity_watermarks.get_watermark("machine-1") == 10
        assert activity_watermarks.get_watermark("machine-2") == 7

        activity_watermarks.WATERMARKS_PATH = orig_path
        print("✓ test_watermark_tracking")


def test_watermark_persistence():
    """Watermarks persist across calls."""
    import activity_watermarks

    orig_path = activity_watermarks.WATERMARKS_PATH
    with tempfile.TemporaryDirectory() as tmpdir:
        activity_watermarks.WATERMARKS_PATH = Path(tmpdir) / "watermarks.json"

        activity_watermarks.update_watermark("machine-1", 5)

        # Simulate reload
        watermarks = activity_watermarks.load_watermarks()
        assert watermarks.get("machine-1") == 5

        # New instance would still read it
        activity_watermarks.update_watermark("machine-1", 10)
        watermarks = activity_watermarks.load_watermarks()
        assert watermarks.get("machine-1") == 10

        activity_watermarks.WATERMARKS_PATH = orig_path
        print("✓ test_watermark_persistence")


if __name__ == "__main__":
    test_watermark_tracking()
    test_watermark_persistence()
    print("\nAll activity_watermarks tests passed!")
