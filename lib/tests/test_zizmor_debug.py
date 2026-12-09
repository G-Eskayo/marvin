"""Debug test to understand zizmor's actual output format."""
import subprocess
from pathlib import Path
import tempfile
import pytest


@pytest.mark.requires_tool("zizmor")
def test_zizmor_output_on_unpinned_action():
    """See what zizmor actually outputs for an unpinned action."""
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

        # Run zizmor and see what it outputs
        result = subprocess.run(["zizmor", str(unpinned)], capture_output=True, text=True, timeout=10)

        print(f"\n\nZizmor exit code: {result.returncode}")
        print(f"Stdout:\n{result.stdout}")
        print(f"Stderr:\n{result.stderr}")

        # Check what keywords are in the output
        combined_output = (result.stdout + result.stderr).lower()
        print(f"\nSearching for severity keywords...")
        print(f"  'high' in output: {'high' in combined_output}")
        print(f"  'medium' in output: {'medium' in combined_output}")
        print(f"  'severity' in output: {'severity' in combined_output}")
        print(f"  'unpinned' in output: {'unpinned' in combined_output}")
        print(f"  'checkout' in output: {'checkout' in combined_output}")

        assert False, "Debug test - check the output above"
