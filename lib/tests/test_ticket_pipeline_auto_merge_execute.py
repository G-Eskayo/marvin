"""The ticket scan starts the auto-merge executor (marvin#343) in the background, right after the shadow step.

In the background because queueing a PR that is next in line answers only when its merge is done (10+ min): the scan
must never wait on it. Best effort: a failure to start never breaks the scan.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ticket_pipeline  # noqa: E402

REAL = ticket_pipeline._auto_merge_execute if hasattr(ticket_pipeline, "_auto_merge_execute") else None


def test_it_starts_the_executor_detached_and_logs_to_a_file(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(ticket_pipeline.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    steps = []
    REAL(lambda name, detail: steps.append((name, detail)), log_path=tmp_path / "x.log")
    (args, kw), = calls
    assert args[-2].endswith("auto_merge_executor.py") and args[-1] == "run"
    assert kw["start_new_session"] is True and kw["stdin"] == ticket_pipeline.subprocess.DEVNULL
    assert steps and steps[0][0] == "Auto-merge"


def test_a_failure_to_start_never_breaks_the_scan(monkeypatch, tmp_path, capsys):
    def boom(*a, **k):
        raise OSError("no python")
    monkeypatch.setattr(ticket_pipeline.subprocess, "Popen", boom)
    REAL(lambda *a: None, log_path=tmp_path / "x.log")
    assert "no python" in capsys.readouterr().err


def test_the_scan_calls_it_right_after_the_shadow_step():
    src = Path(ticket_pipeline.__file__).read_text()
    assert "_auto_merge_shadow(step)\n        _auto_merge_execute(step)" in src


def test_the_log_goes_to_claude_logs_by_default_and_its_folder_is_made(monkeypatch, tmp_path):
    monkeypatch.setattr(ticket_pipeline.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(ticket_pipeline.subprocess, "Popen", lambda args, **kw: None)
    REAL(lambda *a: None)
    assert (tmp_path / ".claude" / "logs" / "auto-merge-executor.log").exists()
    deep = tmp_path / "a" / "b" / "x.log"
    REAL(lambda *a: None, log_path=deep)
    assert deep.exists()
