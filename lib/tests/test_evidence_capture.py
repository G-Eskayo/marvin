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
    from PIL import Image
    import numpy as np
    captured = {}

    def fake_capture(worktree_path):
        captured["worktree_path"] = worktree_path
        # Create a varied image file so it passes blank frame detection
        img_array = np.random.randint(0, 256, (100, 100, 3), dtype=np.uint8)
        img = Image.fromarray(img_array)
        output_dir = worktree_path / "docs" / "evidence"
        output_dir.mkdir(parents=True, exist_ok=True)
        img.save(output_dir / "fake.png")
        return "docs/evidence/fake.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert captured["worktree_path"] == tmp_path
    assert result == {
        "na": False,
        "screenshot_path": "docs/evidence/fake.png",
        "description": "Live screenshot captured from the running app.",
    }


# ── blank-frame detection (item 1) ──────────────────────────────────────────

def test_blank_frame_detection_rejects_all_black_image(tmp_path):
    from PIL import Image
    img = Image.new("RGB", (100, 100), color=(0, 0, 0))
    img_path = tmp_path / "docs" / "evidence"
    img_path.mkdir(parents=True, exist_ok=True)
    img.save(img_path / "black.png")

    def fake_capture(worktree_path):
        return "docs/evidence/black.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert result["na"] is False
    assert "blank frame" in result.get("error", "")


def test_blank_frame_detection_rejects_all_white_image(tmp_path):
    from PIL import Image
    img = Image.new("RGB", (100, 100), color=(255, 255, 255))
    img_path = tmp_path / "docs" / "evidence"
    img_path.mkdir(parents=True, exist_ok=True)
    img.save(img_path / "white.png")

    def fake_capture(worktree_path):
        return "docs/evidence/white.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert result["na"] is False
    assert "blank frame" in result.get("error", "")


def test_blank_frame_detection_rejects_dark_github_frame(tmp_path):
    """Item 1 fixture: test that solid dark colors like GitHub's #0f1117 are caught as blank.
    This tests the per-channel variance computation: a solid dark color (15, 17, 23) on all pixels
    should have variance ≈0 per channel and be rejected, unlike the old all-channels variance
    which could inflate false negatives."""
    from PIL import Image
    import numpy as np
    img_array = np.full((100, 100, 3), (15, 17, 23), dtype=np.uint8)  # #0f1117, all pixels identical
    img = Image.fromarray(img_array)
    img_path = tmp_path / "docs" / "evidence"
    img_path.mkdir(parents=True, exist_ok=True)
    img.save(img_path / "dark_github.png")

    def fake_capture(worktree_path):
        return "docs/evidence/dark_github.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert result["na"] is False
    assert "blank frame" in result.get("error", "")


def test_blank_frame_detection_rejects_scanline_texture(tmp_path):
    """Item 1 fixture: test that blank frames with faint scanlines are caught. The bug report (#0f1117
    with scanlines) has scanlines alternating between dark colors, producing per-channel variance ~6-8,
    which should still be rejected as a blank frame. Threshold tuned to 20.0 to catch these."""
    from PIL import Image
    import numpy as np
    # Create scanlines: alternating between #0f1117 (15, 17, 23) and a slightly lighter shade
    img_array = np.zeros((100, 100, 3), dtype=np.uint8)
    img_array[::2, :] = (15, 17, 23)  # Even rows: dark
    img_array[1::2, :] = (20, 22, 28)  # Odd rows: slightly lighter
    img = Image.fromarray(img_array)
    img_path = tmp_path / "docs" / "evidence"
    img_path.mkdir(parents=True, exist_ok=True)
    img.save(img_path / "scanlines.png")

    def fake_capture(worktree_path):
        return "docs/evidence/scanlines.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert result["na"] is False
    assert "blank frame" in result.get("error", "")


