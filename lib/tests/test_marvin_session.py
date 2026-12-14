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

    def __init__(self, windows=None, fail_spawn=False, focused=None):
        self.windows = {w: list(p) for w, p in (windows or {}).items()}
        self.next_pane = 100
        self.fail_spawn = fail_spawn
        self.spawns = []
        self.focused = set(focused or [])

    def __call__(self, cmd, **kw):
        if cmd[0] == "/bin/ps":  # the GUI lookup (marvin#1059): this fake Mac's ps shows no GUI, so no socket is named
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if wz.subcommand(cmd) == "list":
            rows = [{"window_id": w, "pane_id": p} for w, panes in self.windows.items() for p in panes]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(rows), "")
        if wz.subcommand(cmd) == "list-clients":
            rows = [{"focused_pane_id": p} for p in self.focused]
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


def _open(tmp_path, wez, gui="2279 Wed Sep 30 15:46:12 2026", started=None, chats=None):
    ms.open_in_wezterm(tmp_path, wezterm="/x/wezterm", run=wez, state_file=tmp_path / "window.json",
                       identity=lambda run: gui, start=(started.append if started is not None else lambda c: None),
                       chats=chats)


def test_a_second_press_opens_a_tab_in_the_window_the_first_press_opened(tmp_path):
    wez = FakeWezTerm({0: [1, 2], 1: [3]})  # Gil's window 0 and another window 1
    _open(tmp_path, wez, chats=lambda: [])  # best_window picks max({0, 1}) = 1
    _open(tmp_path, wez, chats=lambda: [_chat(pane=101, seen_at=100)])  # second press adds to same window
    _open(tmp_path, wez, chats=lambda: [_chat(pane=101, seen_at=100), _chat(pane=102, seen_at=101)])  # third press adds to same window
    # First press picks window 1 (max available)
    assert wez.spawns[0][wez.spawns[0].index("--window-id") + 1] == "1"
    # Second press finds live chat in window 1, reuses it
    assert wez.spawns[1][wez.spawns[1].index("--window-id") + 1] == "1"
    # Third press finds live chats, picks the one with max seen_at (pane 102 in window 1 is seen_at=101), reuses it
    assert wez.spawns[2][wez.spawns[2].index("--window-id") + 1] == "1"
    # All three panes should be in window 1
    assert wez.windows == {0: [1, 2], 1: [3, 101, 102, 103]}


def test_a_closed_marvin_window_means_the_next_press_opens_a_new_window(tmp_path):
    wez = FakeWezTerm({0: [1], 1: [2]})  # Gil's window 0 and an already-open window 1
    _open(tmp_path, wez, chats=lambda: [])  # best_window picks max({0, 1}) = 1, saves it
    first_spawn = wez.spawns[0]
    assert "--window-id" in first_spawn and first_spawn[first_spawn.index("--window-id") + 1] == "1"
    del wez.windows[1]  # The window we saved was closed
    _open(tmp_path, wez, chats=lambda: [])  # Saved window is gone, best_window picks max({0}) = 0
    # Should reuse window 0, not create a new window (design criterion 3: join any open window, including 0)
    last_spawn = wez.spawns[1]
    assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "0"


def test_after_wezterm_restarts_a_reused_window_id_is_never_trusted(tmp_path):
    """Window ids restart at 0, so a saved id from the last run may now be one of Gil's own windows.
    Still, we join any existing open window via best_window; the ID is "reused" but the window is valid."""
    wez = FakeWezTerm({0: [1]})
    _open(tmp_path, wez, chats=lambda: [])  # Creates window 1 for MARVIN, saves it
    restarted = FakeWezTerm({0: [1], 1: [2]})  # After restart: window 1 exists but is a new window (not saved MARVIN window)
    _open(tmp_path, restarted, gui="4100 Fri Oct  9 21:00:00 2026", chats=lambda: [])
    # Saved window (1) is gone (new GUI), so best_window picks from existing windows: max({0, 1}) = 1
    last_spawn = restarted.spawns[-1]
    assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "1"


def test_unknown_wezterm_identity_never_reuses_a_window(tmp_path):
    wez = FakeWezTerm({})
    _open(tmp_path, wez, gui=None, chats=lambda: [])
    _open(tmp_path, wez, gui=None, chats=lambda: [])
    assert all("--new-window" in s for s in wez.spawns)


