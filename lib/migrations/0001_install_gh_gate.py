"""Migration 0001: Install the GitHub gate binary.

The gate sits between MARVIN and the GitHub API, enforcing budget limits and catching
rate-limit spikes before they touch the quota. This migration runs bin/install-gh-gate.sh
once per machine (macOS only, skipped on Linux).
"""
import subprocess
import sys
from pathlib import Path

ID = "0001_install_gh_gate"
OS = {"macos"}
SAFE = True


class MigrationError(Exception):
    """gh_gate installation failed."""


def execute(conn) -> None:
    """Install the gh-gate binary by running the install script."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from migration_runner import MigrationError as MigrationRunnerError

    script = Path(__file__).resolve().parents[1] / ".." / "bin" / "install-gh-gate.sh"
    if not script.exists():
        raise MigrationRunnerError(f"install script not found: {script}")

    try:
        result = subprocess.run(["/bin/bash", str(script)], capture_output=True, timeout=60, check=False)
        if result.returncode != 0:
            stderr = result.stderr.decode(errors="replace").strip()
            raise MigrationRunnerError(f"installation failed: {stderr}")
    except subprocess.TimeoutExpired as exc:
        raise MigrationRunnerError(f"installation timed out") from exc
