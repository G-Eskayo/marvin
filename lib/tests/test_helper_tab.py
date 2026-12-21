"""Tests for helper_tab.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_helper_tab.py -v
"""
from __future__ import annotations
import json
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import helper_tab as ht  # noqa: E402


# The memory guard reads this Mac's real pressure. During a merge gate's full suite that is often "warn", so every
# dispatch or launch here would wait and its test fail (#968 sent back, 2026-11-02). Tests run at normal pressure
# unless one sets its own level.
@pytest.fixture(autouse=True)
def _normal_memory_pressure(monkeypatch):
    monkeypatch.setenv("MARVIN_MEMORY_PRESSURE_LEVEL", "normal")


# Mock the notify module so tests don't post real macOS notifications.
@pytest.fixture(autouse=True)
def _mock_notify(monkeypatch):
    def fake_notify(title: str, message: str = "") -> None:
        pass

    sys.path.insert(0, str(LIB))
    monkeypatch.setattr("notify.notify", fake_notify)


def pane(window, tab, pane_id, tab_title="", title="zsh"):
    return {"window_id": window, "tab_id": tab, "pane_id": pane_id, "tab_title": tab_title, "title": title}


# A test that reaches a real window launch (`open -a WezTerm`, or wezterm_cli's own `start` on Linux) opens a window
# on this machine. One without its own mocks did, under a mutant that broke the disk refusal: two WezTerm windows
# from a shadow-mutation run were still open on the Mac mini two days later. Every test here fails loudly instead;
# a test that wants a launch replaces subprocess.run or _wezterm itself, as before. Other commands run as normal.
_REAL_RUN = subprocess.run


class RealWindowLaunch(AssertionError):
    pass


@pytest.fixture(autouse=True)
def _never_open_a_real_window(monkeypatch):
    def guarded(cmd, *a, **k):
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) == "open":
            raise RealWindowLaunch(f"a test tried to open a real window: {cmd[:4]}")
        return _REAL_RUN(cmd, *a, **k)
    monkeypatch.setattr(ht.subprocess, "run", guarded)
    monkeypatch.setattr(ht.wezterm_cli.Wezterm, "start",
                        lambda self, *a, **k: (_ for _ in ()).throw(RealWindowLaunch("a test tried to start real WezTerm")))


def test_the_window_guard_stops_a_launch_that_got_past_its_checks(monkeypatch):
    """What a mutant that breaks the disk or memory refusal does: launch() runs on with no window to reuse."""
    monkeypatch.setenv("HELPER_TAB_SKIP_DISK_CHECK", "1")
    monkeypatch.setattr(ht, "_list_panes", lambda: [])
    monkeypatch.setattr(ht.host_os, "os_name", lambda: "macos")
    with pytest.raises(RealWindowLaunch):
        ht.launch("G", "w", ["true"], "/tmp")
    monkeypatch.setattr(ht.host_os, "os_name", lambda: "linux")
    monkeypatch.setattr(ht.host_os, "graphical_session_env", lambda: {"DISPLAY": ":0"})
    with pytest.raises(RealWindowLaunch):
        ht.launch("G", "w", ["true"], "/tmp")


# ── tab_title ────────────────────────────────────────────────────────────────

def test_title_names_group_and_work():
    assert ht.tab_title("Seal Speak", "#60 split wiring", "running") == "● Seal Speak · #60 split wiring"


def test_title_marks_done_and_failed():
    assert ht.tab_title("Seal Speak", "#60", "done").startswith("✓ ")
    assert ht.tab_title("Seal Speak", "#60", "failed").startswith("✗ ")


def test_title_rejects_unknown_state():
    with pytest.raises(ValueError):
        ht.tab_title("Seal Speak", "#60", "paused")


def test_title_strips_separator_from_group_so_parsing_stays_unambiguous():
    # A group containing the separator would make the group/work split ambiguous for the tab colouring.
    assert ht.tab_title("Seal · Speak", "x", "running") == "● Seal Speak · x"


@pytest.mark.parametrize("group,title", [("", "x"), ("  ", "x"), ("Seal", ""), ("Seal", "   ")])
def test_title_requires_group_and_work(group, title):
    with pytest.raises(ValueError):
        ht.tab_title(group, title, "running")


