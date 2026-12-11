## North-star fit

Reuses the existing module-loading pattern already in `config/wezterm/`: `helper_tabs_marvin.lua` and `tab_marquee.lua` are already separate files, `require`d by `marvin.lua`'s `M.apply` (marvin.lua:181) — I'm extending that same `require('modname')` + `package.path` mechanism (already set up cross-platform by `lib/wezterm_look.py:19,25-29`, `LUA_DIR`/`loader()`) to the rest of `M.apply`'s body, rather than inventing a new loading scheme. No new behaviour is added — it's a pure restructure (north star 1: same capability, fewer future tokens spent on conflict repair). It directly removes the top conflict hotspot named in PRD #1676 (north star 1) and makes the four still-draft WezTerm feature PRs (#1586 links, #1587 keys, #1588 status line, #1589 command palette) each able to land as "one new file + one list line" instead of re-touching a shared function body (north star 4: cheaper to add WezTerm features). Runs wherever WezTerm config loads (every Mac, and Linux per #1661) — there's no machine-specific work here, it's a repo-only change. Leaves the user more capable only indirectly (fewer conflicts for MARVIN to repair on his behalf); it doesn't touch anything Gil interacts with directly, so "more capable vs. more passive" doesn't really apply to this ticket.

**Existing pattern reused:** `config/wezterm/marvin.lua`'s own `require('helper_tabs_marvin')` call (line 181) and `lib/wezterm_look.py`'s `LUA_DIR`/`package.path` installer mechanism (lines 19, 25-29) — both already OS-agnostic, so acceptance item "Linux install path" needs no new code, just not breaking that mechanism.

No owner decision is needed — the module boundaries (which code is "look" vs. "tab bar") fall out directly from the ticket's own feature list and the current file's structure; I'm not introducing a design choice Gil would need to weigh in on.

## Design

Split `config/wezterm/marvin.lua`'s single `M.apply(config)` (currently lines 138-183) into two self-contained modules, matching the two features that exist today (the other four named features — status line, keys, command palette, links — are still unmerged draft PRs and out of scope; this ticket only has to make room for them):

- **`config/wezterm/look.lua`** — everything currently in `marvin.lua` lines 10-164: `read_palette`, `glass`, `smoothstep`, `M.colors`, `M.fade_steps`, `M.TAB_FONT_SIZE`, `M.frame_font`, `M.frame`, `M.glass_settings`, `M.focus_handler`, and an `M.apply(config)` holding today's palette/font/decorations/glass-fade/scrollback block (lines 139-164). Gets its own `M.NAME = 'look'`.
- **`config/wezterm/tab_bar.lua`** — today's tab-bar block (lines 166-181): `use_fancy_tab_bar`, `tab_max_width`, `status_update_interval`, the blinking `update-status` handler, and `require('helper_tabs_marvin')`. `M.NAME = 'tab_bar'`.

`config/wezterm/marvin.lua` becomes the orchestrator only:
- `M.MODULES = { require('look'), require('tab_bar') }` — order matches today's code (look's config fields were set before tab bar's).
- `M.apply(config)` loops the list, `pcall`s each module's `.apply(config)`, and `wezterm.log_error`s (naming the module) on failure instead of aborting — so one broken module never stops the rest, closing the gap in today's single outer `pcall` (which currently drops *everything* on any error).
- Re-exports `M.colors`, `M.fade_steps`, `M.frame`, `M.glass_settings`, `M.focus_handler`, `M.TAB_FONT_SIZE`, `M.frame_font` from `look.lua` so every existing test's `require('marvin').<fn>` call keeps working unchanged — this is what makes "existing tests pass unchanged" and "rendered config identical" true without touching the test file's existing assertions.

## Tests to write first

All added to `lib/tests/test_wezterm_look.py` (existing tests in that file stay untouched — their continuing to pass *is* the "rendered config identical before/after" proof), using the existing `_lua(tmp_path, body)` real-WezTerm harness:

1. **Order dependence** — `test_the_module_list_matches_todays_order`: assert `M.MODULES[1].NAME == 'look'` and `M.MODULES[2].NAME == 'tab_bar'` (today's physical order), so an accidental reorder is caught even though no real dependency exists yet.
2. **A module failing to load** — `test_a_broken_module_does_not_stop_the_others_and_is_logged`: splice `M.MODULES = { {NAME='broken', apply=function() error('boom') end}, require('tab_bar') }`, call `M.apply(config)`, assert `config.use_fancy_tab_bar == false` still landed and the process's stdout/stderr contains the module name and error.
3. **Person's mistake: malformed module** — `test_a_module_missing_apply_does_not_stop_the_others`: splice a module table with no `.apply` field ahead of `tab_bar`; assert `tab_bar`'s fields still land (covers `mod.apply` being `nil`, caught by the same `pcall`).
4. **Two parallel features, no shared lines** — `test_two_independent_modules_only_touch_their_own_config_keys`: splice two trivial fake modules that each set one distinct config key, assert both land regardless of order — demonstrating the list mechanism lets two sibling tickets each add one module + one list line without editing each other's code.
5. **Empty/malformed input** — `test_an_empty_module_list_still_returns_the_config`: `M.MODULES = {}`, assert `M.apply(config)` returns `config` unchanged and doesn't error.
6. **Linux path** — no new runtime test (can't run Linux here); verified by inspection that `look.lua`/`tab_bar.lua` are discovered purely through the existing `package.path`/`require('modname')` mechanism already proven OS-agnostic by `lib/wezterm_look.py`'s installer, with no new Darwin-specific path added.
7. **Regression** — run the full existing `test_wezterm_look.py` suite (font fallback, broken palette, broken look file, glass fade, marquee, tab bar redraw interval tests) against the refactor and confirm every one still passes with no edits to their bodies.

No test for repeats/concurrency/wrong permissions/stale state: this is a static config loader with no persistent state, no new I/O, and runs once per WezTerm startup — those categories don't apply beyond what's already covered above and by the existing palette/font-failure tests.

## Task List

1. Create `config/wezterm/look.lua`: move `read_palette`, `glass`, `smoothstep`, `M.colors`, `M.fade_steps`, `M.TAB_FONT_SIZE`, `M.frame_font`, `M.frame`, `M.glass_settings`, `M.focus_handler` from `marvin.lua`, add `M.NAME = 'look'` and `M.apply(config)` with today's palette/font/decorations/glass-fade/scrollback block.
2. Create `config/wezterm/tab_bar.lua`: move the tab-bar block (`use_fancy_tab_bar`, `tab_max_width`, `status_update_interval`, `update-status` handler, `require('helper_tabs_marvin')`) from `marvin.lua`, add `M.NAME = 'tab_bar'` and `M.apply(config)`.
3. Rewrite `config/wezterm/marvin.lua` as the orchestrator: re-export the `look.lua` functions tests rely on, declare `M.MODULES = { require('look'), require('tab_bar') }`, and implement `M.apply(config)` as a `pcall`-per-module loop that logs (via `wezterm.log_error`) and continues on failure.
4. Add the five new tests (order, broken module, malformed module, two independent modules, empty list) to `lib/tests/test_wezterm_look.py`.
5. Run the full existing `test_wezterm_look.py` suite plus the five new tests against the refactor; confirm no existing test needed a change and all pass.
6. Verify the module list's order/shape by eye against `helper_tabs_marvin.lua`/`tab_marquee.lua`'s untouched `require` chain, to confirm nothing else in the repo (`lib/marvin_hooks.py`, `lib/wezterm_look.py`) needed a change — only `config/wezterm/*` and the one test file.