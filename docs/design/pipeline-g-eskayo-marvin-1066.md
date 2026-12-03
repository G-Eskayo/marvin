I have enough to finalize. The prior draft's design holds up against current `main` exactly — no drift in any touched file. Both blockers (#1060, PR #1032) are now resolved, so this ticket is unblocked. No code has actually been written yet (checked every target test file — none of the new test cases exist).

## North-star fit

Reuses, before adding anything:
- `lib/session_work.py:chat_from_env` (confirmed at line 339) already has the exact pane/helper-tab validity check (`WEZTERM_PANE` digit check, `MARVIN_HELPER_TAB` guard) a new `origin_from_env` sibling needs — no new validation logic, just a thinner twin that returns `{mac, pane}` instead of a full chat record.
- `dashboard/electron/main/chat_tabs.js:createChatsReader` (confirmed) already returns `{macs: [{here, chats: [{id, mac, pane, canFocus, ticket, repo, ...}]}]}` for this Mac and read-only peers — matching an origin against it needs no new store or network call.
- `lib/marvin_session.py:focus_chat`/`_live_chats` (confirmed at lines 232, 261) is exactly "focus this Mac's pane by its record" — a `focus --id` subcommand wraps it, nothing new.
- `dashboard/electron/main/chat_tabs.js:createChatSender` (confirmed at line 127) is the exact shape — id lookup against `readChats()`, then shell out to a Python helper — a `createChatFocuser` mirrors it minus the main-window restriction (that restriction defended against *typed* text for #1067; raising a window carries no such risk).
- `dashboard/electron/main/show.js:parseShowRequest` and `show_window.js:resolve/show` (both read in full) are the existing pure-validator/factory pair; origin is one more optional, bounded field on the same `/show` body already relayed verbatim from `lib/marvin_show.py:build_request` through to `showWindows.show(body)` at `index.js:1446` — confirmed no other call site needs touching.
- Matches #1058's recorded Implementation Decision verbatim (confirmed live in `gh issue view 1058`): *"marvin show sends the requesting pane; the dashboard accepts it only when it matches a live chat, then shows 'from <ticket>' and a jump-back."*

Simplest sufficient shape: origin is two plain fields added to an existing POST body, matched against data the dashboard already polls every few seconds. No new persistence, no new daemon, no new store.

Cost: negligible — a few bytes on an already-tiny local POST, one more `readChats()` consumer (already memoized for peers), one tiny Python subprocess only on an actual jump-back click.

Phone-OS direction: incremental, desktop/WezTerm-only (PRD #1058 scopes cross-Mac focus out), but is exactly the "reachable from where you were shown something" wiring that direction needs.

User experience: more capable, not more passive — removes "which tab asked for this?" hunting (north star 3) without automating anything Gil would rather do himself.

## Design calls already answered by #1058 (no fresh owner decision needed)

- **Match key is (mac, pane) only**, not socket — `sanitize()` in `chat_tabs.js` (confirmed line 82) deliberately omits socket/tty from what the renderer/request layer sees, and PRD #1058 says "sends the requesting pane" (singular).
- **Other Mac**: origin matched against that Mac's read-only `/chats` entries, shown as text ("from #1066"), but `canFocus:false` there (confirmed in `sanitize`'s `live = here && !unknown`) — no jump-back button, consistent with #1058's explicit out-of-scope note.
- **No match** (forged pane, stale/closed pane, plain shell, helper tab, malformed origin) → `origin` simply absent; the show proceeds exactly as today. One fail-closed rule, applied uniformly.

## Tests to write first

**Python — `lib/tests/test_session_work_chats.py`** (new `origin_from_env`, mirrors `chat_from_env`'s check):
1. Valid chat-tab env → `{"mac": ..., "pane": int}`.
2. No `WEZTERM_PANE` (plain shell) → `None`.
3. `MARVIN_HELPER_TAB=1` with a digit pane → `None`.
4. Malformed `WEZTERM_PANE` (empty, `"abc"`, `"-1"`, absurdly long digit string) → `None`, never raises.

**Python — `lib/tests/test_marvin_show.py`** (extend):
5. Chat-tab env → `body["origin"]` present with mac+pane.
6. Plain-shell/helper env → no `"origin"` key at all.
7. `session_work` import/lookup raising → `main()` still completes the show, no origin.
8. `remote_args()` includes `--origin-mac`/`--origin-pane` when body has an origin, omits otherwise.
9. `main()` given explicit `--origin-mac`/`--origin-pane` (cross-Mac relay path) uses those over local env.
10. `--origin-pane` given a non-integer via argv → argparse rejects cleanly.

**JS — `dashboard/test/show.test.js`** (`parseShowRequest`, extend):
11. Well-formed `origin: {mac, pane}` kept.
12. No `origin` key → unaffected.
13. Malformed origin (not an object; missing `mac`/`pane`; `pane` string/float/negative/absurdly large; `mac` not a string/over length) → dropped silently, show still succeeds.
14. `{"origin":{"__proto__":{...}}}` → parsed origin is a fresh plain object, no pollution.

**JS — `dashboard/test/show_window.test.js`** (`createShowWindows`, extend `make()` with `readChats`/`focusChat` fakes):
15. Origin matches a live local chat → `item.origin = {ticket, repo, canFocus: true, chatId}`.
16. Origin matches nothing (forged pane, or one since closed) → no `item.origin`.
17. Origin matches the other Mac's chat (`here:false`) → `item.origin` present, `canFocus:false`.
18. No `origin` in the request → `item.origin` absent (regression guard on existing tests).
19. `readChats()` rejecting/throwing → show still succeeds, no origin.
20. Two shows racing for different projects/origins concurrently → each item keeps its own origin, never swapped.
21. `focusOrigin(webContents)`: no item shown → `{ok:false}`; no origin → `{ok:false}`; `canFocus:false` → `{ok:false}` without calling `focusChat`; `canFocus:true` → calls `focusChat(chatId)`, returns its result; window already closed → no crash.

**JS — `dashboard/test/chat_tabs.test.js`** (new `createChatFocuser`, mirrors existing `createChatSender` tests):
22. Real, `canFocus:true` local id → shells out correctly, resolves parsed JSON.
23. Id not in the current list → refused, no `run` call.
24. Id present but `canFocus:false` (other Mac's chat / `unknown`) → refused without calling `run`.
25. Non-string / empty / null id → refused without calling `readChats`/`run`.
26. `readChats()` throwing → refused gracefully.
27. Subprocess stdout isn't JSON / process errors → refused readably, no crash.
28. Two concurrent focus calls for different ids don't cross-talk.

**Python — `lib/tests/test_marvin_session.py`** (extend; new `find_by_id` + `focus` subcommand):
29. `find_by_id` returns the match, or `None` for empty list / no match.
30. `main(["focus", "--id", ...])` with a live match → calls `focus_chat`, prints `{"ok": true}`, exit 0.
31. `main(["focus", "--id", "nope"])` → `{"ok": false, ...}`, exit 1, never calls `focus_chat`.
32. `focus_chat` raising `wezterm_cli.WeztermError` → caught, `{"ok": false, ...}`, exit 1, no traceback.
33. Missing/empty `--id` → not-found path, no crash.
34. Two `focus` calls in a row for the same id both succeed independently.

**React — `dashboard/test/show_window_view.test.jsx`** (`ShowWindow`, extend):
35. `item.origin = {ticket: 1066, canFocus: true}` → header shows "from #1066" + jump-back control.
36. `item.origin = {repo: 'G-Eskayo/marvin', canFocus: false}` → origin text shown, no jump-back control.
37. No `item.origin` → no origin text, no jump-back control (today's rendering unchanged).

## Decisions
None. #1058's Implementation Decisions already answered the only open design question for this slice (quoted above, verified still live in the issue). Nothing here needs a fresh owner choice.

## Task List

1. `lib/session_work.py`: add `origin_from_env(env) -> dict | None` (mac + pane; reuses `_mac()` and `chat_from_env`'s pane/helper-tab validity check).
2. `lib/marvin_show.py`: capture origin from env in `main()` (guarded import, never blocks a show on failure); add hidden `--origin-mac`/`--origin-pane` CLI args; attach `body["origin"]`; forward origin through `remote_args()` for the cross-Mac relay path.
3. `dashboard/electron/main/show.js`: `parseShowRequest` whitelists and validates an optional `origin: {mac, pane}` (bounded length/type/range), dropping it silently when malformed.
4. `dashboard/electron/main/show_window.js`: accept `readChats`/`focusChat` deps (safe no-op defaults); `resolve()` returns parsed `req` too; `show()` matches `req.origin` against `readChats()` and attaches `item.origin` when found; add `focusOrigin(webContents)`.
5. `dashboard/electron/main/chat_tabs.js`: add `createChatFocuser({ readChats, run })`, mirroring `createChatSender` (id lookup + `canFocus` check, then shell out), minus the main-window restriction.
6. `lib/marvin_session.py`: add `find_by_id()` and a `focus --id <id>` CLI subcommand resolving against `_live_chats()`, calling the existing `focus_chat()`.
7. `dashboard/electron/main/index.js`: have `registerSessionHandlers()` return its `readChats` instance; pass it (plus a new `createChatFocuser`-backed `focusChat`) into `registerShowHandlers()`/`createShowWindows()`; add the `show:focusOrigin` IPC handler.
8. `dashboard/electron/preload/index.js`: expose `show.focusOrigin()`.
9. `dashboard/src/components/ShowWindow.jsx`: render "from #<ticket>" (or repo, when no ticket) next to the item tag when `item.origin` is present, and a jump-back button when `item.origin.canFocus`, wired to `api.focusOrigin()` with a notice on failure (same pattern as the existing history-strip `select` failure notice).
10. Minor CSS in `dashboard/src/components/show_window.css`, reusing existing `.show-btn`/`.show-tag`-style classes for the origin badge/button.
11. Write all 37 tests above, confirming each fails before its code change and passes after.
12. Run the full Python and dashboard suites (not just the new/touched files) before calling this done (per "full suites before a hand-merge"), and attach screenshots of the show-window header (with and without a jump-back) to the PR via `marvin-show`.