def test_parse_round_trips():
    assert ht.parse_title(ht.tab_title("MARVIN", "#735 screenshot gate", "done")) == ("done", "MARVIN", "#735 screenshot gate")


@pytest.mark.parametrize("raw", ["", "zsh", "◑ Translation feature release readiness", "● no separator"])
def test_parse_ignores_tabs_that_are_not_helpers(raw):
    assert ht.parse_title(raw) is None


# ── pick_window ──────────────────────────────────────────────────────────────

def test_no_window_open_means_start_one():
    assert ht.pick_window([]) is None


def test_reuses_the_window_that_already_holds_helpers():
    panes = [pane(0, 0, 0, title="Claude session"),
             pane(3, 7, 9, tab_title=ht.tab_title("MARVIN", "digest", "running"))]
    assert ht.pick_window(panes) == 3


def test_finished_helpers_still_anchor_the_window():
    panes = [pane(0, 0, 0), pane(2, 4, 5, tab_title=ht.tab_title("Seal Speak", "#60", "failed"))]
    assert ht.pick_window(panes) == 2


def test_without_helpers_uses_the_open_window():
    assert ht.pick_window([pane(4, 1, 1), pane(4, 2, 2)]) == 4


def test_without_helpers_and_several_windows_picks_the_lowest_id_deterministically():
    assert ht.pick_window([pane(6, 1, 1), pane(2, 2, 2), pane(9, 3, 3)]) == 2


def test_helpers_in_two_windows_converge_on_the_one_with_most_helpers():
    h = lambda w, t, p: pane(w, t, p, tab_title=ht.tab_title("G", f"w{p}", "running"))
    assert ht.pick_window([h(1, 1, 1), h(5, 2, 2), h(5, 3, 3)]) == 5


# ── wrapper and run_helper: the real script, a fake wezterm that records its title ─────────────────────────

def _fake_env(tmp_path):
    fake = tmp_path / "wezterm"
    fake.write_text(f'#!/bin/sh\nfor a; do last=$a; done\nprintf "%s" "$last" > {tmp_path}/title\n')  # the title is the last argument
    fake.chmod(0o755)
    return {"WEZTERM_PANE": "7", "PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "HELPER_TAB_WEZTERM": str(fake),
            "HELPER_TAB_QUIET": "1", "HELPER_TAB_JOBS_DIR": str(tmp_path / "jobs")}


def _run_wrapper(tmp_path, command, group="G", title="w", on_exit=None):
    script = ht.wrapper_script(command, group, title, on_exit).replace("exec zsh -l", "")
    return subprocess.run(["zsh", "-c", script], capture_output=True, text=True, env=_fake_env(tmp_path))


def test_wrapper_keeps_the_tab_open_afterwards():
    assert ht.wrapper_script(["true"], "G", "w").rstrip().endswith("exec zsh -l")


@pytest.mark.requires_tool("zsh")  # the helper wrapper runs under zsh, macOS's shell
def test_success_retitles_done_and_logs_a_passed_run(tmp_path):
    out = _run_wrapper(tmp_path, ["echo", "hello"], "Seal Speak", "#60 split")
    assert "hello" in out.stdout
    assert (tmp_path / "title").read_text() == ht.tab_title("Seal Speak", "#60 split", "done")
    doc = json.loads((tmp_path / "jobs" / f"{ht.job_name('Seal Speak', '#60 split')}.json").read_text())
    assert doc["runs"][-1]["status"] == "passed"


@pytest.mark.requires_tool("zsh")  # the helper wrapper runs under zsh, macOS's shell
def test_failure_retitles_failed_logs_it_and_keeps_the_exit_code(tmp_path):
    out = _run_wrapper(tmp_path, ["sh", "-c", "exit 3"])
    assert (tmp_path / "title").read_text() == ht.tab_title("G", "w", "failed")
    assert "exit 3" in out.stdout
    doc = json.loads((tmp_path / "jobs" / f"{ht.job_name('G', 'w')}.json").read_text())
    assert doc["runs"][-1]["status"] == "failed"


