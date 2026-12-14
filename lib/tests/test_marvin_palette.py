from pathlib import Path
"""Tests for marvin_palette.py command palette actions."""
import json
import pytest


def test_chat_for_pane_returns_matching_chat():
    """chat_for_pane returns the chat that matches the pane and mac."""
    import marvin_palette as mp
    chats = [
        {"pane": 1, "mac": "mac-mini-1", "id": "chat-1"},
        {"pane": 2, "mac": "mac-mini-1", "id": "chat-2"},
        {"pane": 1, "mac": "mbp", "id": "chat-3"},
    ]
    result = mp.chat_for_pane(chats, "mac-mini-1", 1)
    assert result == {"pane": 1, "mac": "mac-mini-1", "id": "chat-1"}


def test_chat_for_pane_returns_none_when_no_match():
    """chat_for_pane returns None when pane/mac don't match."""
    import marvin_palette as mp
    chats = [{"pane": 1, "mac": "mac-mini-1", "id": "chat-1"}]
    result = mp.chat_for_pane(chats, "mac-mini-1", 99)
    assert result is None


def test_open_action_returns_error_when_no_chat_in_pane():
    """open_action returns ok:false when pane has no chat entry."""
    import marvin_palette as mp
    seen = {}
    # Empty chats list means no pane has a chat entry
    chats = []
    def fake_list_chats():
        return chats
    def fake_mac():
        return "mac-mini-1"
    def fake_open_session(ticket):
        seen["session_opened"] = True
        return {"ok": False, "error": "worktree creation failed"}
    result = mp.open_action(1, list_chats=fake_list_chats, mac=fake_mac, open_session=fake_open_session)
    assert result["ok"] is False
    assert "no ticket" in result.get("message", "").lower()


def test_show_action_returns_error_when_no_chat():
    """show_action returns error when there's no chat for this pane/mac."""
    import marvin_palette as mp
    seen = {}
    def fake_list_chats():
        return []
    def fake_mac():
        return "mac-mini-1"
    def fake_read_catalog():
        return []
    def fake_build_request(ticket, url, projects):
        seen["build_called"] = True
        return {"path": "/tmp/test"}
    def fake_deliver(request):
        return {"ok": True}
    result = mp.show_action(1, list_chats=fake_list_chats, mac=fake_mac, read_catalog=fake_read_catalog,
                            build_request=fake_build_request, deliver=fake_deliver)
    assert result["ok"] is False
    assert "no ticket" in result.get("message", "").lower()


def test_show_action_reports_a_delivery_crash_as_a_failure():
    """If delivering to the dashboard raises, show_action says so instead of crashing the palette."""
    import marvin_palette as mp
    def boom(request):
        raise ConnectionRefusedError("dashboard down")
    result = mp.show_action(5, list_chats=lambda: [{"pane": 5, "mac": "m", "ticket": 9, "repo": "G-Eskayo/marvin"}],
                            mac=lambda: "m", read_catalog=lambda: {}, build_request=lambda t, u, p: {"t": t},
                            deliver=boom)
    assert result == {"ok": False, "message": "error: dashboard down"}


def test_show_action_builds_github_issue_url():
    """show_action builds a GitHub issue URL from the chat's ticket and repo."""
    import marvin_palette as mp
    chats = [{"pane": 1, "mac": "mac-mini-1", "id": "chat-1", "ticket": 456, "repo": "G-Eskayo/marvin"}]
    seen = {}
    def fake_list_chats():
        return chats
    def fake_mac():
        return "mac-mini-1"
    def fake_read_catalog():
        return [{"id": "marvin", "repo": "G-Eskayo/marvin"}]
    def fake_build_request(ticket, url, projects):
        seen["ticket"] = ticket
        seen["url"] = url
        return {"path": "/tmp/test"}
    def fake_deliver(request):
        return {"ok": True}
    result = mp.show_action(1, list_chats=fake_list_chats, mac=fake_mac, read_catalog=fake_read_catalog,
                            build_request=fake_build_request, deliver=fake_deliver)
    assert result["ok"] is True
    assert seen["ticket"] == 456
    assert "github.com" in seen["url"]
    assert "456" in seen["url"]


def test_dispatch_action_validates_command_text():
    """dispatch_action refuses empty or invalid commands."""
    import marvin_palette as mp
    def fake_dispatch(cmd, **kw):
        return {"ok": True}
    def fake_clean(text):
        return None, "empty"
    result = mp.dispatch_action(1, "", mini_device_id=lambda: "mini-1", dispatch=fake_dispatch)
    assert result["ok"] is False


