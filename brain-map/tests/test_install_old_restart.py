"""install.sh removes the old 4 a.m. restart job (marvin#176) without aborting a fresh install.

Only the remove_old_restart_job function is extracted and run, under the script's own `set -euo pipefail`, with a
fake launchctl on PATH and the plist path in tmp. The real installer (build, launchd) never runs.
"""
import re
import subprocess
from pathlib import Path

import pytest

INSTALL = Path(__file__).resolve().parents[1] / "install.sh"


def _function() -> str:
    src = INSTALL.read_text()
    m = re.search(r"^remove_old_restart_job\(\) \{\n.*?^\}\n", src, re.S | re.M)
    assert m, "install.sh defines remove_old_restart_job()"
    return m.group(0)


def _run(tmp_path, rc: int, message: str):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "launchctl"
    fake.write_text(f"#!/bin/sh\necho \"$@\" >> '{tmp_path}/calls'\necho '{message}' >&2\nexit {rc}\n")
    fake.chmod(0o755)
    plist = tmp_path / "com.marvin.desktoplive-restart.plist"
    plist.write_text("<plist/>")
    script = f"set -euo pipefail\nOLD_RESTART_PLIST='{plist}'\n{_function()}\nremove_old_restart_job\necho REACHED_END\n"
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30,
                         env={"PATH": f"{bin_dir}:/usr/bin:/bin", "HOME": str(tmp_path)})
    return out, plist


def test_the_install_calls_the_function():
    src = INSTALL.read_text()
    assert re.search(r"^remove_old_restart_job$", src, re.M)
    assert "desktoplive-restart\" 2>/dev/null || true" not in src


def test_unloaded_job_is_removed_and_install_continues(tmp_path):
    out, plist = _run(tmp_path, 0, "")
    assert out.returncode == 0 and "REACHED_END" in out.stdout
    assert not plist.exists()
    assert "bootout gui/" in (tmp_path / "calls").read_text()
    assert "com.marvin.desktoplive-restart" in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("rc,message", [
    (3, "Boot-out failed: 3: No such process"),
    (113, "Could not find specified service"),
    (113, "Could not find service \"com.marvin.desktoplive-restart\" in domain for port"),
    (5, "Boot-out failed: 5: service is not in a loaded state"),
])
def test_never_loaded_is_fine_under_set_e(tmp_path, rc, message):
    """A fresh Mac never had the old job: launchctl fails, and the install must go on (the review's set -e bug)."""
    out, plist = _run(tmp_path, rc, message)
    assert out.returncode == 0, out.stderr
    assert "REACHED_END" in out.stdout
    assert not plist.exists()


def test_a_real_failure_stops_the_install_and_says_why(tmp_path):
    out, plist = _run(tmp_path, 1, "Boot-out failed: 1: Operation not permitted")
    assert out.returncode != 0
    assert "REACHED_END" not in out.stdout
    assert "Operation not permitted" in out.stderr
    assert "com.marvin.desktoplive-restart" in out.stderr
    assert plist.exists(), "a job that couldn't be unloaded keeps its plist"
