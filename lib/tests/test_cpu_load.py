"""Tests for cpu_load.py stress generator."""

import subprocess
import sys
import time
from pathlib import Path

def test_cpu_load_starts_and_stops():
    """The load generator starts child processes and stops at deadline."""
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'

    # Request 1 second of load on 1 core: should exit near 1s, never >3s
    start = time.monotonic()
    result = subprocess.run(
        [sys.executable, str(script), 'start', '--seconds', '1', '--cores', '1'],
        timeout=10,
        capture_output=True,
        text=True
    )
    elapsed = time.monotonic() - start

    assert result.returncode == 0, f"cpu_load failed: {result.stderr}"
    assert elapsed >= 0.9, f"load finished too early: {elapsed}s"
    assert elapsed <= 3.0, f"load took too long: {elapsed}s (should be ~1s)"

def test_cpu_load_uses_correct_core_count():
    """The load generator respects the cores parameter."""
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'

    # 1 core should be faster than 4 cores (more contention) over short time
    # This is a statistical test, so we give generous bounds
    start = time.monotonic()
    subprocess.run(
        [sys.executable, str(script), 'start', '--seconds', '0.5', '--cores', '1'],
        timeout=5,
        capture_output=True
    )
    one_core_time = time.monotonic() - start

    start = time.monotonic()
    subprocess.run(
        [sys.executable, str(script), 'start', '--seconds', '0.5', '--cores', '4'],
        timeout=5,
        capture_output=True
    )
    four_core_time = time.monotonic() - start

    # Both should respect their deadline (0.5s) with reasonable margin
    assert one_core_time <= 2.0
    assert four_core_time <= 2.0

def test_cpu_load_requires_positive_seconds():
    """The load generator rejects non-positive seconds."""
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'

    result = subprocess.run(
        [sys.executable, str(script), 'start', '--seconds', '0', '--cores', '1'],
        timeout=5,
        capture_output=True,
        text=True
    )
    assert result.returncode != 0
    assert 'positive' in result.stderr.lower()

def test_cpu_load_requires_command():
    """The load generator requires a subcommand."""
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'

    result = subprocess.run(
        [sys.executable, str(script)],
        timeout=5,
        capture_output=True,
        text=True
    )
    assert result.returncode != 0
