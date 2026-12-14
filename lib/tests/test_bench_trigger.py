"""Tests for bench_trigger.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_bench_trigger.py -v
"""
from __future__ import annotations
import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import bench_trigger as bt  # noqa: E402


# ── fixtures ─────────────────────────────────────────────────────────────

@pytest.fixture
def worktree(tmp_path):
    """A temporary worktree directory."""
    return tmp_path / "worktree"


@pytest.fixture
def mock_dispatch(monkeypatch):
    """Mock task_dispatch.dispatch."""
    mock = MagicMock()
    monkeypatch.setattr(bt.task_dispatch, "dispatch", mock)
    return mock




@pytest.fixture
def mock_box_runner(monkeypatch):
    """Mock box_runner functions."""
    make_bundle = MagicMock(return_value=b"fake-bundle")
    box_head = MagicMock(return_value="abc123def456" * 3 + "abcd")  # 40-char SHA
    monkeypatch.setattr(bt.box_runner, "make_bundle", make_bundle)
    monkeypatch.setattr(bt.box_runner, "box_head", box_head)
    return {"make_bundle": make_bundle, "box_head": box_head}


# ── touches_bench_paths ──────────────────────────────────────────────────

def _mock_result(stdout="", returncode=0):
    """Create a mock subprocess result."""
    r = MagicMock()
    r.returncode = returncode
    r.stdout = stdout
    return r


def test_touches_bench_paths_with_skills_change(monkeypatch, worktree):
    """Returns True when skill files changed."""
    mock_run = MagicMock(return_value=_mock_result("skills/diagnose/SKILL.md\n"))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is True
    mock_run.assert_called_once()
    call_args = mock_run.call_args[0][0]
    assert "git" in call_args
    assert "diff" in call_args


def test_touches_bench_paths_with_claude_config_change(monkeypatch, worktree):
    """Returns True when claude-config files changed."""
    mock_run = MagicMock(return_value=_mock_result("claude-config/settings.json\n"))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is True


def test_touches_bench_paths_with_bench_change(monkeypatch, worktree):
    """Returns True when bench files changed."""
    mock_run = MagicMock(return_value=_mock_result("bench/bench.py\n"))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is True


def test_touches_bench_paths_no_match(monkeypatch, worktree):
    """Returns False when no bench-relevant paths changed."""
    mock_run = MagicMock(return_value=_mock_result("docs/adr/0001.md\nREADME.md\n"))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is False


def test_touches_bench_paths_empty_diff(monkeypatch, worktree):
    """Returns False on empty diff."""
    mock_run = MagicMock(return_value=_mock_result(""))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is False


def test_touches_bench_paths_git_error_returns_false(monkeypatch, worktree):
    """Returns False gracefully on git error."""
    mock_run = MagicMock(return_value=_mock_result("", returncode=1))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is False


def test_touches_bench_paths_uses_fnmatch(monkeypatch, worktree):
    """Uses fnmatch glob matching, * crosses /."""
    mock_run = MagicMock(return_value=_mock_result("skills/diagnose/inner/file.md\nlib/diagnostic.py\n"))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is True  # first path matches


# ── submit ───────────────────────────────────────────────────────────────

def test_submit_no_bench_impact_does_not_dispatch(monkeypatch):
    """submit() doesn't dispatch if touches_bench_paths returns False."""
    monkeypatch.setattr(bt, "touches_bench_paths", MagicMock(return_value=False))
    mock_dispatch = MagicMock()
    monkeypatch.setattr(bt.task_dispatch, "dispatch", mock_dispatch)

    bt.submit("G-Eskayo/marvin#99", Path("/tmp/wt"), "https://github.com/G-Eskayo/marvin/pull/99")

    mock_dispatch.assert_not_called()


def test_submit_with_bench_impact_dispatches_async(monkeypatch):
    """submit() spawns detached work when bench paths touched."""
    monkeypatch.setattr(bt, "touches_bench_paths", MagicMock(return_value=True))
    monkeypatch.setattr(bt, "_get_head_sha", MagicMock(return_value="a" * 40))
    mock_dispatch = MagicMock()
    monkeypatch.setattr(bt.task_dispatch, "dispatch", mock_dispatch)

    bt.submit("G-Eskayo/marvin#99", Path("/tmp/wt"), "https://github.com/G-Eskayo/marvin/pull/99")

    mock_dispatch.assert_called_once()
    call_args = mock_dispatch.call_args
    assert call_args.kwargs.get("mode") == "async" or "async" in str(call_args)