def test_dispatch_action_dispatches_to_mini():
    """dispatch_action dispatches the command to the Mini."""
    import marvin_palette as mp
    seen = {}
    def fake_dispatch(cmd, **kw):
        seen["cmd"] = cmd
        seen["kwargs"] = kw
        return {"ok": True, "device_id": "mini-1"}
    def fake_mini_device_id():
        return "mini-1"
    result = mp.dispatch_action(1, "echo hello", mini_device_id=fake_mini_device_id, dispatch=fake_dispatch)
    assert result["ok"] is True
    assert seen["cmd"] == "echo hello"
    assert seen["kwargs"].get("need") == "general"
    assert seen["kwargs"].get("mode") == "async"


def test_dispatch_action_returns_error_when_mini_unavailable():
    """dispatch_action returns error when Mini is not available."""
    import marvin_palette as mp
    def fake_dispatch(cmd, **kw):
        return {"ok": False, "error": "unreachable"}
    def fake_mini_device_id():
        return None
    result = mp.dispatch_action(1, "echo hello", mini_device_id=fake_mini_device_id, dispatch=fake_dispatch)
    assert result["ok"] is False


def test_handoff_action_returns_error_when_dialog_shown():
    """handoff_action refuses when a permission dialog is on screen."""
    import marvin_palette as mp
    seen = {}
    class FakeWezterm:
        def get_text(self, pane):
            return "Do you want to approve this?"
    def fake_on_screen_prompt(text):
        return True
    result = mp.handoff_action(1, wezterm=FakeWezterm(), on_screen_prompt=fake_on_screen_prompt)
    assert result["ok"] is False
    assert "dialog" in result.get("message", "").lower() or "permission" in result.get("message", "").lower()


def test_handoff_action_sends_handoff_command():
    """handoff_action sends /handoff command when safe."""
    import marvin_palette as mp
    seen = {}
    class FakeWezterm:
        def get_text(self, pane):
            return "✳ chat tab ready"
        def send_text(self, pane, text, paste=False):
            seen.setdefault("sends", []).append({"text": text, "paste": paste})
    def fake_on_screen_prompt(text):
        return False
    result = mp.handoff_action(1, wezterm=FakeWezterm(), on_screen_prompt=fake_on_screen_prompt)
    assert result["ok"] is True
    sends = seen.get("sends", [])
    assert any("/handoff" in s.get("text", "") for s in sends), "should send /handoff"


def test_main_open_action():
    """main() parses 'open' action and returns JSON response."""
    import marvin_palette as mp
    seen = {}
    def fake_open_action(pane, **kw):
        seen["pane"] = pane
        return {"ok": True, "message": "opened"}
    result = mp.main(["open", "--pane", "1"], open_action=fake_open_action)
    assert result == 0, "should exit 0 on success"
    assert seen["pane"] == 1


def test_main_returns_1_on_invalid_action():
    """main() returns 1 for invalid action."""
    import marvin_palette as mp
    result = mp.main(["invalid", "--pane", "1"])
    assert result in [1, 2], "should return error code for invalid action"


def test_main_returns_1_on_missing_pane():
    """main() returns 1 when --pane is missing."""
    import marvin_palette as mp
    result = mp.main(["open"])
    assert result in [1, 2], "should return error code when --pane is missing"




# ── open routes to marvin_session.open_session (review finding, design tests 1, 2, 8) ──

def _chats(**extra):
    return lambda: [{"pane": 1, "mac": "m", "ticket": 456, "repo": "G-Eskayo/marvin", **extra}]


def test_open_action_routes_to_open_session_with_the_chats_ticket_and_repo():
    import marvin_palette as mp
    seen = []
    def fake_open(ticket, repo="G-Eskayo/marvin", **kw):
        seen.append((ticket, repo)); return Path("/wt/ticket-456")
    r = mp.open_action(1, list_chats=_chats(repo="G-Eskayo/other"), mac=lambda: "m", open_session=fake_open)
    assert seen == [(456, "G-Eskayo/other")]
    assert r["ok"] is True and "456" in r["message"]


def test_open_action_session_error_surfaces_as_message():
    import marvin_palette as mp, marvin_session
    def boom(ticket, repo="x", **kw):
        raise marvin_session.SessionError("WezTerm isn't installed on this Mac")
    r = mp.open_action(1, list_chats=_chats(), mac=lambda: "m", open_session=boom)
    assert r == {"ok": False, "message": "WezTerm isn't installed on this Mac"}


def test_open_action_bare_oserror_is_caught():
    import marvin_palette as mp
    def boom(ticket, repo="x", **kw):
        raise FileNotFoundError("gh")
    r = mp.open_action(1, list_chats=_chats(), mac=lambda: "m", open_session=boom)
    assert r["ok"] is False and "gh" in r["message"]


