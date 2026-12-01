"""Build verify uses the required check's own test timeout, the gate's, not a 1200 s default (marvin#1452).

marvin#1201 timed out at verify ("timed out after 1200s running ......") while the merge gate gives the same Python
tests 1800 s in .github/required-checks.json."""
from __future__ import annotations
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import build_type_measure as btm  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def _checks(tmp_path, checks):
    (tmp_path / ".github").mkdir(exist_ok=True)
    (tmp_path / ".github" / "required-checks.json").write_text(
        checks if isinstance(checks, str) else json.dumps({"checks": checks}))
    return tmp_path


def _py(timeout):
    return {"id": "python", "name": "Python tests", "command": ["python", "x"], "timeout_s": timeout}


def _dash(timeout):
    return {"id": "dashboard", "name": "Dashboard unit tests", "cwd": "dashboard", "command": ["npx", "vitest", "run"],
            "timeout_s": timeout}


def test_this_repo_gives_pytest_the_gates_1800_and_vitest_its_1200():
    assert btm.suite_timeout(REPO, "pytest") == 1800
    assert btm.suite_timeout(REPO, "vitest") == 1200


def test_follows_the_list_when_it_changes(tmp_path):
    wt = _checks(tmp_path, [_py(2400), _dash(900)])
    assert btm.suite_timeout(wt, "pytest") == 2400
    assert btm.suite_timeout(wt, "vitest") == 900


@pytest.mark.parametrize("bad", [0, -5, "1800", None, True, 1e9, float("nan")])
def test_a_bad_timeout_falls_back_never_zero(tmp_path, bad):
    wt = _checks(tmp_path, [_py(bad)])
    assert btm.suite_timeout(wt, "pytest") == btm.DEFAULT_SUITE_TIMEOUT_S == 1800


@pytest.mark.parametrize("content", ["{not json", "[]", json.dumps({"checks": []}), json.dumps({"checks": "x"})])
def test_a_broken_list_falls_back(tmp_path, content):
    assert btm.suite_timeout(_checks(tmp_path, content), "pytest") == 1800


def test_no_list_or_no_matching_check_falls_back(tmp_path):
    assert btm.suite_timeout(tmp_path, "pytest") == 1800
    assert btm.suite_timeout(_checks(tmp_path, [_dash(600)]), "pytest") == 1800
    assert btm.suite_timeout(tmp_path, "something-else") == 1800


def test_measure_passes_the_timeout_to_every_suite(tmp_path, monkeypatch):
    wt = _checks(tmp_path, [_py(2400), _dash(900)])
    (wt / "dashboard").mkdir()
    (wt / "dashboard" / "package.json").write_text("{}")
    (wt / "dashboard" / "node_modules").mkdir()
    seen = []
    monkeypatch.setattr(btm, "capture_test_results",
                        lambda w, cmd, timeout_s=None, **kw: seen.append((btm._suite_label(cmd), timeout_s)) or
                        {"passed": 1, "failed": 0, "output_tail": ""})
    btm.measure(wt)
    assert seen == [("pytest", 2400), ("vitest", 900)]


def test_paired_measure_passes_the_timeout(tmp_path, monkeypatch):
    wt = _checks(tmp_path, [_py(2400)])
    seen = []
    monkeypatch.setattr(btm, "capture_test_results",
                        lambda w, cmd, timeout_s=None, **kw: seen.append(timeout_s) or {"passed": 1, "failed": 0, "output_tail": ""})
    btm.PairedMeasure()._pytest(wt, None)
    assert seen == [2400]


def test_run_tickets_fallback_reading_uses_it_too():
    src = (REPO / "lib" / "run_ticket.py").read_text()
    assert "capture_test_results(worktree_path, test_command_for(worktree_path))" not in src
    assert "suite_timeout(" in src
