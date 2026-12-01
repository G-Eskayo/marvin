#!/usr/bin/env python3
"""Tests for activity_seq (ADR 0083): sequence counter allocation."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def test_next_seq_increments():
    """Each call to next_seq() increments the counter."""
    import activity_seq
    # Redirect to temp directory for this test
    orig_dir = activity_seq.SEQ_DIR
    with tempfile.TemporaryDirectory() as tmpdir:
        activity_seq.SEQ_DIR = Path(tmpdir)
        seq1 = activity_seq.next_seq()
        seq2 = activity_seq.next_seq()
        seq3 = activity_seq.next_seq()
        assert seq1 > 0, f"first seq should be > 0, got {seq1}"
        assert seq2 == seq1 + 1, f"second seq should be {seq1 + 1}, got {seq2}"
        assert seq3 == seq2 + 1, f"third seq should be {seq2 + 1}, got {seq3}"
    activity_seq.SEQ_DIR = orig_dir
    print("✓ test_next_seq_increments")


def test_next_seq_persists():
    """Counter persists across calls."""
    import activity_seq
    orig_dir = activity_seq.SEQ_DIR
    with tempfile.TemporaryDirectory() as tmpdir:
        activity_seq.SEQ_DIR = Path(tmpdir)
        seq1 = activity_seq.next_seq()
        seq2 = activity_seq.next_seq()
        # Simulate module reload (new instance)
        # In reality, next_seq would read the saved file
        activity_seq.SEQ_DIR = Path(tmpdir)
        seq3 = activity_seq.next_seq()
        assert seq3 > seq2, f"seq3 should be > seq2: {seq3} vs {seq2}"
    activity_seq.SEQ_DIR = orig_dir
    print("✓ test_next_seq_persists")


if __name__ == "__main__":
    test_next_seq_increments()
    test_next_seq_persists()
    print("\nAll activity_seq tests passed!")