@pytest.mark.requires_tool("zsh")  # the helper wrapper runs under zsh, macOS's shell
def test_on_exit_fires_once_with_the_exit_code(tmp_path):
    _run_wrapper(tmp_path, ["sh", "-c", "exit 2"], on_exit=f'echo "$HELPER_RC" >> {tmp_path}/fired')
    assert (tmp_path / "fired").read_text() == "2\n"


@pytest.mark.requires_tool("zsh")  # the helper wrapper runs under zsh, macOS's shell
def test_missing_command_fails_the_tab_instead_of_crashing_the_wrapper(tmp_path):
    out = _run_wrapper(tmp_path, ["/no/such/helper"])
    assert (tmp_path / "title").read_text() == ht.tab_title("G", "w", "failed")


@pytest.mark.requires_tool("zsh")  # the helper wrapper runs under zsh, macOS's shell
def test_hostile_titles_and_arguments_are_never_expanded(tmp_path):
    canary = tmp_path / "pwned"
    hostile = f"it's $(touch {canary}) `touch {canary}`"
    out = _run_wrapper(tmp_path, ["printf", "%s", hostile], "G", hostile)
    assert out.stdout.startswith(hostile)
    assert (tmp_path / "title").read_text() == ht.tab_title("G", hostile, "done")
    assert not canary.exists()


# ── install_wezterm ─────────────────────────────────────────────────────────

def test_install_adds_the_require_before_return_and_is_idempotent(tmp_path):
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text("local wezterm = require 'wezterm'\nlocal config = wezterm.config_builder()\nconfig.x = 1\nreturn config\n")
    assert ht.install_wezterm(cfg, tmp_path / "helper_tabs.lua") == "installed"
    text = cfg.read_text()
    assert text.index(ht.INSTALL_LINE) < text.index("return config") and "config.x = 1" in text
    assert ht.install_wezterm(cfg, tmp_path / "helper_tabs.lua") == "already installed"
    assert cfg.read_text() == text


def test_install_creates_a_config_when_there_is_none(tmp_path):
    cfg = tmp_path / "sub" / "wezterm.lua"
    assert ht.install_wezterm(cfg, tmp_path / "helper_tabs.lua") == "installed"
    assert ht.INSTALL_LINE in cfg.read_text()


def test_install_refuses_a_config_it_cannot_place_safely(tmp_path):
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text("return { font_size = 14 }\n")
    with pytest.raises(ValueError):
        ht.install_wezterm(cfg, tmp_path / "helper_tabs.lua")
    assert cfg.read_text() == "return { font_size = 14 }\n"


# ── disk (marvin#765): check space before a helper starts, tidy its downloads when it ends ───────────────────

def test_launch_refuses_before_opening_a_tab_when_the_disk_is_too_full(monkeypatch, capsys):
    import disk_triggers
    seen = []
    monkeypatch.setattr(disk_triggers, "preflight",
                        lambda what, **k: seen.append(what) or {"ok": False, "message": f"Not starting {what}: 2.0 GB free"})
    monkeypatch.setattr(ht, "_list_panes", lambda: pytest.fail("no tab may open on a full disk"))
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    monkeypatch.delenv("HELPER_TAB_SKIP_DISK_CHECK", raising=False)
    assert ht.launch("Seal Speak", "#60 split", ["true"], "/tmp") == ht.DISK_REFUSED_RC
    assert seen == ["helper Seal Speak: #60 split"]
    assert "Not starting helper Seal Speak: #60 split" in capsys.readouterr().err


def test_launch_goes_ahead_when_the_preflight_passes(monkeypatch):
    import disk_triggers
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.delenv("HELPER_TAB_SKIP_DISK_CHECK", raising=False)
    opened = []
    monkeypatch.setattr(ht, "_list_panes", lambda: opened.append(1) or [pane(1, 1, 1)])
    monkeypatch.setattr(ht.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="9\n"))
    assert ht.launch("G", "w", ["true"], "/tmp") == 0
    assert opened


