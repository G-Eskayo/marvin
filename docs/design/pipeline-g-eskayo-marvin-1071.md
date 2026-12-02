## North-star fit

**Reuses, before adding anything:**
- The single `wezterm.on('format-tab-title', ...)` handler in `config/wezterm/helper_tabs_marvin.lua:15-25` — PRD #1058's own "Tab drawing" decision: *"one tab-title handler draws `<state mark> <ticket> · <Claude's own title>`, merged with the helper-tab colouring (Lua uses only the first handler)."* The chat branch is added inside this same handler, not a second `wezterm.on(...)`.
- The chat record itself, written by `lib/session_work.py` (`chat_from_env`, `register_chat`, `state_event`) into `~/.claude/logs/sessions-active.json`. Real shape confirmed by `lib/tests/test_session_work_chats.py:_rec()`: `mac`, `socket`, `pane` (int), `tty`, `ticket` (int|None), `repo`, `cwd`, `state`. **There is no `machine` field** — the real key is `mac`.
- The checked AAA palette in `config/palette/wezterm.json` (`pairs`: amber `#f0b32a`, green `#54ff8a`, orange `#ff6a1f`, red `#ff645a`, all level `"pixel"` on bg `#05040A`) for the four state colours.
- The exact ticket→repo→cwd fallback already used by the `chats` CLI, `session_work.py:641`: `f"#{c['ticket']}" if c.get("ticket") else (c.get("repo") or c.get("cwd") or "")`.
- `wezterm.truncate_right` and the existing hash-based `group_colour`/`palette` pattern already in `helper_tabs_marvin.lua`, and the real-WezTerm test technique (`_wezterm()`, `_fonts_used`, `_copy_agents`, `wezterm.log_info` markers) from `lib/tests/test_wezterm_look.py`.

**Why simplest sufficient:** no new process, store, or hook — one more branch in the handler that already exists, reading the same JSON the dashboard already reads, at draw time.

**Where it saves/spends:** adds one `io.open` + `json_parse` per tab-bar repaint, TTL-cached at 1s via `os.time()` (Lua has no reliable file-stat here) so a noisy pane doesn't hammer disk on every repaint — the one piece of machinery, justified because `format-tab-title` can fire many times a second (north star 1).

