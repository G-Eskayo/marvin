"""Background GitHub callers tag themselves as background for the gh gate (marvin#1463).

The gate (bin/gh, priority_of) only treats a call as background when its launchd label is com.marvin.*. Scans started
by redispatch_trigger (from run_ticket, often over ssh) or by the webhook, and the dashboard's timed reads through
ticket_queue / rework_status, inherited no such label, so on 2026-12-02 the Mini's ticket_pipeline made 577
"interactive" calls in 10 minutes and skipped the gate's spacing and 20% reserve. These tests try to break the fix:
an explicit choice must still win, junk must not leak through as "interactive", children must inherit it, merely
importing a module must not change the process, and the webhook's own click calls must stay interactive.

    ~/.agents/venv/bin/python -m pytest lib/tests/test_gh_background_priority.py -v
"""
from __future__ import annotations

import ast
import importlib.machinery
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
ROOT = LIB.parent
sys.path.insert(0, str(LIB))
import gh_env  # noqa: E402
import redispatch_trigger as rt  # noqa: E402

_loader = importlib.machinery.SourceFileLoader("gh_gate_bg", str(ROOT / "bin" / "gh"))
_spec = importlib.util.spec_from_loader("gh_gate_bg", _loader)
gg = importlib.util.module_from_spec(_spec)
_loader.exec_module(gg)

VAR = "MARVIN_GH_PRIORITY"
ENTRY_SCRIPTS = ["ticket_pipeline.py", "ticket_queue.py", "rework_status.py", "purpose_metrics.py"]


# ── the helper ──────────────────────────────────────────────────────────────

def test_unset_becomes_background():
    e = {}
    assert gh_env.mark_background(e) == "background"
    assert e[VAR] == "background"


@pytest.mark.parametrize("explicit", ["interactive", "background"])
def test_an_explicit_choice_wins(explicit):
    e = {VAR: explicit}
    assert gh_env.mark_background(e) == explicit
    assert e[VAR] == explicit


@pytest.mark.parametrize("junk", ["", "Interactive", "loud", "1", " background "])
def test_junk_is_replaced_with_background_not_left_to_read_as_interactive(junk):
    # priority_of ignores values it doesn't know and falls back to "interactive" -- the very leak being fixed
    e = {VAR: junk}
    assert gh_env.mark_background(e) == "background"
    assert gg.priority_of(e) == "background"


def test_background_env_copies_and_never_mutates_its_base():
    base = {"PATH": "/usr/bin"}
    out = gh_env.background_env(base)
    assert out[VAR] == "background" and out["PATH"] == "/usr/bin"
    assert VAR not in base


def test_background_env_keeps_an_explicit_interactive():
    assert gh_env.background_env({VAR: "interactive"})[VAR] == "interactive"


def test_mark_background_defaults_to_this_process(monkeypatch):
    monkeypatch.delenv(VAR, raising=False)
    gh_env.mark_background()
    assert os.environ[VAR] == "background"


# ── the gate reads it the way we mean ───────────────────────────────────────

@pytest.mark.parametrize("xpc,own,want", [
    ("", None, "interactive"),                                   # a person at a terminal
    ("", "background", "background"),                            # a script that marked itself
    ("", "interactive", "interactive"),
    ("com.marvin.ticket-pipeline", None, "background"),
    ("com.marvin.ticket-pipeline", "interactive", "interactive"),  # explicit always wins
    ("com.marvin.dashboard-webhook", None, "interactive"),        # the webhook's own click calls
    ("com.marvin.dashboard-webhook", "background", "background"),  # a scan the webhook spawned, once marked
    ("application.com.gileskayo.marvin-metrics-dashboard.1.2", None, "interactive"),
    ("application.com.gileskayo.marvin-metrics-dashboard.1.2", "background", "background"),
])
def test_priority_matrix(xpc, own, want):
    env = {}
    if xpc:
        env["XPC_SERVICE_NAME"] = xpc
    if own is not None:
        env[VAR] = own
    assert gg.priority_of(env) == want