def test_the_disk_check_can_be_skipped_on_purpose(monkeypatch):
    import disk_triggers
    monkeypatch.setattr(disk_triggers, "preflight", lambda *a, **k: pytest.fail("skipped on purpose"))
    monkeypatch.setenv("HELPER_TAB_SKIP_DISK_CHECK", "1")
    monkeypatch.setattr(ht, "_list_panes", lambda: [pane(1, 1, 1)])
    monkeypatch.setattr(ht.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="9\n"))
    assert ht.launch("G", "w", ["true"], "/tmp") == 0


@pytest.mark.requires_tool("zsh")  # the helper wrapper runs under zsh, macOS's shell
def test_the_helper_is_told_where_the_download_cache_is(tmp_path):
    out = _run_wrapper(tmp_path, ["sh", "-c", 'printf "%s" "$MARVIN_DOWNLOAD_CACHE"'])
    assert out.stdout.startswith(str(tmp_path / ".cache" / "marvin-downloads"))


def test_the_helpers_exit_enforces_the_download_cap_without_changing_its_exit_code(monkeypatch, tmp_path):
    import download_cache
    calls = []
    monkeypatch.setattr(download_cache, "enforce_cap", lambda **k: calls.append(1) or {"removed": [], "freed_bytes": 0})
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    monkeypatch.setenv("HELPER_TAB_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.delenv("WEZTERM_PANE", raising=False)
    assert ht.run_helper("G", "w", ["sh", "-c", "exit 4"]) == 4
    assert calls == [1]
    monkeypatch.setattr(download_cache, "enforce_cap", lambda **k: 1 / 0)
    assert ht.run_helper("G", "w", ["true"]) == 0   # a broken trim never changes the helper's result


# ── memory (marvin#845): refuse and queue at warn or critical, start the next queued one on exit ─────────────

def _disk_ok(monkeypatch):
    import disk_triggers
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.delenv("HELPER_TAB_SKIP_DISK_CHECK", raising=False)


def test_launch_under_memory_pressure_opens_no_tab_and_queues_the_same_launch(monkeypatch, capsys):
    import memory_guard
    _disk_ok(monkeypatch)
    seen = []
    monkeypatch.setattr(memory_guard, "guard", lambda what, argv, cwd, **k: seen.append((what, argv, cwd)) or
                        {"ok": False, "queued": True, "message": f"The Mac mini's memory is under pressure, so {what} waits."})
    monkeypatch.setattr(ht, "_list_panes", lambda: pytest.fail("no tab may open under memory pressure"))
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    rc = ht.launch("Seal Speak", "#60 split", ["make", "build"], "/tmp/x", on_exit="zsh lane.sh f 3")
    assert rc == ht.MEMORY_REFUSED_RC
    what, argv, cwd = seen[0]
    assert what == "Seal Speak: #60 split" and cwd == "/tmp/x"
    # The queued item is this same launch, --on-exit included, so a lane carries on from it when it finally runs.
    assert argv[-7:] == ["--cwd", "/tmp/x", "--on-exit", "zsh lane.sh f 3", "--", "make", "build"]
    assert argv[argv.index("--group") + 1] == "Seal Speak" and argv[argv.index("--title") + 1] == "#60 split"
    assert "memory is under pressure, so Seal Speak: #60 split waits" in capsys.readouterr().err


def test_launch_with_normal_memory_goes_ahead(monkeypatch):
    import memory_guard
    _disk_ok(monkeypatch)
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})
    monkeypatch.setattr(ht, "_list_panes", lambda: [pane(1, 1, 1)])
    monkeypatch.setattr(ht.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="9\n"))
    assert ht.launch("G", "w", ["true"], "/tmp") == 0


def test_a_full_disk_is_refused_before_memory_is_read(monkeypatch):
    import disk_triggers
    import memory_guard
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": False, "message": "full"})
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: pytest.fail("disk refused first: nothing queued"))
    monkeypatch.delenv("HELPER_TAB_SKIP_DISK_CHECK", raising=False)
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    assert ht.launch("G", "w", ["true"], "/tmp") == ht.DISK_REFUSED_RC


