#!/usr/bin/env python3
"""Command palette actions for the MARVIN dashboard — route show/open/handoff/dispatch requests.

Each action is called by config/wezterm/command_palette_marvin.lua and returns {"ok": bool, "message": str} JSON.
Failures are {"ok": false, "reason": str}.

    main(["open", "--pane", "N"])           Open the ticket in the pane's chat in a new session
    main(["show", "--pane", "N"])           Display the ticket in the dashboard
    main(["dispatch", "--pane", "N", "--command=TEXT"])  Send a command to the desktop Mac
    main(["handoff", "--pane", "N"])        Send /handoff to the pane's chat
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))


def chat_for_pane(chats: list[dict], mac: str, pane: int) -> dict | None:
	"""Find the chat for a pane on this Mac, or None."""
	for chat in chats:
		if chat.get("mac") == mac and chat.get("pane") == pane:
			return chat
	return None


def open_action(pane: int, *, list_chats=None, mac: str | None = None,
		open_session=None) -> dict:
	"""Open the ticket in the pane's chat in a new session."""
	if list_chats is None:
		import session_work
		list_chats = session_work.list_chats
	if mac is None:
		import session_work
		mac = session_work._mac()
	if open_session is None:
		import marvin_session
		open_session = marvin_session.open_session

	chat = chat_for_pane(list_chats(), mac, pane)
	if not chat:
		return {"ok": False, "reason": "no ticket for this tab"}

	ticket = chat.get("ticket")
	repo = chat.get("repo", "G-Eskayo/marvin")

	try:
		open_session(ticket, repo=repo)
		return {"ok": True, "message": "opened"}
	except Exception as exc:
		return {"ok": False, "reason": f"failed to open: {exc}"}


def show_action(pane: int, *, list_chats=None, mac: str | None = None,
		read_catalog=None, build_request=None, deliver=None, port: int | None = None) -> dict:
	"""Display the ticket in the dashboard."""
	if list_chats is None:
		import session_work
		list_chats = session_work.list_chats
	if mac is None:
		import session_work
		mac = session_work._mac()
	if read_catalog is None:
		import marvin_show
		read_catalog = marvin_show.read_catalog
	if build_request is None:
		import marvin_show
		build_request = marvin_show.build_request
	if deliver is None:
		import marvin_show
		deliver = marvin_show.deliver
	if port is None:
		port = int(os.environ.get("MARVIN_DASHBOARD_REFRESH_PORT", "7879"))

	chat = chat_for_pane(list_chats(), mac, pane)
	if not chat:
		return {"ok": False, "reason": "no ticket for this tab"}

	ticket = chat.get("ticket")
	repo = chat.get("repo", "G-Eskayo/marvin")

	try:
		target = f"https://github.com/{repo}/issues/{ticket}"
		request = build_request(target, pr=None, repo=None, project=None, topic=None,
				label=None, cwd=chat.get("cwd"), projects=read_catalog())
		result = deliver(request, port)
		if result.get("reason"):
			return {"ok": False, "reason": result["reason"]}
		return {"ok": True, "message": "shown"}
	except Exception as exc:
		return {"ok": False, "reason": f"failed to show: {exc}"}


def dispatch_action(pane: int, command: str, *, mini_device_id=None, dispatch=None,
		chat_send_clean=None) -> dict:
	"""Send a command to the desktop Mac."""
	if mini_device_id is None:
		import task_dispatch
		mini_device_id = task_dispatch.mini_device_id
	if dispatch is None:
		import task_dispatch
		dispatch = task_dispatch.dispatch
	if chat_send_clean is None:
		import chat_send
		chat_send_clean = chat_send.clean

	body, error = chat_send_clean(command)
	if error:
		return {"ok": False, "reason": f"invalid command: {error}"}

	mini = mini_device_id()
	if not mini:
		return {"ok": False, "reason": "no desktop Mac found for dispatch"}

	try:
		result = dispatch(body, target=mini, need="general", mode="async")
		if result.ok:
			return {"ok": True, "message": "dispatched"}
		return {"ok": False, "reason": result.error or "dispatch failed"}
	except Exception as exc:
		return {"ok": False, "reason": f"dispatch error: {exc}"}


def handoff_action(pane: int, *, list_chats=None, mac: str | None = None,
		wezterm_for=None, on_screen_prompt=None) -> dict:
	"""Send /handoff to the pane's chat."""
	if list_chats is None:
		import session_work
		list_chats = session_work.list_chats
	if mac is None:
		import session_work
		mac = session_work._mac()
	if wezterm_for is None:
		import wezterm_cli
		wezterm_for = lambda chat: wezterm_cli.Wezterm(socket=chat.get("socket") or None)
	if on_screen_prompt is None:
		import chat_send
		on_screen_prompt = chat_send.on_screen_prompt

	chat = chat_for_pane(list_chats(), mac, pane)
	if not chat:
		return {"ok": False, "reason": "no ticket for this tab"}

	try:
		wez = wezterm_for(chat)
		screen = wez.get_text(pane)
		if on_screen_prompt(screen):
			return {"ok": False, "reason": "a permission or question prompt is on screen"}
		wez.send_text(pane, "/handoff", paste=False)
		wez.send_text(pane, "\r", paste=False)
		return {"ok": True, "message": "handoff sent"}
	except Exception as exc:
		return {"ok": False, "reason": f"handoff error: {exc}"}


def main(argv: list[str]) -> dict:
	"""Parse command line and dispatch to the appropriate action."""
	if not argv or argv[0] not in ("open", "show", "dispatch", "handoff"):
		return {"ok": False, "reason": "unknown command"}

	command = argv[0]

	try:
		if command == "open":
			parser = argparse.ArgumentParser()
			parser.add_argument("--pane", type=int, required=True)
			args = parser.parse_args(argv[1:])
			return open_action(args.pane)

		elif command == "show":
			parser = argparse.ArgumentParser()
			parser.add_argument("--pane", type=int, required=True)
			args = parser.parse_args(argv[1:])
			return show_action(args.pane)

		elif command == "dispatch":
			parser = argparse.ArgumentParser()
			parser.add_argument("--pane", type=int, required=True)
			parser.add_argument("--command", type=str, required=True)
			args = parser.parse_args(argv[1:])
			return dispatch_action(args.pane, args.command)

		elif command == "handoff":
			parser = argparse.ArgumentParser()
			parser.add_argument("--pane", type=int, required=True)
			args = parser.parse_args(argv[1:])
			return handoff_action(args.pane)

	except SystemExit:
		return {"ok": False, "reason": "invalid arguments"}
	except Exception as exc:
		return {"ok": False, "reason": f"error: {exc}"}

	return {"ok": False, "reason": "unknown error"}


if __name__ == "__main__":
	result = main(sys.argv[1:])
	print(json.dumps(result))
	sys.exit(0 if result.get("ok") else 1)
