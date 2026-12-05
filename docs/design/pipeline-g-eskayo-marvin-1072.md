## North-star fit

**Reuses before adding anything:**
- `config/wezterm/marvin.lua`'s `M.apply(config)` (already installed on both Macs by #1069's guarded loader) — hyperlink/quick-select config is just more fields on the same `config` table, no new install step.
- `lib/wezterm_cli.py`'s pattern of injectable `run`/`start` callables for testability — mirrored in Lua as a pure decision function (`resolve_uri`) separated from the side-effecting spawn call.
- `lib/marvin_show.py`'s existing `build_request`/`check_path`/`repo_of_dir`/`deliver`/`deliver_remote` machinery — a ticket or file:line click just becomes a new `marvin-show` CLI flag (`--ticket`, `--line`), not a new transport. Bad/missing paths fall through to the *existing* `Refused("Not found...")` handling — no new error path needed for "a path that doesn't exist" or "paths with spaces".
- `dashboard/electron/main/index.js`'s `show:openInDocs` IPC round-trip (lines ~1362-1370: focus main window → send IPC → `App.jsx` navigates) — the exact precedent for "ticket opens in the dashboard, not a browser": a new `show:openTicket` IPC event copy-adapted from it, consumed by `App.jsx`'s already-built `openItem(repo, number, 'ticket')` (the Workshop item page, #863).
- `wezterm.default_hyperlink_rules()` — kept first in `config.hyperlink_rules`, with MARVIN's rules appended after. This is what makes "`#123` inside a URL" safe for free: WezTerm's own URL rule claims the span first, so the appended ticket rule never re-examines text already inside a matched `https://...#123` URL. No custom exclusion needed for that attack.
- `DocsExplorer.jsx:779`'s `scrollIntoView({block:'start', behavior:'smooth'})` anchor pattern — reused for jumping to a line in `FileView`'s code/text view.
- `lib/tests/test_wezterm_look.py`'s established trick (write a temp `wezterm.lua` that asserts and logs, then run the real `wezterm` binary non-interactively, e.g. `ls-fonts`) — reused to unit-test the new Lua regex/URI logic without a live GUI pane. This is very likely *why the previous 3 automated attempts failed verification*: hyperlink/quick-select behavior can't be observed by actually clicking in a GUI pane headlessly. Testing the pure Lua functions through this existing harness avoids that trap entirely.

**Simplest sufficient approach:** no new store, no new installer, no new protocol scheme beyond one internal `marvin://` URI consumed only by our own `open-uri` handler (which returns `true`/unhandled for anything else, so normal `https://` links are untouched). Ticket-opening skips the per-project "show window" machinery entirely (that's for files/PRs/pages) and goes straight to the main window's existing Workshop navigation — reusing, not duplicating, #863's item page.

**Spends tokens/resources:** the real new surface area is the file:line viewer (FileView has no line-numbered rendering today — confirmed by search, nothing to reuse) and the ticket IPC round-trip (new but copy-shaped from an existing one). Both are required by the acceptance criteria, not discretionary.

**Phone-OS direction:** incremental — one more "reach MARVIN from wherever you are" path (terminal → dashboard) consistent with north star 2's reachability aim.

**More capable, not more passive:** yes — it removes a manual copy/alt-tab/search step Gil currently repeats constantly ("Chats mention these constantly and each is a manual hunt today"); it doesn't do any judgment on his behalf.

---

## Decisions

<!-- marvin:decisions -->
### hexlen: How should the ticket-number hyperlink avoid hex colours?
- [ ] A: Exclude bare `#N` matches of exactly 6 or 8 digits (the standard `#RRGGBB`/`#RRGGBBAA` lengths — confirmed by a real example already in `config/palette/wezterm.json`: `"backdrop": "#808080"`). Tickets up to 5 digits (and 7, oddly) stay clickable, including every current 3-4 digit ticket (`#109`, `#402`, `#715`...). A hypothetical 6-digit ticket number (decades away) or a 3/4-digit all-numeral colour (none exist in the repo today) stays ambiguous either way.
- [ ] B: Something stricter/looser than A (say what)

### repoctx: Which repo does a bare `#N` (no `owner/repo` prefix) resolve against?
- [ ] A: The clicked pane's own working directory's git remote (same `repo_of_dir()`/`session_project()` resolution `marvin-show` already uses for files) — consistent with how files already resolve by cwd, and correct across Gil's many repos (finance-os, Seal Speak, portfolio, marvin...).
- [ ] B: Always MARVIN's own repo (`G-Eskayo/marvin`), regardless of which pane/repo you're in

---

## Tests to write first

From "How we'll try to break it":
1. `#123` immediately inside a URL fragment (e.g. `https://x.com/y#123`) is **not** separately turned into a ticket link — the URL itself is the only clickable span (tests rule ordering: defaults before MARVIN's rules).
2. `#123` that is part of a 6-digit or 8-digit all-numeral hex colour (e.g. `#808080`, `#12345678`) does **not** become a ticket link; a 3-5 digit bare ticket number still does.
3. `owner/repo#N` for a repo other than the current one opens that other repo's ticket (not the cwd's repo).
4. `file:line` where the path contains a space: only the space-free tail is matched and `marvin-show` reports "Not found" cleanly (via the existing `Refused` path) — no crash, no wrong file opened.
5. `file:line` where the file doesn't exist: same graceful `Refused("Not found...")`, exit code 2, nothing shown.

Misuse the ticket's list didn't name, added per the north-star testing rule:
6. Bad/empty/huge input: a line with thousands of candidate matches (e.g. `cat`-ing a huge minified JSON full of `#`-prefixed numeric keys) doesn't hang WezTerm — bound via the length-restricted alternation, not a catastrophic-backtracking pattern (verify no nested unbounded quantifiers).
7. Malformed `marvin://` URI (truncated, wrong scheme, garbage after the expected shape) is not-ours (`intercept=false`) and falls through, never crashes the handler.
8. Dependency failing: the dashboard isn't running when a hyperlink/ticket is clicked — `marvin-show`'s existing launch-and-retry (`deliver()`) kicks in unchanged; no new failure mode introduced by the ticket/`--line` path.
9. Repeats: clicking the same ticket twice in a row reuses the main window (no duplicate windows), matching existing `show:openInDocs` behavior.
10. Stale state: a `file:line` click where `line` is beyond the file's actual length — scrolls to the last line instead of throwing (FileView guard).
11. A person's mistake: `--ticket` and a file target both given to `marvin-show` on the CLI — refused with a clear message, not silently picking one.
12. Wrong permissions/machine: ticket click happens while the dashboard is on the *other* Mac — the existing `pick_mac`/`deliver_remote` path still routes it there (reused, not re-tested in depth, but one smoke test confirms `kind: 'ticket'` round-trips through `remote_args`).
13. Quick select: a palette hex colour and a real ticket number of the same digit-length both appear on one line — quick select still *offers* both as candidates (it's a copy aid, not a safety filter — confirm this is intentionally looser than the hyperlink rule, since over-matching here only costs an extra Tab press, never a wrong click).

Where a mock would hide the real contract: tests 1-2, 6-7, 10 run the **real** `wezterm` binary via the existing `test_wezterm_look.py`-style harness (temp config + `wezterm --config-file ... ls-fonts`) rather than re-implementing Rust-regex semantics in Python — a Python-regex stand-in could pass while the real WezTerm config fails to load or matches differently.

---

## Task List

1. **`config/wezterm/links.lua`** (new, required from `marvin.lua`'s `M.apply`): pure functions —
   - `M.rules(default_rules)` → `default_rules` (WezTerm's own, unchanged, first) followed by MARVIN's: owner/repo#N, bare #N (with the hex-length exclusion from Decision `hexlen`, `highlight` set to skip the consumed leading boundary char), and `path:line`.
   - `M.quick_select_patterns()` → ticket/PR number, this repo's `pipeline/<user>/<repo>#<ticket>` branch pattern, plus whatever WezTerm's own defaults don't already cover for commit SHAs (check `wezterm.default_quick_select_patterns()` first — likely already covers hashes; don't re-add if so).
   - `M.resolve_uri(uri, cwd)` → `{intercept, argv, cwd}` for a `marvin://ticket/...` or `marvin://file/...` URI, or `{intercept=false}` for anything else (http/https pass through untouched).
2. Wire `config.hyperlink_rules`, `config.quick_select_patterns`, and a `wezterm.on('open-uri', ...)` handler into `marvin.lua`'s `M.apply`: handler calls `links.resolve_uri`, and only when `intercept` is true calls `wezterm.background_child_process(argv, {cwd=...})` and returns `false`; otherwise returns `true` (WezTerm's default open-in-browser).
3. `lib/tests/test_wezterm_look.py` (or a new `test_wezterm_links.py` beside it, same REPO/_wezterm() helpers): the config-loading-trick tests for items 1, 2, 6, 7, 10 above, plus `resolve_uri` unit assertions run the same way.
4. `lib/marvin_show.py`: add `--ticket <N>` and `--line <N>` to the argparse; make `target` optional (`nargs='?'`) when `--ticket` is given; extend `build_request` to emit `{"kind": "ticket", "repo": ..., "number": ...}` (repo from `--repo` or `repo_of_dir(cwd)`, per Decision `repoctx`), and to add `"line"` onto `file`/`pr` bodies when `--line` is given; extend `remote_args` with the `ticket` case.
5. `lib/tests/test_marvin_show.py`: tests 4, 5, 8, 11, 12 above against `build_request`/`remote_args`/`main`.
6. `dashboard/electron/main/show.js`: `parseShowRequest` — new `kind: 'ticket'` branch (repo via `REPO_RE`, number a positive integer); optional `line` (positive integer) on `file`/`pr` kinds.
7. `dashboard/electron/main/show_window.js`: `createShowWindows` takes a new `openTicket(repo, number)` dependency; `resolve()` short-circuits `kind === 'ticket'` (no `projectFor`, no per-project window); `show()` delegates to `openTicket` for that kind instead of building a show window; `resolve()` passes `line` through into the `file`/`pr` item (no change needed in `publicItem`, it already spreads unknown fields).
8. `dashboard/electron/main/index.js`: in `registerShowHandlers()`, implement `openTicket` by copy-adapting the existing `show:openInDocs` block (show/focus `mainWindow`, send `'show:openTicket'` once loaded).
9. `dashboard/electron/preload/index.js`: add `onOpenTicket` under `window.api.show`, mirroring `onOpenInDocs`.
10. `dashboard/src/App.jsx`: subscribe to `window.api.show.onOpenTicket`, call the existing `openItem(repo, number, 'ticket')`.
11. `dashboard/src/components/FileView.jsx`: for `kind === 'code' | 'text'`, add a line-numbered render path (gutter + per-line `id`) and accept a `line` prop; `useEffect` scrolls the target line into view and highlights it, clamped to the file's actual length (test 10). `dashboard/src/components/ShowWindow.jsx` passes `item?.line` through to `FileView`.
12. `dashboard/test/show.test.js`, `show_window.test.js`, `show_window_view.test.jsx`, a `FileView` test: cover the new `ticket`/`line` request shapes, the `openTicket` delegation, and the line-scroll/highlight/clamp behavior.
13. Update `CONTEXT.md`'s chat-records area naming the `marvin://` URI scheme and the ticket-vs-file-show split (per the ticket's own "Docs" pointer), and add an ADR if the hex-length heuristic (Decision `hexlen`) is confirmed, since it's a real, non-obvious tradeoff future readers will otherwise rediscover from scratch.