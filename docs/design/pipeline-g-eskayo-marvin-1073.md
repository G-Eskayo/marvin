## North-star fit

**Reuses before adding anything:** `config/wezterm/marvin.lua`'s `M.colors(t, alpha)` (marvin.lua:32-47) — the one function that already ties `window_background_opacity` and the tab-bar's rgba backgrounds together — so "solid" sets both consistently instead of leaving the tab bar translucent while the pane goes opaque (a real bug in the previous attempt at this ticket, see below); `read_palette()` (marvin.lua:18-26) for `t.glass_focused`; the `require(...)` wrapped in its own `pcall`, same defensive pattern as `helper_tabs_marvin` (marvin.lua:68), for the new module; and the font's pixel-grid constants already fixed in `design/fonts/src/build.py` (`P = 40` font units/pixel, `FontBuilder(1000, ...)` → 1000 units/em) and already alluded to in marvin.lua's own comment ("25 pt puts each font pixel on exactly two screen pixels on a Retina display"). No new store, no new file, no new process beyond one sibling Lua module — `config.keys`/command-palette wiring is genuinely new (nothing in the repo registers `augment-command-palette` or `config.keys` today), but it rides the same `M.apply(config)` entry point everything else uses.

**Simplest sufficient approach:** per-window state lives entirely in WezTerm's own `window:get_config_overrides()`/`set_config_overrides()` — no module-level table, so "several windows" is free. Crisp sizes come from one formula derived from the pixel-grid constants (`font_size_pt * scale * (P/UPM)` must be a positive integer — verified by hand: at `font_size=25, scale=2` this is `25*2*0.04 = 2`, matching marvin.lua's own comment exactly), not a hand-maintained size table, so Retina vs. non-Retina falls out of one parameter.

**Resources:** zero runtime cost beyond two small handlers and the palette read #1069 already pays for; no disk, network, background work, or installer step (pure in-memory WezTerm config — nothing to install per Mac).

**Phone-OS direction (north star 2):** neutral — desktop terminal readability, doesn't move this axis.

**North star 3 (more capable, not more passive):** yes — hands Gil manual, always-available control rather than deciding for him. This is explicitly the recorded escape hatch for the 30% unfocused glass exception in `config/palette/wezterm.json` (two `"exception"` entries name `#1073` by number), so it's corrective, not cosmetic.

**Checking the ticket's own stated fit:** accurate, but incomplete in one way worth flagging: it names "the wezterm wrapper" and "existing dashboard data" among reused things from #1058 — neither is actually relevant to a pure-Lua, in-process WezTerm key binding (no `wezterm cli` call, no dashboard data). The parts that *do* apply (`marvin.lua`'s palette/colours plumbing, the `pcall`-wrapped-require pattern) are the ones above.

**Why not build on #1070 (the glass-fade ticket):** #1073 is blocked only by #1069 (merged). #1070 (focus-based fade between 30%/60%) is a sibling ticket under the same PRD, still an **open draft PR (#1541) with unresolved code-review findings** — it is not merged, and `window-focus-changed`/the fade loop do not exist anywhere in this repo today. Building against it would mean building on code that doesn't exist on `main`. Instead the toggle is designed so it is forward-compatible once #1070 does land: "solid" is defined as `window_background_opacity == 1.0`, a value the palette's glass levels (0.3/0.6) can never produce, so a future fade step can never be mistaken for solid, and vice versa. (Whether #1070's fade handler itself checks `is_solid` before overwriting overrides is #1070's responsibility, not this ticket's — noted as a limitation below, not solved here.)

