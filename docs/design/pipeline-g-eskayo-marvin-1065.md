## North-star fit

**Reuses before adding anything:**
- `dashboard/electron/main/chat_tabs.js::createChatsReader`/`sanitize` (marvin#1064/PR #1093) — the data layer already returns `{ macs: [{ id, here, status, chats: [{id, mac, pane, ticket, repo, branch, cwd, title, state, waitingFor, canFocus, canSend}] }] }`, with the other Mac forced read-only and WezTerm-down/unreachable as explicit states, exactly what AC1–AC3 need. `window.api.marvin.listChats()` is already wired end to end (preload → IPC → main).
- `dashboard/src/components/ChatHelpers.jsx` (marvin#612) — the exact shape for "read once, refresh on a trigger topic, backstop interval only for the unreachable-peer case" that `polling_guard.js` already allowlists. The new Sessions panel copies this container/view split.
- `dashboard/src/components/WorkshopTab.jsx::Section`/`ShowAll`/`shownRows` (ADR 0080, #862) — the collapsible-section and "show all N" pattern for the twenty-chats break case, already built into the page the panel is landing on.
- `dashboard/src/components/AgentsPanel.jsx::AgentCard` (DOT + STATUS_TEXT) and its `Links` ticket chip — the one existing accessible state-mark pattern (colour dot **and** a word) already in the dashboard, reused for the four chat states.
- `lib/marvin_session.py::focus_chat` (marvin#1063) — the pane-activate-then-raise-app logic already exists and is already unit-tested; it just isn't reachable from a generic "focus this id" call yet.
- `dashboard/electron/main/index.js`'s `triggerHub.watchFiles(topic, [...])` (e.g. the `'activity'`/`'agents'` watches) — the trigger-not-polling mechanism (CONTEXT.md, marvin#556) the new panel must use instead of a timer.
- `lib/contrast.py::check` + the exact assertion pattern in `lib/tests/test_wezterm_look.py` (`assert contrast.check(PALETTE)["ok"]`) — reused for the new colour pairs instead of inventing a second checker.

**Correction to the ticket's own stated fit:** it says to use "the same marks as the tabs," but the ticket that defines those tab marks, #1071 ("Tab drawing: state shape and word..."), is still `needs-info` — not built, not decided. There is no canonical shape/word/colour mapping to reuse yet. I'm treating this as a Decision (below) rather than guessing Gil's pick, and defaulting to the one accessible mark pattern that already exists in the dashboard (AgentCard's dot+word) so the panel isn't blocked on #1071.

**Simplest sufficient approach:** no new store, no new polling loop, no new contrast tool, no new ticket-reference UI — one new read-only React panel wired to data that already exists, plus one small new capability (generic focus-by-id) built the same way #1067's send-by-id was built.

**Resource cost:** spends a small, bounded amount — one new IPC round trip (focus) reusing the already-running `session_work` state file watch, one new `fs.watch` (no new timer beyond the already-allowlisted peer backstop), and one new small palette JSON checked by the existing Python contrast tool. No new background processes, no new state file.

**Phone-OS direction:** reachable-from-everywhere in miniature — it's the one place all of Gil's live chats on both Macs become visible without hunting through WezTerm tabs, and it's the first consumer of the cross-Mac `listChats` IPC outside of sending.

**User capability:** more capable, not more passive — lets him see and jump to any chat without memorising WezTerm window layout; doesn't do any of his work for him.

**Machine:** runs inside the existing Electron main process on whichever Mac's dashboard is open; no machine-placement decision needed (it's UI, not a dispatched job).

## Decisions

This ticket's own text requires it ("Build interactively: mock-ups and real screenshots, Gil picks, then lock the choice into tests"), and no prior mock-up for this ticket exists anywhere I can read (checked `~/.claude/outbox`, `docs/screenshots`). Running headless, I can't hold a live screen session, so the implementation step produces real screenshots of each option below and attaches them above this block in the PR, per `docs/agents/decisions-format.md`.

```markdown
## Decisions
<!-- marvin:decisions -->
### placement: Where does the Sessions panel sit on Workshop ▸ Now?
- [ ] A: Its own section above Stuck (most prominent — "what's running" before "what's stuck")
- [ ] B: Its own section below Waiting, at the bottom of the page
- [ ] C: Collapsed by default between Stuck and Your move, expands on click

### marks: State mark style for working / waiting-on-you / your-turn / done (interim, until #1071 decides the WezTerm tab marks)
- [ ] A: Coloured dot + word, reusing AgentCard's existing pattern (blue "Working", amber "Waiting on you", emerald "Your turn", grey "Done")
- [ ] B: Distinct glyph per state + word (so the shape itself differs, not just colour): ⟳ Working, ▲ Waiting on you, ✓ Your turn, ○ Done
```

## Tests (written first)

From "How we'll try to break it":
1. No chats on either Mac → panel shows an explicit empty message, never renders blank.
2. Twenty chats → `ShowAll`/`shownRows` kicks in; no layout break, no missed rows.
3. Very long chat titles (sanitize already caps at 120 chars) → row truncates/wraps (`break-words [overflow-wrap:anywhere]`), never overflows or pushes the focus button off-row.
4. The other Mac unreachable → shown as a status line ("unreachable"), not an empty list; its chats (if any cached) stay read-only — no focus/send control renders for them.
5. Red-tint mode → for every state, the word label alone (DOM text, colour stripped) identifies the state; a snapshot-style test asserts the text node exists independent of class names.

Misuse the ticket's list didn't name, required by ADR 0063 / north-star guiding principles:
6. WezTerm not running on this Mac → `status: 'wezterm-down'` renders its own message, distinct from "no chats."
7. A chat whose peer didn't answer (`unknown: true`) → shown, but `canFocus`/`canSend` are false and no button renders (existing `sanitize` behaviour — add a render-level regression test).
8. Focus clicked on a chat whose pane just closed (TOCTOU) → `focus --id` / `focus_chat` raises `WeztermError`, the IPC returns `{ok:false, why}`, the UI shows the failure, nothing crashes.
9. Forged focus request from a non-main window (e.g. a `marvin show` window) → refused before any subprocess runs, mirroring `createChatSender`'s `isMainWindow` check exactly.
10. Focus requested for an id belonging to the other Mac, or any `canFocus:false` row → refused client-side and server-side (defense in depth: the renderer never shows the button, the IPC still rechecks).
11. Malformed `id` (not 16 lowercase hex chars) sent to `marvin:focusChat` → refused with a clear `why`, same validation shape as `sendToChat`.
12. Double-click / repeated focus on the same chat → idempotent (activating an already-focused pane twice is harmless); no duplicate panes, no duplicate `osascript` calls beyond what's needed.
13. Concurrency: the trigger fires again while a previous `listChats` read is still in flight → no overlapping-fetch race (reuse the `cancelled`/`running.current` guard from `ChatHelpers.jsx`/`useWorkshopNow`).
14. Stale state: `sessions-active.json` is deleted or corrupt while the panel is mounted → the trigger still fires (file removal/recreation is a watched event), `list_chats`/`listLocalChats` tolerate it (existing `_Locked` fallback — add a regression test at the CLI layer for `focus`, since that's the new code path).
15. A person's mistake: focusing a chat right as its tty is reused by a new tab (pane-id reuse after WezTerm restart) → `_valid`/tty check already guards this in `session_work`; add a test that `focus` refuses (not crash) when the id's underlying record no longer matches a live pane.
16. Colours: every new colour pair introduced (dot vs. panel background, label text vs. panel background) passes `contrast.py check` at the right level (3:1 UI marks, 4.5:1 text) — same assertion pattern as `test_wezterm_look.py`'s `assert contrast.check(PALETTE)["ok"]`, against a new `config/palette/dashboard.json`.
17. Polling-guard: the new component's one backstop interval (other-Mac-only, no push channel) is declared in `dashboard/test/polling_guard.js`'s `ALLOWLIST` with a reason, or the guard test fails — add the entry as part of the same change, not as an afterthought.

## Task List

1. `lib/marvin_session.py`: add a `focus` subcommand (`--id`) that loads this Mac's chats via `session_work.list_chats()` filtered to `session_work._mac()`, finds the matching `id`, and calls the existing `focus_chat` — prints `{"ok": ..., "error": ...}`. Add CLI-layer tests (items 8, 14, 15 above) in `lib/tests/test_marvin_session.py`.
2. `dashboard/electron/main/chat_tabs.js`: add `createChatFocuser({ isMainWindow, readChats, run })`, mirroring `createChatSender` — validates `id` shape, rechecks `canFocus` against a fresh `readChats()`, shells out to `marvin_session.py focus --id <id>`. Add tests in `dashboard/test/chat_tabs.test.js` (items 9, 10, 11, 12).
3. `dashboard/electron/main/index.js`: register `ipcMain.handle('marvin:focusChat', ...)` next to the existing `marvin:listChats`/`marvin:sendToChat` handlers; add `triggerHub.watchFiles('chats', [{ dir: <dirname of ~/.claude/logs/sessions-active.json>, match: (n) => n === 'sessions-active.json' }])`.
4. `dashboard/electron/preload/index.js`: expose `marvin.focusChat(id)`.
5. `config/palette/dashboard.json` (new) + a test (e.g. `lib/tests/test_dashboard_palette.py`) asserting `contrast.check(PALETTE)["ok"]`, covering every colour the panel introduces (item 16); adjust any failing hex until green.
6. `dashboard/src/components/SessionsPanel.jsx` (new): `ChatHelpers.jsx`-shaped container (read on mount, refresh on `triggers.on` topic `'chats'`, one backstop interval only for peers) + a view that renders each Mac's status line, each chat's state mark (per the `marks` decision), ticket chip (reusing `AgentsPanel.jsx`'s `Links` pattern via the existing `onOpenTicket`), title text, and a focus button wired to `window.api.marvin.focusChat`. Uses `WorkshopTab.jsx`'s `Section`/`ShowAll`/`shownRows` for the twenty-chats and collapsible cases.
7. `dashboard/test/polling_guard.js` `ALLOWLIST`: add `src/components/SessionsPanel.jsx` with its one interval and the "other Mac has no push channel" reason, matching `ChatHelpers.jsx`'s existing entry.
8. Wire `SessionsPanel` into `WorkshopTab.jsx` / `WorkshopNow` at the location the `placement` decision picks (code it behind the Decision answer, or place it per the mock-up Gil approves first).
9. Write the remaining tests from the list above (1–7, 13, 17) alongside each piece as it's built, not after.
10. Take real screenshots of both Decision options (placement × marks) with the panel populated (no chats / several chats / an unreachable peer), attach them above the Decisions block in the PR per `docs/agents/decisions-format.md`, and open the PR with Decisions required before merge.
11. Run `npm test` (dashboard) and the full Python suite (not under `nice`) before marking done, per the full-suites-before-hand-merge rule.