## North-star fit

**Reuses, before adding anything:**
- `lib/session_work.py`'s existing chat-tab plumbing (`_mac()`, the `WEZTERM_PANE`/`MARVIN_HELPER_TAB` validity check already written once in `chat_from_env()`, and `list_chats()`) — origin capture is a thin new `origin_from_env()` sibling, not a new concept.
- The dashboard's existing `readChats()` (`dashboard/electron/main/chat_tabs.js:createChatsReader`, wired in `registerSessionHandlers()`) already returns sanitized `{mac, pane, ticket, repo, branch, canFocus, id}` for every live chat on this Mac *and* read-only entries for the other Mac (via the webhook's already-live `GET /chats`, `dashboard/webhook-server/index.js:194`). Matching a show request's origin against that list needs no new store, no new network call — just one more consumer of the same reader instance.
- `lib/marvin_session.py:focus_chat()` and `_live_chats()` (built for #1063, "open session focuses the existing chat") is exactly "focus this Mac's chat tab by its record" — the jump-back reuses it verbatim via a new `focus` subcommand, not a new WezTerm-activation path.
- `dashboard/electron/main/chat_tabs.js:createChatSender` is the exact shape for "dashboard main process calls a Python helper by opaque chat id, after checking the sanitized list says it's allowed" — `createChatFocuser` mirrors it (same id lookup, same `run`/stdin-JSON convention), dropping only the `isMainWindow` restriction (which existed specifically to stop a *typed-into-a-prompt* risk for #1067 that doesn't apply to raising a window).
- This is exactly the implementation decision #1058 already recorded: *"marvin show sends the requesting pane; the dashboard accepts it only when it matches a live chat, then shows 'from <ticket>' and a jump-back."* Nothing here contradicts or reopens that decision.

**Why this is the simplest sufficient shape:** origin is two plain fields (mac, pane) added to the existing `/show` POST body, matched against data the dashboard already computes every few seconds for the Sessions list — no new persistence, no new polling, no new daemon.

**Cost:** a few extra bytes on an already-small local POST, one extra `readChats()` call per show (already memoized/cached for peers), and one new tiny Python subprocess call only when Gil actually clicks jump-back. Negligible.

**Phone-OS direction:** incremental — it's desktop/WezTerm-only (PRD #1058 explicitly scopes cross-Mac focus/send out), but it's the kind of "one system, reachable from anywhere you're shown something" wiring that direction needs.

**User experience:** more capable, not more passive — it removes "which tab asked for this?" hunting (north star 3, explicitly named in the ticket) without automating anything Gil would rather do himself.

## Design calls I'm making (no owner decision needed — the PRD already answered these)

- **Match key is (mac, pane) only**, not socket — the sanitized chat records the dashboard already exposes (`sanitize()` in `chat_tabs.js`) deliberately omit socket/tty ("stays in the main process"), and the PRD's own decision text says "sends the requesting pane" (singular). I will not widen that exposure just for this slice.
- **A show from the other Mac**: origin is matched against that Mac's read-only `/chats` entries (already fetched for the Sessions panel) and shown as text (e.g. "from #1066"), but `canFocus` is false there, so no jump-back button renders — consistent with #1058's explicit out-of-scope item ("focusing... chats on the other Mac... follow-up").
- **No match (forged pane, stale/closed pane, plain shell, helper tab, malformed origin)** → `origin` is simply absent from the item; the show proceeds exactly as it does today. This is the one fail-closed rule the ticket asks for, applied uniformly rather than special-cased per attack.

## Tests to write first

**Python — `lib/tests/test_session_work_chats.py`** (new `origin_from_env`, mirroring `chat_from_env`'s existing validity check):
1. A valid chat-tab env (`WEZTERM_PANE` digit, no `MARVIN_HELPER_TAB`) → `{"mac": ..., "pane": int}`.
2. No `WEZTERM_PANE` at all (plain shell) → `None`. *("a show from... a plain shell")*
3. `MARVIN_HELPER_TAB=1` even with a digit pane → `None`. *("a show from a helper")*
4. `WEZTERM_PANE` malformed: empty string, non-digit (`"abc"`, `"-1"`), and an absurdly long digit string → `None` (never raises, never returns a giant int). *(malformed/oversized pane)*

**Python — `lib/tests/test_marvin_show.py`** (extend):
5. Running with a chat-tab env → `body["origin"]` present with mac+pane.
6. Running with a plain-shell/helper env → no `"origin"` key in body at all. *("shows without a pane work as before")*
7. `session_work` import/lookup raising for any reason → `main()` still completes the show; body has no origin (never blocks a show on this feature's own failure, same philosophy as `session_work.handle()`).
8. `remote_args()` includes `--origin-mac`/`--origin-pane` when body has an origin, omits them otherwise.
9. `main()` invoked with explicit `--origin-mac`/`--origin-pane` (the cross-Mac relay path) uses those over whatever the local env happens to contain.
10. `--origin-pane` given a non-integer via argv → argparse rejects it (a person's mistake at the CLI, not a crash).

**JS — `dashboard/test/show.test.js`** (`parseShowRequest`, extend):
11. Well-formed `origin: {mac, pane}` is kept.
12. No `origin` key → request unaffected, no error.
13. Malformed origin — not an object, missing `mac`, missing `pane`, `pane` a string/float/negative, `pane` absurdly large (beyond a sane cap), `mac` not a string, `mac` over length — each dropped silently (request still succeeds without origin), never refuses the whole show. *(covers "forged or fake pane", "oversized or malformed pane fields")*
14. A junk/prototype-pollution-shaped body (`{"origin":{"__proto__":{...}}}`) → parsed origin is a fresh plain object with only `mac`/`pane`, no pollution.

**JS — `dashboard/test/show_window.test.js`** (`createShowWindows`, extend `make()` with `readChats`/`focusChat` fakes):
15. Origin matches a live local chat → `item.origin` has `{ticket, repo, canFocus: true, chatId}`.
16. Origin doesn't match anything in the chats list (forged pane number, or a pane that's since closed and dropped from the live list) → no `item.origin`. *("a forged pane id" / "a pane that closed since")*
17. Origin matches a chat reported for the other Mac (`here: false`) → `item.origin` present with `canFocus: false`. *("a show from the other Mac")*
18. No `origin` in the request at all → `item.origin` absent, behaves exactly as the pre-existing tests expect (regression guard).
19. `readChats()` rejecting/throwing → show still succeeds, just without origin.
20. Two shows racing for different projects/origins concurrently → each item ends up with its own correct origin, never swapped.
21. `focusOrigin(webContents)`: no item shown yet → `{ok:false}`; item has no origin → `{ok:false}`; `canFocus:false` → `{ok:false}` without calling `focusChat`; `canFocus:true` → calls `focusChat(chatId)` and returns its result; window already closed → no crash.

**JS — `dashboard/test/chat_tabs.test.js`** (new `createChatFocuser`, mirroring the `createChatSender` tests already there):
22. A real, `canFocus:true` local id → shells out with the right args, resolves the parsed JSON.
23. An id not present in the current list → refused without calling `run`.
24. An id present but `canFocus:false` (the other Mac's chat, or `unknown`) → refused without calling `run`, even though the id itself is "real". *(defends against a client replaying a peer's id)*
25. Non-string / empty / null id → refused without calling `readChats`/`run`. *(bad/empty input)*
26. `readChats()` throwing → refused gracefully.
27. The Python process's stdout isn't JSON / the process errors → refused with a readable reason, no crash.
28. Two concurrent focus calls for different ids don't cross-talk (no shared mutable state).

**Python — `lib/tests/test_marvin_session.py`** (extend; new `find_by_id` + `focus` subcommand):
29. `find_by_id` returns the matching record, or `None` for an empty list / no match.
30. `main(["focus", "--id", ...])` with a matching live local chat → calls `focus_chat`, prints `{"ok": true}`, exit 0.
31. `main(["focus", "--id", "nope"])` → prints `{"ok": false, ...}`, exit 1, never calls `focus_chat`. *("stale" — closed since)*
32. `focus_chat` raising `wezterm_cli.WeztermError` (pane gone a moment ago) → caught, `{"ok": false, ...}`, exit 1, no traceback. *(dependency — WezTerm — failing)*
33. Missing/empty `--id` → same not-found path, no crash. *(a person's mistake)*
34. Calling `focus` twice in a row for the same id both succeed independently. *(repeats)*

**React — `dashboard/test/show_window_view.test.jsx`** (`ShowWindow`, extend):
35. `item.origin = {ticket: 1066, canFocus: true}` → header shows "from #1066" and a jump-back control is present.
36. `item.origin = {repo: 'G-Eskayo/marvin', canFocus: false}` (other Mac) → origin text shown, no jump-back control.
37. No `item.origin` → no origin text, no jump-back control (today's rendering unchanged).

## Decisions
None — the owner already answered the open design question for this slice in #1058's Implementation Decisions ("marvin show sends the requesting pane; the dashboard accepts it only when it matches a live chat, then shows 'from <ticket>' and a jump-back"). Nothing here needs a fresh choice.

## Task List

1. `lib/session_work.py`: add `origin_from_env(env) -> dict | None` (mac + pane; reuses `_mac()` and the pane/helper-tab validity check already written for `chat_from_env`).
2. `lib/marvin_show.py`: capture origin from env (guarded import, never blocks a show on failure); add hidden `--origin-mac`/`--origin-pane` CLI args; attach `body["origin"]`; forward origin through `remote_args()` for the cross-Mac relay path.
3. `dashboard/electron/main/show.js`: `parseShowRequest` whitelists and validates an optional `origin: {mac, pane}` (bounded length/type/range), dropping it silently when malformed.
4. `dashboard/electron/main/show_window.js`: accept `readChats`/`focusChat` deps (safe no-op defaults); `resolve()` returns the parsed `req` too; `show()` matches `req.origin` against `readChats()` and attaches `item.origin` when found; add `focusOrigin(webContents)`.
5. `dashboard/electron/main/chat_tabs.js`: add `createChatFocuser({ readChats, run })`, mirroring `createChatSender` (id lookup + `canFocus` check, then shells out), minus the main-window restriction.
6. `lib/marvin_session.py`: add `find_by_id()` and a `focus --id <id>` CLI subcommand that resolves against `_live_chats()` and calls the existing `focus_chat()`.
7. `dashboard/electron/main/index.js`: have `registerSessionHandlers()` return its `readChats` instance; pass it (and a new `createChatFocuser`-backed `focusChat`) into `registerShowHandlers()`/`createShowWindows()`; add the `show:focusOrigin` IPC handler.
8. `dashboard/electron/preload/index.js`: expose `show.focusOrigin()`.
9. `dashboard/src/components/ShowWindow.jsx`: render "from #<ticket>" (or repo, when no ticket) next to the item tag when `item.origin` is present, and a jump-back button when `item.origin.canFocus`, wired to `api.focusOrigin()` with a notice on failure (same pattern as the existing history-strip `select` failure notice).
10. Minor CSS in `dashboard/src/components/show_window.css` reusing existing `.show-btn`/`.show-tag`-style classes for the new origin badge/button — no new design system needed.
11. Write all tests listed above, confirming each one fails before its code change and passes after.
12. Run the full Python and dashboard suites (not just the new files) before calling this done, per the "full suites before a hand-merge" rule, and take screenshots of the show window header (with and without a jump-back) to attach to the PR.