def test_submit_returns_immediately(monkeypatch):
    """submit() never raises and returns quickly."""
    monkeypatch.setattr(bt, "touches_bench_paths", MagicMock(return_value=True))
    monkeypatch.setattr(bt, "_get_head_sha", MagicMock(return_value="a" * 40))
    mock_dispatch = MagicMock()
    monkeypatch.setattr(bt.task_dispatch, "dispatch", mock_dispatch)

    # Should not raise, should return at once
    result = bt.submit("G-Eskayo/marvin#99", Path("/tmp/wt"), "https://example.com/pr")
    assert result is None  # best-effort, no return value


def test_submit_deduplicates_by_pr_and_sha(monkeypatch):
    """submit() doesn't dispatch the same (PR, head SHA) twice."""
    monkeypatch.setattr(bt, "touches_bench_paths", MagicMock(return_value=True))
    mock_dispatch = MagicMock()
    monkeypatch.setattr(bt.task_dispatch, "dispatch", mock_dispatch)

    pr_url = "https://github.com/G-Eskayo/marvin/pull/99"
    ticket = "G-Eskayo/marvin#99"
    wt = Path("/tmp/wt1")

    # Mark this PR/SHA as already flagged
    key = (pr_url, "fake_sha")
    bt._submitted = {key}

    # Mock _get_head_sha to return the same SHA
    monkeypatch.setattr(bt, "_get_head_sha", MagicMock(return_value="fake_sha"))

    bt.submit(ticket, wt, pr_url)

    # Should not have dispatched because we marked it as submitted
    mock_dispatch.assert_not_called()


# ── run (worker) ─────────────────────────────────────────────────────────

def test_run_builds_bundle_and_dispatches(monkeypatch, mock_box_runner, mock_dispatch):
    """run() builds a bundle and dispatches the bench command."""
    repo = "/home/marvin/.agents"
    sha = "abc123def456" * 3 + "abcd"

    bt.run(ticket_ref="G-Eskayo/marvin#99", worktree_path=Path(repo), pr_url="http://pr", sha=sha)

    mock_box_runner["make_bundle"].assert_called_once()
    mock_dispatch.assert_called_once()
    # Verify the command includes bench
    call_args = mock_dispatch.call_args
    cmd = call_args[0][0] if call_args[0] else call_args[1].get("command", "")
    assert "bench" in str(cmd).lower()


def test_run_does_not_raise_on_bundle_error(monkeypatch, mock_box_runner, mock_dispatch):
    """run() catches bundle-creation errors gracefully."""
    mock_box_runner["make_bundle"].side_effect = RuntimeError("box head unknown")

    # Should not raise
    bt.run(ticket_ref="G-Eskayo/marvin#99", worktree_path=Path("/tmp/repo"), pr_url="http://pr", sha="a" * 40)

    # Dispatch should not have been called (early exit)
    mock_dispatch.assert_not_called()


def test_run_does_not_raise_on_dispatch_error(monkeypatch, mock_box_runner, mock_dispatch):
    """run() catches dispatch errors gracefully."""
    mock_dispatch.side_effect = RuntimeError("dispatch failed")

    # Should not raise
    bt.run(ticket_ref="G-Eskayo/marvin#99", worktree_path=Path("/tmp/repo"), pr_url="http://pr", sha="a" * 40)


# ── post_result ──────────────────────────────────────────────────────────

def test_post_result_posts_as_pr_comment(monkeypatch):
    """post_result() formats and posts comparison as a PR comment."""
    mock_run = MagicMock(return_value=_mock_result())
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    baseline_metrics = {"accuracy": 0.85, "latency": 1.2}
    current_metrics = {"accuracy": 0.87, "latency": 1.1}
    comparison = {
        "subsystem": "bench",
        "baseline_metrics": baseline_metrics,
        "current_metrics": current_metrics,
        "verdict": "improved",
    }

    bt.post_result("G-Eskayo/marvin#99", comparison, "http://pr", "abc123def456" * 3 + "abcd")

    mock_run.assert_called_once()
    call_args = mock_run.call_args[0][0]
    assert "gh" in call_args
    assert "pr" in call_args
    assert "comment" in call_args


