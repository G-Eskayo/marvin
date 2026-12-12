"""Command palette actions for the MARVIN dashboard — route show/open/handoff/dispatch requests.

Tests the marvin_palette module's actions (chat_for_pane, open_action, show_action, dispatch_action, handoff_action)
and main entry point. Each action returns {"ok": bool, "message": str} or {"ok": false, "reason": str}.
"""
import json
import sys
from pathlib import Path
from unittest.mock import Mock, MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import marvin_palette  # noqa: E402


# ── chat_for_pane: find the chat for a tab ────────────────────────────────────────────────────

def test_chat_for_pane_returns_the_matching_chat():
	"""When a chat exists for the pane on this Mac, chat_for_pane returns it."""
	chats = [
		{"id": "1", "pane": 1, "mac": "mini", "cwd": "/tmp"},
		{"id": "2", "pane": 2, "mac": "mini", "cwd": "/tmp"},
	]
	result = marvin_palette.chat_for_pane(chats, "mini", 2)
	assert result == chats[1]


def test_chat_for_pane_returns_none_when_no_chat_matches_pane():
	"""When no chat exists for the pane, chat_for_pane returns None."""
	chats = [
		{"id": "1", "pane": 1, "mac": "mini", "cwd": "/tmp"},
	]
	result = marvin_palette.chat_for_pane(chats, "mini", 999)
	assert result is None


def test_chat_for_pane_returns_none_when_no_chat_matches_mac():
	"""When the chat exists but on a different Mac, chat_for_pane returns None."""
	chats = [
		{"id": "1", "pane": 1, "mac": "mbp", "cwd": "/tmp"},
	]
	result = marvin_palette.chat_for_pane(chats, "mini", 1)
	assert result is None


def test_chat_for_pane_ignores_chats_without_ticket_info():
	"""When a chat has no ticket info but matches pane/mac, it still returns it."""
	chats = [
		{"id": "1", "pane": 1, "mac": "mini", "cwd": "/tmp"},
	]
	result = marvin_palette.chat_for_pane(chats, "mini", 1)
	assert result is not None


# ── open_action: open the ticket in a new session ──────────────────────────────────────────────

def test_open_action_returns_ok_when_chat_found():
	"""When a chat exists for the pane, open_action calls open_session with the ticket."""
	chat = {"id": "1", "pane": 1, "ticket": 1234, "repo": "G-Eskayo/marvin", "cwd": "/tmp", "mac": "mini"}

	def mock_list_chats():
		return [chat]

	mock_open_session = Mock(return_value=Path("/tmp/work"))

	result = marvin_palette.open_action(
		1,
		list_chats=mock_list_chats,
		mac="mini",
		open_session=mock_open_session
	)

	assert result["ok"] is True
	mock_open_session.assert_called_once()


def test_open_action_returns_error_when_no_chat():
	"""When no chat exists for the pane, open_action returns an error."""
	def mock_list_chats():
		return []

	result = marvin_palette.open_action(
		1,
		list_chats=mock_list_chats,
		mac="mini",
		open_session=Mock()
	)

	assert result["ok"] is False
	assert "no ticket" in result.get("reason", "").lower()


# ── show_action: display something in the dashboard ────────────────────────────────────────────

def test_show_action_returns_ok_when_target_built():
	"""When build_request succeeds, show_action calls deliver."""
	chat = {"id": "1", "pane": 1, "ticket": 1234, "repo": "G-Eskayo/marvin", "cwd": "/tmp", "mac": "mini"}

	def mock_list_chats():
		return [chat]

	mock_build_request = Mock(return_value={"target": "https://github.com/G-Eskayo/marvin/issues/1234"})
	mock_read_catalog = Mock(return_value=[])
	mock_deliver = Mock(return_value={"ok": True})

	result = marvin_palette.show_action(
		1,
		list_chats=mock_list_chats,
		mac="mini",
		read_catalog=mock_read_catalog,
		build_request=mock_build_request,
		deliver=mock_deliver,
		port=7879
	)

	assert result["ok"] is True


def test_show_action_returns_error_when_no_chat():
	"""When no chat exists for the pane, show_action returns an error."""
	def mock_list_chats():
		return []

	result = marvin_palette.show_action(
		1,
		list_chats=mock_list_chats,
		mac="mini",
		read_catalog=Mock(),
		build_request=Mock(),
		deliver=Mock(),
		port=7879
	)

	assert result["ok"] is False
	assert "no ticket" in result.get("reason", "").lower()


# ── dispatch_action: send work to a machine ──────────────────────────────────────────────────

def test_dispatch_action_validates_command_text():
	"""dispatch_action refuses command text that fails clean()."""
	def mock_clean(text):
		if "\x1b" in text:
			return None, "contains escape sequence"
		return text, None

	result = marvin_palette.dispatch_action(
		1,
		"echo test\x1b",
		mini_device_id=Mock(return_value="mini"),
		dispatch=Mock(),
		chat_send_clean=mock_clean
	)

	assert result["ok"] is False


def test_dispatch_action_calls_dispatch_when_text_valid():
	"""When command text is valid, dispatch_action sends it."""
	mock_mini_id = Mock(return_value="mini-1")
	mock_dispatch_result = Mock(ok=True)
	mock_dispatch = Mock(return_value=mock_dispatch_result)

	def mock_clean(text):
		return text, None

	result = marvin_palette.dispatch_action(
		1,
		"echo test",
		mini_device_id=mock_mini_id,
		dispatch=mock_dispatch,
		chat_send_clean=mock_clean
	)

	assert result["ok"] is True
	mock_dispatch.assert_called_once()


