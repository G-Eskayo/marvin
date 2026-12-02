## North-star fit

**Reuses before adding anything:**
- **Data**: `createChatsReader`/`sanitize` in `dashboard/electron/main/chat_tabs.js` (marvin#1064, merged) already returns exactly what this ticket needs — `{ macs: [{ id, here, status, chats: [{ id, mac, pane, ticket, repo, branch, cwd, title, state, waitingFor, canFocus, canSend }] }] }`, with the other Mac read-only and `wezterm-down`/`unreachable`/`error` as explicit states (never an empty list hiding work). `marvin:listChats` is already wired as an IPC handler (`dashboard/electron/main/index.js:438`) and exposed on `window.api.marvin.listChats()` (`preload/index.js:107`). Nothing new on the data-fetch side.
- **Live panel shown inside Activity pattern**: `dashboard/src/components/ChatHelpers.jsx` + `dashboard/electron/main/chat_helpers.js` is the existing "live cross-Mac status, shown as a panel inside Activity" slice (marvin#612) — same shape of problem (local push + remote poll backstop, read-only remote, "not reachable" text, rendered with `renderToStaticMarkup` fixture tests in `dashboard/test/chat_helpers.test.jsx`). The new Sessions panel is built the same way, not invented from scratch.
- **State marks (shape + word, color never alone)**: `dashboard/src/components/StageStrip.jsx` (`SEGMENT_ICON`/`SEGMENT_CLASS`, ADR 0074) is the one place in this codebase that already renders accessible per-state glyphs next to a word. The new chat-state marks reuse that exact pattern (a map of 4(+unknown) glyphs and Tailwind classes), not a new mechanism.
- **Truncation for many rows**: the `ShowAll`/`SHOWN_ROWS` pattern in `dashboard/src/components/WorkshopTab.jsx` / `dashboard/src/lib/workshop_feed.js` is the existing "twenty-items" answer; a small self-contained version is used here (not exported/shared, since the existing one is coupled to `WorkshopTab`'s section-collapse state — three similar lines beat a forced shared abstraction for one more call site).
- **Mac display names**: `machineLabel()` in `dashboard/src/lib/merge_progress.js:118` is reused for the other Mac's label instead of a new name formatter.
- **Focus**: `focus_chat()` / `_raise_gui()` already in `lib/marvin_session.py` (marvin#1063) does exactly "activate this pane, raise its WezTerm" — reused directly rather than re-implemented. It currently only runs from inside `_open()` (ticket-keyed); this ticket adds the thin generic entry point (`session_work.py chats focus <id>`) that was never built, because #1063 only needed the ticket-keyed path.
- **Trigger-over-polling** (CONTEXT.md, `dashboard/electron/main/triggers.js` header comment): a new `triggerHub.watchFiles('chat-tabs', [{ dir: ~/.claude/logs, match: n => n === 'sessions-active.json' }])`, mirroring the existing `'activity'`/`'support'`/`'agents'` watches at `dashboard/electron/main/index.js:1385-1422`, replaces polling for *this* Mac. Polling survives only as the already-established backstop for the other Mac (no push channel exists cross-machine), exactly like `ChatHelpers`'s `REMOTE_POLL_MS`.

**Simplest sufficient approach:** no new store, no new data shape, no new chat concept — one read-only renderer panel over data that already exists, plus the one missing primitive (focus-by-id) built the same way its sibling primitives (`listChats`, `sendToChat`) were built: a tiny Python CLI verb → a thin Electron wrapper → an IPC handler restricted to the main window.

**Resources:** spends a little (one new file watcher, one new IPC round trip per focus click) to remove continuous local polling it would otherwise need; the only poll that remains (remote Mac, 10s TTL cache already in `chat_tabs.js`, ~30s UI backstop) is a pre-existing, already-paid cost from #1064.

**Phone-OS direction:** low relevance — desktop-only (WezTerm panes don't exist on the phone); it does not block or help Mobile.

**More capable or more passive:** more capable — replaces "which of my six chats needs me?" hunting across WezTerm windows with one glanceable, keyboard/focus-reachable list; the human still reads and decides, MARVIN just stops making them hunt.

---

Three things are genuinely undecided and belong to Gil, not to a silent default, because the ticket's own "What to build" says so ("Build interactively: mock-ups and real screenshots, Gil picks") and because the mark vocabulary the ticket says to reuse ("the same marks as the tabs") doesn't exist yet — #1071 (Tab drawing) is still open. These are listed under Decisions below; a reasonable default is still built and shipped for each, so the PR is end-to-end usable while the picks are pending.

## Tests to write first

Mirrors `dashboard/test/chat_helpers.test.jsx` (fixture-rendered, `renderToStaticMarkup`) for the UI, and `lib/tests/test_session_work_chats.py` conventions for the new Python verb.

**From "How we'll try to break it":**
1. `data === null` / not yet loaded → nothing destructive rendered, a loading state, not a crash.
2. No chats on any Mac → an explicit "nothing open" message, never an empty-looking blank panel (so it reads as "checked, found nothing," not "broken").
3. Twenty chats on one Mac → all render without layout breakage; beyond the shown-rows cutoff, a "Show all N" control appears and reveals the rest (mirrors `ShowAll`).
4. A very long ticket title / branch / cwd (near and over the server's own 120/200/400-char caps) → the row wraps/truncates visually, never overflows or breaks the layout; the pre-truncated server value is trusted, not re-measured.
5. The other Mac `unreachable`, `wezterm-down`, or `error` → that Mac's section says so in words (not colour-only), this Mac's section still renders normally, and the other Mac's rows (if any were cached) stay read-only.
6. Red-tint / colour-stripped rendering → for every state (`working`, `waiting` × {`permission`,`question`}, `your-turn`, `done`, `unknown`) the rendered row's **text** names the state unambiguously (asserted via `getByText`/`toContain` on the word, independent of any CSS colour class), and the glyph used per state is a distinct Unicode character (no two states share a shape).

**Misuse the section didn't list, added per the repo's "tests try to break it" rule:**
7. Malformed/garbage rows inside the already-sanitized list (wrong types, missing `id`, duplicate ids) → dropped or rendered inert, never a render crash (defence in depth even though `chat_tabs.js` already sanitizes).
8. Focus clicked on a row whose `canFocus` is `false` (other Mac, or `unknown` state) → the control is not rendered/not clickable; if invoked anyway (a person's mistake, or a stale click from before a refresh), the backend refuses rather than acting.
9. Focus clicked for a chat id that no longer exists (closed between list and click — stale state) → a clear refusal, not a crash, and the panel's next refresh drops the row.
10. Focus requested from a non-main window (e.g. a mock-up/show window) → refused before any WezTerm call runs, mirroring `createChatSender`'s `isMainWindow` check.
11. Two rapid repeated focus clicks on the same id (double-click, or a stuck UI re-firing) → idempotent, no error, no duplicate side effect (focus never mutates state, only activates a pane).
12. The new `session_work.py chats focus <id>` CLI: a garbage/empty id, an id with no matching record, and a WezTerm that errors on `activate_pane` (`WeztermError`) → each prints `{"ok": false, ...}` and exits 0 (the hook/CLI convention: never throws past its own boundary), never a stack trace on stdout.
13. The new `'chat-tabs'` file watcher: `sessions-active.json` missing, truncated mid-write, or rewritten rapidly by concurrent hook events across several panes at once → debounced to one trigger, no crash, no duplicate fetch storm (same guarantee `triggerHub`'s debounce already gives every other topic).
14. Permissions: a `sessions-active.json` MARVIN's own process can't read (wrong permissions / wrong machine) → `listLocalChats` already surfaces this as the `error` status (test 5 covers the UI side; this adds the file-watcher's reaction — it must not throw, just fail to debounce usefully, which is fine since the regular remote-poll backstop still ticks).

**Decisions** (format per `docs/agents/decisions-format.md`):

```markdown
## Decisions
<!-- marvin:decisions -->
### placement: Where does the Sessions panel sit inside the Workshop?
- [ ] A: A new section in Workshop's "Now" page (top, above Stuck/Your move), always visible
- [ ] B: Same as A, but collapsed by default (click to expand), since it's ambient context, not a queue item
- [ ] C: Its own sub-view in the Workshop tab bar ("Sessions", alongside Now/Projects/Shipped/Proposals)
> **Note:** #1058 already decided "a panel inside Activity," landing wherever Activity's content lands in the Workshop — but #864 (Projects/Shipped migration) isn't built yet, so there's no existing "Activity-in-Workshop" spot to drop it into today. A ships first as the default so this lands end-to-end now; screenshots of A are attached to the PR.

### marks: Which shape+word mark set for chat state?
- [ ] A: ◐ Working · ◆ Waiting on you · ● Your turn · ✓ Done (reuses StageStrip's glyph family)
- [ ] B: Text-only state chips, no glyph (word + colour + border only)
- [ ] C: A different glyph family (attach your own)
> **Note:** #1071 (Tab drawing, open) owns the canonical marks for the WezTerm tab titles themselves and hasn't picked yet either. Whatever is picked here is proposed back to #1071 so the terminal and the dashboard agree. Option A ships as the default.

### other-mac-empty: When the other Mac has no WezTerm chats open at all, show its section or hide it?
- [ ] A: Always show a line for every known Mac (even "No chats open"), so silence never looks like "didn't check"
- [ ] B: Hide a Mac's section entirely when it legitimately has zero chats and is reachable
> **Note:** Option A ships as the default (matches the ticket's own "no chats" break-case and the existing WezTerm-down/unreachable convention of always stating a status).
```

## Task List

1. **`lib/session_work.py`**: add `chats focus <id>` to `main()` (after the existing `chats` branch) — look up the record by `id` in `list_chats()`, call `marvin_session.focus_chat()` on it (lazy import, matching the file's existing lazy-import style), print `{"ok": true}` or `{"ok": false, "why": "..."}`, exit 0 always.
2. **`lib/tests/test_session_work_chats.py`**: tests 8, 9, 12 above for the new verb (unknown id, WezTerm error from `activate_pane`, happy path calls `focus_chat` with the right record).
3. **`dashboard/electron/main/chat_tabs.js`**: add `focusChat(id)` (shells to `session_work.py chats focus <id> --json`, same `execFile`/timeout/JSON-tail-parse convention as `listLocalChats`) and `createChatFocuser({ isMainWindow, readChats, run })` mirroring `createChatSender`'s shape (refuse non-main window, refuse an id whose current `canFocus` is false or that isn't found on this Mac).
4. **`dashboard/test/chat_tabs.test.js`**: tests 8, 9, 10, 11 above for `createChatFocuser`/`focusChat`.
5. **`dashboard/electron/main/index.js`**: wire `ipcMain.handle('marvin:focusChat', ...)` beside the existing `marvin:listChats`/`marvin:sendToChat` handlers; add the `triggerHub.watchFiles('chat-tabs', [{ dir: join(homedir(), '.claude', 'logs'), match: (n) => n === 'sessions-active.json' }])` watcher beside the other topic watches.
6. **`dashboard/electron/preload/index.js`**: expose `marvin.focusChat(id)` under the existing `marvin: {...}` block.
7. **`dashboard/src/lib/chat_state_marks.js`** (new, small): the state→{glyph, word, Tailwind classes} map for `working`/`waiting-permission`/`waiting-question`/`your-turn`/`done`/`unknown`, following the Decisions pick for `marks`.
8. **`dashboard/src/components/SessionsPanel.jsx`** (new): `SessionsPanelView({ data, now, onFocus })` (pure, fixture-testable like `ChatHelpersView`) + default export that polls `window.api.marvin.listChats()` on mount, refreshes on the new `'chat-tabs'` trigger (local) and a ~30s backstop interval (remote backstop, matching `ChatHelpers`'s `REMOTE_POLL_MS`), renders per-Mac sections (status line + rows), per-row state mark + ticket + title + a Focus button wired to `window.api.marvin.focusChat(id)` (only rendered when `canFocus`), and the "Show all N" truncation for >SHOWN_ROWS rows.
9. **`dashboard/test/sessions_panel.test.jsx`** (new): tests 1–7 above against `SessionsPanelView` with fixture data, plus a thin mount test for the default export's refresh wiring (mirrors `chat_helpers.test.jsx`'s split between presentational and data-flow tests).
10. **Wire into the Workshop** per the `placement` Decision's default (Option A): render `<SessionsPanel .../>` as a new `Section` inside `WorkshopNow` (or directly above it in `WorkshopTab`'s render, if keeping it out of the collapsible-section persistence machinery is simpler) — `dashboard/src/components/WorkshopTab.jsx`.
11. **Accessibility**: add the new mark colours (and any new background/border colours the panel introduces) as pairs to a palette JSON under `config/palette/`, run `lib/contrast.py check config/palette/*.json`, fix any failing pair before shipping (acceptance criterion: "Colours pass the contrast checker").
12. **Screenshots + PR**: take real screenshots of the shipped default (empty, a few chats, twenty chats truncated, other-Mac-unreachable, and a red-tint/grayscale simulation) via `marvin-show`, attach them to the PR above the Decisions section, open the PR with the Decisions block from above.