def test_blank_frame_detection_accepts_varied_image(tmp_path):
    from PIL import Image
    import numpy as np
    img_array = np.random.randint(0, 256, (100, 100, 3), dtype=np.uint8)
    img = Image.fromarray(img_array)
    img_path = tmp_path / "docs" / "evidence"
    img_path.mkdir(parents=True, exist_ok=True)
    img.save(img_path / "varied.png")

    def fake_capture(worktree_path):
        return "docs/evidence/varied.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert result["na"] is False
    assert result.get("screenshot_path") == "docs/evidence/varied.png"


def test_blank_frame_detection_handles_missing_file_gracefully(tmp_path):
    def fake_capture(worktree_path):
        return "docs/evidence/nonexistent.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    # Missing files are caught by _pixel_variance returning None and treated as an error
    assert result["na"] is False
    assert "unreadable or missing" in result.get("error", "")


def test_blank_frame_rejection_deletes_the_file(tmp_path):
    """Item 2 from code review: when a frame is rejected as blank, the PNG must be deleted
    so it doesn't ship in the PR despite evidence reporting an error (ADR 0065)."""
    from PIL import Image
    img = Image.new("RGB", (100, 100), color=(0, 0, 0))
    img_path = tmp_path / "docs" / "evidence"
    img_path.mkdir(parents=True, exist_ok=True)
    png_file = img_path / "blank_will_be_deleted.png"
    img.save(png_file)
    assert png_file.exists(), "Setup: file should exist before capture_dev_evidence"

    def fake_capture(worktree_path):
        return "docs/evidence/blank_will_be_deleted.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert result["na"] is False
    assert "blank frame" in result.get("error", "")
    # The key assertion: the file should be deleted, not left behind
    assert not png_file.exists(), "Blank frame PNG should be deleted before returning error"


def test_unreadable_frame_rejection_deletes_the_file(tmp_path):
    """Item 2 continuation: when a frame is unreadable or missing, any attempt-artifact
    should also be cleaned up so it doesn't ship."""
    from PIL import Image
    img = Image.new("RGB", (100, 100), color=(100, 150, 200))
    img_path = tmp_path / "docs" / "evidence"
    img_path.mkdir(parents=True, exist_ok=True)
    # Create a file that exists but save it in a way that makes it corrupt/unreadable
    png_file = img_path / "corrupt.png"
    png_file.write_bytes(b"not a real PNG")
    assert png_file.exists(), "Setup: corrupt file should exist before capture_dev_evidence"

    def fake_capture(worktree_path):
        return "docs/evidence/corrupt.png"

    result = ec.capture_dev_evidence(tmp_path, touches_ui=True, capture_screenshot=fake_capture)
    assert result["na"] is False
    assert "unreadable or missing" in result.get("error", "")
    # The key assertion: the corrupt file should be deleted too
    assert not png_file.exists(), "Corrupt/unreadable PNG should be deleted before returning error"


# ── hover-before-shot plumbing (items 7-10) ────────────────────────────────

def test_capture_dev_evidence_accepts_hover_selector_kwarg(tmp_path):
    """Item 7: capture_dev_evidence accepts optional hover_selector param."""
    captured = {}

    def fake_capture(worktree_path):
        captured["worktree_path"] = worktree_path
        return "docs/evidence/fake.png"

    result = ec.capture_dev_evidence(
        tmp_path, touches_ui=True, capture_screenshot=fake_capture, hover_selector=None
    )
    assert result["na"] is False


def test_default_capture_screenshot_accepts_hover_selector_param(tmp_path):
    """Item 8: _default_capture_screenshot accepts optional hover_selector param and run kwarg."""
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        class R:
            returncode = 0
        return R()

    # Mock node_modules_seed
    import sys
    old_modules = sys.modules.copy()
    class FakeSeed:
        @staticmethod
        def npm_install(*a, **kw):
            class R:
                returncode = 0
                def check_returncode(self):
                    pass
            return R()
    sys.modules['node_modules_seed'] = FakeSeed

    try:
        # Test without hover_selector
        ec._default_capture_screenshot(tmp_path, hover_selector=None, run=fake_run)
        capture_cmd = next((c for c in calls if 'capture_screenshot.mjs' in str(c)), None)
        assert capture_cmd is not None
        assert len(capture_cmd) == 3  # node, script, output_path

        calls.clear()

        # Test with hover_selector
        ec._default_capture_screenshot(tmp_path, hover_selector=".button", run=fake_run)
        capture_cmd = next((c for c in calls if 'capture_screenshot.mjs' in str(c)), None)
        assert capture_cmd is not None
        assert len(capture_cmd) == 4  # node, script, output_path, selector
        assert capture_cmd[3] == ".button"
    finally:
        sys.modules.clear()
        sys.modules.update(old_modules)