# ── processes ───────────────────────────────────────────────────────────────

def _clean_env(**extra):
    e = {k: v for k, v in os.environ.items() if k != VAR}
    e.update(extra)
    return e


CHILD = (
    "import sys; sys.path.insert(0, {lib!r}); import gh_env, os, subprocess; gh_env.mark_background(); "
    "print(subprocess.run([sys.executable, '-c', 'import os; print(os.environ.get(\"{var}\"))'], "
    "capture_output=True, text=True).stdout.strip())"
).format(lib=str(LIB), var=VAR)


def test_a_fresh_process_marks_itself_and_its_children_inherit():
    out = subprocess.run([sys.executable, "-c", CHILD], env=_clean_env(), capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "background", out.stderr


def test_an_explicit_interactive_parent_is_passed_through_to_children():
    out = subprocess.run([sys.executable, "-c", CHILD], env=_clean_env(**{VAR: "interactive"}),
                         capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "interactive", out.stderr


def test_importing_a_script_as_a_module_does_not_change_the_process():
    # webhook/dashboard code may import these modules on a click path; only running them as a script marks background
    code = ("import sys, os; sys.path.insert(0, {lib!r}); import rework_status; "
            "print(os.environ.get({var!r}))").format(lib=str(LIB), var=VAR)
    out = subprocess.run([sys.executable, "-c", code], env=_clean_env(), capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "None", out.stderr


# ── each entry point marks itself first (rule check on the source) ─────────

def _main_path_calls(tree: ast.Module) -> list[ast.stmt]:
    """Statements of the `if __name__ == "__main__":` block, plus main()'s body if that block calls main()."""
    block = next(n for n in tree.body if isinstance(n, ast.If) and "__main__" in ast.unparse(n.test))
    return list(block.body)


@pytest.mark.parametrize("script", ENTRY_SCRIPTS)
def test_entry_script_marks_background_before_anything_else_in_its_main_block(script):
    tree = ast.parse((LIB / script).read_text())
    first = _main_path_calls(tree)[0]
    assert "gh_env.mark_background()" in ast.unparse(first), (
        f"{script}: the first statement under __main__ must be gh_env.mark_background(), got: {ast.unparse(first)}")


@pytest.mark.parametrize("script", ENTRY_SCRIPTS)
def test_entry_script_does_not_mark_background_at_import_time(script):
    tree = ast.parse((LIB / script).read_text())
    top_level = [n for n in tree.body if not (isinstance(n, ast.If) and "__main__" in ast.unparse(n.test))]
    assert not any("mark_background" in ast.unparse(n) for n in top_level
                   if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))


# ── redispatch_trigger spawns its worker and the scan as background ────────

class _Popen:
    calls: list = []

    def __init__(self, args, **kw):
        _Popen.calls.append((args, kw))


@pytest.mark.parametrize("spawn", ["_spawn_worker", "_spawn_scan"])
def test_redispatch_spawns_with_background_priority(monkeypatch, tmp_path, spawn):
    monkeypatch.delenv(VAR, raising=False)
    _Popen.calls = []
    monkeypatch.setattr(rt.subprocess, "Popen", _Popen)
    if spawn == "_spawn_worker":
        rt._spawn_worker(tmp_path / "l.lock", 0)
    else:
        rt._spawn_scan()
    (_, kw), = _Popen.calls
    assert kw["env"][VAR] == "background"
    assert VAR not in os.environ  # the parent (run_ticket) is not changed


def test_redispatch_keeps_an_explicit_interactive(monkeypatch):
    monkeypatch.setenv(VAR, "interactive")
    _Popen.calls = []
    monkeypatch.setattr(rt.subprocess, "Popen", _Popen)
    rt._spawn_scan()
    assert _Popen.calls[0][1]["env"][VAR] == "interactive"