def test_the_helpers_exit_starts_the_next_queued_one_without_changing_its_exit_code(monkeypatch, tmp_path):
    import memory_guard
    kicks = []
    monkeypatch.setattr(memory_guard, "kick", lambda: kicks.append(1))
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    monkeypatch.setenv("HELPER_TAB_JOBS_DIR", str(tmp_path / "jobs"))
    monkeypatch.delenv("WEZTERM_PANE", raising=False)
    assert ht.run_helper("G", "w", ["sh", "-c", "exit 5"]) == 5
    assert kicks == [1]
    monkeypatch.setattr(memory_guard, "kick", lambda: 1 / 0)
    assert ht.run_helper("G", "w", ["true"]) == 0


# ── group names come from the project catalog (marvin#848) ───────────────────

def test_a_project_group_is_named_the_way_the_catalog_names_it(monkeypatch):
    import project_catalog
    monkeypatch.setattr(project_catalog, "display_name", lambda term, *a, **k: {"clarity-captions": "Seal Speak"}.get(term, term))
    seen = []
    monkeypatch.setattr(ht, "launch", lambda group, title, command, cwd, on_exit=None, keep_claude_env=False: seen.append(group) or 0)
    assert ht.main(["--group", "clarity-captions", "--title", "#60", "--", "true"]) == 0
    assert ht.main(["--group", "Disk", "--title", "trim", "--", "true"]) == 0
    assert seen == ["Seal Speak", "Disk"]


def test_a_broken_catalog_never_stops_a_helper(monkeypatch):
    import project_catalog
    monkeypatch.setattr(project_catalog, "display_name", lambda *a, **k: (_ for _ in ()).throw(OSError("gone")))
    seen = []
    monkeypatch.setattr(ht, "launch", lambda group, *a, **k: seen.append(group) or 0)
    assert ht.main(["--group", "clarity-captions", "--title", "#60", "--", "true"]) == 0
    assert seen == ["clarity-captions"]


def test_launch_uses_open_a_wezterm_on_macos_when_no_window(monkeypatch, tmp_path):
    """When no window is open on macOS, use the existing 'open -a WezTerm' approach."""
    import disk_triggers
    import memory_guard
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})
    monkeypatch.setattr(ht.host_os, "os_name", lambda: "macos")
    opened = []
    monkeypatch.setattr(ht.subprocess, "run", lambda cmd, **k: opened.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    monkeypatch.setattr(ht, "_list_panes", lambda: None)
    monkeypatch.setattr(ht, "_wezterm", lambda: mock.MagicMock(spec=ht.wezterm_cli.Wezterm, set_tab_title=mock.MagicMock()))
    ht.launch("G", "w", ["echo", "hi"], "/tmp")
    assert any("open" in str(c) and "-a" in str(c) and "WezTerm" in str(c) for c in opened)


def test_launch_fails_on_linux_when_no_graphical_session(monkeypatch, tmp_path, capsys):
    """When no window is open on Linux and no graphical session is available, fail with a clear error."""
    import disk_triggers
    import memory_guard
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})
    monkeypatch.setattr(ht.host_os, "os_name", lambda: "linux")
    monkeypatch.setattr(ht.host_os, "graphical_session_env", lambda pattern="xfce4-session": {})
    monkeypatch.setattr(ht, "_list_panes", lambda: None)
    result = ht.launch("G", "w", ["echo", "hi"], "/tmp")
    assert result == ht.NO_GRAPHICAL_SESSION_RC
    captured = capsys.readouterr()
    assert "no graphical session" in captured.err


