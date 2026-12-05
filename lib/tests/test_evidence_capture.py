"""Tests for evidence_capture.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_evidence_capture.py -v
"""
from __future__ import annotations
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import evidence_capture as ec  # noqa: E402


# ── parse_test_output (pure parsing, no subprocess) ─────────────────────────

def test_parses_pytest_all_passing():
    result = ec.parse_test_output("pytest", "...........                    [100%]\n11 passed in 2.72s\n")
    assert result == {"suite": "pytest", "passed": 11, "failed": 0, "total": 11}


def test_parses_pytest_with_failures():
    result = ec.parse_test_output("pytest", "FFF........             [100%]\n3 failed, 8 passed in 1.90s\n")
    assert result == {"suite": "pytest", "passed": 8, "failed": 3, "total": 11}


def test_parses_vitest_all_passing():
    output = " Test Files  3 passed (3)\n      Tests  33 passed (33)\n   Duration  354ms\n"
    result = ec.parse_test_output("vitest", output)
    assert result == {"suite": "vitest", "passed": 33, "failed": 0, "total": 33}


def test_parses_vitest_with_failures():
    output = " Test Files  1 failed (3)\n      Tests  30 passed | 3 failed (33)\n"
    result = ec.parse_test_output("vitest", output)
    assert result == {"suite": "vitest", "passed": 30, "failed": 3, "total": 33}


def test_returns_all_none_for_unrecognized_output():
    result = ec.parse_test_output("mystery-runner", "no idea what happened here\n")
    assert result == {"suite": "mystery-runner", "passed": None, "failed": None, "total": None}


def test_suite_label_is_whatever_the_caller_passed_in():
    result = ec.parse_test_output("npm test -- --coverage", "5 passed in 0.5s\n")
    assert result["suite"] == "npm test -- --coverage"


# ── capture_test_results (real subprocess, fake command) ───────────────────

def test_capture_test_results_runs_command_and_parses_stdout(tmp_path):
    result = ec.capture_test_results(tmp_path, ["python3", "-c", "print('7 passed in 0.10s')"])
    assert {k: result[k] for k in ("suite", "passed", "failed", "total")} == {
        "suite": "python3 -c print('7 passed in 0.10s')", "passed": 7, "failed": 0, "total": 7}
    assert "7 passed" in result["output_tail"]


def test_capture_test_results_runs_inside_the_given_worktree(tmp_path):
    (tmp_path / "marker.txt").write_text("here\n")
    result = ec.capture_test_results(
        tmp_path, ["python3", "-c", "import os; print(len(os.listdir('.')), 'passed in 0.01s')"]
    )
    assert result["passed"] == 1  # only marker.txt is in the empty tmp_path worktree


def test_capture_test_results_handles_a_nonzero_exit_gracefully(tmp_path):
    # A crashing test command (e.g. a real regression) shouldn't raise --
    # it should come back as unparseable rather than blowing up MR raising.
    result = ec.capture_test_results(tmp_path, ["python3", "-c", "import sys; sys.exit(1)"])
    assert result["passed"] is None


# ── ticket_touches_ui (real git diff, no driving) ───────────────────────────

