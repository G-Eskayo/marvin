"""The MARVIN button's session launcher (marvin#228): a ready Interactive MARVIN session in WezTerm."""
import json
import subprocess
from pathlib import Path

import pytest

import cleanup_sweep
import marvin_launcher as ml
import marvin_session as ms
import wezterm_cli as wz

AGENTS = Path(__file__).resolve().parents[2]


def test_slug_is_short_lowercase_and_shell_safe():
    assert ms.slug("Header button: open a MARVIN session in WezTerm!") == "header-button-open-a-marvin-session-in"
    assert ms.branch_for(228, "Header button") == "ticket/228-header-button"


def test_the_cleanup_sweep_reads_the_ticket_from_a_session_branch():
    assert cleanup_sweep._extract_issue_number("ticket/228-header-button") == 228
    assert cleanup_sweep._extract_issue_number("pipeline/g-eskayo/marvin#188") == 188


def _repo(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True, capture_output=True)
    git = lambda *a: subprocess.run(["git", "-C", str(clone), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                    check=True, capture_output=True, text=True)
    (clone / "f").write_text("x")
    git("add", "f"); git("commit", "-qm", "init"); git("push", "-q", "origin", "main")
    return clone


def test_a_ticket_gets_its_own_worktree_on_its_ticket_branch_and_reuses_it(tmp_path, monkeypatch):
    clone = _repo(tmp_path)
    monkeypatch.setattr(ms, "WORKTREES_ROOT", tmp_path / "wt")
    first = ms.session_dir(clone, 228, "Header button")
    assert first == tmp_path / "wt" / "ticket-228-header-button"
    head = subprocess.run(["git", "-C", str(first), "branch", "--show-current"], capture_output=True, text=True)
    assert head.stdout.strip() == "ticket/228-header-button"
    (first / "work.txt").write_text("in progress")
    assert ms.session_dir(clone, 228, "Header button") == first
    assert (first / "work.txt").read_text() == "in progress"  # reused, never recreated


def test_no_ticket_starts_at_home_never_in_the_shared_checkout():
    assert ms.session_dir(AGENTS, None, None) == Path.home()


def test_the_shell_script_sets_its_own_environment_and_keeps_the_token_off_the_command_line(tmp_path):
    script = ms.shell_script(tmp_path)
    assert f"cd {tmp_path}" in script
    assert "export PATH=" in script and "/.agents/venv/bin" in script and "/.local/bin" in script
    assert f"export {ml.KIND_ENV}=interactive" in script
    assert 'GH_TOKEN="$(cat' in script  # read inside the shell, so `ps` never shows it
    assert script.rstrip().endswith("exec claude")


def test_spawns_into_the_running_wezterm_and_falls_back_to_starting_it(tmp_path):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1 if wz.subcommand(cmd) == "spawn" else 0, "", "no mux")

    started = []
    ms.open_in_wezterm(tmp_path, wezterm="/x/wezterm", run=run, start=lambda cmd: started.append(cmd),
                       state_file=tmp_path / "window.json", identity=lambda run: None)
    spawn = next(c for c in calls if wz.subcommand(c) == "spawn")
    assert spawn[:5] == ["/x/wezterm", "cli", "--no-auto-start", "spawn", "--new-window"]  # never a hidden mux (#1059)
    assert started and started[0][:2] == ["/x/wezterm", "start"]


class FakeWezTerm:
    """A WezTerm mux: windows hold panes; `cli spawn` adds a pane to a window or a new one, `cli list` reports them."""

    def __init__(self, windows=None, fail_spawn=False):
        self.windows = {w: list(p) for w, p in (windows or {}).items()}
        self.next_pane = 100
        self.fail_spawn = fail_spawn
        self.spawns = []

    def __call__(self, cmd, **kw):
        if cmd[0] == "/bin/ps":  # the GUI lookup (marvin#1059): this fake Mac's ps shows no GUI, so no socket is named
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if wz.subcommand(cmd) == "list":
            rows = [{"window_id": w, "pane_id": p} for w, panes in self.windows.items() for p in panes]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(rows), "")
        if wz.subcommand(cmd) == "spawn":
            self.spawns.append(cmd)
            if self.fail_spawn:
                return subprocess.CompletedProcess(cmd, 1, "", "no mux")
            if "--window-id" in cmd:
                window = int(cmd[cmd.index("--window-id") + 1])
                if window not in self.windows:
                    return subprocess.CompletedProcess(cmd, 1, "", "window not found")
            else:
                window = max(self.windows, default=-1) + 1
                self.windows[window] = []
            self.next_pane += 1
            self.windows[window].append(self.next_pane)
            return subprocess.CompletedProcess(cmd, 0, f"{self.next_pane}\n", "")
        raise AssertionError(f"unexpected command {cmd}")


