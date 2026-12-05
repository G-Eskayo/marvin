## North-star fit

**Reuses before adding anything:**
- `lib/session_work.py`'s existing `chats` record (`state`, `ticket`, `repo`, `cwd`, `pane` fields written by the already-closed #1060/#1061 hooks) as the one and only new input — no new store, no new hook.
- `config/wezterm/helper_tabs_marvin.lua`'s `group_colour()` / pattern-match / `wezterm.truncate_right` logic, refactored into a pure `render()` function instead of rewritten.
- `config/wezterm/marvin.lua:68`'s single `require('helper_tabs_marvin')` wiring line — repointed at the new merged module, not duplicated.
- `config/palette/wezterm.json`'s already contrast-checked (#1062) colours for the four state marks, instead of inventing new ones.
- `lib/tests/test_wezterm_look.py`'s pattern for testing Lua (spawn the real `wezterm --config-file ... ls-fonts`, assert, `wezterm.log_info(...)`) and `lib/wezterm_cli.py:find_binary()` for locating the binary, instead of hand-rolling another binary finder.

**Simplest sufficient approach:** one merged `wezterm.on('format-tab-title', ...)` call (Lua only fires the first one registered — PRD #1058 decision, and today's code already relies on that being true), wrapped in `pcall`. It tries, in order: a matching chat record → chat render; else the existing helper-tab title pattern → helper render; else `nil` (WezTerm's own default). No polling process, no shelling out to `ps`/`wezterm cli` from Lua on every redraw — it reads the one JSON file the hooks already maintain, cached for ~1s.

**Resource cost:** zero LLM tokens (pure config code); the only runtime cost is a cached, sub-millisecond local JSON read per tab redraw — cheaper than any approach that shells out per pane.

**Phone-OS fit:** indirect — this is the "give every chat an identity" slice of #1058, which that PRD ties to north star 3, not 2.

**User capability:** more capable, not more passive — purely informational (tells chats apart, surfaces what needs Gil without a sound). It adds no automation and touches no control path into a chat, consistent with the "never freeze Claude's own title" boundary: MARVIN augments awareness, Claude Code's own UI feedback stays authoritative.

**Correcting the ticket's stated fit:** its "North-star fit" line only points at #1058's list in general; the concrete files/functions it reuses are the ones named above, not previously spelled out.

## Current violation found

`config/wezterm/helper_tabs_marvin.lua`'s hashed group palette already contains `#9ece6a` (green) and `#f7768e` (red). That directly fails this ticket's own acceptance criterion ("Group colours never use red or green") and must be fixed as part of this slice, replaced with non-red/green colours already present in `config/palette/wezterm.json` (blue `#8fb4ff`, cyan `#7fe0c8`, moon `#cfd6e6`, amber variants `#b89235`/`#b6933f`, brights `#b5ccff`/`#aef0de`) rather than inventing a second palette.

## Tests to write first

1. **No record for a tab** — a pane with no matching chat entry: the dispatcher returns `nil` (no crash, no stray text).
2. **Very long titles** — a 300-char raw pane title truncates via `wezterm.truncate_right` to `max_width`, never overflows or errors.
3. **Claude changing its title glyph** — an arbitrary raw title (including unicode status glyphs MARVIN has never seen) passes through verbatim after the `·`; nothing parses or strips it.
4. **A helper tab** — a pane with no chat record but a title matching `^[●✓✗] (.-) · ` still gets its own mark/group colour exactly as today.
5. **Red tint mode** — for each of the 4 states, the rendered text contains the literal word, not just the glyph/colour (string assertion per state, independent of colour).
6. **Group colours never use red/green** — every colour in the (fixed) group palette is checked against the palette's own red/green entries (`#ff645a`, `#ff7a70`, `#54ff8a`, `#8affb0`, and the orange reserved for "working": `#ff6a1f`, `#ff9a5f`) — regression test for the violation found above.
7. **Marks are distinct shapes** — the 4 state glyphs are pairwise different characters.
8. **Malformed chats file** — corrupt JSON, `chats` not a table, a record missing `pane`/`state`, `pane` as a bool or string: the reader never raises, returns `{}`/`nil` (mirrors `session_work._valid()`).
9. **Missing chats file** (first run, before any SessionStart hook fired) — same fail-closed behaviour.
10. **Stale record reused after a WezTerm GUI restart** — a record whose `seen_at` is older than a bounded window is ignored rather than shown (documented tradeoff below).
11. **Repeated/rapid calls** (WezTerm calls `format-tab-title` on every redraw tick) — the file is read at most once per cache TTL; inject a fake clock+reader and assert it's called once across two calls inside the TTL, again after it elapses.
12. **A bug in our own render path** — force the chat/helper render function to error; the top-level `pcall` still yields `nil`, never breaks the tab bar.
13. **Unreadable state file** (permissions) — fails closed to `{}`, no crash.
14. **A person's/future schema mistake** — a non-numeric or `0` `ticket` field: label falls back to repo/cwd instead of printing garbage.
15. **Wired exactly once** — a source-level check that `wezterm.on(` for `format-tab-title` appears exactly once across the two Lua files combined, so a future edit can't silently reintroduce "only the first handler fires."

Not outward-facing (local file written by MARVIN's own hooks, read by MARVIN's own config) — the Attacks list doesn't apply; malformed/corrupt-file handling above covers the realistic misuse.

All Lua tests run through the real `wezterm` binary (`lib/wezterm_cli.find_binary()`), skipped only where WezTerm genuinely isn't installed — same as `test_wezterm_look.py`, so this is tested against the real collaborator, not a mock of WezTerm's Lua runtime.

## Decisions
<!-- marvin:decisions -->
### marks: Which shape + colour set for the four chat states?
- [ ] A: ● working (orange) · ▲ waiting (red) · ◆ your turn (amber) · ✓ done (green) — reuses helper tabs' existing ● and ✓, adds a triangle for "needs you" and a diamond for "your move"
- [ ] B: ○ working (orange) · ⚠ waiting (red) · ► your turn (amber) · ✓ done (green) — a hollow circle keeps "working" visually lighter than helper tabs' filled ●
- [ ] C: ⟳ working (orange) · ‼ waiting (red) · » your turn (amber) · ✓ done (green)

### words: Any change to the words shown next to each shape? (text) (optional)
</motion>

## Task List

1. Fix `config/wezterm/helper_tabs_marvin.lua`'s group palette to drop `#9ece6a`/`#f7768e`, replacing both with non-red/green entries from `config/palette/wezterm.json`; refactor its `wezterm.on('format-tab-title', ...)` body into a pure `M.render(tab, max_width)` function (no self-registration).
2. Write `config/wezterm/chat_tabs_marvin.lua`: pure functions `read_chats(now, path, io_open, json_parse)` (cached, fail-closed), `chat_for_pane(chats, pane_id, now)` (applies the staleness window), `ticket_label(rec)`, and `render(rec, raw_title, max_width, truncate)` using the MARKS table (glyph/word/colour per state) from the Decision above.
3. Write `config/wezterm/tab_title_marvin.lua`: the single `wezterm.on('format-tab-title', ...)` registration, wrapped in `pcall`, dispatching chat-render → helper-render → `nil`.
4. Repoint `config/wezterm/marvin.lua:68` from `require('helper_tabs_marvin')` to `require('tab_title_marvin')`.
5. Write `lib/tests/test_tab_title_marvin.py` covering tests 1–15 above, reusing `wezterm_cli.find_binary()`.
6. Record the chosen mark/word/colour scheme and the bounded-staleness tradeoff in CONTEXT.md (or a short ADR), since #1075, #1078 and #1079 will build on this same vocabulary.