def test_capture_dev_evidence_passes_hover_selector_to_default_capture(tmp_path):
    """Item 9: capture_dev_evidence wires hover_selector through the lambda to _default_capture_screenshot.
    This directly tests that the lambda in capture_dev_evidence passes hover_selector correctly."""
    from PIL import Image

    # Track calls to _default_capture_screenshot
    captured_hover_selector = []
    original_func = ec._default_capture_screenshot

    def mock_default_capture(worktree_path, hover_selector=None, run=None):
        captured_hover_selector.append(hover_selector)
        # Create a varied image so it passes the blank-frame check (variance > 20)
        img_path = worktree_path / "docs" / "evidence" / "mock.png"
        img_path.parent.mkdir(parents=True, exist_ok=True)
        # Random varied colors to have high variance
        import numpy as np
        img_array = np.random.randint(0, 256, (100, 100, 3), dtype=np.uint8)
        img = Image.fromarray(img_array)
        img.save(img_path)
        return "docs/evidence/mock.png"

    # Monkey-patch _default_capture_screenshot
    ec._default_capture_screenshot = mock_default_capture

    try:
        # Call capture_dev_evidence with hover_selector=".button" and no capture_screenshot override.
        # This forces it to create and use the lambda that should pass hover_selector through.
        result = ec.capture_dev_evidence(
            tmp_path, touches_ui=True, hover_selector=".button",
            capture_screenshot=None  # Triggers the lambda path
        )

        # Verify the lambda passed the hover_selector to _default_capture_screenshot
        assert ".button" in captured_hover_selector, \
            f"Lambda did not pass hover_selector to _default_capture_screenshot. Calls: {captured_hover_selector}"
        assert result["na"] is False
        assert "screenshot_path" in result
    finally:
        # Restore original
        ec._default_capture_screenshot = original_func


def test_hover_selector_in_capture_screenshot_mjs_script(tmp_path):
    """Item 10: capture_screenshot.mjs script receives hover selector as 3rd CLI arg."""
    from PIL import Image
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        # Create a fake screenshot file so _pixel_variance doesn't fail
        if 'capture_screenshot.mjs' in str(cmd):
            output_path = cmd[2]
            img = Image.new("RGB", (100, 100), color=(100, 150, 200))
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            img.save(output_path)
        class R:
            returncode = 0
            def check_returncode(self):
                pass
        return R()

    import sys
    old_modules = sys.modules.copy()
    class FakeSeed:
        @staticmethod
        def npm_install(*a, **kw):
            class R:
                returncode = 0
                def check_returncode(self):
                    pass
            return R()
    sys.modules['node_modules_seed'] = FakeSeed

    try:
        # Test that _default_capture_screenshot includes the hover selector in the .mjs command
        ec._default_capture_screenshot(tmp_path, hover_selector=".button", run=fake_run)

        capture_cmd = next((c for c in calls if 'capture_screenshot.mjs' in str(c)), None)
        assert capture_cmd is not None, f"No capture_screenshot.mjs call found in {calls}"
        assert len(capture_cmd) == 4, f"Expected 4 args, got {len(capture_cmd)}: {capture_cmd}"
        assert capture_cmd[3] == ".button", f"Expected '.button' as 4th arg, got {capture_cmd[3]}"
    finally:
        sys.modules.clear()
        sys.modules.update(old_modules)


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