def test_launch_on_linux_uses_wezterm_start_with_graphical_session_env(monkeypatch):
    """When no window is open on Linux and a graphical session exists, use _wezterm().start() with env."""
    import disk_triggers
    import memory_guard
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})
    monkeypatch.setattr(ht.host_os, "os_name", lambda: "linux")
    session_env = {"DISPLAY": ":0", "HOME": "/home/u", "PATH": "/usr/bin"}
    monkeypatch.setattr(ht.host_os, "graphical_session_env", lambda pattern="xfce4-session": session_env)
    started_with_env = []
    mock_wezterm = mock.MagicMock()
    mock_wezterm.start = lambda cwd, argv, env=None: started_with_env.append(env)
    monkeypatch.setattr(ht, "_wezterm", lambda: mock_wezterm)
    monkeypatch.setattr(ht, "_list_panes", lambda: None)
    # Mock set_tab_title to avoid issues
    mock_wezterm.set_tab_title = mock.MagicMock()
    monkeypatch.setattr(ht, "_list_panes", lambda: [])  # Empty list to trigger wait loop
    # Mock the pane polling loop
    monkeypatch.setattr(ht.time, "sleep", lambda s: None)
    # Need to mock the second _list_panes call to return new pane
    pane_calls = [[], [pane(1, 1, 1)]]
    pane_index = [0]
    def side_effect(*a, **k):
        result = pane_calls[pane_index[0]]
        pane_index[0] = min(pane_index[0] + 1, len(pane_calls) - 1)
        return result
    monkeypatch.setattr(ht, "_list_panes", side_effect)
    result = ht.launch("G", "w", ["echo", "hi"], "/tmp")
    assert result == 0
    assert started_with_env[0] is not None
    assert started_with_env[0].get("DISPLAY") == ":0"


def test_no_graphical_session_has_its_own_exit_code_4(monkeypatch, capsys):
    """bin/helper-tab callers tell the refusals apart by exit code: no display is 4, not memory's 3 or the disk's."""
    monkeypatch.setenv("HELPER_TAB_SKIP_DISK_CHECK", "1")
    monkeypatch.setattr(ht, "_list_panes", lambda: [])
    monkeypatch.setattr(ht.host_os, "os_name", lambda: "linux")
    monkeypatch.setattr(ht.host_os, "graphical_session_env", lambda: {})
    assert ht.launch("G", "w", ["true"], "/tmp") == 4
    assert len({4, ht.MEMORY_REFUSED_RC, ht.DISK_REFUSED_RC}) == 3
    assert "no graphical session" in capsys.readouterr().err


def test_a_failed_open_of_wezterm_on_macos_raises_instead_of_waiting_for_a_window(monkeypatch):
    monkeypatch.setenv("HELPER_TAB_SKIP_DISK_CHECK", "1")
    monkeypatch.setattr(ht, "_list_panes", lambda: [])
    monkeypatch.setattr(ht.host_os, "os_name", lambda: "macos")
    monkeypatch.setattr(ht.time, "sleep", lambda s: pytest.fail("waited for a window that never opened"))

    def failing_open(cmd, check=False, **k):
        if check:
            raise subprocess.CalledProcessError(1, cmd)
        return subprocess.CompletedProcess(cmd, 1)
    monkeypatch.setattr(ht.subprocess, "run", failing_open)
    with pytest.raises(subprocess.CalledProcessError):
        ht.launch("G", "w", ["true"], "/tmp")


# ── env var stripping (marvin#1209): strip CLAUDE_CODE_* by default, --keep-claude-env to preserve ─────────────

def test_run_helper_strips_claude_env_vars_by_default(monkeypatch, tmp_path):
    import download_cache
    import job_events
    monkeypatch.setattr(download_cache, "cache_dir", lambda: tmp_path / ".cache" / "marvin-downloads")
    monkeypatch.setattr(job_events, "job_run", lambda *a, **k: mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None))
    seen_env = []
    real_subprocess_run = subprocess.run
    def capture_env(*a, **k):
        if 'env' in k:
            env = k['env']
            seen_env.append({
                "CLAUDE_CODE_FOO": env.get("CLAUDE_CODE_FOO"),
                "CLAUDECODE": env.get("CLAUDECODE"),
                "CLAUDE_EFFORT": env.get("CLAUDE_EFFORT"),
                "NORMAL_VAR": env.get("NORMAL_VAR"),
            })
        return subprocess.CompletedProcess(a, 0)
    monkeypatch.setattr(subprocess, "run", capture_env)
    monkeypatch.setenv("CLAUDE_CODE_FOO", "bar")
    monkeypatch.setenv("CLAUDECODE", "123")
    monkeypatch.setenv("CLAUDE_EFFORT", "max")
    monkeypatch.setenv("NORMAL_VAR", "keep")
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    monkeypatch.delenv("WEZTERM_PANE", raising=False)
    monkeypatch.delenv("WEZTERM_UNIX_SOCKET", raising=False)
    ht.run_helper("G", "w", ["true"], keep_claude_env=False)
    assert len(seen_env) == 1
    assert seen_env[0]["CLAUDE_CODE_FOO"] is None
    assert seen_env[0]["CLAUDECODE"] is None
    assert seen_env[0]["CLAUDE_EFFORT"] is None
    assert seen_env[0]["NORMAL_VAR"] == "keep"