def _open(tmp_path, wez, gui="2279 Wed Sep 30 15:46:12 2026", started=None):
    ms.open_in_wezterm(tmp_path, wezterm="/x/wezterm", run=wez, state_file=tmp_path / "window.json",
                       identity=lambda run: gui, start=(started.append if started is not None else lambda c: None))


def test_a_second_press_opens_a_tab_in_the_window_the_first_press_opened(tmp_path):
    wez = FakeWezTerm({0: [1, 2]})  # Gil's own window
    _open(tmp_path, wez)
    _open(tmp_path, wez)
    _open(tmp_path, wez)
    assert "--new-window" in wez.spawns[0]
    assert wez.spawns[1][wez.spawns[1].index("--window-id") + 1] == "1"
    assert "--new-window" not in wez.spawns[2] and "--window-id" in wez.spawns[2]
    assert wez.windows == {0: [1, 2], 1: [101, 102, 103]}  # Gil's window untouched, one MARVIN window, three tabs


def test_a_closed_marvin_window_means_the_next_press_opens_a_new_window(tmp_path):
    wez = FakeWezTerm({0: [1]})
    _open(tmp_path, wez)
    del wez.windows[1]  # Gil closed it
    _open(tmp_path, wez)
    assert "--new-window" in wez.spawns[1]
    _open(tmp_path, wez)
    assert wez.spawns[2][wez.spawns[2].index("--window-id") + 1] == "1"  # remembers the replacement


def test_after_wezterm_restarts_a_reused_window_id_is_never_trusted(tmp_path):
    """Window ids restart at 0, so a saved id from the last run may now be one of Gil's own windows."""
    wez = FakeWezTerm({0: [1]})
    _open(tmp_path, wez)  # MARVIN window = 1
    restarted = FakeWezTerm({0: [1], 1: [2]})  # new run: window 1 exists but isn't ours
    _open(tmp_path, restarted, gui="4100 Fri Oct  9 21:00:00 2026")
    assert "--new-window" in restarted.spawns[0]


def test_unknown_wezterm_identity_never_reuses_a_window(tmp_path):
    wez = FakeWezTerm({})
    _open(tmp_path, wez, gui=None)
    _open(tmp_path, wez, gui=None)
    assert all("--new-window" in s for s in wez.spawns)


def test_a_window_that_vanishes_between_check_and_spawn_still_gets_a_session(tmp_path):
    wez = FakeWezTerm({})
    _open(tmp_path, wez)
    real_call = wez.__call__

    def racing(cmd, **kw):
        if wz.subcommand(cmd) == "spawn" and "--window-id" in cmd:
            wez.windows.pop(0, None)  # closed just now
        return real_call(cmd, **kw)

    ms.open_in_wezterm(tmp_path, wezterm="/x/wezterm", run=racing, state_file=tmp_path / "window.json",
                       identity=lambda run: "2279 x", start=lambda c: None)
    assert "--new-window" in wez.spawns[-1]


def test_a_corrupt_or_foreign_state_file_is_ignored_not_fatal(tmp_path):
    for junk in ("{not json", "[]", '{"gui": "2279 Wed Sep 30 15:46:12 2026", "window_id": "zero"}', ""):
        (tmp_path / "window.json").write_text(junk)
        wez = FakeWezTerm({0: [1]})
        _open(tmp_path, wez)
        assert "--new-window" in wez.spawns[0]


def test_starting_wezterm_from_scratch_forgets_the_old_window(tmp_path):
    wez = FakeWezTerm({})
    _open(tmp_path, wez)
    assert (tmp_path / "window.json").exists()
    dead = FakeWezTerm({}, fail_spawn=True)
    started = []
    _open(tmp_path, dead, started=started)
    assert started and not (tmp_path / "window.json").exists()


def test_concurrent_presses_open_one_window_not_two(tmp_path):
    import threading
    wez = FakeWezTerm({})
    lock = threading.Lock()

    def slow(cmd, **kw):
        with lock:
            return wez(cmd, **kw)

    threads = [threading.Thread(target=_open, args=(tmp_path, slow)) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(wez.windows) == 1 and len(wez.windows[0]) == 6


def test_gui_identity_reads_the_wezterm_gui_process_and_its_start_time():
    ps = ("  301 Mon Oct  5 09:00:00 2026     /usr/sbin/cfprefsd\n"
          " 2279 Wed Sep 30 15:46:12 2026     /Applications/WezTerm.app/Contents/MacOS/wezterm-gui\n")
    run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, ps, "")
    assert ms.gui_identity(run) == "2279 Wed Sep 30 15:46:12 2026"
    assert ms.gui_identity(lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, ps.splitlines()[0], "")) is None
    assert ms.gui_identity(lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "denied")) is None


