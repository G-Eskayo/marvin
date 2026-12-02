1. Write `lib/tests/test_tab_drawing.py` with the full test list above (all failing/skipped against current code).
2. In `config/wezterm/helper_tabs_marvin.lua`: replace the two red/green entries in `palette` (line 7) with the Decision's answer (`group_palette`); keep the existing helper-tab branch unchanged.
3. In the same file, add the chat-tab branch inside the existing `wezterm.on('format-tab-title', ...)`:
   - a pure `chat_mark(state)` lookup table (glyph + hex, from `config/palette/wezterm.json`'s checked pairs, fallback to `your-turn`'s mark for an unknown state),
   - a pure `chat_label(ticket, repo, cwd)` matching `session_work.py:641`'s fallback exactly (ticket → repo → cwd, no invented fourth "chat" literal),
   - a pure `chat_text(mark, label, pane_title, max_width)` formatter (truncate via `wezterm.truncate_right`),
   - an impure `chats_by_pane()` reader: `io.open` + `wezterm.json_parse`, TTL-cached via `os.time()` (1s), matching only on `pane == tab.active_pane.pane_id and (chat.socket == nil or chat.socket == "")` — **no machine/mac matching, no read of `machine-profile.json`**,
   - wired so the helper-tab branch runs first and returns before any chat lookup happens, and a tab with neither a helper title nor a chat record returns `nil` unchanged.
4. Update the file's header comment to describe the merged responsibility (tab drawing for both helper and chat tabs, marvin#1071) and why it must stay one handler (cite PRD #1058's "Lua uses only the first handler" decision).
5. Run the new tests against the real `wezterm` binary; fix until green.
6. Run the full existing `lib/tests/test_helper_tab.py` and `lib/tests/test_wezterm_look.py` suites to confirm no regression.
7. Render both Decision options as an actual WezTerm screenshot via `marvin-show` for the PR.
8. Open the PR with the Decisions section (images attached) and `Closes #1071`.