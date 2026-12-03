"""Tests for priority-lowering in dispatched jobs (ADR 0078, marvin #1456)."""
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import task_dispatch as td  # noqa: E402


def test_wrapper_script_is_syntactically_valid():
    # Test 16: generated script is syntactically valid (bash -n)
    script = td._build_wrapper_script("echo hi", "task123", "label", "device-1")
    result = subprocess.run(["/bin/bash", "-n"], input=script, capture_output=True, text=True)
    assert result.returncode == 0, f"Syntax error in wrapper: {result.stderr}"


def test_wrapper_invokes_taskpolicy_when_available(tmp_path):
    # Test 17: with fake taskpolicy stub on PATH, it's invoked with -b -p <pid> before real command
    stub_taskpolicy = tmp_path / "taskpolicy"
    stub_taskpolicy.write_text(f"""#!/bin/bash
echo "taskpolicy called with: $@" >> {tmp_path / "calls.log"}
exit 0
""")
    stub_taskpolicy.chmod(0o755)

    script = td._build_wrapper_script("echo 'hello world'", "task123", "label", "device-1")

    env = {"PATH": str(tmp_path) + ":/bin:/usr/bin", "HOME": str(tmp_path)}
    result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, env=env)
    assert result.returncode == 0
    assert result.stdout.strip() == "hello world"

    # Verify taskpolicy was called with correct arguments, including a numeric PID after -p
    calls_log = tmp_path / "calls.log"
    assert calls_log.exists(), "taskpolicy stub was never invoked"
    content = calls_log.read_text()
    # Verify -b and -p are present, and that a numeric PID follows -p
    assert "-b" in content, f"Expected '-b' in taskpolicy call, got: {content}"
    # Extract the PID that was passed: should be numeric after -p
    import re
    match = re.search(r'-p\s+(\d+)', content)
    assert match, f"Expected numeric PID after -p in taskpolicy call, got: {content}"
    assert match.group(1).isdigit(), f"PID should be numeric, got: {match.group(1)}"


def test_wrapper_falls_back_to_renice_when_taskpolicy_missing(tmp_path):
    # Test 18: with taskpolicy absent but renice present, wrapper uses renice
    # Build an isolated PATH with only needed shims, no /usr/bin which has real taskpolicy
    stub_renice = tmp_path / "renice"
    stub_renice.write_text(f"""#!/bin/bash
echo "renice called with: $@" >> {tmp_path / "calls.log"}
exit 0
""")
    stub_renice.chmod(0o755)

    script = td._build_wrapper_script("echo 'hello from renice'", "task123", "label", "device-1")

    # Isolated PATH: only /bin (bash builtins) and tmp_path (our stubs), not /usr/bin (real taskpolicy)
    env = {"PATH": str(tmp_path) + ":/bin", "HOME": str(tmp_path)}
    result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, env=env)
    assert result.returncode == 0
    assert result.stdout.strip() == "hello from renice"

    # Verify renice was called with correct arguments, including numeric PID
    calls_log = tmp_path / "calls.log"
    assert calls_log.exists(), "renice stub was never invoked"
    content = calls_log.read_text()
    assert "-n 10" in content, f"Expected '-n 10' in renice call, got: {content}"
    # Verify numeric PID after -p
    import re
    match = re.search(r'-p\s+(\d+)', content)
    assert match, f"Expected numeric PID after -p in renice call, got: {content}"
    assert match.group(1).isdigit(), f"PID should be numeric, got: {match.group(1)}"


def test_wrapper_still_runs_when_both_tools_missing(tmp_path):
    # Test 19: with neither taskpolicy nor renice, job still runs and exits with command's code
    script = td._build_wrapper_script("echo 'no tools'; exit 42", "task123", "label", "device-1")

    # Empty PATH to ensure neither tool is available
    env = {"PATH": "/nonexistent", "HOME": str(tmp_path)}
    result = subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True, env=env)
    assert result.returncode == 42
    assert "no tools" in result.stdout


def test_concurrent_wrapper_runs_independent_priority(tmp_path):
    # Test 20: two wrapper scripts run concurrently, each lowers their own PID independently
    stub_taskpolicy = tmp_path / "taskpolicy"
    stub_taskpolicy.write_text(f"""#!/bin/bash
echo "$@" >> {tmp_path / "pids.log"}
exit 0
""")
    stub_taskpolicy.chmod(0o755)

    script1 = td._build_wrapper_script("sleep 0.1; echo job1", "task1", "label1", "device-1")
    script2 = td._build_wrapper_script("sleep 0.1; echo job2", "task2", "label2", "device-1")

    env = {"PATH": str(tmp_path) + ":/bin:/usr/bin", "HOME": str(tmp_path)}

    # Run both concurrently
    proc1 = subprocess.Popen(["/bin/bash", "-c", script1], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=env, text=True)
    proc2 = subprocess.Popen(["/bin/bash", "-c", script2], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=env, text=True)

    out1, _ = proc1.communicate(timeout=10)
    out2, _ = proc2.communicate(timeout=10)

    assert proc1.returncode == 0 and proc2.returncode == 0
    assert "job1" in out1 and "job2" in out2

    # Verify both jobs had their own PIDs lowered independently
    pids_log = tmp_path / "pids.log"
    assert pids_log.exists(), "taskpolicy was never invoked"
    content = pids_log.read_text().strip()
    lines = content.split('\n')
    assert len(lines) >= 2, f"Expected at least 2 taskpolicy invocations (one per job), got: {content}"

    # Extract all PIDs passed with -p from each line
    import re
    pids = []
    for line in lines:
        match = re.search(r'-p\s+(\d+)', line)
        if match:
            pids.append(int(match.group(1)))

    # Should have 2 distinct PIDs (one for each job's subshell)
    assert len(pids) >= 2, f"Expected at least 2 PIDs in taskpolicy calls, got: {pids}"
    # Both PIDs should be non-zero and numeric
    assert all(p > 0 for p in pids), f"All PIDs should be positive, got: {pids}"
