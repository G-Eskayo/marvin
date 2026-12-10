#!/usr/bin/env python3
"""MARVIN command palette actions: open ticket session, show it on the dashboard, dispatch a command to the Mini.

Calls from WezTerm's Lua:
    wezterm.run_child_process(python marvin_palette.py <action> --pane <pane_id>)
        dispatch: ... dispatch --pane <pane_id> --command <text>

Each action returns JSON: {"ok": bool, "message": str}

Actions:
- open <pane>: open/focus this ticket's Interactive session
- show <pane>: show this ticket in the dashboard
- handoff <pane>: send /handoff to this chat
- dispatch <pane> --command <text>: dispatch the text to the Mini, async
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import marvin_session  # noqa: E402
import marvin_show  # noqa: E402
import session_work  # noqa: E402
import task_dispatch  # noqa: E402
import wezterm_cli  # noqa: E402
import chat_send  # noqa: E402


def chat_for_pane(chats: list[dict], mac: str, pane: int) -> dict | None:
    """Find the chat record matching this pane and Mac."""
    for chat in chats:
        if chat.get("pane") == pane and chat.get("mac") == mac:
            return chat
    return None


def open_action(pane: int, *, list_chats: Callable = session_work.list_chats,
                mac: Callable = session_work._mac, open_session: Callable = marvin_session.open_session) -> dict:
    """Open or focus this ticket's Interactive session."""
    this_mac = mac()
    chats = list_chats()
    chat = chat_for_pane(chats, this_mac, pane)

    if not chat:
        return {"ok": False, "message": "no ticket for this tab"}

    ticket, repo = chat.get("ticket"), chat.get("repo")
    if not ticket or not repo:   # a plain tab, or a worktree with no GitHub remote: nothing to open (design test 8)
        return {"ok": False, "message": "no ticket for this tab"}
    # open_session focuses the ticket's chat if one is already open (marvin#1654) and opens it otherwise
    try:
        where = open_session(int(ticket), repo=repo)
    except marvin_session.SessionError as exc:
        return {"ok": False, "message": str(exc)}
    except OSError as exc:       # e.g. gh missing: _ticket_title doesn't catch it (design test 2)
        return {"ok": False, "message": f"couldn't open ticket #{ticket}: {exc}"}
    return {"ok": True, "message": f"ticket #{ticket}'s session: {where}"}


def show_action(pane: int, *, list_chats: Callable = session_work.list_chats,
                mac: Callable = session_work._mac, read_catalog: Callable = marvin_show.read_catalog,
                build_request: Callable = marvin_show.build_request,
                deliver: Callable = marvin_show.deliver) -> dict:
    """Show this ticket in the dashboard."""
    this_mac = mac()
    chats = list_chats()
    chat = chat_for_pane(chats, this_mac, pane)

    if not chat:
        return {"ok": False, "message": "no ticket for this tab"}

    ticket = chat.get("ticket")
    repo = chat.get("repo")
    if not ticket or not repo:
        return {"ok": False, "message": "this chat has no ticket or repo"}

    # Build GitHub issue URL
    owner_repo = repo.lower() if isinstance(repo, str) else ""
    url = f"https://github.com/{owner_repo}/issues/{ticket}"

    # Build and deliver the request
    projects = read_catalog()
    try:
        request = build_request(ticket, url, projects)
        result = deliver(request)
        if result.get("ok"):
            return {"ok": True, "message": f"showing ticket #{ticket}"}
        return {"ok": False, "message": result.get("error", "failed to show")}
    except Exception as exc:
        return {"ok": False, "message": f"error: {exc}"}


def dispatch_action(pane: int, command: str, *, mini_device_id: Callable = task_dispatch.mini_device_id,
                    dispatch: Callable = task_dispatch.dispatch) -> dict:
    """Dispatch a command to the Mini asynchronously."""
    # Validate command
    cleaned, why = chat_send.clean(command)
    if why:
        return {"ok": False, "message": why}

    # Find the Mini
    mini = mini_device_id()
    if not mini:
        return {"ok": False, "message": "Mac Mini is not available"}

    # Dispatch it
    result = dispatch(cleaned, target=mini, need="general", mode="async")
    ok = result.ok if hasattr(result, "ok") else result.get("ok")
    error = result.error if hasattr(result, "error") else result.get("error")
    if ok:
        return {"ok": True, "message": f"command dispatched to {mini}"}
    return {"ok": False, "message": error or "dispatch failed"}


def handoff_action(pane: int, *, wezterm: wezterm_cli.Wezterm | None = None,
                   on_screen_prompt: Callable = chat_send.on_screen_prompt) -> dict:
    """Send /handoff to this chat tab."""
    if wezterm is None:
        wezterm = wezterm_cli.Wezterm(socket=None)

    try:
        # Check if a permission dialog is on screen
        screen = wezterm.get_text(pane)
        if on_screen_prompt(screen):
            return {"ok": False, "message": "a permission dialog is on the screen"}

        # Send /handoff + Enter
        wezterm.send_text(pane, "/handoff", paste=False)
        wezterm.send_text(pane, "\r", paste=False)
        return {"ok": True, "message": "handoff sent"}
    except (wezterm_cli.WeztermError, ValueError, KeyError) as exc:
        return {"ok": False, "message": f"WezTerm refused: {exc}"}


def main(argv: list[str] | None = None, open_action: Callable | None = None, show_action: Callable | None = None,
         handoff_action: Callable | None = None, dispatch_action: Callable | None = None) -> int:
    """CLI entry point: open|show|handoff --pane N; dispatch --pane N --command TEXT. Always one JSON line on stdout."""
    if open_action is None:
        open_action = globals()["open_action"]
    if show_action is None:
        show_action = globals()["show_action"]
    if handoff_action is None:
        handoff_action = globals()["handoff_action"]
    if dispatch_action is None:
        dispatch_action = globals()["dispatch_action"]

    if argv is None:
        argv = sys.argv[1:]

    if not argv:
        print(__doc__)
        return 2

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["open", "show", "handoff", "dispatch"])
    parser.add_argument("--pane", type=int, required=True, help="WezTerm pane ID")
    parser.add_argument("--command", help="dispatch: the command text (an argument, so no temp file is left behind)")

    try:
        args = parser.parse_args(argv)
    except SystemExit:
        return 2

    pane = args.pane

    try:
        if args.action == "open":
            result = open_action(pane)
        elif args.action == "show":
            result = show_action(pane)
        elif args.action == "handoff":
            result = handoff_action(pane)
        elif args.action == "dispatch":
            if not (args.command or "").strip():
                print(json.dumps({"ok": False, "message": "dispatch needs --command with the text to send"}))
                return 1
            result = dispatch_action(pane, args.command)
        else:
            result = {"ok": False, "message": f"unknown action: {args.action}"}

        print(json.dumps(result))
        return 0 if result.get("ok") else 1
    except Exception as exc:
        result = {"ok": False, "message": f"error: {exc}"}
        print(json.dumps(result))
        return 1


if __name__ == "__main__":
    sys.exit(main())