**Leaves the user more capable:** yes — six parallel chats read identically today; this lets Gil tell them apart and see who needs him without extra polling (PRD #1058 user stories 1, 2, 8; north star 3).

**A ticket-stated fit the code corrects:** the current `palette` (not `GROUP_PALETTE` — I'm correcting that name from the previous design doc, the real local variable is `palette`) already violates this ticket's own acceptance criterion ("Group colours never use red or green") via `#9ece6a` and `#f7768e`. Fixing it is in scope because the AC says so explicitly.

### Why this attempt will differ from the three that already failed

I read the local run history (`~/.claude/logs/ticket-stages/g-eskayo__marvin-1071.json`) and recovered the abandoned work from `origin/backup/pipeline/g-eskayo/marvin#1071-20261202` (the branch itself was reset to `main` with no diff — only the backup still has the code). The prior attempt's design doc was sound, but its **implementation diverged from its own plan** and introduced a real bug:

- The plan said match local chats on `(pane == tab.active_pane.pane_id and (socket == nil or socket == ''))` only. The implementation *also* added `chat.machine ~= my_mac` filtering, reading `my_mac` from `~/.claude/machine-profile.json`'s `.name` field.
- `machine-profile.json` has no `name` field — `lib/machine_profile.py` writes `"label"` (`machine_label()` reads `.get("label", ...)`; `lib/chat_helpers.py:_machine()` independently confirms this by reading `.get("label")`).
- The chat record has no `machine` field either — it's `mac` (`session_work.py:chat_from_env`/`chat_key`).
- Net effect: `chat.machine` is always `nil` in production, so `(not chat.machine or chat.machine ~= my_mac)` is always true, so **every chat is always skipped** — the whole feature silently never renders. The test file hid this by inventing its own fixture schema (`_make_home_with_state` writes `"machine": mac` and `machine-profile.json` as `{"name": machine}`), matching the buggy Lua, not the real collaborator.
- This also explains why two of the three failures say the identical verdict "code review found must-fix issues": `"planning reused from round 1"` on iterations 2 and 3 means the same flawed design carried forward unchanged.

The state file is written only by this Mac's own hooks and is never merged across machines (confirmed: only `session_work.py` and `chat_helpers.py` touch `sessions-active.json`; cross-machine chat visibility goes through a separate live HTTP fetch, `fetch_remote_sessions`, never written into this file). So machine-matching is both based on nonexistent fields **and unnecessary** — the file already only ever contains this Mac's own chats, and the PRD's own stated rule for excluding mux/cross-Mac pane-id collisions is the `socket == ''` check alone ("Other Mac and mux domain chats are read-only in v1 — pane ids differ across the mux"). **Fix: drop machine-matching entirely**, match only on `pane` and `socket == ""`, and build every test fixture through the real `session_work.py` functions (or its exact field names) instead of a hand-invented schema.

## Decisions
<!-- marvin:decisions -->
### marks: Which shapes for the four chat states?
- [ ] A: ◐ working (orange) · ▲ waiting-on-you (red) · ◆ your-turn (amber/default) · ✓ done (green) — circle/triangle/diamond/check, each a different silhouette even in grayscale
- [ ] B: ○ working (orange) · ⚠ waiting-on-you (red) · ● your-turn (amber/default) · ✓ done (green) — open-circle/warning-triangle/filled-circle/check
- [ ] C: something else (note below)

### group_palette: Replace the two removed colours (was green `#9ece6a`, red `#f7768e`) with?
- [ ] A: `#c0caf5` (lavender) and `#2ac3de` (cyan) — both already in this file's existing Tokyo Night set
- [ ] B: pull two accents from MARVIN's own checked palette (`config/palette/wezterm.json`) instead of Tokyo Night, for one less colour source (slightly bigger diff)

Both options render as an actual WezTerm screenshot via `marvin-show` on the PR before either is picked — these are placeholders for that image, not a request to pick blind.

## Tests to write first

New file `lib/tests/test_tab_drawing.py`, reusing `_wezterm()`, `_fonts_used`, `_copy_agents` from `test_wezterm_look.py` (real `wezterm` binary, `pytest.skip` when absent) and real record shapes from `lib/tests/test_session_work_chats.py:_rec()`/`session_work.ticket_from_branch` rather than inventing a parallel schema:

**Ticket's own break-list:**
1. No record for a tab (pane id absent from the JSON) → handler returns `nil`, WezTerm draws its default — never crashes.
2. Very long Claude-set title → `wezterm.truncate_right` from the right; mark+label prefix stays visible.
3. Claude changing its title glyph between two draws → both draws reflect the *current* `active_pane.title`, proving nothing is cached/frozen (only the chat lookup is TTL-cached, never the pane title).
4. A helper tab (`tab_title` matches `^[●✓✗] (.-) · `) → keeps its group colour unchanged and is never run through the chat-lookup path even if its pane happens to also have a chat record.
5. Red-tint mode (can't test colour perception) → proxy test: the four state marks are four distinct glyphs, so the signal survives on shape alone.

**Misuse the ticket's list missed:**
6. Empty state file (0 bytes) → no record, no crash.
7. Corrupt JSON → no record, no crash.
8. Valid JSON but `chats` is not a table (e.g. a string) → no record, no crash.
9. An individual chat record missing/wrong-typed `pane` → skipped, doesn't break parsing of sibling records.
10. A record whose `state` isn't one of the four known values (`working`/`waiting`/`your-turn`/`done`) → falls back to the neutral `your-turn` mark instead of erroring.
11. A record with a non-empty `socket` (a remote/mux chat) → never matched locally, even when its `pane` number collides with a local pane id — **this is the only "wrong machine" style case that exists in the real system; there is no `machine`/`mac` filtering to test because none should exist.**
12. No ticket but a `repo` → label falls back to the repo, matching `session_work.py:641`'s fallback exactly (duplicate that one-line expression in the test with a comment citing the source line, so a future edit there without a matching test edit is caught, per "verify fails when code changes without a test changing").
13. No ticket, no repo, but a `cwd` → falls back to `cwd` (every real record always has `cwd`, since `chat_from_env` sets it unconditionally).
14. The state file is swapped out (atomic rename, same technique `session_work.py`'s `_Locked` uses) between two draws → the second draw picks up the new content; the handler never holds a stale filehandle across the swap (repeats/concurrency case).
15. A plain non-MARVIN shell tab (no helper title, no chat record) → untouched, left to WezTerm's default.
16. The cache is read twice inside the same TTL window → second read reuses the cached table and does not re-open the file (proves the TTL cache actually caches, not just that it doesn't crash).
17. `machine-profile.json` missing or unreadable entirely → no effect, since the implementation must not read it at all (regression guard against the exact bug that caused the last 3 failures: grep the final `.lua` for `machine-profile` and assert absence, in addition to a behavioural pass with the file missing).

**Accessibility / AC regression:**
18. `palette` (the helper-tab hash table) contains neither `#ff645a`/`#54ff8a` nor any other value matching the reserved red/green hues, and still has 8 entries (hash spread unchanged).
19. The four chat-state colours used are exactly the four from `config/palette/wezterm.json`'s checked `pairs` (reused via a direct read of that JSON in the test, not duplicated hex literals) — fails if someone later hardcodes an unchecked value.
20. The new mark glyphs (whichever the Decision picks) render from MARVIN Term Mono or its IBM 3270 fallback, not `.notdef` — reusing the `_font_for`/`ls-fonts --text` pattern already proven for `✓`/`⏺` in `test_wezterm_look.py`.

**Regression on existing behaviour:**
21. Run the full existing `lib/tests/test_helper_tab.py` and `lib/tests/test_wezterm_look.py` suites unchanged — no regression to helper-tab rendering or the look loader.

## Task List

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