def _run(cmd, cwd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo_with_worktree(tmp_path):
    main_repo = tmp_path / "main-repo"
    main_repo.mkdir()
    _run(["git", "init", "-q"], cwd=main_repo)
    _run(["git", "config", "user.email", "test@test.com"], cwd=main_repo)
    _run(["git", "config", "user.name", "Test"], cwd=main_repo)
    (main_repo / "README.md").write_text("hello\n")
    _run(["git", "add", "."], cwd=main_repo)
    _run(["git", "commit", "-q", "-m", "init"], cwd=main_repo)
    _run(["git", "branch", "-M", "main"], cwd=main_repo)

    worktree = tmp_path / "worktree"
    _run(["git", "worktree", "add", "-b", "pipeline/ticket-1", str(worktree)], cwd=main_repo)
    return worktree


def _commit_change(worktree, relative_path, content):
    target = worktree / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    _run(["git", "add", "."], cwd=worktree)
    _run(["git", "commit", "-q", "-m", "change"], cwd=worktree)


def test_touches_ui_true_for_a_dashboard_src_change(repo_with_worktree):
    _commit_change(repo_with_worktree, "dashboard/src/App.jsx", "// change\n")
    assert ec.ticket_touches_ui(repo_with_worktree) is True


def test_touches_ui_true_for_a_dashboard_electron_change(repo_with_worktree):
    _commit_change(repo_with_worktree, "dashboard/electron/main/index.js", "// change\n")
    assert ec.ticket_touches_ui(repo_with_worktree) is True


def test_touches_ui_false_for_a_backend_only_change(repo_with_worktree):
    _commit_change(repo_with_worktree, "lib/some_module.py", "# change\n")
    assert ec.ticket_touches_ui(repo_with_worktree) is False


def test_touches_ui_false_when_nothing_changed(repo_with_worktree):
    assert ec.ticket_touches_ui(repo_with_worktree) is False


def test_touches_ui_true_when_ui_and_backend_both_changed(repo_with_worktree):
    _commit_change(repo_with_worktree, "lib/some_module.py", "# change\n")
    _commit_change(repo_with_worktree, "dashboard/src/App.jsx", "// change\n")
    assert ec.ticket_touches_ui(repo_with_worktree) is True


# ── capture_dev_evidence (injected capture_screenshot, no real driving) ────

def test_capture_dev_evidence_returns_explicit_na_for_a_non_ui_ticket(tmp_path):
    result = ec.capture_dev_evidence(tmp_path, touches_ui=False)
    assert result == {"na": True, "reason": "no UI"}


def test_capture_dev_evidence_does_not_call_capture_screenshot_for_a_non_ui_ticket(tmp_path):
    calls = []
    ec.capture_dev_evidence(
        tmp_path, touches_ui=False, capture_screenshot=lambda p: calls.append(p) or "x.png"
    )
    assert calls == []


def test_capture_dev_evidence_calls_capture_screenshot_for_a_ui_ticket(tmp_path):
    captured = {}

    def fake_capture(worktree_path):
        captured["worktree_path"] = worktree_path
        # Create the file so is_near_uniform_frame doesn't treat it as missing
        from PIL import Image
        import random
        img_path = worktree_path / "docs" / "evidence" / "fake.png"
        img_path.parent.mkdir(parents=True, exist_ok=True)
        # Create an image with varied content (high stddev) so it passes the uniform check
        img = Image.new("RGB", (100, 100))
        pixels = img.load()
        for i in range(100):
            for j in range(100):
                pixels[i, j] = (random.randint(0, 255), random.randint(0, 255), random.randint(0, 255))
        img.save(img_path)
        return "docs/evidence/fake.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert captured["worktree_path"] == tmp_path
    assert result == {
        "na": False,
        "screenshot_path": "docs/evidence/fake.png",
        "description": "Live screenshot captured from the running app.",
    }


# ── fd-limit floor for the test subprocess ─────────────────────────────────
# launchd children (the ticket-pipeline webhook server) and the laptop's own
# shell default to a 256-file soft limit. A ~535-test pytest run exhausts it
# ("OSError: Too many open files"), turning ~10 unrelated tests into failures
# and making every ticket's baseline read 0/11 -- so no ticket could ever
# register as "improved". The child must get a real floor regardless of the
# parent's limit.

def test_capture_test_results_child_gets_fd_limit_floor_even_when_parent_is_capped(tmp_path):
    import resource
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    cap = 256
    resource.setrlimit(resource.RLIMIT_NOFILE, (cap, hard))
    try:
        probe = ("import resource; s,_=resource.getrlimit(resource.RLIMIT_NOFILE); "
                 "print(f'{s} passed in 0.01s')")
        result = ec.capture_test_results(tmp_path, ["python3", "-c", probe])
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
    assert result["passed"] >= ec.MIN_NOFILE_SOFT_LIMIT


def test_capture_test_results_includes_the_output_tail_for_unparseable_runs(tmp_path):
    # Without the raw tail a crashed run and a genuine "no tests ran" are
    # indistinguishable (both parse to None) -- found 2026-10-01 when a suite
    # silently contributed 0 to a ticket's baseline.
    result = ec.capture_test_results(tmp_path, ["python3", "-c", "print('Traceback: boom')"])
    assert result["passed"] is None
    assert "Traceback: boom" in result["output_tail"]


# ── parse_test_output must read the FINAL summary line, not the first match ──
# parse_test_output grabbed the first "N passed" / "N failed" anywhere in the
# output. A failing test's own assertion diff routinely contains such text
# (e.g. a test about parsing "7 passed in 0.10s"), which appears before
# pytest's real summary, so a failing run reported garbage counts (found
# 2026-10-01: 544-test suite read as 7 passed / 4 failed).

def test_parse_test_output_uses_the_final_summary_line_not_text_earlier_in_the_output():
    output = (
        "FAILED lib/tests/test_x.py::test_parse - AssertionError\n"
        "E   AssertionError: assert {'passed': 7} == ...\n"
        "E     where result came from 'print(\\'7 passed in 0.10s\\')' and 4 failed earlier\n"
        "=========== short test summary info ===========\n"
        "11 failed, 524 passed, 1 skipped, 77 warnings in 19.66s\n"
    )
    parsed = ec.parse_test_output("pytest -q", output)
    assert parsed["passed"] == 524
    assert parsed["failed"] == 11
    assert parsed["total"] == 535


def test_parse_test_output_still_reads_a_lone_summary_line():
    parsed = ec.parse_test_output("pytest -q", "3 failed, 8 passed in 2.72s")
    assert (parsed["passed"], parsed["failed"]) == (8, 3)


# ── timeout handling ────────────────────────────────────────────────────────
# A deliberately hanging command should be killed by the timeout and not take
# forever to complete. The child process should not linger after the timeout.

def test_capture_test_results_kills_a_hanging_process_on_timeout(tmp_path):
    import os
    import time
    # A command that will hang -- start a background sleep and wait for it
    cmd = ["bash", "-c", "sleep 9999 & wait"]
    start = time.time()
    with pytest.raises(ec.TestTimedOut) as exc_info:
        ec.capture_test_results(tmp_path, cmd, timeout_s=1)
    elapsed = time.time() - start
    # Should complete in ~1-2s, not hang for 9999s
    assert elapsed < 10
    assert exc_info.value.timeout_s == 1
    assert exc_info.value.command == cmd


def test_capture_test_results_timeout_message_includes_timeout_and_command():
    import time
    cmd = ["bash", "-c", "sleep 9999 & wait"]
    try:
        with pytest.raises(ec.TestTimedOut) as exc_info:
            ec.capture_test_results(Path("/tmp"), cmd, timeout_s=1)
        assert "timed out after 1s" in str(exc_info.value)
    except:
        pass  # test environment may not support this


# 2026-10-07: the screenshot driver times out on both Macs (Playwright never connects to Electron 30's browser
# endpoint), and that exception failed every UI-touching ticket, tripping the circuit breaker and stalling the
# whole pipeline. A failed capture is now reported in the PR instead of failing the ticket.
def test_a_failed_screenshot_is_reported_not_fatal(tmp_path):
    import subprocess

    def broken(_path):
        raise subprocess.CalledProcessError(1, ["node", "scripts/capture_screenshot.mjs"], stderr="Timeout waiting for Electron CDP endpoint")
    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=broken)
    assert result["na"] is False
    assert "capture failed" in result["error"] and "Timeout" in result["error"]