def test_post_result_includes_sha_in_output(monkeypatch):
    """post_result() marks the result with the measured SHA."""
    mock_run = MagicMock(return_value=_mock_result())
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    comparison = {
        "subsystem": "bench",
        "baseline_metrics": {},
        "current_metrics": {},
        "verdict": "stable",
    }
    sha = "abc123def456" * 3 + "abcd"

    bt.post_result("G-Eskayo/marvin#99", comparison, "http://pr", sha)

    call_args = mock_run.call_args[0][0]
    body = call_args[call_args.index("--body") + 1]
    assert sha[:8] in body


def test_post_result_classifies_timeout(monkeypatch):
    """post_result() marks timeouts distinctly."""
    mock_run = MagicMock(return_value=_mock_result())
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    comparison = {"subsystem": "bench", "verdict": "timeout"}

    bt.post_result("G-Eskayo/marvin#99", comparison, "http://pr", "a" * 40)

    call_args = mock_run.call_args[0][0]
    body = call_args[call_args.index("--body") + 1]
    # Timeout should be marked distinctly from a normal result
    assert "timeout" in body.lower() or "⏱" in body or "stall" in body.lower()


def test_post_result_does_not_raise_on_gh_failure(monkeypatch):
    """post_result() never raises on gh failure."""
    mock_result = _mock_result("", returncode=1)
    mock_result.stderr = "gh error"
    mock_run = MagicMock(return_value=mock_result)
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    comparison = {"subsystem": "bench", "verdict": "stable"}

    # Should not raise
    bt.post_result("G-Eskayo/marvin#99", comparison, "http://pr", "a" * 40)


# ── Integration with mr_raiser ──────────────────────────────────────────

def test_mr_raiser_integration_signature(monkeypatch):
    """The bench_trigger.submit signature matches what mr_raiser expects."""
    # mr_raiser calls bench_check(ticket_ref, worktree_path, pr_url)
    # so bench_trigger.submit should accept those args
    import inspect
    sig = inspect.signature(bt.submit)
    params = list(sig.parameters.keys())
    assert "ticket_ref" in params or params[0] == "ticket_ref"
    assert "worktree_path" in params or params[1] == "worktree_path"
    assert "pr_url" in params or params[2] == "pr_url"


# ── edge cases & robustness ──────────────────────────────────────────────

def test_submit_handles_missing_worktree(monkeypatch):
    """submit() doesn't crash if worktree doesn't exist yet."""
    monkeypatch.setattr(bt, "touches_bench_paths", MagicMock(return_value=False))

    # Should not raise
    bt.submit("G-Eskayo/marvin#99", Path("/nonexistent/wt"), "http://pr")


def test_touches_bench_paths_with_overlapping_globs(monkeypatch, worktree):
    """touches_bench_paths correctly matches overlapping patterns."""
    mock_run = MagicMock(return_value=_mock_result("skills/bench-related/file.md\n"))
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    result = bt.touches_bench_paths(worktree, "origin/main")
    assert result is True


def test_run_with_invalid_sha_format(monkeypatch, mock_box_runner, mock_dispatch):
    """run() handles invalid SHA gracefully."""
    # Short SHA should be accepted and passed through
    bt.run(ticket_ref="G-Eskayo/marvin#99", worktree_path=Path("/tmp/repo"),
           pr_url="http://pr", sha="abc123")


def test_post_result_with_missing_metrics(monkeypatch):
    """post_result() handles comparison with missing metrics."""
    mock_run = MagicMock(return_value=_mock_result())
    monkeypatch.setattr(bt.subprocess, "run", mock_run)

    comparison = {"subsystem": "bench", "verdict": "incomplete"}

    # Should not raise
    bt.post_result("G-Eskayo/marvin#99", comparison, "http://pr", "a" * 40)
