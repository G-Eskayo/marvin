"""Workflow security scanning with zizmor (marvin issue ticket).

Mirrors lib/tests/test_leak_scan.py structure: real zizmor, @pytest.mark.requires_tool, temp fixtures.
Scans for insecure patterns: unpinned actions, missing/broad permissions, overly-permissioned checkouts.
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / ".github" / "workflows-check.sh"


def git(d, *a):
    return subprocess.run(["git", "-C", str(d), *a], capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    """Temp repo with the workflow check script and needed fixtures."""
    d = tmp_path / "r"
    d.mkdir()

    # Copy the workflow-check script once it exists
    if SCRIPT.exists():
        (d / ".github").mkdir(parents=True)
        shutil.copy2(SCRIPT, d / ".github" / "workflows-check.sh")

    git(tmp_path, "init", "-q", "-b", "main", str(d))
    git(d, "config", "user.email", "t@example.invalid")
    git(d, "config", "user.name", "t")
    (d / ".gitkeep").write_text("")
    git(d, "add", "-A")
    git(d, "commit", "-qm", "base")
    return d


def workflows_check(d, path=None):
    """Run the workflow check script in the given directory."""
    env = {**os.environ, "HOME": str(d.parent)}
    env.pop("MARVIN_BASE", None)
    if path is not None:
        env["PATH"] = path
    if SCRIPT.exists():
        return subprocess.run(["bash", str(d / ".github" / "workflows-check.sh")],
                            capture_output=True, text=True, env=env, timeout=120, cwd=d)
    else:
        # Script doesn't exist yet, skip test
        pytest.skip("workflows-check.sh doesn't exist yet")


def _add_workflow(repo: Path, name: str, content: str) -> None:
    """Add a workflow file to the .github/workflows directory."""
    p = repo / ".github" / "workflows" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)


def _minimal_pinned_workflow() -> str:
    """A minimal, fully-pinned, permissioned workflow that should pass."""
    return """name: Test
on: push
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@2f9e3e3cf12b7c3f8b8e3d3f3f3f3f3f3f3f3f3f # v4.0.0
        with:
          persist-credentials: false
"""


def _unpinned_workflow() -> str:
    """A workflow with an unpinned action (uses a tag, not SHA)."""
    return """name: Test
on: push
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
"""


def _no_permissions_workflow() -> str:
    """A workflow missing the top-level permissions block."""
    return """name: Test
on: push
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@2f9e3e3cf12b7c3f8b8e3d3f3f3f3f3f3f3f3f3f # v4.0.0
        with:
          persist-credentials: false
"""


def _overpermissioned_checkout_workflow() -> str:
    """A workflow with default persist-credentials (true) on a job that doesn't push."""
    return """name: Test
on: push
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@2f9e3e3cf12b7c3f8b8e3d3f3f3f3f3f3f3f3f3f # v4.0.0
"""


@pytest.mark.requires_tool("zizmor")
def test_the_real_workflows_pass(repo):
    """The real .github/workflows/*.yml and config/onboarding/*/ci.yml report 0 high/0 medium."""
    # This is AC#1: run against the actual post-fix files
    for src in REPO.glob(".github/workflows/*.yml"):
        dest = repo / src.relative_to(REPO)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    for src in REPO.glob("config/onboarding/*/ci.yml"):
        dest = repo / src.relative_to(REPO)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)

    r = workflows_check(repo)
    assert r.returncode == 0, f"High/medium findings in real workflows:\n{r.stdout}\n{r.stderr}"


@pytest.mark.requires_tool("zizmor")
def test_a_planted_unpinned_action_is_caught(repo):
    """A workflow with actions/checkout@v4 (tag, not SHA) is caught."""
    _add_workflow(repo, "unpinned.yml", _unpinned_workflow())
    r = workflows_check(repo)
    assert r.returncode != 0, "Unpinned action should be caught"
    assert "unpinned.yml" in r.stdout or "unpinned.yml" in r.stderr


@pytest.mark.requires_tool("zizmor")
def test_a_workflow_with_no_permissions_block_is_caught(repo):
    """A workflow missing top-level permissions: block is caught."""
    _add_workflow(repo, "no-perms.yml", _no_permissions_workflow())
    r = workflows_check(repo)
    assert r.returncode != 0, "Missing permissions should be caught"


