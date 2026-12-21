#!/usr/bin/env python
"""Validate margin fixes by running affected tests 20 times."""
import subprocess
import sys
from pathlib import Path

def run_test_file(test_file, runs=20, label="alone"):
    """Run a test file N times and report results."""
    print(f"\n{'='*70}")
    print(f"Validating {test_file} ({runs} times, {label})")
    print('='*70)

    failures = []
    for i in range(1, runs + 1):
        result = subprocess.run(
            [sys.executable, "-m", "pytest", test_file, "-q"],
            capture_output=True,
            text=True
        )
        status = "✓" if result.returncode == 0 else "✗"
        print(f"  Run {i:2d}: {status}", end="", flush=True)
        if (i % 5) == 0:
            print()

        if result.returncode != 0:
            failures.append((i, result.stdout + result.stderr))
            print(f"\n    FAILED: {result.stdout.splitlines()[-1] if result.stdout else 'unknown error'}")

    print()
    if failures:
        print(f"❌ FAILED on {len(failures)} runs:")
        for run_num, output in failures[:3]:  # Show first 3 failures
            print(f"\n  Run {run_num}:\n{output[:300]}")
        return False
    else:
        print(f"✅ All {runs} runs PASSED")
        return True

if __name__ == "__main__":
    files = [
        "lib/tests/test_verify_slot_wait.py",
        "lib/tests/test_dispatch_fallback.py",
    ]

    print("PHASE 1: 20 runs alone for each file")
    all_passed = True
    for test_file in files:
        if not run_test_file(test_file, runs=20, label="alone"):
            all_passed = False

    if all_passed:
        print("\n" + "="*70)
        print("✅ VALIDATION PASSED: All tests stable across 20 runs")
        print("="*70)
        sys.exit(0)
    else:
        print("\n" + "="*70)
        print("❌ VALIDATION FAILED: Tests flaked during 20-run validation")
        print("="*70)
        sys.exit(1)
