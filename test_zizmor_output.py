#!/usr/bin/env python3
"""Debug zizmor output to understand what it reports."""
import subprocess
import tempfile
from pathlib import Path

# Create a temporary directory with an unpinned action
with tempfile.TemporaryDirectory() as tmpdir:
    tmpdir = Path(tmpdir)
    workflow_dir = tmpdir / ".github" / "workflows"
    workflow_dir.mkdir(parents=True)

    # Create an unpinned workflow
    unpinned = workflow_dir / "unpinned.yml"
    unpinned.write_text("""name: Test
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
""")

    # Run zizmor and capture output
    print("=" * 60)
    print("Running zizmor on unpinned action workflow...")
    print("=" * 60)
    result = subprocess.run(["zizmor", str(unpinned)], capture_output=True, text=True, timeout=10)

    print(f"Exit code: {result.returncode}")
    print(f"\nStdout:\n{result.stdout}")
    print(f"\nStderr:\n{result.stderr}")

    # Try with --format json if available
    print("\n" + "=" * 60)
    print("Trying with --format json...")
    print("=" * 60)
    result = subprocess.run(["zizmor", "--format", "json", str(unpinned)],
                          capture_output=True, text=True, timeout=10)

    print(f"Exit code: {result.returncode}")
    print(f"\nStdout:\n{result.stdout}")
    print(f"\nStderr:\n{result.stderr}")

    # Try listing available options
    print("\n" + "=" * 60)
    print("Zizmor version and help...")
    print("=" * 60)
    result = subprocess.run(["zizmor", "--version"], capture_output=True, text=True, timeout=10)
    print(f"Version output:\n{result.stdout}{result.stderr}")