def test_dispatch_action_returns_error_when_mini_not_found():
	"""When no desktop Mac exists, dispatch_action returns an error."""
	mock_mini_id = Mock(return_value=None)

	result = marvin_palette.dispatch_action(
		1,
		"echo test",
		mini_device_id=mock_mini_id,
		dispatch=Mock(),
		chat_send_clean=lambda t: (t, None)
	)

	assert result["ok"] is False
	assert "no desktop" in result.get("reason", "").lower()


# ── handoff_action: send /handoff to the chat ──────────────────────────────────────────────────

def test_handoff_action_refuses_when_no_chat():
	"""When no chat exists for the pane, handoff_action returns an error."""
	def mock_list_chats():
		return []

	result = marvin_palette.handoff_action(
		1,
		list_chats=mock_list_chats,
		mac="mini",
		wezterm_for=Mock(),
		on_screen_prompt=Mock()
	)

	assert result["ok"] is False
	assert "no ticket" in result.get("reason", "").lower()


def test_handoff_action_refuses_when_permission_prompt_on_screen():
	"""When a permission prompt is on screen, handoff_action refuses."""
	chat = {"id": "1", "pane": 1, "ticket": 1234, "repo": "G-Eskayo/marvin", "cwd": "/tmp", "mac": "mini"}

	def mock_list_chats():
		return [chat]

	mock_wezterm = Mock()
	mock_wezterm.get_text = Mock(return_value="Do you want to allow this?")

	result = marvin_palette.handoff_action(
		1,
		list_chats=mock_list_chats,
		mac="mini",
		wezterm_for=lambda c: mock_wezterm,
		on_screen_prompt=lambda s: True
	)

	assert result["ok"] is False
	assert "permission" in result.get("reason", "").lower() or "prompt" in result.get("reason", "").lower()


def test_handoff_action_sends_handoff_when_safe():
	"""When the chat is safe, handoff_action sends /handoff and Enter."""
	chat = {"id": "1", "pane": 1, "ticket": 1234, "repo": "G-Eskayo/marvin", "cwd": "/tmp", "socket": "sock", "mac": "mini"}

	def mock_list_chats():
		return [chat]

	mock_wezterm = Mock()
	mock_wezterm.get_text = Mock(return_value="")
	mock_wezterm.send_text = Mock()

	result = marvin_palette.handoff_action(
		1,
		list_chats=mock_list_chats,
		mac="mini",
		wezterm_for=lambda c: mock_wezterm,
		on_screen_prompt=lambda s: False
	)

	assert result["ok"] is True
	calls = mock_wezterm.send_text.call_args_list
	assert len(calls) == 2
	assert "/handoff" in calls[0][0]


# ── main entry point ──────────────────────────────────────────────────────────────────────────

def test_main_parses_open_command():
	"""main() parses 'open --pane N' and calls open_action."""
	with patch.object(marvin_palette, "open_action", return_value={"ok": True, "message": "opened"}) as mock_open:
		argv = ["open", "--pane", "1"]
		result = marvin_palette.main(argv)
		assert result["ok"] is True


def test_main_parses_show_command():
	"""main() parses 'show --pane N' and calls show_action."""
	with patch.object(marvin_palette, "show_action", return_value={"ok": True, "message": "shown"}) as mock_show:
		argv = ["show", "--pane", "1"]
		result = marvin_palette.main(argv)
		assert result["ok"] is True


def test_main_parses_dispatch_command():
	"""main() parses 'dispatch --pane N --command=TEXT' and calls dispatch_action."""
	with patch.object(marvin_palette, "dispatch_action", return_value={"ok": True}) as mock_dispatch:
		argv = ["dispatch", "--pane", "1", "--command=echo test"]
		result = marvin_palette.main(argv)
		assert result["ok"] is True


def test_main_parses_handoff_command():
	"""main() parses 'handoff --pane N' and calls handoff_action."""
	with patch.object(marvin_palette, "handoff_action", return_value={"ok": True}) as mock_handoff:
		argv = ["handoff", "--pane", "1"]
		result = marvin_palette.main(argv)
		assert result["ok"] is True


def test_main_returns_error_for_invalid_command():
	"""main() returns an error for unknown commands."""
	argv = ["invalid", "--pane", "1"]
	result = marvin_palette.main(argv)
	assert result["ok"] is False


def test_main_returns_error_when_pane_missing():
	"""main() returns an error when --pane is missing."""
	argv = ["open"]
	result = marvin_palette.main(argv)
	assert result["ok"] is False


def test_main_handles_dispatch_with_text_containing_dashes():
	"""main() correctly parses 'dispatch --pane N --command=TEXT' even when TEXT has dashes."""
	with patch.object(marvin_palette, "dispatch_action", return_value={"ok": True}) as mock_dispatch:
		argv = ["dispatch", "--pane", "1", "--command=git commit -m 'test'"]
		result = marvin_palette.main(argv)
		assert result["ok"] is True


def test_main_outputs_json():
	"""main() prints JSON output."""
	with patch("sys.stdout"):
		with patch.object(marvin_palette, "open_action", return_value={"ok": True}):
			argv = ["open", "--pane", "1"]
			marvin_palette.main(argv)
			# Verify no exceptions were raised