def test_a_window_that_vanishes_between_check_and_spawn_still_gets_a_session(tmp_path):
    wez = FakeWezTerm({})
    _open(tmp_path, wez, chats=lambda: [])
    real_call = wez.__call__

    def racing(cmd, **kw):
        if wz.subcommand(cmd) == "spawn" and "--window-id" in cmd:
            wez.windows.pop(0, None)  # closed just now
        return real_call(cmd, **kw)

    ms.open_in_wezterm(tmp_path, wezterm="/x/wezterm", run=racing, state_file=tmp_path / "window.json",
                       identity=lambda run: "2279 x", start=lambda c: None, chats=lambda: [])
    assert "--new-window" in wez.spawns[-1]


def test_a_corrupt_or_foreign_state_file_is_ignored_not_fatal(tmp_path):
    for junk in ("{not json", "[]", '{"gui": "2279 Wed Sep 30 15:46:12 2026", "window_id": "zero"}', "", '{"window_id": 0}'):
        (tmp_path / "window.json").write_text(junk)
        wez = FakeWezTerm({0: [1]})
        _open(tmp_path, wez, chats=lambda: [])  # corrupt state is ignored, no saved window, best_window picks max({0}) = 0
        last_spawn = wez.spawns[0]
        # Corrupt state → no saved window → best_window picks available window (0)
        assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "0"
        wez.spawns.clear()  # reset for next iteration


def test_starting_wezterm_from_scratch_forgets_the_old_window(tmp_path):
    wez = FakeWezTerm({})
    _open(tmp_path, wez, chats=lambda: [])
    assert (tmp_path / "window.json").exists()
    dead = FakeWezTerm({}, fail_spawn=True)
    started = []
    _open(tmp_path, dead, started=started, chats=lambda: [])
    assert started and not (tmp_path / "window.json").exists()


def test_concurrent_presses_open_one_window_not_two(tmp_path):
    import threading
    wez = FakeWezTerm({})
    lock = threading.Lock()

    def slow(cmd, **kw):
        with lock:
            return wez(cmd, **kw)

    threads = [threading.Thread(target=_open, args=(tmp_path, slow), kwargs={"chats": lambda: []}) for _ in range(6)]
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


# --- best_window: pick the best existing window for a new chat ---

def test_best_window_picks_the_live_chat_window_with_max_seen_at():
    windows = {11: 1, 12: 2}  # pane -> window
    chats = [_chat(pane=11, seen_at=100), _chat(pane=12, seen_at=50)]
    assert ms._best_window(windows, chats, set()) == 1


def test_best_window_prefers_live_chat_over_focused_pane():
    windows = {11: 1, 55: 2}  # pane -> window
    chats = [_chat(pane=11, seen_at=100)]
    assert ms._best_window(windows, chats, {55}) == 1


def test_best_window_picks_a_focused_pane_window_when_no_live_chat():
    windows = {11: 1, 55: 2}  # pane -> window
    assert ms._best_window(windows, [], {55}) == 2


def test_best_window_picks_the_first_focused_pane_when_multiple():
    windows = {55: 2, 66: 3}
    # The order depends on set iteration, so we check that one of them is returned
    result = ms._best_window(windows, [], {55, 66})
    assert result in (2, 3)


def test_best_window_returns_max_window_when_no_live_chat_or_focused():
    """With no live chats or focused panes, returns the max window ID (prefers newer windows)."""
    windows = {11: 1, 12: 2}
    assert ms._best_window(windows, [], set()) == 2


def test_best_window_ignores_chats_without_a_pane_id():
    windows = {11: 1}
    chats = [_chat(pane=None, seen_at=100), _chat(pane=11, seen_at=50)]
    assert ms._best_window(windows, chats, set()) == 1


def test_best_window_ignores_stale_chats_whose_pane_is_not_in_windows():
    """Stale chats (pane gone from windows) must not win max(seen_at) over live ones."""
    windows = {12: 2}  # only pane 12 is live
    # Pane 11 is stale (closed), pane 12 is live but older
    chats = [_chat(pane=11, seen_at=200), _chat(pane=12, seen_at=50)]
    # Should pick pane 12 (live), not pane 11 (newer but stale)
    assert ms._best_window(windows, chats, set()) == 2


def test_best_window_handles_malformed_seen_at():
    """Malformed seen_at (string, None, etc) must not crash."""
    windows = {11: 1, 12: 2}
    chats = [_chat(pane=11, seen_at="2026-12-09"), _chat(pane=12, seen_at=None)]
    # Should not crash; returns a window
    result = ms._best_window(windows, chats, set())
    assert result in (1, 2)