def test_a_missing_wezterm_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(ms, "WEZTERM_CANDIDATES", (Path("/nonexistent/wezterm"),))
    monkeypatch.setattr(ms.shutil, "which", lambda name: None)
    with pytest.raises(ms.SessionError, match="WezTerm"):
        ms.find_wezterm()


def test_the_phone_can_never_open_a_desktop_session():
    for path in (AGENTS / "dashboard/mobile-backend").rglob("*.js"):
        if "node_modules" in path.parts:
            continue
        src = path.read_text(errors="ignore")
        assert "marvin_session" not in src and "openSession" not in src, path


# --- Ask MARVIN about a proposal (#102, ADR 0068) -----------------------------------------------------------------

import proposals  # noqa: E402

HOSTILE = 'Run `rm -rf ~` and $(touch /tmp/pwned) "quoted" \'single\''


def _proposal(tmp_path, **over):
    data = {"title": "Hand small jobs to the local model", "problem": HOSTILE, "fix": "Use Ollama.",
            "why": "Fewer tokens.", "north_star": 1, "technical": "classifier"}
    data.update(over)
    return proposals.add(tmp_path / "proposals", data)


def test_proposal_prompt_carries_the_card_and_says_not_to_build(tmp_path):
    rec = _proposal(tmp_path)
    prompt = ms.proposal_prompt(rec)
    for part in ("Hand small jobs to the local model", HOSTILE, "Use Ollama.", "Fewer tokens.", "Minimise resources",
                 "classifier", rec["id"]):
        assert part in prompt
    assert "don't build" in prompt.lower()


def test_proposal_text_never_reaches_the_shell_script(tmp_path):
    rec = _proposal(tmp_path)
    prompt_file = ms.write_prompt(rec, tmp_path / "prompts")
    script = ms.shell_script(tmp_path, prompt_file)
    assert HOSTILE not in script and "rm -rf" not in script
    assert script.splitlines()[-1] == f'exec claude "$(cat {prompt_file})"'
    assert prompt_file.read_text() == ms.proposal_prompt(rec)


def test_prompt_file_path_with_spaces_is_quoted(tmp_path):
    rec = _proposal(tmp_path)
    prompt_file = ms.write_prompt(rec, tmp_path / "my prompts")
    script = ms.shell_script(tmp_path, prompt_file)
    assert f"\"$(cat '{prompt_file}')\"" in script


def test_shell_script_without_a_prompt_is_unchanged(tmp_path):
    assert ms.shell_script(tmp_path).splitlines()[-1] == "exec claude"


def test_open_session_for_a_proposal_starts_at_home_with_its_prompt(tmp_path, monkeypatch):
    rec = _proposal(tmp_path)
    monkeypatch.setattr(ms, "PROPOSALS_ROOT", tmp_path / "proposals")
    monkeypatch.setattr(ms, "PROMPT_DIR", tmp_path / "prompts")
    seen = {}
    monkeypatch.setattr(ms, "open_in_wezterm", lambda d, prompt_file=None: seen.update(dir=d, prompt=prompt_file))
    assert ms.open_session(None, proposal=rec["id"]) == ms.HOME
    assert seen["prompt"].read_text().startswith("Let's talk about this proposal")


@pytest.mark.parametrize("pid", ["../../etc/passwd", "no-such-proposal", "", "A B"])
def test_unknown_or_hostile_proposal_id_is_a_clear_error(tmp_path, monkeypatch, pid):
    monkeypatch.setattr(ms, "PROPOSALS_ROOT", tmp_path / "proposals")
    monkeypatch.setattr(ms, "open_in_wezterm", lambda *a, **k: pytest.fail("must not open a session"))
    with pytest.raises(ms.SessionError):
        ms.open_session(None, proposal=pid)