def test_run_helper_keeps_claude_env_vars_when_flag_set(monkeypatch, tmp_path):
    import download_cache
    import job_events
    monkeypatch.setattr(download_cache, "cache_dir", lambda: tmp_path / ".cache" / "marvin-downloads")
    monkeypatch.setattr(job_events, "job_run", lambda *a, **k: mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None))
    seen_env = []
    def capture_env(*a, **k):
        if 'env' in k:
            env = k['env']
            seen_env.append({
                "CLAUDE_CODE_FOO": env.get("CLAUDE_CODE_FOO"),
                "CLAUDECODE": env.get("CLAUDECODE"),
                "CLAUDE_EFFORT": env.get("CLAUDE_EFFORT"),
                "NORMAL_VAR": env.get("NORMAL_VAR"),
            })
        return subprocess.CompletedProcess(a, 0)
    monkeypatch.setattr(subprocess, "run", capture_env)
    monkeypatch.setenv("CLAUDE_CODE_FOO", "bar")
    monkeypatch.setenv("CLAUDECODE", "123")
    monkeypatch.setenv("CLAUDE_EFFORT", "max")
    monkeypatch.setenv("NORMAL_VAR", "keep")
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    monkeypatch.delenv("WEZTERM_PANE", raising=False)
    monkeypatch.delenv("WEZTERM_UNIX_SOCKET", raising=False)
    ht.run_helper("G", "w", ["true"], keep_claude_env=True)
    assert len(seen_env) == 1
    assert seen_env[0]["CLAUDE_CODE_FOO"] == "bar"
    assert seen_env[0]["CLAUDECODE"] == "123"
    assert seen_env[0]["CLAUDE_EFFORT"] == "max"
    assert seen_env[0]["NORMAL_VAR"] == "keep"


@pytest.mark.requires_tool("zsh")
def test_wrapper_includes_keep_claude_env_flag_in_the_script(tmp_path):
    script = ht.wrapper_script(["true"], "G", "w", keep_claude_env=True)
    assert "--keep-claude-env" in script


@pytest.mark.requires_tool("zsh")
def test_wrapper_does_not_include_flag_when_false(tmp_path):
    script = ht.wrapper_script(["true"], "G", "w", keep_claude_env=False)
    assert "--keep-claude-env" not in script


def test_memory_ok_includes_keep_claude_env_flag_in_requeue_argv(monkeypatch, tmp_path):
    import memory_guard
    seen = []
    monkeypatch.setattr(memory_guard, "guard",
                        lambda what, argv, cwd, **k: seen.append(argv) or {"ok": True, "message": ""})
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    ht.memory_ok("G", "w", ["true"], "/tmp", None, keep_claude_env=True)
    assert "--keep-claude-env" in seen[0]


def test_memory_ok_does_not_include_flag_when_false(monkeypatch, tmp_path):
    import memory_guard
    seen = []
    monkeypatch.setattr(memory_guard, "guard",
                        lambda what, argv, cwd, **k: seen.append(argv) or {"ok": True, "message": ""})
    monkeypatch.setenv("HELPER_TAB_QUIET", "1")
    ht.memory_ok("G", "w", ["true"], "/tmp", None, keep_claude_env=False)
    assert "--keep-claude-env" not in seen[0]


def test_main_accepts_keep_claude_env_flag(monkeypatch):
    import disk_triggers
    import memory_guard
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})
    seen = []
    monkeypatch.setattr(ht, "_list_panes", lambda: [pane(1, 1, 1)])
    monkeypatch.setattr(ht.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="9\n"))
    # Monkeypatch launch to capture the keep_claude_env value
    original_launch = ht.launch
    def capture_launch(group, title, command, cwd, on_exit=None, keep_claude_env=False):
        seen.append(keep_claude_env)
        return 0
    monkeypatch.setattr(ht, "launch", capture_launch)
    monkeypatch.delenv("HELPER_TAB_SKIP_DISK_CHECK", raising=False)
    ht.main(["--group", "G", "--title", "w", "--keep-claude-env", "--", "true"])
    assert seen == [True]


