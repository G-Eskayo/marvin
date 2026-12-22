## North-star fit

Reuses, before adding anything: `marvin_session.open_session` (`lib/marvin_session.py:296`) for "open a ticket's session"; `marvin_show.build_request`/`deliver` (`lib/marvin_show.py:231,334`) for "show this in the dashboard"; `task_dispatch.dispatch`/`select_machine`/the existing `kind == "desktop"` test for "the Mini" (`lib/task_dispatch.py:258,159`) for "send to the Mini"; `chat_send.on_screen_prompt`/`DIALOG` (`lib/chat_send.py:37,67`) for the one new safety check "hand off" needs; and the pane-lookup idiom already duplicated between `marvin_session._live_chats` (`lib/marvin_session.py:232`) and `chat_send._find` (`lib/chat_send.py:82`) — `session_work.list_chats()` filtered by `session_work._mac()`. The only new code is a thin `lib/marvin_palette.py` that routes a pane id to the right existing call, plus a Lua glue file that registers the four palette entries and shells out to it — the same split the repo already uses for `wezterm_look.py` (tested Python) + `helper_tabs_marvin.lua` (untested Lua glue), because WezTerm's Lua has no test harness here, so logic worth testing stays in Python.

This is the smallest slice that works end to end: no new dashboard endpoint, no new chat-list mechanism, no new WezTerm wrapper call. It spends one new ~150-line Python module and one new ~80-line Lua file; it saves the repeated keystrokes/menu-hunting the ticket exists to remove, and it leaves Gil more capable (one search instead of remembering which script, which flags, which ticket number) without taking any judgment away from him — nothing here decides anything he didn't already decide by invoking the palette entry.

**Where it runs:** nowhere but the Mac whose WezTerm the palette was opened in (dispatch's remote leg already runs over `task_dispatch`'s own ssh path onto the Mini; nothing here chooses machines beyond that).

## Decisions

```markdown
## Decisions
<!-- marvin:decisions -->
### show-target: What does "show this in the dashboard" show?
- [ ] The ticket's GitHub issue page (always available, one call, no extra lookup)
- [ ] The ticket's open PR if one exists, falling back to the issue (richer, but needs an extra `gh pr list` call per press and an undefined case when no PR exists yet)
```

## Tests (written first)

Against `lib/marvin_palette.py`'s pure functions, with `session_work.list_chats`, `marvin_session.open_session`, `marvin_show.build_request`/`deliver`, `task_dispatch.dispatch`/`select_machine`, and `chat_send.on_screen_prompt`/`wezterm_cli.Wezterm` all injected as fakes (the real collaborators MARVIN already trusts and tests elsewhere; only *their* boundaries — `gh`, `wezterm cli`, `ssh` — are faked, one level down, by those modules' own suites). No test touches real WezTerm, `gh`, or `ssh`.