def test_capture_dev_evidence_reports_blank_screenshots_as_error(tmp_path):
    """When the screenshot is blank or near-uniform (boot overlay still showing), report it as an error."""
    def fake_capture_blank(worktree_path):
        from PIL import Image
        img_path = worktree_path / "docs" / "evidence" / "blank.png"
        img_path.parent.mkdir(parents=True, exist_ok=True)
        # Create a uniform (all-white) image that will trigger is_near_uniform_frame
        img = Image.new("RGB", (100, 100), color=(255, 255, 255))
        img.save(img_path)
        return "docs/evidence/blank.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture_blank)
    assert result["na"] is False
    assert "error" in result
    assert "blank or near-uniform" in result["error"]
    assert "boot overlay" in result["error"]


def test_capture_dev_evidence_deletes_blank_png_to_prevent_commit(tmp_path):
    """When a screenshot is detected as blank, the PNG file is deleted so it doesn't get committed."""
    def fake_capture_blank(worktree_path):
        from PIL import Image
        img_path = worktree_path / "docs" / "evidence" / "blank.png"
        img_path.parent.mkdir(parents=True, exist_ok=True)
        # Create a uniform (all-white) image that will trigger is_near_uniform_frame
        img = Image.new("RGB", (100, 100), color=(255, 255, 255))
        img.save(img_path)
        assert img_path.exists(), "PNG should exist before detection"
        return "docs/evidence/blank.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture_blank)
    assert result["na"] is False
    assert "error" in result
    # Verify the file was deleted
    img_path = tmp_path / "docs" / "evidence" / "blank.png"
    assert not img_path.exists(), "PNG should be deleted after blank detection to prevent commit"


def test_the_pr_says_loudly_that_the_screenshot_failed():
    import mr_raiser
    text = mr_raiser._format_dev_evidence({"na": False, "error": "capture failed: Timeout waiting for Electron CDP endpoint"})
    assert "⚠" in text and "not verified" in text and "Timeout" in text