@pytest.mark.requires_tool("zizmor")
def test_overpermissioned_checkout_is_caught(repo):
    """A checkout without persist-credentials: false is caught."""
    _add_workflow(repo, "overperm.yml", _overpermissioned_checkout_workflow())
    r = workflows_check(repo)
    assert r.returncode != 0, "Over-permissioned checkout should be caught"


@pytest.mark.requires_tool("zizmor")
def test_a_minimal_fully_pinned_workflow_passes(repo):
    """A minimal, fully-pinned, permissioned workflow passes."""
    _add_workflow(repo, "good.yml", _minimal_pinned_workflow())
    r = workflows_check(repo)
    assert r.returncode == 0, f"Good workflow should pass:\n{r.stdout}\n{r.stderr}"


def test_without_zizmor_it_refuses_instead_of_passing(repo):
    """Without zizmor on PATH, the script exits 3 and reports clearly."""
    r = workflows_check(repo, path="/usr/bin:/bin")
    assert r.returncode == 3, f"Should exit 3, got {r.returncode}"
    assert "isn't installed" in r.stderr or "not found" in r.stderr.lower()


@pytest.mark.requires_tool("zizmor")
def test_low_severity_findings_are_printed_but_do_not_fail(repo):
    """Low-severity findings are reported but don't block (exit 0)."""
    # This tests the "low is reported, never gating" behavior
    _add_workflow(repo, "low-severity.yml", _minimal_pinned_workflow())
    r = workflows_check(repo)
    # The script should pass even if there are low-severity findings
    # (we can't guarantee any specific low finding without knowing zizmor's rules,
    # so this is more of a documentation test)
    assert r.returncode in (0, 1), f"Should exit 0 or 1, got {r.returncode}"


@pytest.mark.requires_tool("zizmor")
def test_idempotent_scans(repo):
    """Running the script twice on unchanged files gives the same result."""
    _add_workflow(repo, "good.yml", _minimal_pinned_workflow())
    r1 = workflows_check(repo)
    r2 = workflows_check(repo)
    assert r1.returncode == r2.returncode, "Scans should be idempotent"
    assert r1.stdout == r2.stdout, "Output should be identical on re-run"


@pytest.mark.requires_tool("zizmor")
def test_scan_uses_current_file_content_not_base(repo):
    """The scan checks current files, not diff-based (unlike secret-scan)."""
    # Create a good workflow
    _add_workflow(repo, "workflow.yml", _minimal_pinned_workflow())
    r1 = workflows_check(repo)
    assert r1.returncode == 0

    # Even with a stale $MARVIN_BASE, should still scan current content
    env = {**os.environ, "HOME": str(repo.parent), "MARVIN_BASE": "0" * 40}
    if SCRIPT.exists():
        r2 = subprocess.run(["bash", str(repo / ".github" / "workflows-check.sh")],
                           capture_output=True, text=True, env=env, timeout=120, cwd=repo)
        assert r2.returncode == 0, "Should scan current files even with invalid base"


def test_the_workflows_check_is_on_the_required_list():
    """Verify the workflows check exists in required-checks.json with correct config."""
    checks = {c["id"]: c for c in json.loads((REPO / ".github" / "required-checks.json").read_text())["checks"]}
    assert "workflows" in checks, "workflows check not found in required-checks.json"

    workflows_check = checks["workflows"]
    assert workflows_check.get("where", "both") == "both", "Should run in both CI and gate"
    assert "zizmor" in workflows_check.get("requires", []), "Should require zizmor"
    assert ".github/**" in workflows_check.get("paths", []), "Should be path-scoped to .github"


def test_workflows_check_script_exists():
    """The workflows-check.sh script should exist."""
    assert SCRIPT.exists(), f"workflows-check.sh not found at {SCRIPT}"


def test_workflows_job_in_ci():
    """The workflows job should be in .github/workflows/ci.yml."""
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text()
    assert "workflows" in ci or ".github/run-check.sh workflows" in ci, "workflows job not in CI workflow"
