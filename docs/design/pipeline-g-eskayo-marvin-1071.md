## North-star fit

This is a pure drawing change inside the WezTerm Lua layer `#1058` already designed and partly built. It reuses, before adding anything:
- **The single `format-tab-title` handler** in `config/wezterm/helper_tabs_marvin.lua:15-25` — PRD #1058's "Tab drawing" decision says Lua runs only the first handler registered for an event, so the chat-tab logic must live inside this same handler, not a second `wezterm.on(...)` call.
- **The chat record itself**, already written by `lib/session_work.py` (`register_chat`, `state_event`, `chat_from_env`) into `~/.claude/logs/sessions-active.json` (closed #1060/#1061) — no new store, no new hook, just a reader.
- **The existing accessible palette**, `config/palette/wezterm.json`, already contains contrast-checked pairs for red (`errors`, #ff645a), green (`ok / phosphor green`, #54ff8a), orange (`in progress`, #ff6a1f) and amber (`main text`) on the terminal's background (#05040A) — all at the "pixel" (7:1 AAA) level, since the tab bar renders in MARVIN Term Mono. I reuse these instead of inventing new hex values.
- **The existing truncation and group-hash pattern** already in `helper_tabs_marvin.lua` (`wezterm.truncate_right`, `group_colour`) and the existing test harness pattern in `lib/tests/test_wezterm_look.py` (`_wezterm()`, `_fonts_used`, `_copy_agents`, the "write a tiny `wezterm.lua`, assert via `wezterm.log_info` marker in stdout" technique) — this is how Lua gets tested against the *real* WezTerm binary in this repo; I will not invent a mock Lua runtime.
- **The CLI's own ticket/repo fallback**, `lib/session_work.py:641` (`f"#{c['ticket']}" if c.get("ticket") else (c.get("repo") or c.get("cwd") or "")`) — reused verbatim in Lua for the chat-tab label so the tab and `marvin chats` agree.

Why simplest sufficient: no new process, no new file, no new hook — the handler reads the same JSON the dashboard already reads, at draw time, and renders. "Never freeze Claude's own title" falls out for free by reading `tab.active_pane.title` fresh on every draw instead of caching it.

Where it spends/saves: it adds one `io.open`+`json_parse` per tab-bar repaint (small file, cheap); I cap this with a 1-second TTL cache (not mtime — WezTerm's Lua doesn't reliably expose file-stat to config scripts, but `os.time()` is available) so a "working" chat producing continuous output doesn't hammer disk I/O on every repaint. This is the one piece of "machinery" added, and it's justified by north star 1 (format-tab-title can fire many times a second while a pane is noisy) rather than sized for a hypothetical.

Leaves the user more capable: yes — six parallel chats currently look identical in the tab bar (`CONTEXT.md` itself names this as the problem #1058 exists to solve). This lets Gil tell them apart and see which need him, without more polling or attention cost.

**A defect I found, not introduced by me:** `helper_tabs_marvin.lua`'s current group-hash palette (`'#9ece6a'` green, `'#f7768e'` red) already violates this ticket's own AC ("Group colours never use red or green") — that AC exists precisely so red/green stay reserved for chat state. Fixing it is in scope for this ticket since the AC says so explicitly.

## Decisions
<!-- marvin:decisions -->
### marks: Which shapes for the four chat states?
- [x] A: ◐ working (orange) · ▲ waiting-on-you (red) · ◆ your-turn (amber/default) · ✓ done (green) — circle/triangle/diamond/check, each a different silhouette even in grayscale
- [ ] B: ○ working (orange) · ⚠ waiting-on-you (red) · ● your-turn (amber/default) · ✓ done (green) — open-circle/warning-triangle/filled-circle/check
- [ ] C: something else (note below)

### group_palette: Replace the two removed colours (red `#9ece6a`-green, `#f7768e`-red) with?
- [x] A: `#c0caf5` (lavender) and `#2ac3de` (cyan) — both already in the Tokyo Night set this file uses
- [ ] B: pull two accents from MARVIN's own checked palette (`config/palette/wezterm.json`) instead of Tokyo Night, for one less colour source (slightly bigger diff)

I'll render both options as an actual WezTerm screenshot (via `marvin-show`) on the PR before Gil answers, per the visual-options rule — these are placeholders for that image, not a request to pick blind.

## Tests to write first

Against the real `wezterm` binary (skip via `pytest.skip` when absent, same as `test_wezterm_look.py`), new file `lib/tests/test_tab_drawing.py`, reusing `_wezterm()`/`_fonts_used`/`_copy_agents` from `test_wezterm_look.py`:

**Ticket's own break-list:**
1. No record for a tab (pane id absent from the JSON) → handler returns `nil`, WezTerm draws its default — never crashes.
2. Very long Claude-set title → truncated from the right (`wezterm.truncate_right`), mark+ticket prefix stays visible.
3. Claude changing its title glyph between two draws → both draws reflect the *current* `active_pane.title`, proving nothing is cached/frozen.
4. A helper tab (tab_title matches `^[●✓✗] (.-) · `) → still gets its group colour unchanged, and is never run through the chat-lookup path even if its pane happens to also have a chat record.
5. Red-tint mode (can't test colour perception) → proxy test: the four state marks are four distinct glyphs, so the signal survives on shape alone.

**Misuse the ticket's list missed:**
6. Empty state file (0 bytes) → no record, no crash.
7. Corrupt JSON → no record, no crash.
8. Valid JSON but `chats` is not a table (e.g. a string) → no record, no crash.
9. An individual chat record missing/wrong-typed `pane` → skipped, doesn't break parsing of sibling records.
10. A record whose `state` isn't one of the four known values → falls back to a neutral default mark instead of erroring.
11. A record with a non-empty `socket` (a remote/mux chat) → not matched locally, even if its `pane` number collides with a local pane id (stale-state / wrong-machine misuse).
12. No ticket but a repo → label falls back to the repo, matching `session_work.py`'s own CLI fallback exactly (pin this via a shared-fixture comparison, not a duplicated literal).
13. No ticket and no repo → falls back to `"chat"`.
14. The state file is swapped out (atomic rename, same technique `session_work.py._Locked` uses) between two draws → the second draw picks up the new content; the handler never holds a stale filehandle across the swap (repeats/concurrency case).
15. A plain non-MARVIN shell tab (no helper title, no chat record) → untouched, left to WezTerm's default.

**Accessibility / AC regression:**
16. `GROUP_PALETTE` contains neither `#ff645a` nor `#54ff8a` nor any other value matching the reserved red/green hues — and still has 8 entries (hash spread unchanged).
17. The four state colours used are drawn from `config/palette/wezterm.json`'s checked `pairs` (reused, not invented) — fails if someone later hardcodes a new unchecked hex.
18. The new mark glyphs (whichever the Decision picks) actually render from MARVIN Term Mono or its IBM 3270 fallback, not `.notdef` — reusing the `_font_for`/`ls-fonts --text` pattern already proven for `✓`, `⏺`, etc. in `test_wezterm_look.py`.

## Task List

1. Resolve the two Decisions above with Gil (render the actual WezTerm mockup via `marvin-show` first) before merging — implementation can proceed in parallel on everything that doesn't depend on the glyph choice.
2. Write `lib/tests/test_tab_drawing.py` with the full test list above (all failing/skipped against current code).
3. In `config/wezterm/helper_tabs_marvin.lua`: replace the two red/green entries in `GROUP_PALETTE` with the Decision's answer; keep the file's existing helper-tab branch unchanged.
4. In the same file, add the chat-tab branch inside the existing `wezterm.on('format-tab-title', ...)`: a pure `chat_mark(state)` lookup table (glyph + palette key), a pure `chat_text(rec, pane_title, max_width)` formatter (ticket/repo/"chat" fallback, truncate, render `{Background=dark, Foreground=state_colour, Text=...}`), and an impure `chats_by_pane()` reader (`io.open` + `wezterm.json_parse`, TTL-cached via `os.time()`, matching on `pane == tab.active_pane.pane_id and (socket == nil or socket == "")`) — wired so the helper-tab check runs first and returns before any chat lookup happens.
5. Update the file's header comment to describe the merged responsibility (tab drawing for both helper and chat tabs, marvin#1071) and why it must stay one handler.
6. Run the new tests against the real `wezterm` binary; fix until green.
7. Run the full existing `lib/tests/test_helper_tab.py` and `lib/tests/test_wezterm_look.py` suites to confirm no regression to helper-tab rendering or the look loader.
8. Open the PR with the Decisions section (images attached) and `Closes #1071`.