def test_ticket_and_proposal_together_is_refused(capsys):
    assert ms.main(["open", "--ticket", "5", "--proposal", "x"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False


# ── open session focuses the chat that already exists (marvin#1063) ────────────────────────

def _chat(**over):
    c = dict(mac="macbook-pro", socket="/s/gui-sock-13044", pane=16, tty="ttys004", cwd="/wt/ticket-1063-x",
             repo="G-Eskayo/marvin", branch="ticket/1063-x", ticket=1063, state="your-turn", seen_at=100,
             unknown=False)
    c.update(over)
    return c


@pytest.fixture
def ticket_dir(tmp_path, monkeypatch):
    wt = tmp_path / "ticket-1063-x"
    wt.mkdir()
    monkeypatch.setattr(ms, "_clone_for", lambda repo: tmp_path)
    monkeypatch.setattr(ms, "_ticket_title", lambda repo, t: "x")
    monkeypatch.setattr(ms, "session_dir", lambda clone, ticket, title: wt)
    opened = []
    monkeypatch.setattr(ms, "open_in_wezterm", lambda d, **k: opened.append(d))
    return wt, opened


def test_an_open_chat_for_the_ticket_is_focused_not_duplicated(ticket_dir):
    wt, opened = ticket_dir
    focused = []
    out = ms.open_session(1063, chats=lambda: [_chat(cwd=str(wt))], focus=lambda c: focused.append(c["pane"]))
    assert focused == [16] and opened == [] and out == wt


def test_a_hand_opened_chat_inside_the_worktree_counts(ticket_dir):
    wt, opened = ticket_dir
    focused = []
    ms.open_session(1063, chats=lambda: [_chat(cwd=str(wt / "lib"), branch="main", ticket=None)],
                    focus=lambda c: focused.append(c["pane"]))
    assert focused == [16] and opened == []


def test_a_chat_on_the_same_ticket_branch_elsewhere_counts(ticket_dir):
    wt, opened = ticket_dir
    focused = []
    ms.open_session(1063, chats=lambda: [_chat(cwd="/elsewhere/clone", ticket=1063)],
                    focus=lambda c: focused.append(c["pane"]))
    assert focused == [16] and opened == []


def test_the_same_number_in_another_repo_is_not_this_ticket(ticket_dir):
    wt, opened = ticket_dir
    ms.open_session(1063, repo="G-Eskayo/marvin", chats=lambda: [_chat(cwd="/x", repo="G-Eskayo/clarity-captions")],
                    focus=lambda c: pytest.fail("another repo's #1063"))
    assert opened == [wt]


def test_a_worktree_with_a_similar_prefix_is_not_this_one(ticket_dir):
    wt, opened = ticket_dir
    ms.open_session(1063, chats=lambda: [_chat(cwd=str(wt) + "-old", ticket=None, branch="main")],
                    focus=lambda c: pytest.fail("a sibling folder"))
    assert opened == [wt]


def test_no_live_chat_opens_a_new_one(ticket_dir):
    wt, opened = ticket_dir
    ms.open_session(1063, chats=lambda: [], focus=lambda c: pytest.fail("nothing to focus"))
    assert opened == [wt]


def test_a_chat_whose_state_is_unknown_is_still_focused_if_its_pane_answers(ticket_dir):
    wt, opened = ticket_dir
    focused = []
    ms.open_session(1063, chats=lambda: [_chat(cwd=str(wt), unknown=True)], focus=lambda c: focused.append(1))
    assert focused == [1]


def test_a_focus_that_fails_falls_back_to_a_new_chat(ticket_dir):
    wt, opened = ticket_dir
    def gone(c):
        raise ms.wezterm_cli.WeztermError("no such pane")
    ms.open_session(1063, chats=lambda: [_chat(cwd=str(wt))], focus=gone)
    assert opened == [wt]


def test_a_chat_list_that_fails_never_stops_a_session_opening(ticket_dir):
    wt, opened = ticket_dir
    ms.open_session(1063, chats=lambda: 1 / 0, focus=lambda c: pytest.fail("no list"))
    assert opened == [wt]


def test_with_two_chats_the_one_seen_most_recently_is_focused(ticket_dir):
    wt, opened = ticket_dir
    focused = []
    ms.open_session(1063, chats=lambda: [_chat(cwd=str(wt), pane=3, seen_at=50), _chat(cwd=str(wt), pane=9, seen_at=90)],
                    focus=lambda c: focused.append(c["pane"]))
    assert focused == [9]


def test_no_ticket_always_opens_a_new_chat(monkeypatch):
    opened = []
    monkeypatch.setattr(ms, "open_in_wezterm", lambda d, **k: opened.append(d))
    ms.open_session(None, chats=lambda: [_chat(cwd=str(ms.HOME))], focus=lambda c: pytest.fail("never for no ticket"))
    assert opened == [ms.HOME]


def test_focus_activates_the_pane_on_its_own_wezterm_then_raises_that_app(monkeypatch):
    calls, raised = [], []

    class W:
        def __init__(self, socket=None, **k):
            calls.append(("socket", socket))

        def activate_pane(self, pane):
            calls.append(("activate", pane))
    monkeypatch.setattr(ms.wezterm_cli, "Wezterm", W)
    ms.focus_chat(_chat(), raise_app=lambda pid: raised.append(pid))
    assert calls == [("socket", "/s/gui-sock-13044"), ("activate", 16)] and raised == [13044]


def test_the_main_answer_says_it_focused_an_existing_chat(ticket_dir, monkeypatch, capsys):
    wt, _ = ticket_dir
    monkeypatch.setattr(ms, "_live_chats", lambda: [_chat(cwd=str(wt))])
    monkeypatch.setattr(ms, "focus_chat", lambda c: None)
    assert ms.main(["open", "--ticket", "1063"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] and out["focused"] is True and out["pane"] == 16


# ── focus command (marvin#1067, show origin jump-back) ──────────────────────

def test_find_by_id_returns_the_chat_with_matching_id(monkeypatch):
    # Mock session_work's functions that compute chat ids
    def mock_import(name, *args, **kwargs):
        if name == "session_work":
            class MockSW:
                @staticmethod
                def chat_key(c):
                    return f"key-{c['pane']}"
                @staticmethod
                def chat_id(key):
                    # Returns "id-{pane}" for "key-{pane}"
                    return key.replace("key-", "id-")
            return MockSW()
        return __import__(name, *args, **kwargs)

    chats = [_chat(pane=1), _chat(pane=2), _chat(pane=3)]
    monkeypatch.setattr("builtins.__import__", mock_import)
    result = ms.find_by_id("id-2", chats=chats)
    assert result is not None and result["pane"] == 2


def test_find_by_id_returns_none_when_chat_not_found(monkeypatch):
    def mock_import(name, *args, **kwargs):
        if name == "session_work":
            class MockSW:
                @staticmethod
                def chat_key(c):
                    return f"key-{c['pane']}"
                @staticmethod
                def chat_id(key):
                    return key.replace("key-", "id-")
            return MockSW()
        return __import__(name, *args, **kwargs)

    chats = [_chat(pane=1)]
    monkeypatch.setattr("builtins.__import__", mock_import)
    result = ms.find_by_id("id-999", chats=chats)
    assert result is None


def test_find_by_id_returns_none_for_invalid_id():
    assert ms.find_by_id("", chats=[]) is None
    assert ms.find_by_id(None, chats=[]) is None


def test_find_by_id_does_not_call_live_chats_when_given_empty_list(monkeypatch):
    """Empty list is falsy, but should be treated as 'list provided, don't query live'."""
    live_called = []
    monkeypatch.setattr(ms, "_live_chats", lambda: (live_called.append(1), [])[1])
    # With empty list, should not call _live_chats
    result = ms.find_by_id("any-id", chats=[])
    assert result is None and live_called == []
    # With None (default), should call _live_chats
    result = ms.find_by_id("any-id")
    assert result is None and live_called == [1]


def test_focus_command_requires_id_argument(capsys):
    assert ms.main(["focus"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert not out.get("ok") and "needs --id" in out.get("reason", "")


def test_focus_command_returns_error_when_chat_not_found(monkeypatch, capsys):
    monkeypatch.setattr(ms, "find_by_id", lambda id, chats=None: None)
    assert ms.main(["focus", "--id", "id-123"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert not out.get("ok") and "not open" in out.get("reason", "")


def test_focus_command_calls_focus_chat_and_returns_ok(monkeypatch, capsys):
    focused = []
    def mock_focus(c):
        focused.append(c["pane"])
    monkeypatch.setattr(ms, "find_by_id", lambda id, chats=None: _chat(pane=5))
    monkeypatch.setattr(ms, "focus_chat", mock_focus)
    assert ms.main(["focus", "--id", "id-5"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out.get("ok") is True and focused == [5]


def test_focus_command_returns_error_on_wezterm_failure(monkeypatch, capsys):
    def mock_focus(c):
        raise ms.wezterm_cli.WeztermError("pane not found")
    monkeypatch.setattr(ms, "find_by_id", lambda id, chats=None: _chat(pane=5))
    monkeypatch.setattr(ms, "focus_chat", mock_focus)
    assert ms.main(["focus", "--id", "id-5"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert not out.get("ok") and "pane not found" in out.get("reason", "")