**Ticket's "How we'll try to break it":**
1. `test_open_action_session_error_surfaces_as_message` — `open_session` raises `SessionError("WezTerm isn't installed...")` → `{"ok": False, "message": "WezTerm isn't installed..."}`, never a traceback. (the command missing on this Mac)
2. `test_open_action_bare_oserror_is_caught` — `open_session` raises a raw `FileNotFoundError` (e.g. `gh` absent, which `marvin_session._ticket_title` doesn't itself catch) → still a clean `ok:false` message, never propagates. (the command missing on this Mac, defence in depth)
3. `test_open_action_no_chat_for_pane` — no chat record matches the pane → `ok:false`, "no ticket for this tab", `open_session` never called. (no ticket for the current tab)
4. `test_open_action_chat_found_but_ticket_none` — chat matches but `ticket` is `None` (a plain shell/helper tab) → same refusal, not called.
5. `test_show_action_no_ticket_for_tab` — same two shapes as 3/4, for the show action.
6. `test_dispatch_action_no_mini_registered` — no registry entry has `kind == "desktop"` → `ok:false`, names the Mini. (the Mini unreachable)
7. `test_dispatch_action_mini_offline_or_busy` — `task_dispatch.dispatch` returns `DispatchResult(ok=False, error=...)` (target unreachable) → that exact error surfaces. (the Mini unreachable)

**Misuse the section didn't list:**
8. `test_open_action_ticket_set_but_repo_none` — branch matches a ticket but the worktree has no GitHub remote → treated as "no ticket for this tab" (bad/incomplete state, not a crash).
9. `test_dispatch_action_rejects_empty_command` — empty/whitespace text → refused, `dispatch` never called. (empty input)
10. `test_dispatch_action_rejects_huge_command` — text over a cap (reuse `chat_send.MAX_CHARS`'s convention) → refused before shelling out. (huge input)
11. `test_dispatch_action_rejects_non_string_command` — `None`/int from a malformed JSON stdin payload → refused cleanly. (malformed input)
12. `test_dispatch_action_rejects_escape_sequences` — reuse `chat_send.clean`/its `ESCAPES` rule on the typed command before it ever reaches a shell. (a person's mistake / injection shape)
13. `test_dispatch_action_targets_desktop_kind_with_general_need` — spy asserts `dispatch(cmd, target=<desktop id>, need="general", mode="async")`; never `"test"`/`"bench"`/`"quarantine"` (wrong tag would silently mis-route or trigger unwanted Mac fallback reruns). (a person's/our mistake)
14. `test_handoff_refuses_on_screen_permission_prompt` — `wezterm_cli.get_text` returns a screen whose tail matches `chat_send.DIALOG` → refused, `send_text` never called (sending `/handoff` + Enter could silently accept a pending permission prompt). (misuse via timing/stale state)
15. `test_handoff_sends_regardless_of_working_state` — unlike `chat_send`, "your-turn" is **not** required (this is a local self-interrupt, not a cross-machine dashboard send) — asserts it's allowed while the chat is "working" (that's the useful case: ask to hand off mid-task).
16. `test_handoff_dead_pane_does_not_crash` — `wezterm_cli.WeztermError` from `get_text`/`send_text` (pane just closed) → `ok:false`, caught.
17. `test_chat_for_pane_ignores_other_macs` — a same-pane-id record from a different `mac` never matches (defensive, since pane ids aren't globally unique).
18. `test_main_cli_bad_pane_argument` — `--pane` missing, non-digit, or negative (a person running it by hand, or a malformed call from Lua) → clean `ok:false` JSON, exit 1, never a traceback.
19. `test_main_cli_unknown_action` — unrecognised subcommand → usage/`ok:false`, not a crash.
20. `test_calls_list_chats_fresh_each_time` — two calls (e.g. `/clear` or branch switch happened between them) both re-call the injected `list_chats`, never cache — guards a stale-state regression. (repeats / stale state)

## Task List

1. Add `task_dispatch.mini_device_id()` — a one-line public helper factoring out the `kind == "desktop"` scan already inlined in `pick_fallback_mac` (`lib/task_dispatch.py:258`), returning the device id or `None`. Add/extend its unit test in `lib/tests/test_task_dispatch.py`.
2. Write `lib/tests/test_marvin_palette.py` with tests 1–20 above, against the not-yet-written module (red).
3. Write `lib/marvin_palette.py`:
   - `chat_for_pane(chats, mac, pane) -> dict | None`
   - `open_action(pane, *, list_chats=session_work.list_chats, mac=session_work._mac, open_session=marvin_session.open_session) -> dict`
   - `show_action(pane, *, ..., build_request=marvin_show.build_request, deliver=marvin_show.deliver, read_catalog=marvin_show.read_catalog) -> dict` — builds `https://github.com/<repo>/issues/<ticket>` (per the `show-target` decision, until answered)
   - `dispatch_action(pane, command, *, ..., mini_device_id=task_dispatch.mini_device_id, dispatch=task_dispatch.dispatch) -> dict` — validates the text with `chat_send.clean`-style rules (empty/huge/escape/non-string), then dispatches with `need="general", mode="async"`
   - `handoff_action(pane, *, wezterm=wezterm_cli.Wezterm(socket=None), on_screen_prompt=chat_send.on_screen_prompt) -> dict` — refuses on a visible permission/question dialog, else sends `/handoff` + a separate `\r`, same send sequence as `chat_send.send`
   - `main(argv)` — `open|show|handoff --pane N` and `dispatch --pane N` (reads `{"command": "..."}` from stdin, mirroring `chat_send.py`'s stdin-JSON convention), each printing one `{"ok": bool, "message": str}` JSON line, exit 0/1, never a traceback
   Run tests until green.
4. Write `config/wezterm/command_palette_marvin.lua`: `wezterm.on('augment-command-palette', ...)` registering four static entries ("MARVIN: Open this ticket's session", "MARVIN: Show this ticket in the dashboard", "MARVIN: Hand off this chat", "MARVIN: Send a command to the Mini"); each `action_callback` shells to `~/.agents/venv/bin/python ~/.agents/lib/marvin_palette.py <action> --pane <pane:pane_id()>` via `wezterm.run_child_process`, parses the JSON with `wezterm.json_parse`, and shows the message with `window:toast_notification('MARVIN', message, nil, 4000)`. The Mini action first performs `wezterm.action.PromptInputLine` to collect the command text, then pipes it to `marvin_palette.py dispatch --pane N` on stdin as `{"command": text}`.
5. Edit `config/wezterm/marvin.lua`'s `apply()` to add `pcall(function() require('command_palette_marvin') end)` next to the existing `helper_tabs_marvin` require (`config/wezterm/marvin.lua:68`), same guarded style/comment, citing marvin#1076.
6. Manually verify in a real WezTerm session on this Mac (no Lua test harness exists in this repo): open the palette in a ticket worktree's chat tab and confirm all four entries run and toast correctly; open it in a non-ticket tab and confirm "no ticket for this tab"; confirm "Hand off" is refused while a permission prompt is on screen and succeeds otherwise.
7. Run the full Python test suite (not just the new file) before handing off, per the standing "full suites before a hand-merge" rule — this ticket's prior two attempts both failed at the commit step, not at implementation, so confirm `git commit` succeeds cleanly (check for a pre-commit hook needing `--author`/token setup matching the earlier failing commits) before considering the ticket done.