**A concrete bug this plan avoids repeating:** a previous, abandoned attempt at this ticket (branch `backup/pipeline/g-eskayo/marvin#1073-20261203`, never opened as a PR — the ticket's own comments show it was released after "mixed" verdict, 3 iterations) built `toggle_override(overrides, palette)` touching only `window_background_opacity`, never `colors`. Since the tab bar's translucency comes from a literal `rgba(...)` alpha channel in `config.colors.tab_bar.background` — independent of `window_background_opacity` — toggling to "solid" under that design would leave the tab bar visibly translucent while the pane went opaque. It also had each action (`_toggle_action`, `_size_up_action`, `_size_down_action`) call `set_config_overrides` with only its own field, which **clobbers whatever the other action had already set** (toggle solid, then resize, silently un-toggles back to glass). This plan fixes both: every override write reads the current overrides table first, copies it, and only updates the field(s) that action owns.

## Tests first

From the ticket's "How we'll try to break it":

1. **Toggle during a fade** — no live fade exists on `main` (see above), so this is tested as: start from an overrides table that already has a non-default, non-1.0 opacity (e.g. `0.45`, standing in for a mid-fade value a future handler might leave behind) and assert `toggle` still flips it to solid (`1.0`, with `colors` solid too), and toggling again restores glass. Also assert `is_solid` is `false` for every value `< 1.0` including `0.3` and `0.6` (the palette's two defined glass levels) and `true` only for exactly `1.0`.
2. **Several windows** — `is_solid`, `toggle`, `crisp_sizes`, `step` are pure functions of their arguments, no module-level or global state; call each twice with two independent override tables and assert neither call's result leaks into the other.
3. **Non-Retina screens** — `crisp_sizes(scale, lo, hi)`: at `scale=2` (Retina) steps of 12.5pt (`{12.5, 25, 37.5, ...}`); at `scale=1` (non-Retina) steps of 25pt (`{25, 50, 75, ...}`); assert `25` (today's shipped size) appears in both lists, since it must stay crisp everywhere.

Misuse the ticket's list didn't cover:

4. **Huge/malformed input** — `crisp_sizes` with `lo > hi` returns `{}`, not an error; with a huge range (`1..1000`) still returns promptly and bounded (no runaway loop).
5. **Bad input** — `crisp_sizes`/`step` called with `scale = 0`, negative, or `nil` fall back to the reviewed default (`scale = 2`, Retina) instead of dividing by zero.
6. **A person's mistake** — `step(current, scale, dir, lo, hi)` where `current` is off-grid (e.g. someone hand-edits `font_size = 30`) snaps to the nearest crisp size in the requested direction, not past it and not erroring.
7. **Repeats / overshoot** — `step` at the boundary (already at `hi` stepping up, or `lo` stepping down) clamps; repeated calls at the boundary are idempotent.
8. **A dependency failing** — mirrors the existing `test_a_broken_palette_file_keeps_the_font_and_skips_the_colours`: with a corrupt palette file, `M.apply(config)` must not error, and the toggle/size keys must still register (they fall back to the hard default `0.6`/`25`, never depend on a readable palette to exist at all).
9. **Stale/bad state (a broken file)** — a new case where `readability.lua` itself is syntactically broken: because its `require` is wrapped in its own `pcall` (mirroring `helper_tabs_marvin`, marvin.lua:68), a bug there must not also break the font/colour parts of the look (re-run `test_a_broken_look_file_leaves_wezterm_working_on_its_own_settings`-style check against this module specifically).
10. **A person's existing bindings** — a fixture `wezterm.lua` that already sets `config.keys` with an unrelated binding keeps that binding after `require('marvin').apply(config)` runs (mirrors the existing `font_dirs`-append test).
11. **The clobber bug above, made explicit** — toggle to solid, then call a size-step action, then assert `window_background_opacity` is still `1.0` (size didn't silently un-toggle); and the reverse order (resize, then toggle, then assert the resized `font_size` survived).
12. **Command palette (AC3)** — the registered `augment-command-palette` handler returns exactly 3 entries (toggle, size up, size down), each with a non-empty `brief`, and each one's `action` is the *same* callback object bound to the matching key (so palette and keys can never drift apart).
13. **Wrong permissions** — N/A: no filesystem writes, no installer step; noted explicitly rather than invented.

All of 1–12 run against the real WezTerm Lua runtime the same way `test_wezterm_look.py` already does (`wezterm --config-file ... ls-fonts`/a script asserting + `wezterm.log_info`, skipped via the existing `_wezterm()` helper when WezTerm isn't installed) — no mocking of `wezterm` itself, and the pure functions (`crisp_sizes`, `step`, `is_solid`) are exercised through that same real runtime rather than re-implemented in the Python test (the exact mistake #1070's code review caught in a sibling ticket: a test that checks a copy of the formula instead of the shipped code).

## Decisions

<!-- marvin:decisions -->
### toggle-key: Which key toggles glass/solid for the focused window?
- [ ] A: CMD+SHIFT+G (G for glass)
- [ ] B: CMD+SHIFT+O (O for opacity)
- [ ] C: something else (text)

### size-keys: Should the crisp size keys replace WezTerm's default CMD+=/CMD+- (so the defaults always land crisp), or sit on new dedicated keys alongside the defaults (leaving WezTerm's normal, non-crisp step available too)?
- [ ] A: Replace the defaults
- [ ] B: New dedicated keys (e.g. CMD+SHIFT+=/CMD+SHIFT+-), defaults unchanged

## Task List

1. [ ] Add `config/wezterm/readability.lua`: font-pixel-grid constants (`P = 40`, `UPM = 1000`, matching `design/fonts/src/build.py`) and pure functions `crisp_sizes(scale, lo, hi)` / `step(current, scale, dir, lo, hi)`.
2. [ ] Add `is_solid(overrides)` / `toggle(overrides, t)` to the same module — `toggle` takes the palette's `t` table (as read by `marvin.lua`'s `read_palette()`) and calls `marvin.lua`'s exported `M.colors(t, alpha)` for the colours half, so opacity and tab-bar colour always move together; both read-merge-write the existing overrides table rather than replacing it.
3. [ ] Add `size_step(overrides, window, dir, lo, hi)` using a correct DPI read (`(window:get_dimensions().dpi or 96) / 96` for `scale`, not the broken `dpi_by_screen`-truthiness check from the abandoned attempt), merged into overrides the same read-merge-write way.
4. [ ] Add `palette_entries()` returning the 3 command-palette descriptors (toggle, size up, size down), each binding the *same* action object used by the key bindings.
5. [ ] Export `M.colors` from `marvin.lua` for `readability.lua` to call (it's currently local-only on the `M` table already returned, so this is exposing an existing function, not adding one).
6. [ ] Add `M.apply(config, t)` in `readability.lua`: appends the toggle + size-up/size-down bindings to `config.keys` per the `toggle-key`/`size-keys` decisions above (without clearing pre-existing entries) and registers the `augment-command-palette` handler.
7. [ ] Wire `readability.lua` into `marvin.lua`'s `M.apply()`, inside its own `pcall` (same pattern as `helper_tabs_marvin`, marvin.lua:68), passing the palette table already read by `read_palette()`; keep the font/colour parts of `M.apply` working even if this `require` throws.
8. [ ] Write `lib/tests/test_wezterm_readability.py` covering tests 1–12 above, following `test_wezterm_look.py`'s existing real-WezTerm-with-skip pattern; include the explicit clobber-prevention test (case 11).
9. [ ] Run the new test file, the full existing `test_wezterm_look.py`, and the full repo suite (hand-merge/full-suite rule) before opening the PR.
10. [ ] Open the PR ("Closes #1073") carrying the Decisions section above; `marvin-show` the `marvin.lua`/`readability.lua` diff.