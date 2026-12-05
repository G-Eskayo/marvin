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


def test_open_action_returns_ok_true_with_ticket():
    """open_action returns ok:true when ticket is already open in current pane."""
    import marvin_palette as mp
    seen = {}
    # Pane 1 already has ticket 456, so opening should not call open_session again
    chats = [{"pane": 1, "mac": "mac-mini-1", "ticket": 456}]
    def fake_list_chats():
        return chats
    def fake_mac():
        return "mac-mini-1"
    def fake_open_session(ticket):
        seen["session_opened"] = True
        return {"ok": True, "dir": "/path"}
    result = mp.open_action(1, list_chats=fake_list_chats, mac=fake_mac, open_session=fake_open_session)
    assert result["ok"] is True
    assert seen.get("session_opened") is None, "should not open a session when ticket is already in this pane"
    assert "already open in this pane" in result.get("message", "").lower()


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


def test_open_action_does_not_reopen_in_same_pane():
    """open_action does not try to open a new session when ticket is already in this pane."""
    import marvin_palette as mp
    # Pane 1 and pane 2 both have the same ticket 123 - one is a session window, one is the tab we're calling from
    chats = [
        {"pane": 1, "mac": "mac-mini-1", "id": "chat-1", "ticket": 123},
        {"pane": 2, "mac": "mac-mini-1", "id": "chat-2", "ticket": 123},
    ]
    seen = {}
    def fake_list_chats():
        return chats
    def fake_mac():
        return "mac-mini-1"
    def fake_open_session(ticket):
        seen["session_opened"] = True
        return {"ok": True, "dir": "/path"}
    result = mp.open_action(1, list_chats=fake_list_chats, mac=fake_mac, open_session=fake_open_session)
    assert result["ok"] is True
    assert seen.get("session_opened") is None, "should not open a new session when ticket is already in this pane"
    assert "already open in this pane" in result.get("message", "").lower()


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


def test_main_dispatch_action_reads_json_from_stdin(monkeypatch, capsys):
    """main() reads command from stdin for dispatch action."""
    import marvin_palette as mp
    import sys
    from io import StringIO
    seen = {}
    def fake_dispatch_action(pane, cmd, **kw):
        seen["pane"] = pane
        seen["cmd"] = cmd
        return {"ok": True, "message": "dispatched"}
    stdin_data = json.dumps({"command": "echo test"})
    monkeypatch.setattr(sys, "stdin", StringIO(stdin_data))
    result = mp.main(["dispatch", "--pane", "1"], dispatch_action=fake_dispatch_action)
    assert result == 0, "should exit 0 on successful dispatch"
    assert seen["pane"] == 1
    assert seen["cmd"] == "echo test"
    captured = capsys.readouterr()
    output = json.loads(captured.out)
    assert output.get("ok") is True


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


def test_open_action_never_opens_duplicate_session():
    """open_action never attempts to open a session when ticket is in this pane (regression test for marvin#1076)."""
    import marvin_palette as mp
    seen = {}
    # Ticket 789 is in pane 5
    chats = [{"pane": 5, "mac": "mac-mini-1", "ticket": 789}]
    def fake_list_chats():
        return chats
    def fake_mac():
        return "mac-mini-1"
    def fake_open_session(ticket):
        seen["open_session_called"] = ticket
        return {"ok": True, "dir": "/path"}
    # Call from pane 5 where the ticket is already open
    result = mp.open_action(5, list_chats=fake_list_chats, mac=fake_mac, open_session=fake_open_session)
    assert result["ok"] is True
    assert "already open in this pane" in result.get("message", "").lower()
    # Most importantly: open_session should NEVER be called
    assert "open_session_called" not in seen, "open_session was incorrectly called when ticket already in this pane"
