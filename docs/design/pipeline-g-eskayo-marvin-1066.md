I now have a complete picture of the existing patterns. Let me produce the implementation plan.

## North-star fit

Reuses, rather than adds new machinery, at every layer: `session_work.env_chat_key()` + `chat_id()` (lib/session_work.py:353-389, already used to key chats and already the thing PR #1084 calls "the opaque id the dashboard holds for a chat") to name the origin instead of inventing a new identifier scheme; `chat_tabs.createChatsReader`/`listLocalChats`/`sanitize` (dashboard/electron/main/chat_tabs.js, built for the not-yet-wired Sessions list) to validate a chat is live, instead of writing a second WezTerm-reaching path; `marvin_session.focus_chat`/`open_session`'s existing focus mechanism (lib/marvin_session.py:261-298, already used by "open session" to avoid duplicate tabs) to jump back, instead of a new activation primitive; and `show_window.js`'s existing `resolve()`/`show()`/`remember()`/`publicItem()` pipeline plus its history-strip pattern (PR #1032) to carry and display the origin, instead of a new channel. The ticket's own stated fit ("reuses what #1058 lists... before adding anything") checks out against the code — all four named primitives (store, hooks table, wezterm wrapper, dashboard data) already exist and are what this slice stacks on.

This is the smallest slice that works end to end: one new field on the existing `/show` POST body, one lookup against an existing in-memory list, one new tiny CLI subcommand reusing an existing function, one IPC handler, one UI row. It spends a few tokens on one extra local lookup per show (no extra WezTerm calls beyond what the Sessions-list code already makes) and saves the owner the "which chat was that" hunt — directly serving north star 3 (keeps context) and leaves the owner more capable (one click back to context) rather than more passive.

No owner Decisions are needed: #1058's Implementation Decisions already settle every open question this slice raises (how a chat is keyed, that liveness is never read from age, that a forged pane must fail closed, that focus activates the pane then raises the app). The one residual judgment call — what to label the origin when the chat isn't on a ticket branch — is a plain UX fallback (ticket → else branch → else repo → else "a MARVIN chat"), not a fork worth asking the owner to pick.

## Tests first

**Python (`lib/tests/test_marvin_show.py`, extending the existing fixtures/style):**
1. `test_a_show_from_inside_a_chat_tab_includes_its_origin_id` — `WEZTERM_PANE`/`WEZTERM_UNIX_SOCKET` set in env → `build_request`'s body carries `fromChat` equal to `session_work.chat_id(session_work.env_chat_key(env))`.
2. `test_a_show_from_a_helper_tab_carries_no_origin` — `MARVIN_HELPER_TAB=1` set → no `fromChat` field (misuse case from "a show from a helper or a plain shell").
3. `test_a_show_from_a_plain_shell_carries_no_origin` — no `WEZTERM_PANE` at all → no `fromChat` field.
4. `test_a_show_with_a_non_digit_pane_env_carries_no_origin` — malformed `WEZTERM_PANE` (empty string, non-numeric) → no `fromChat`, doesn't raise.

**Python (`lib/tests/test_marvin_session.py`, extending `focus_chat`/`open_session` tests):**
5. `test_focus_subcommand_focuses_a_live_chat_by_id` — `marvin_session.py focus --id <id>` finds the matching live chat (via `session_work.list_chats()`) and calls `focus_chat`; prints `{"ok": true}`.
6. `test_focus_subcommand_refuses_an_id_not_in_the_live_list` — forged/unknown id → `{"ok": false, "reason": ...}`, no WezTerm call attempted.
7. `test_focus_subcommand_refuses_a_chat_that_just_closed` — id was live a moment ago, now absent from `list_chats()` (pane closed) → refused, not a stale activate.

**JS (`dashboard/test/show.test.js`, extending `parseShowRequest` tests):**
8. `parseShowRequest keeps a well-formed fromChat id` — 16-hex-char string passes through into `req.fromChat`.
9. `parseShowRequest drops a malformed fromChat` (oversized, wrong charset, non-string, object) — ignored, not a refusal of the whole show (fails closed on the field, not the request — matches "oversized or malformed pane fields" attack).
10. `parseShowRequest with no fromChat is unchanged` — "shows without a pane work as before".

**JS (`dashboard/test/show_window.test.js`, extending `resolve`/`show`):**
11. `show() attaches origin for a fromChat id that matches a live, non-unknown local chat` — injected `originOf` returns `{id, ticket, repo, title}`; item carries `origin`.
12. `show() attaches no origin for a fromChat id with no matching live chat` (forged) — `originOf` returns null → `item.origin` is undefined/null, no error.
13. `show() attaches no origin for a fromChat id that matches a chat marked unknown` (stale: pane gone but record not yet pruned) — same as above.
14. `show() attaches no origin for a fromChat id that matches a chat on the other Mac's list` — simulated by `originOf` only ever consulting the *local* chats reader (test asserts it's never called with remote data).
15. `jumpBack() re-checks liveness just before focusing and calls focus for a still-live origin`.
16. `jumpBack() refuses when the origin chat closed since the item was shown` (re-check catches a chat that died between show and click).
17. `jumpBack() refuses when nothing is shown in that window` / window already closed.

**JS (`dashboard/test/chat_tabs.test.js` or a small new `origin_chat.js` test, depending on where the lookup helper lands):**
18. the local-chat-lookup-by-id helper returns the record only for a non-unknown chat whose `id` matches, from `sanitize`'s own fields (ticket/repo/title), independent of pane-id collisions across two different GUI sockets (two live chats with the same numeric pane on different sockets must resolve to different ids — exercises that `chat_id` is socket-scoped, not just pane-scoped).

**Concurrency / misuse already covered by what's reused, exercised at this slice's seam:**
19. `test_two_shows_racing_with_different_origins_for_the_same_project` — `show_window.js` already serializes per-project window creation (`byProject` map); confirm the second show's origin doesn't leak onto the first's still-open window's history entry (the existing `remember()` keyed-by-request dedupe must carry `fromChat`/origin into the history entry's own request without letting a repeated show of the *same* item silently drop a newer origin — i.e. "stale state").
20. `test_a_corrupt_or_missing_sessions_store_makes_listLocalChats_fail_and_origin_lookup_fails_closed` — `listLocalChats` rejecting (matches chat_tabs.js's existing error path) must make `originOf` return null, not throw and break the show.

Verify fails when `show.js`, `show_window.js`, `marvin_show.py`, `marvin_session.py` or `chat_tabs.js` change without the corresponding test above changing.

## Task List

1. **`lib/marvin_show.py`**: in `build_request()` (or `main()`, right before constructing the body), compute `fromChat` from `session_work.env_chat_key(os.environ)` + `session_work.chat_id(...)`; set it on the body only when non-helper and a real pane is present. Keep it out of `remote_args()` so cross-Mac delivery is unaffected (origin is Mac-scoped by construction).
2. **`dashboard/electron/main/show.js`**: extend `parseShowRequest()` to accept an optional `fromChat` field, validated against the same `/^[0-9a-f]{16}$/` shape `chat_tabs.js`'s `sanitize()` already uses; drop it silently if malformed rather than refusing the whole request.
3. **`dashboard/electron/main/chat_tabs.js`**: add a small exported lookup, e.g. `originOf(id, { listLocal } = {})` → `{ id, ticket, repo, title } | null`, built from the same raw `listLocalChats()` + the non-unknown check `sanitize()` already encodes (reuse, don't reimplement).
4. **`dashboard/electron/main/show_window.js`**: thread an injected `originOf` dependency through `createShowWindows()`; in `resolve()`/`show()`, when `req.fromChat` is present, call it and attach `item.origin` (or null); include `origin` in `remember()`'s stored request/history entry and in `publicItem()`'s output. Add a `jumpBack(webContents)` function that re-reads the *current* item's origin, re-validates liveness via `originOf` at call time, and on success calls an injected `focusChat(id)` dependency; add it to the returned object.
5. **`lib/marvin_session.py`**: add a `focus` subcommand (`--id`) that looks up the id in `session_work.list_chats()` and calls the existing `focus_chat()`; print the same `{"ok": ...}` JSON convention as `open`'s handler.
6. **`dashboard/electron/main/index.js`**: in `registerShowHandlers()`, wire `context()`/`createShowWindows()`'s new `originOf` to `chat_tabs.js`'s helper, wire a `focusChat` dependency that shells out to `marvin_session.py focus --id <id>` (same `execFile` pattern as `openMarvinSession`), and add `ipcMain.handle('show:jumpBack', (event) => showWindows.jumpBack(event.sender))`.
7. **`dashboard/electron/preload/index.js`**: add `jumpBack: () => ipcRenderer.invoke('show:jumpBack')` to `api.show`.
8. **`dashboard/src/components/ShowWindow.jsx`**: render `item.origin` in the header (label per the ticket/branch/repo fallback) with a "Jump back" button calling `api.jumpBack()`; on a refusal (chat closed since), show the existing `notice` pattern rather than a dead button lingering.
9. Run the full Python + dashboard suites (per the hard rule after the last two send-backs on this ticket) before committing, and confirm `gh issue view 1066 --comments` has no unaddressed denial feedback left outstanding.