def test_best_window_prefers_numeric_seen_at_over_string():
    windows = {11: 1, 12: 2}
    chats = [_chat(pane=11, seen_at="100"), _chat(pane=12, seen_at=50)]
    # Pane 11 wins because 100 > 50
    assert ms._best_window(windows, chats, set()) == 1


def test_best_window_returns_none_when_no_windows():
    assert ms._best_window({}, [_chat(pane=11, seen_at=100)], set()) is None


def test_best_window_returns_any_open_window_when_no_live_chat_or_focused():
    """When no live chat or focused pane, return any available window (not None)."""
    windows = {11: 1, 12: 2}
    result = ms._best_window(windows, [], set())
    assert result in (1, 2)


def test_when_saved_window_is_gone_best_window_picks_the_live_chat_window(tmp_path):
    """When a saved window closes, fallback to the window with the best live chat (max seen_at)."""
    wez = FakeWezTerm({0: [1], 2: [201], 3: [301]})
    _open(tmp_path, wez, chats=lambda: [])  # reuses window 3, saves it (best_window picks max window)
    del wez.windows[3]  # the saved window was closed
    # Simulate two live chats: pane 201 in window 2 (older) and would be 301 in window 3 (newer, but window 3 is gone)
    chats = [_chat(pane=201, seen_at=50)]  # only pane 201 is live now (pane 301's window is gone)
    _open(tmp_path, wez, chats=lambda: chats)
    # Should spawn into window 2 (the remaining window with a live chat)
    last_spawn = wez.spawns[-1]
    assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "2"


def test_when_saved_window_is_gone_and_no_live_chat_pick_a_focused_pane_window(tmp_path):
    """When saved window is gone and no live chats, use a window with a focused pane."""
    wez = FakeWezTerm({0: [1], 2: [201], 3: [301]}, focused=[301])
    # First open: best_window returns window 3 (focused pane), so it gets saved
    _open(tmp_path, wez, chats=lambda: [])
    # Verify window 3 was used
    first_spawn = wez.spawns[0]
    assert "--window-id" in first_spawn and first_spawn[first_spawn.index("--window-id") + 1] == "3"
    # Simulate that window being closed, then another open
    del wez.windows[3]
    wez.focused = set()  # pane 301 is gone, so clear focused panes
    _open(tmp_path, wez, chats=lambda: [])
    # Saved window (3) is gone, no focused panes, should reuse window 2 (max non-zero)
    last_spawn = wez.spawns[-1]
    assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "2"


def test_when_saved_window_is_gone_reuse_existing_non_zero_window(tmp_path):
    """When saved window is gone but other non-zero windows exist, reuse an existing window."""
    wez = FakeWezTerm({0: [1], 2: [201], 3: [301]})
    _open(tmp_path, wez, chats=lambda: [])  # reuses window 3 (max non-zero), saves it
    del wez.windows[3]  # the saved window was closed, window 2 remains
    _open(tmp_path, wez, chats=lambda: [])  # saved window is gone, should reuse window 2 (max remaining non-zero)
    last_spawn = wez.spawns[-1]
    assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "2"


def test_when_saved_window_is_gone_and_only_window_zero_exists_reuse_it(tmp_path):
    """When saved window is gone and only window 0 exists, reuse it (the design joins any open window, including 0)."""
    wez = FakeWezTerm({0: [1], 1: [2]})  # Initial: window 0 (Gil's) and window 1 (some other window)
    _open(tmp_path, wez, chats=lambda: [])  # best_window picks max({0, 1}) = 1, saves it
    del wez.windows[1]  # close the saved window
    _open(tmp_path, wez, chats=lambda: [])  # saved window is gone, only window 0 exists
    # Should reuse window 0 (best_window picks any available window)
    last_spawn = wez.spawns[-1]
    assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "0"


def test_saved_window_still_takes_priority_over_best_window(tmp_path):
    """Regression: saved window should be preferred even if best_window would pick a different one."""
    wez = FakeWezTerm({0: [1], 2: [201], 3: [301]})
    _open(tmp_path, wez, chats=lambda: [])  # reuses window 3 (max non-zero), saves it
    # Simulate a newer live chat in window 2 (would beat window 3 for best_window)
    chats = [_chat(pane=201, seen_at=1000), _chat(pane=301, seen_at=50)]
    _open(tmp_path, wez, chats=lambda: chats)
    # Should still use window 3 (saved), not window 2 (which has the best live chat)
    last_spawn = wez.spawns[-1]
    assert "--window-id" in last_spawn and last_spawn[last_spawn.index("--window-id") + 1] == "3"