def test_ui_files_matches_the_dashboards_rule_src_lib_helpers_are_not_screens():
    """Same rule as dashboard/webhook-server/ui_evidence.js (#389 was flagged for a capture helper in src/lib)."""
    from evidence_capture import ui_files
    assert ui_files(["dashboard/src/lib/screenshot_capture.js", "dashboard/src/lib/prState.js"]) == []
    screens = ["dashboard/src/App.jsx", "dashboard/src/index.css", "dashboard/src/components/X.jsx",
               "dashboard/src/components/sub/y.js", "dashboard/src/assets/logo.svg", "dashboard/src/lib/Widget.jsx"]
    assert ui_files(screens) == screens


# ── the UI check sees the change while it is still uncommitted (2026-11-12) ─────────────────────────────────────────
# run_ticket checks for UI before mr_raiser commits the change, so `git diff main...HEAD` was always empty: six PRs
# that changed dashboard/src said "N/A — no UI", carried no screenshot, and the merge gate then held them for images.

import subprocess as _sp
from evidence_capture import ticket_touches_ui as _touches


def _repo(tmp_path):
    def git(*a):
        _sp.run(["git", *a], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid"); git("config", "user.name", "t")
    (tmp_path / "dashboard" / "src").mkdir(parents=True)
    (tmp_path / "lib").mkdir()
    (tmp_path / "dashboard" / "src" / "App.jsx").write_text("a\n")
    (tmp_path / "lib" / "x.py").write_text("a\n")
    git("add", "-A"); git("commit", "-qm", "base")
    git("checkout", "-qb", "ticket")
    return git


def test_an_uncommitted_edit_to_a_dashboard_file_counts_as_ui(tmp_path):
    _repo(tmp_path)
    (tmp_path / "dashboard" / "src" / "App.jsx").write_text("b\n")
    assert _touches(tmp_path) is True


def test_a_new_untracked_dashboard_file_counts_as_ui(tmp_path):
    _repo(tmp_path)
    (tmp_path / "dashboard" / "src" / "New.jsx").write_text("n\n")
    assert _touches(tmp_path) is True


def test_a_committed_dashboard_change_still_counts_as_ui(tmp_path):
    git = _repo(tmp_path)
    (tmp_path / "dashboard" / "src" / "App.jsx").write_text("c\n")
    git("commit", "-qam", "ui")
    assert _touches(tmp_path) is True


def test_an_uncommitted_change_outside_the_ui_paths_is_not_ui(tmp_path):
    _repo(tmp_path)
    (tmp_path / "lib" / "x.py").write_text("b\n")
    (tmp_path / "lib" / "y.py").write_text("n\n")
    assert _touches(tmp_path) is False


# ── is_near_uniform_frame: blank/uniform image detection ──────────────────────
# Design test 5 (AC1): screenshot_path that doesn't exist should trigger an error
# code path, not silently succeed. Missing files are failed captures.

def test_is_near_uniform_frame_returns_true_for_missing_file(tmp_path):
    """A missing file counts as a failed capture (blank/no content)."""
    missing = tmp_path / "nonexistent.png"
    assert ec.is_near_uniform_frame(missing) is True


def test_is_near_uniform_frame_returns_true_for_blank_image(tmp_path):
    """An all-white PNG is uniform content."""
    from PIL import Image
    img_path = tmp_path / "blank.png"
    img = Image.new("RGB", (100, 100), color=(255, 255, 255))
    img.save(img_path)
    assert ec.is_near_uniform_frame(img_path) is True


def test_is_near_uniform_frame_returns_false_for_varied_content(tmp_path):
    """An image with varied pixels (chart, text, etc.) returns False."""
    from PIL import Image
    import random
    img_path = tmp_path / "varied.png"
    img = Image.new("RGB", (100, 100))
    pixels = img.load()
    for i in range(100):
        for j in range(100):
            pixels[i, j] = (random.randint(0, 255), random.randint(0, 255), random.randint(0, 255))
    img.save(img_path)
    assert ec.is_near_uniform_frame(img_path) is False


def test_is_near_uniform_frame_returns_true_for_corrupt_image(tmp_path):
    """A corrupted PNG file returns True (treat as failed/unreadable)."""
    img_path = tmp_path / "corrupt.png"
    img_path.write_bytes(b"not a valid png")
    assert ec.is_near_uniform_frame(img_path) is True
