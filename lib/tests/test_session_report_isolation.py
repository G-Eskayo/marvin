"""No test may write the real session-start report (marvin#1675).

The report at ~/.agents/var/session-start-report.md is what the session-start hook points Gil to when the brief is cut.
Three tests called session_start_report.main() without moving FULL_REPORT, so every suite run overwrote the Mini's
real report with test output (2026-12-09 19:55). conftest now moves it for every test; these prove it.
"""
from __future__ import annotations

from pathlib import Path

import session_start_report as ssr

REAL = Path.home() / ".agents" / "var" / "session-start-report.md"


def test_every_test_sees_a_report_path_outside_the_real_one():
    assert ssr.FULL_REPORT != REAL
    assert REAL not in ssr.FULL_REPORT.parents and ".agents/var" not in str(ssr.FULL_REPORT)


def test_main_with_no_redirect_of_its_own_leaves_the_real_report_alone(monkeypatch, capsys):
    before = (REAL.stat().st_mtime_ns, REAL.read_bytes()) if REAL.exists() else None
    for name in dir(ssr):
        if name.startswith("check_") or name in ("load_lexicon", "process_and_check_quarantine"):
            monkeypatch.setattr(ssr, name, lambda *a, **k: None)
    monkeypatch.setattr(ssr, "check_identity", lambda: "MARVIN active — isolation test")
    ssr.main()
    assert "isolation test" in capsys.readouterr().out
    after = (REAL.stat().st_mtime_ns, REAL.read_bytes()) if REAL.exists() else None
    assert after == before
    assert "isolation test" in ssr.FULL_REPORT.read_text()  # it went to the test's own copy


def test_a_reloaded_module_is_still_kept_off_the_real_report(monkeypatch):
    import importlib
    reloaded = importlib.reload(ssr)
    # A reload re-runs the module's top level and resets FULL_REPORT to the real path; the guard must catch the write.
    for name in dir(reloaded):
        if name.startswith("check_") or name in ("load_lexicon", "process_and_check_quarantine"):
            monkeypatch.setattr(reloaded, name, lambda *a, **k: None)
    before = REAL.stat().st_mtime_ns if REAL.exists() else None
    reloaded.main()
    assert (REAL.stat().st_mtime_ns if REAL.exists() else None) == before
