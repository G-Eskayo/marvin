"""Tests for marvin_palette.py command palette actions."""
import json
import os
from pathlib import Path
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
	def fake_build_request(*args, **kw):
		seen["build_called"] = True
		return {"path": "/tmp/test"}, "/tmp/test"
	def fake_deliver(request, port):
		return 0, {"ok": True}
	result = mp.show_action(1, list_chats=fake_list_chats, mac=fake_mac, read_catalog=fake_read_catalog,
							build_request=fake_build_request, deliver=fake_deliver)
	assert result["ok"] is False
	assert "no ticket" in result.get("message", "").lower()


def test_show_action_builds_and_delivers_with_current_api():
	"""show_action builds and delivers using the current API signatures (keyword args, port)."""
	import marvin_palette as mp
	import marvin_show
	seen = {}
	chats = [{"pane": 1, "mac": "mac-mini-1", "id": "chat-1", "ticket": 456, "repo": "G-Eskayo/marvin", "cwd": "/tmp"}]
	def fake_list_chats():
		return chats
	def fake_mac():
		return "mac-mini-1"
	def fake_read_catalog():
		return [{"id": "marvin", "repo": "G-Eskayo/marvin"}]
	def fake_project_of_repo(repo, projects):
		return "marvin"
	def fake_build_request(target, *, pr, repo, project, topic, label, cwd, projects, **kw):
		seen["build_kwargs"] = {"target": target, "pr": pr, "repo": repo, "project": project, "topic": topic, "label": label, "cwd": cwd}
		return {"kind": "url", "url": target}, target
	def fake_deliver(body, port):
		seen["deliver_called"] = (body, port)
		return 0, {"ok": True}
	result = mp.show_action(1, list_chats=fake_list_chats, mac=fake_mac, read_catalog=fake_read_catalog,
							build_request=fake_build_request, deliver=fake_deliver,
							project_of_repo=fake_project_of_repo)
	assert result["ok"] is True
	# Verify keyword args
	assert seen["build_kwargs"]["target"] == "https://github.com/G-Eskayo/marvin/issues/456"
	assert seen["build_kwargs"]["pr"] is None
	assert seen["build_kwargs"]["repo"] == "G-Eskayo/marvin"
	assert seen["build_kwargs"]["project"] == "marvin"
	assert seen["build_kwargs"]["topic"] is None
	assert seen["build_kwargs"]["label"] is None
	# Verify deliver was called with port
	body, port = seen["deliver_called"]
	assert isinstance(port, int) and port > 0


def test_dispatch_action_validates_command_text():
	"""dispatch_action refuses empty or invalid commands."""
	import marvin_palette as mp
	def fake_dispatch(cmd, **kw):
		return {"ok": True}
	def fake_mini_device_id():
		return "mini-1"
	# Need to mock chat_send.clean to return a why message
	seen = {}
	def fake_clean(text):
		return None, "empty" if not text else None
	# Inject it via monkeypatch or test locally - for now test with empty string
	result = mp.dispatch_action(1, "", mini_device_id=fake_mini_device_id, dispatch=fake_dispatch)
	assert result["ok"] is False


def test_dispatch_action_dispatches_to_mini():
	"""dispatch_action dispatches the command to the Mini."""
	import marvin_palette as mp
	seen = {}
	def fake_dispatch(cmd, **kw):
		seen["cmd"] = cmd
		seen["kwargs"] = kw
		return type('obj', (object,), {'ok': True, 'error': None})()
	def fake_mini_device_id():
		return "mini-1"
	# Mock chat_send.clean
	import unittest.mock as mock
	with mock.patch('chat_send.clean', return_value=("echo hello", None)):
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
	result = mp.main(["open", "--pane", "1"], open_action_fn=fake_open_action)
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
	assert mp.main(["dispatch", "--pane", "3", "--command", "run the tests"], dispatch_action_fn=fake_dispatch) == 0
	assert seen == [(3, "run the tests")]


def test_main_dispatch_without_a_command_refuses_cleanly(capsys):
	import marvin_palette as mp
	assert mp.main(["dispatch", "--pane", "3"], dispatch_action_fn=lambda *a: {"ok": True}) == 1
	out = json.loads(capsys.readouterr().out)
	assert out["ok"] is False and "command" in out["message"]


def test_a_failed_action_prints_its_reason_on_stdout(capsys):
	import marvin_palette as mp
	assert mp.main(["open", "--pane", "1"], open_action_fn=lambda p: {"ok": False, "message": "no ticket for this tab"}) == 1
	assert json.loads(capsys.readouterr().out)["message"] == "no ticket for this tab"


# ── import sanity (new: catch reapplication errors early) ──

def test_marvin_palette_imports_successfully():
	"""marvin_palette.py imports without AttributeError or ImportError."""
	import marvin_palette
	assert hasattr(marvin_palette, 'main')
	assert hasattr(marvin_palette, 'open_action')
	assert hasattr(marvin_palette, 'show_action')
	assert hasattr(marvin_palette, 'dispatch_action')
	assert hasattr(marvin_palette, 'handoff_action')


# ── mutation-closure tests: paste=False and callable injection ──

def test_handoff_uses_paste_false():
	"""handoff_action sends text with paste=False, not paste=True."""
	import marvin_palette as mp
	seen_calls = []
	class TrackingWezterm:
		def get_text(self, pane):
			return "ready"
		def send_text(self, pane, text, paste=False):
			seen_calls.append({"pane": pane, "text": text, "paste": paste})
	def fake_prompt(text):
		return False
	mp.handoff_action(1, wezterm=TrackingWezterm(), on_screen_prompt=fake_prompt)
	# Both sends should have paste=False
	assert all(c["paste"] is False for c in seen_calls), "all sends must use paste=False"


def test_handoff_sends_carriage_return_not_newline():
	"""handoff_action sends \\r, not \\n, for the Enter key."""
	import marvin_palette as mp
	seen_calls = []
	class TrackingWezterm:
		def get_text(self, pane):
			return "ready"
		def send_text(self, pane, text, paste=False):
			seen_calls.append(text)
	def fake_prompt(text):
		return False
	mp.handoff_action(1, wezterm=TrackingWezterm(), on_screen_prompt=fake_prompt)
	assert "\r" in seen_calls, "should send \\r (carriage return)"
	assert "\n" not in seen_calls, "should not send \\n (newline)"


def test_main_calls_injected_callable_not_global():
	"""main() uses the injected callable, not a global."""
	import marvin_palette as mp
	calls = []
	def injected_open(pane, **kw):
		calls.append("injected"); return {"ok": True, "message": ""}
	mp.main(["open", "--pane", "1"], open_action_fn=injected_open)
	assert calls == ["injected"], "should use the injected callable"


def test_main_returns_2_on_empty_argv():
	"""main([]) returns 2 (shows usage)."""
	import marvin_palette as mp
	result = mp.main([])
	assert result == 2
