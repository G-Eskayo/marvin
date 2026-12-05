## North-star fit

**Reuses before adding anything:**
- The chats data layer is already built and closed (#1060, #1064): `lib/session_work.py` (store + hooks), `dashboard/electron/main/chat_tabs.js` (`createChatsReader`, already wired to `marvin:listChats` in `index.js:439` and exposed at `window.api.marvin.listChats()` in `preload/index.js:107`). **#1065 adds no new chat data source** — it only renders what `listChats()` already returns (`macs: [{id, here, status, chats: [{id, mac, pane, ticket, repo, branch, cwd, title, state, waitingFor, canFocus, canSend}]}]`).
- Focus itself is already built for the "open session" case: `lib/marvin_session.py:255-263` (`_raise_gui`, `focus_chat`) activates a pane and raises WezTerm across Spaces — exactly #1058 story 14's behaviour. #1065 adds a thin `focus_by_id` wrapper around the *same* `focus_chat`, and a CLI entry (`marvin_session.py focus`, JSON-on-stdin) mirroring the exact shape `lib/chat_send.py`'s `send` CLI already uses (#1067) — not a new focus mechanism, not a new IPC pattern.
- The IPC/preload wiring style, the `createChatSender`-shaped guard (only "here" + `canFocus` chats; malformed/forged ids refused), the `Section`/`Box`/collapse-persistence chrome and `SHOWN_ROWS` cutoff (`WorkshopTab.jsx`, `workshop_feed.js`), the trigger-vs-poll pattern (`createTriggerHub.watchFiles`, `polling_guard.test.js`'s `ALLOWLIST`), and the contrast-checker (`lib/contrast.py` + its auto-discovering test over `config/palette/*.json`) are all existing MARVIN mechanisms this ticket plugs into rather than reinventing.
- Placement follows the parent PRD's own answered Decision (#1058 `sessions-place`: "A panel inside Activity," with the note that Activity's content that has actually landed lives in Workshop's **Now** view, `WorkshopNow` in `WorkshopTab.jsx` — the only Workshop view built so far (#862); `ChatHelpers.jsx` is the trap to avoid: it's the closest-looking existing panel but it still only renders inside the **old** `ActivityBoard.jsx`, which #1058's note explicitly says not to build into.

**Why this is the smallest sufficient slice:** no new backend data source, no new store, one small reusable focus primitive (needed by this ticket and reusable by #1066's later jump-back button), one new presentational component plus the five small wiring edits (main-process IPC, preload, trigger watch, polling-guard allowlist, contrast palette) that any new live-local-state panel needs under this repo's existing rules.

**Resource cost:** this-Mac chat state changes push via a new `'chats'` file-watch trigger on `session_work.py`'s existing state file (`~/.claude/logs/sessions-active.json`) — no added polling for the common case. A 15 s backstop interval (same cadence already accepted for `DeviceColumns.jsx`) only covers what a trigger structurally can't: a tab closed by hand (no hook fires) and the other Mac (no local file to watch, already cached 10 s server-side in `chat_tabs.js`). Both the local `session_work.list_chats()` call and the cached remote fetch are cheap, bounded, local-network operations — no GitHub calls, no new tokens.

**Phone-OS direction:** direct hit on north star 2 — "every chat visible in one place," reachable from the dashboard that's meant to work the same on the phone later, rather than only visible by `wezterm cli list` from a terminal.

**More capable, not more passive:** this is pure visibility (list + jump-to), no new automation — it saves Gil from alt-tabbing/Mission-Controlling across Spaces and worktrees to find which chat is which; it doesn't do anything *for* him he'd otherwise decide himself.

## Scope note on an unresolved precondition

The ticket's own "What to build" says this slice is "decided on screen: mock-ups, Gil picks, then lock into tests." Running headless, there's no live screen session available. The one placement question #1058 already resolved via its own Decisions block (which panel/tab); what's *not* yet resolved — exact position within Workshop ▸ Now, and the shape+word vocabulary for the five chat states (nothing upstream defines them; the WezTerm tab-title handler that would also need them doesn't exist yet) — goes into this PR's own Decisions block below, with real screenshots at 1440 px and ~860 px attached, same mechanism #1058 itself was decided through.

## Tests first

**Backend — `lib/marvin_session.py` (`focus_by_id`, extending `test_marvin_session.py`'s existing `_chat()`/monkeypatch style):**
1. A known id on this Mac → `focus_chat` is called with that chat, returns `{"ok": True}`.
2. An unknown id → `{"ok": False, "why": ...}`, `focus_chat` never called.
3. A chat whose pane has closed since (`focus_chat` raises `WeztermError`) → `{"ok": False, "why": ...}`, no crash.
4. Malformed stdin (`main(["focus"])` with non-JSON, missing `id`, `id` not a string) → `{"ok": False, ...}`, exit 1, never calls `_live_chats`/`focus_chat`.
5. `_live_chats()` itself already scopes to `session_work._mac()` — a chat id that only exists on the other Mac's record is never found (reuse, not reimplemented): test it behaves as "unknown."

**Backend — `dashboard/electron/main/chat_tabs.js` (`createChatFocuser`, extending `chat_tabs.test.js` next to `createChatSender`'s tests):**
6. Focuses a this-Mac chat with `canFocus: true`; the id goes over stdin, never on the command line (mirror the existing stdin-not-argv assertion for `sendToChat`).
7. Refuses: a forged/unknown id, a chat with `canFocus: false` (unknown/other-Mac), a non-string/wrong-length id, a Python call that dies or returns garbage — each a clean refusal, not a throw.
8. Two focuses in flight at once don't share/corrupt state (independent promises, independent `run` mocks).
9. No main-window restriction (unlike `sendToChat`) — explicitly test any `event.sender` can call it, since focus carries none of send's permission-prompt risk and #1066 will need to call it from a non-main "show" window.

**Backend — `dashboard/electron/main/index.js` wiring + trigger:**
10. `marvin:focusChat` handler registered and reachable (smoke-level, consistent with how `marvin:listChats`/`marvin:sendToChat` are already covered).
11. The new `'chats'` file watch fires on a change to `~/.claude/logs/sessions-active.json` (reuse `createTriggerHub`'s own existing test harness/shape, not a new watcher implementation).

**`polling_guard.test.js`:**
12. The new component's backstop interval is present in `ALLOWLIST` with a real reason and the correct count; removing the entry (or adding a second, unlisted timer) fails the existing allowlist-drift tests exactly as it does today for every other entry.

**Contrast — `config/palette/dashboard-chats.json`, auto-covered by `lib/tests/test_contrast.py::test_every_marvin_palette_meets_the_rule`:**
13. Every state-mark fg/bg pair in the new palette file passes at "text" level (4.5:1) against the row background it's actually rendered on — no new test code, just a correctly-filled palette file; a wrong/failing pair fails the existing auto-discovery test.

**Frontend — pure logic (plain unit tests, no DOM, matching this repo's established style):**
14. `stateMark(state, waitingFor)`: correct glyph+word for each of working/waiting/your-turn/done/unknown; `waitingFor` ("permission"/"question") only modifies the "waiting" word; an unrecognised state falls back to the same "not responding" treatment as `unknown` rather than rendering nothing.
15. `chatLabel(chat)`: `#ticket` when present; else `repo`; else `cwd`; mirrors `session_work.py chats`'s own CLI fallback order exactly.
16. `visibleRows`/show-all cutoff: 0, exactly `SHOWN_ROWS`, `SHOWN_ROWS + 1`, and 20 chats (the ticket's own break-case) — never silently drops a row, "Show all N" only appears when truncated.
17. `macStatusMessage(mac)`: distinct, correctly-worded messages for `wezterm-down`, `unreachable`, `error` (with the error message truncated/escaped, never raw), and `ok` with zero chats ("No chats open" — never an indistinguishable blank list, the ticket's own "no chats" break-case).
18. A focus-click handler (`createFocusHandler`-style pure function) calls `window.api.marvin.focusChat(id)` exactly once per click, surfaces `{ok:false, why}` as an inline message rather than throwing, and is a no-op (button not wired / absent) when `canFocus` is false.

**Frontend — presentational (`renderToStaticMarkup`, matching `chat_helpers.test.jsx`'s own style):**
19. Each of the five states renders shape **and** word together in the markup (the ticket's own "red tint mode" break-case: assert the word text is present independent of colour class, not just a coloured dot).
20. A 300+ character ticket title (the "very long ticket titles" break-case) renders in full with the wrapping class applied, no truncation of the underlying text.
21. The other Mac's section shows no Focus button regardless of what `canFocus` claims (defence in depth matching `chat_tabs.js`'s own "here" gate) — a forged `canFocus: true` row for a `here: false` Mac still can't focus.
22. Twenty chats across two Macs render grouped correctly, each group's own cutoff independent of the other's.
23. `null`/`undefined`/malformed `listChats()` response (a bad dependency answer) renders a clear "can't read the chat list" state, never a blank panel or a thrown error.

## Decisions

<!-- marvin:decisions -->
### placement: Where exactly in Workshop ▸ Now should the Live chats panel sit?
- [ ] Above "Stuck" — first thing on the page, orientation before action items
- [ ] Below "Up next" — last, since it's about machines/terminals, not the owner's queue

### shapes: Any change to the built shape/word pairs? (screenshots attached on the PR)
- [ ] Yes, see my note
- [ ] No, ship as built

> **Note:** Built as ▸ Working (sky) · ◆ Waiting on you (amber, pulsing) · ▪ Your turn (light, no pulse) · ✓ Done (emerald) · ? Not responding (neutral) — deliberately distinct from Claude Code's own `◐`/idle-mark in the chat's title (shown separately), so the two don't look like the same signal.

## Task List

1. **`lib/marvin_session.py`** — add `focus_by_id(cid, chats=None, focus=None)` reusing `_live_chats()` + `focus_chat()`; add `"focus"` to the CLI's `command` choices, reading `{"id": ...}` from stdin (mirrors `chat_send.py`'s `send`), never from argv.
2. **`lib/tests/test_marvin_session.py`** — tests 1–5 above.
3. **`dashboard/electron/main/chat_tabs.js`** — add `const MARVIN_SESSION = path.join(homedir(), '.agents', 'lib', 'marvin_session.py')` and `createChatFocuser({ readChats, run })`, mirroring `createChatSender`'s shape (id validated against the `16-hex` id format, restricted to `here && canFocus` chats, stdin not argv, no main-window gate).
4. **`dashboard/test/chat_tabs.test.js`** — tests 6–9 above.
5. **`dashboard/electron/main/index.js`** — wire `const focusChat = createChatFocuser({ readChats }); ipcMain.handle('marvin:focusChat', (event, id) => focusChat(id))` beside the existing `marvin:listChats`/`marvin:sendToChat` registration; add `mkdirSync(join(homedir(), '.claude', 'logs'), { recursive: true })` and `triggerHub.watchFiles('chats', [{ dir: join(homedir(), '.claude', 'logs'), match: (n) => n === 'sessions-active.json' }])` beside the existing `support`/`agents`/`goals` watches.
6. **`dashboard/electron/preload/index.js`** — add `focusChat: (id) => ipcRenderer.invoke('marvin:focusChat', id)` under the `marvin:` namespace, commented with the ticket number like its siblings.
7. **`dashboard/src/lib/chat_marks.js`** (new, small) — pure, exported: `STATE_MARKS` (glyph/word/hex per state), `stateMark(state, waitingFor)`, `chatLabel(chat)`, `macStatusMessage(mac)`, a small `visibleRows` cutoff helper using the existing `SHOWN_ROWS` constant from `workshop_feed.js`.
8. **Frontend unit tests** for every function in (7) — tests 14–17 above.
9. **`dashboard/src/components/SessionsPanel.jsx`** (new) — `useChats()` hook (`window.api.marvin.listChats()`, `triggers.on('chats')`, 15 s backstop poll, cleanup on unmount) + presentational rows using (7)'s helpers + a focus-click handler per test 18, wired to `window.api.marvin.focusChat`.
10. **`dashboard/test/sessions_panel.test.jsx`** (new) — tests 18–23 above.
11. **`dashboard/src/components/WorkshopTab.jsx`** — insert `<Section id="chats" title="Live chats" ...><Box><SessionsPanel /></Box></Section>` into `WorkshopNow`'s render, at the position the `placement` Decision answers (defaulting to "above Stuck" until answered).
12. **`dashboard/test/polling_guard.test.js`** — add the `src/components/SessionsPanel.jsx` entry to `ALLOWLIST` (`interval: [1, '<real reason, matching DeviceColumns.jsx's own 15 s precedent>']`).
13. **`config/palette/dashboard-chats.json`** (new) — the five state fg/bg pairs at `"text"` level against the row background actually used, computed and verified to pass before committing (test 13 above requires no new test code, only a correct file).
14. **Screenshots** at 1440 px and ~860 px of the built panel (empty, several chats, twenty chats, wezterm-down, other-Mac-unreachable states) attached to the PR, per the ticket's own "mock-ups and real screenshots" requirement and the Decisions block above.
15. Run the full dashboard test suite plus `lib/tests/test_contrast.py` and `lib/tests/test_marvin_session.py` before opening the PR (per the full-suites-before-merge rule); `marvin show` the real screenshots to Gil rather than attaching a file card.