def test_main_defaults_keep_claude_env_to_false(monkeypatch):
    import disk_triggers
    import memory_guard
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})
    seen = []
    monkeypatch.setattr(ht, "_list_panes", lambda: [pane(1, 1, 1)])
    monkeypatch.setattr(ht.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, stdout="9\n"))
    # Monkeypatch launch to capture the keep_claude_env value
    def capture_launch(group, title, command, cwd, on_exit=None, keep_claude_env=False):
        seen.append(keep_claude_env)
        return 0
    monkeypatch.setattr(ht, "launch", capture_launch)
    monkeypatch.delenv("HELPER_TAB_SKIP_DISK_CHECK", raising=False)
    ht.main(["--group", "G", "--title", "w", "--", "true"])
    assert seen == [False]


# ── network_ok guard (network connectivity preflight) ─────────────────────

@pytest.fixture(autouse=True)
def _network_ready_fixture(monkeypatch):
    # Mock network_reachability.ready() to return True by default for all tests,
    # so network checks don't block other test scenarios. Specific tests can override.
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: True)


def test_network_ok_returns_true_when_network_is_ready(monkeypatch):
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: True)
    assert ht.network_ok("Test", "task") is True


def test_network_ok_returns_false_when_network_is_not_ready(monkeypatch):
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: False)
    monkeypatch.setattr(nr, "unreachable_message", lambda **k: "unreachable: github.com")
    stderr_lines = []
    import sys
    original_stderr = sys.stderr
    class FakeStderr:
        def write(self, text):
            stderr_lines.append(text)
        def flush(self):
            pass
    monkeypatch.setattr(sys, "stderr", FakeStderr())
    result = ht.network_ok("Test", "task")
    assert result is False
    assert "network not ready" in "".join(stderr_lines).lower()


def test_network_ok_skips_check_when_env_var_set(monkeypatch):
    monkeypatch.setenv("HELPER_TAB_SKIP_NETWORK_CHECK", "1")
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: False)  # This should not be called
    assert ht.network_ok("Test", "task") is True


def test_launch_refuses_helper_when_network_not_ready(monkeypatch):
    import network_reachability as nr
    monkeypatch.setattr(nr, "ready", lambda **k: False)
    monkeypatch.setattr(nr, "unreachable_message", lambda **k: "unreachable: api.anthropic.com")
    import disk_triggers
    import memory_guard
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: {"ok": True, "message": ""})
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: {"ok": True, "queued": False, "message": ""})

    result = ht.launch("Test", "task", ["echo", "hi"], "/tmp")

    assert result == ht.NETWORK_REFUSED_RC


def test_launch_calls_checks_in_order_disk_memory_then_network(monkeypatch):
    # Checks are ordered: disk (cheapest) -> memory -> network. Disk check runs first
    # so a full disk blocks both memory and network checks (which is fine: disk full is
    # the most likely block and needs immediate attention, not a network bounce).
    import disk_triggers
    import memory_guard
    import network_reachability as nr

    calls = []
    monkeypatch.setattr(disk_triggers, "preflight", lambda what, **k: (calls.append("disk"), {"ok": True, "message": ""})[1])
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: (calls.append("memory"), {"ok": True, "queued": False, "message": ""})[1])
    monkeypatch.setattr(nr, "ready", lambda **k: (calls.append("network"), True)[1])

    # Launch will fail when trying to open WezTerm, but the checks should run in order
    monkeypatch.setattr(ht, "_list_panes", lambda: None)
    def raise_error(*a, **k):
        raise RuntimeError("expected WezTerm failure")
    monkeypatch.setattr(ht.subprocess, "run", raise_error)

    try:
        ht.launch("Test", "task", ["echo", "hi"], "/tmp")
    except RuntimeError:
        pass

    assert calls == ["disk", "memory", "network"]