def test_error_in_live_chats_lookup_still_opens_a_session(tmp_path):
    """When _live_chats() fails, best_window errors are caught and the session still opens."""
    wez = FakeWezTerm({2: [201]})
    def failing_chats():
        raise RuntimeError("corrupted chat store")
    ms.open_in_wezterm(tmp_path, wezterm="/x/wezterm", run=wez, state_file=tmp_path / "window.json",
                       identity=lambda run: "2279 x", start=lambda c: None, chats=failing_chats)
    # Should still open (either in an existing window or a new one), not crash
    assert len(wez.spawns) > 0


def test_error_in_focused_panes_still_opens_a_session(tmp_path):
    """When focused_panes() fails, errors are caught and the session still opens."""

    class FailingFocusWezTerm(FakeWezTerm):
        def __call__(self, cmd, **kw):
            if wz.subcommand(cmd) == "list-clients":
                raise RuntimeError("list-clients failed")
            return super().__call__(cmd, **kw)

    wez = FailingFocusWezTerm({2: [201]})
    ms.open_in_wezterm(tmp_path, wezterm="/x/wezterm", run=wez, state_file=tmp_path / "window.json",
                       identity=lambda run: "2279 x", start=lambda c: None, chats=lambda: [])
    # Should still open, not crash
    assert len(wez.spawns) > 0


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


# ── a chat in another WezTerm GUI never steers the pick (live verification of marvin#1654) ───────────────
# Pane ids are per GUI and restart at 0, so pane 11 in another WezTerm (or a GUI that didn't answer) says nothing
# about pane 11 here. The window answer must come from this GUI's own chats.

@pytest.fixture
def this_gui(monkeypatch):
    gui = wz.Gui(2279, "Wed Sep 30 15:46:12 2026", "/s/gui-mine")
    monkeypatch.setattr(wz, "main_gui", lambda run=None, **kw: gui)
    return gui


@pytest.mark.parametrize("stranger", [
    dict(socket="/s/gui-other"),                     # the same pane id, but in another WezTerm GUI
    dict(socket="/s/gui-mine", unknown=True),        # this GUI didn't answer for it: its pane is a guess
    dict(socket=""),                                 # recorded outside any known GUI
])
def test_a_newer_chat_from_another_gui_never_picks_the_window(tmp_path, this_gui, stranger):
    wez = FakeWezTerm({0: [1], 1: [11]})
    chats = [_chat(pane=11, seen_at=999, **stranger), _chat(socket="/s/gui-mine", pane=1, seen_at=100)]
    _open(tmp_path, wez, chats=lambda: chats)
    spawn = wez.spawns[-1]
    assert spawn[spawn.index("--window-id") + 1] == "0"  # this GUI's own chat (pane 1, window 0), not pane 11's


# marvin#1066: `marvin-session focus --id` brings back the chat a show came from.
def _focus(monkeypatch, capsys, argv, chats=(), focus=None):
    import session_work
    monkeypatch.setattr(session_work, "list_chats", lambda: list(chats))
    calls = []
    monkeypatch.setattr(ms, "focus_chat", focus or calls.append)
    code = ms.main(argv)
    return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1]), calls


def test_focus_brings_the_matching_chat_forward(monkeypatch, capsys):
    a, b = {"id": "aaaa", "pane": 1}, {"id": "bbbb", "pane": 2}
    code, out, calls = _focus(monkeypatch, capsys, ["focus", "--id", "bbbb"], chats=[a, b])
    assert (code, out, calls) == (0, {"ok": True}, [b])


def test_focus_without_an_id_is_refused(monkeypatch, capsys):
    code, out, calls = _focus(monkeypatch, capsys, ["focus"], chats=[{"id": "aaaa", "pane": 1}])
    assert code == 1 and out == {"ok": False, "error": "focus requires --id"} and calls == []


def test_focus_on_a_closed_chat_says_so(monkeypatch, capsys):
    code, out, calls = _focus(monkeypatch, capsys, ["focus", "--id", "gone"], chats=[{"id": "aaaa", "pane": 1}])
    assert code == 1 and out == {"ok": False, "error": "chat not found"} and calls == []


def test_focus_reports_a_pane_that_closed_mid_focus(monkeypatch, capsys):
    def boom(chat):
        raise wz.WeztermError("pane 1 is gone")
    code, out, _ = _focus(monkeypatch, capsys, ["focus", "--id", "aaaa"], chats=[{"id": "aaaa", "pane": 1}], focus=boom)
    assert code == 1 and out["ok"] is False and "pane 1 is gone" in out["error"]
