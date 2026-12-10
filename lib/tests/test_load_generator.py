"""Tests for load_generator.py."""

import subprocess
import sys
import os
import tempfile
import time
from pathlib import Path

import pytest


def run_load_gen(command, workers=1, max_seconds=None, output_dir=None, verbose=False):
    """Helper to run load_generator.py with given args."""
    args = [sys.executable, str(Path(__file__).parent.parent / 'load_generator.py'), 'run']
    args.extend(['--command', command])
    args.extend(['--workers', str(workers)])
    if max_seconds is not None:
        args.extend(['--max-seconds', str(max_seconds)])
    if output_dir:
        args.extend(['--output-dir', output_dir])
    if verbose:
        args.append('--verbose')

    result = subprocess.run(args, capture_output=True, text=True)
    return result


def test_load_gen_single_success():
    """Single worker, successful command."""
    result = run_load_gen('exit 0', workers=1)
    assert result.returncode == 0


def test_load_gen_single_failure():
    """Single worker, failing command."""
    result = run_load_gen('exit 1', workers=1)
    assert result.returncode == 1


def test_load_gen_multiple_success():
    """Multiple workers, all succeed."""
    result = run_load_gen('exit 0', workers=3)
    assert result.returncode == 0


def test_load_gen_multiple_one_fails():
    """Multiple workers, one fails."""
    result = run_load_gen('[ $WORKER_ID -eq 2 ] && exit 1 || exit 0', workers=3)
    # At least one worker failed, so overall exit should be non-zero
    assert result.returncode == 1  # At least one worker should have failed


def test_load_gen_timeout():
    """Worker timeout."""
    result = run_load_gen('sleep 10', workers=1, max_seconds=0.1)
    assert result.returncode == 1  # Should fail due to timeout


def test_load_gen_output_capture():
    """Output files are created."""
    with tempfile.TemporaryDirectory() as tmpdir:
        result = run_load_gen('echo hello', workers=2, output_dir=tmpdir, verbose=True)
        assert result.returncode == 0
        # Check that output files were created
        out_files = list(Path(tmpdir).glob('worker-*.out'))
        assert len(out_files) == 2


def test_load_gen_concurrent_timing():
    """Verify workers run concurrently (rough check)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        # 2 workers, each sleeps 0.5s. If serial, would take ~1.0s.
        # If concurrent, should take ~0.5s.
        start = time.time()
        result = run_load_gen('sleep 0.5', workers=2, output_dir=tmpdir)
        elapsed = time.time() - start
        assert result.returncode == 0
        # Concurrent should be faster than serial; allow 0.7s for overhead
        assert elapsed < 0.9  # 2 * 0.5 = 1.0s serial, should be ~0.5s concurrent


if __name__ == '__main__':
    pytest.main([__file__, '-v'])
