"""Debug test to understand why workflow_problems() returns empty."""
import sys
import subprocess
from pathlib import Path
import tempfile
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
import rule_checks as rc


@pytest.mark.requires_tool("zizmor")
def test_workflow_problems_directly(tmp_path):
    """Test workflow_problems() directly on a staged workflow."""
    # Create a temp repo
    repo = tmp_path / "repo"
    repo.mkdir()

    # Initialize git repo
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)

    # Create initial commit
    (repo / "README.md").write_text("hi\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

    # Create and stage the unpinned workflow (must be valid GitHub Actions YAML)
    workflow_dir = repo / ".github" / "workflows"
    workflow_dir.mkdir(parents=True)
    workflow_file = workflow_dir / "ci.yml"
    workflow_file.write_text("""name: Test
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
""")
    subprocess.run(["git", "-C", str(repo), "add", ".github/workflows/ci.yml"], check=True)

    # Check what's staged
    staged_result = subprocess.run(["git", "-C", str(repo), "diff", "--cached", "--name-only"],
                                  capture_output=True, text=True, check=True)
    print(f"\nStaged files: {staged_result.stdout}")

    # Call workflow_problems()
    print(f"\nCalling workflow_problems() with repo={repo}")
    staged = staged_result.stdout.strip().split("\n")
    print(f"Staged list: {staged}")

    problems = rc.workflow_problems(repo, staged)
    print(f"\nWorkflow problems returned: {problems}")
    print(f"Number of problems: {len(problems)}")

    # Also run zizmor directly on the file
    print(f"\nRunning zizmor directly on {workflow_file}:")
    result = subprocess.run(["zizmor", str(workflow_file)], capture_output=True, text=True, timeout=10)
    print(f"Exit code: {result.returncode}")
    print(f"Stdout:\n{result.stdout}")
    print(f"Stderr:\n{result.stderr}")

    # Check if the files exist
    print(f"\nFile exists: {workflow_file.exists()}")
    print(f".github/workflows dir exists: {workflow_dir.exists()}")
    print(f"Files in .github/workflows: {list(workflow_dir.glob('*'))}")

    assert len(problems) > 0, f"Expected workflow_problems to find issues, but got: {problems}"
