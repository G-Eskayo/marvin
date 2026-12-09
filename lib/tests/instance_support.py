"""Shared utilities for instance-based testing (ADR 0071)."""
import subprocess
from pathlib import Path


def engine(tmp_path: Path, origin: str | None) -> Path:
    """Create a temporary git repo (engine) with an optional origin."""
    e = tmp_path / f"engine{len(list(tmp_path.glob('engine*')))}"
    e.mkdir()
    subprocess.run(["git", "init", "-q", str(e)], check=True)
    if origin:
        subprocess.run(["git", "-C", str(e), "remote", "add", "origin", origin], check=True)
    return e