def test_open_action_ticket_set_but_repo_none_is_no_ticket():
    import marvin_palette as mp
    called = []
    r = mp.open_action(1, list_chats=_chats(repo=None), mac=lambda: "m", open_session=lambda *a, **k: called.append(a))
    assert r["ok"] is False and "no ticket" in r["message"].lower() and not called


# ── dispatch takes the command as an argument: no temp file left behind (review finding) ──

def test_main_dispatch_takes_the_command_as_an_argument(capsys):
    import marvin_palette as mp
    seen = []
    def fake_dispatch(pane, command):
        seen.append((pane, command)); return {"ok": True, "message": "sent"}
    assert mp.main(["dispatch", "--pane", "3", "--command", "run the tests"], dispatch_action=fake_dispatch) == 0
    assert seen == [(3, "run the tests")]


def test_main_dispatch_without_a_command_refuses_cleanly(capsys):
    import marvin_palette as mp
    assert mp.main(["dispatch", "--pane", "3"], dispatch_action=lambda *a: {"ok": True}) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False and "command" in out["message"]


def test_a_failed_action_prints_its_reason_on_stdout(capsys):
    import marvin_palette as mp
    assert mp.main(["open", "--pane", "1"], open_action=lambda p: {"ok": False, "message": "no ticket for this tab"}) == 1
    assert json.loads(capsys.readouterr().out)["message"] == "no ticket for this tab"


# ── the Lua glue, run in real WezTerm Lua (skipped where WezTerm isn't installed) ──

def _wezterm():
    import shutil
    for c in (Path.home() / ".local/bin/wezterm", Path("/Applications/WezTerm.app/Contents/MacOS/wezterm")):
        if c.exists():
            return str(c)
    found = shutil.which("wezterm")
    if not found:
        pytest.skip("WezTerm isn't installed on this machine")
    return found


def _lua(tmp_path, code):
    import subprocess
    repo = Path(__file__).resolve().parents[2]
    cfg = tmp_path / "wezterm.lua"
    cfg.write_text(f"local wezterm = require 'wezterm'\nlocal config = wezterm.config_builder()\n"
                   f"package.path = package.path .. ';{repo}/config/wezterm/?.lua'\n{code}\nreturn config\n")
    r = subprocess.run([_wezterm(), "--config-file", str(cfg), "ls-fonts", "--text", "I"], capture_output=True, text=True, timeout=60)
    return r.stdout + r.stderr


def test_lua_reads_the_reason_from_stdout_even_when_the_action_failed(tmp_path):
    out = _lua(tmp_path, """
local p = require('command_palette_marvin')
assert(p.message(false, '{"ok": false, "message": "Mac Mini is not available"}', '') == 'Mac Mini is not available')
assert(p.message(true, '{"ok": true, "message": "showing ticket #5"}', '') == 'showing ticket #5')
assert(p.message(false, '', 'Traceback boom') == 'Error: Traceback boom')
assert(p.message(false, '', '') == 'Error: no output')
wezterm.log_info('LUA_MESSAGE OK')
""")
    assert "LUA_MESSAGE OK" in out


def test_lua_runs_actions_with_a_plain_argv_and_no_temp_file(tmp_path):
    out = _lua(tmp_path, """
local p = require('command_palette_marvin')
local calls = {}
local fake = function(argv) table.insert(calls, argv) return false, '{"ok": false, "message": "nope"}', '' end
assert(p.run({ 'dispatch', '--pane', '7', '--command', 'hi there' }, fake) == 'nope')
local argv = calls[1]
assert(type(argv) == 'table' and argv[1]:match('python$'), 'plain argv, python first')
assert(argv[#argv] == 'hi there' and argv[#argv - 1] == '--command', 'command passed as an argument')
for _, a in ipairs(argv) do assert(not tostring(a):match('/tmp/'), 'no temp file') end
wezterm.log_info('LUA_ARGV OK')
""")
    assert "LUA_ARGV OK" in out


def test_marvin_apply_loads_the_palette_alongside_readability(tmp_path):
    """marvin.lua must load both the command palette (#1076) and readability (#1073).

    They were added on separate branches at the same line; a merge that keeps only one side
    would silently drop the palette actions or the glass/size keys.
    """
    out = _lua(tmp_path, """
local marvin = require('marvin')
local cfg = wezterm.config_builder()
marvin.apply(cfg)
assert(package.loaded['command_palette_marvin'], 'palette module not loaded by marvin.apply')
assert(package.loaded['readability'], 'readability module not loaded by marvin.apply')
wezterm.log_info('LUA_BOTH_LOADED OK')
""")
    assert "LUA_BOTH_LOADED OK" in out
