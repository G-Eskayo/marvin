## North-star fit

**Reuses:** `config/wezterm/marvin.lua`'s `read_palette()` and `M.apply()` entry point (added by #1069, now closed/unblocked); the `helper_tabs_marvin.lua` require-and-merge pattern (marvin.lua:68) for adding a sibling Lua module without clobbering Gil's own `wezterm.lua` settings, the same non-destructive-append style already used for `config.font_dirs` (marvin.lua:57-59); and the font's pixel-grid constants already fixed in `design/fonts/src/build.py` (`P = 40` font units per pixel, `FontBuilder(1000, ...)` → 1000 units/em) and already alluded to in marvin.lua's own comment ("25 pt puts each font pixel on exactly two screen pixels on a Retina display"). No new store, no new file format, no new process — this is the first ticket to add `config.keys`/command-palette wiring to this repo, so that plumbing is genuinely new, but it rides the same `apply(config)` entry point everything else uses.

**Simplest sufficient approach:** the glass/solid toggle uses WezTerm's own `window:set_config_overrides()`, which is inherently scoped per GUI window — "several windows" is satisfied for free, with no module-level table to keep in sync. Crisp sizes are computed from one arithmetic rule (`size_pt * backing_scale` must be a multiple of 25, derived from `P/upm = 0.04`) rather than a hand-maintained size table, so Retina vs. non-Retina ("non-Retina screens") falls out of the same formula instead of needing special-casing.

**Resources:** no runtime cost beyond two small key/palette-entry handlers and the palette read #1069 already pays for; no disk, network, or background work.

**Phone-OS direction (north star 2):** neutral — a desktop terminal readability control, doesn't move this axis.

**North star 3 (more capable, not more passive):** yes — it hands Gil manual, always-available control over readability (glass/solid, crisp size) rather than deciding for him; this is explicitly the "escape hatch" for a recorded accessibility exception (30% unfocused glass over a white window), so it's corrective, not cosmetic.

**Checking the ticket's own stated fit:** accurate as far as it goes ("reuses what #1058 lists... smallest slice that works end to end"), but it doesn't mention that the *crisp-size math itself* also needs to be newly derived and exposed as data (it currently lives only as a comment + a Python build constant, not as something the Lua config can consult) — not a contradiction, just a gap I'm filling, documented above.

## Tests first

From the ticket's "How we'll try to break it":
1. **Toggle during a fade** — no focus-based glass fade (PRD story 29) exists in this repo yet (`window-focus-changed` isn't implemented anywhere); the glass value is static. To be robust to it landing later, mode is read back unambiguously as `window_background_opacity == 1.0` (solid) vs. anything else (glass) — glass values are always `< 1.0` per the palette (0.3/0.6), so a future fade step can never collide with "solid". Test: `is_solid(overrides)` returns `false` for `0.3` and `0.6`, `true` for `1.0`, and round-tripping `toggle_override` twice returns to the original glass opacity.
2. **Several windows** — `toggle_override`/`is_solid`/`step`/`crisp_sizes` are pure functions of their arguments with no module-level or global state; test by calling them with two independent override tables and asserting neither call affects the other's result.
3. **Non-Retina screens** — `crisp_sizes(scale, lo, hi)`: at `scale=2` steps by 12.5pt (`{12.5, 25, 37.5, 50}`); at `scale=1` steps by 25pt (`{25, 50, 75, 100}`).

Misuse the ticket's list didn't cover:
4. **Huge/malformed input** — `crisp_sizes` with reversed bounds (`lo > hi`) returns an empty list, not an error or infinite loop; with a huge range (e.g. `1..1000`) still returns promptly and bounded.
5. **Bad input** — `crisp_sizes`/`step` called with `scale = 0`, negative, or `nil` (WezTerm fails to report DPI) fall back to the reviewed default scale (2, Retina) instead of dividing by zero or erroring.
6. **A person's mistake** — `step(current, scale, dir, lo, hi)` where `current` isn't itself on the crisp grid (e.g. someone hand-set `font_size = 30`) snaps to the *nearest* crisp size in the requested direction, rather than erroring or overshooting.
7. **Overshoot/repeats** — `step` at the boundary (already at `hi` stepping up, or `lo` stepping down) clamps instead of going out of range; calling `step` repeatedly is idempotent at the boundary (no runaway growth).
8. **Dependency failing** — palette JSON missing/corrupt (mirrors existing `test_a_broken_palette_file_keeps_the_font_and_skips_the_colours`): `M.apply(config)` for the readability module must not error; the toggle still works (falls back to toggling against WezTerm's own current opacity vs. `1.0`) and the size keys still work (they never depended on the palette).
9. **Stale/bad state (a broken file)** — re-run the existing `test_a_broken_look_file_leaves_wezterm_working_on_its_own_settings` after wiring in the new module, plus a new case where only `readability.lua` itself is syntactically broken: wrap its `require` in its own `pcall` (same pattern already used for `helper_tabs_marvin`, marvin.lua:68) so a bug there doesn't also take down the font/colour parts of the look.
10. **Wrong permissions** — N/A: this feature touches no filesystem writes or installer step (pure in-memory WezTerm config), so there is nothing to test here; noting this explicitly rather than inventing a case.
11. **Keeps Gil's own bindings** — mirrors the existing `font_dirs`-append test: a fixture `wezterm.lua` that already sets `config.keys` with an unrelated binding keeps that binding after `require('marvin').apply(config)`, with our bindings appended alongside it.
12. **Command palette (AC3)** — `palette_entries()` returns exactly the 3 entries (toggle, size up, size down), each with a non-empty `brief` and a valid `action`, and they're the same action objects bound to the keys (so palette and keys can't drift); run for real through the installed WezTerm binary the same way the existing suite's `_wezterm()`-skip tests do.

All of 1–12 run against the real WezTerm Lua runtime the same way the existing suite does it (`wezterm --config-file ... ls-fonts` evaluating a script that `require`s the module and asserts + `wezterm.log_info`s, skipped via `_wezterm()` when WezTerm isn't installed) — a mock would hide real `wezterm.action`/`wezterm.json_parse` behavior, so no mocking of WezTerm itself.

## Decisions

<!-- marvin:decisions -->
### toggle-key: Which key toggles glass/solid for the focused window?
- [ ] A: CMD+SHIFT+G (G for glass)
- [ ] B: CMD+SHIFT+O (O for opacity)
- [ ] C: something else (text)

### size-keys: Should the crisp size keys replace WezTerm's default CMD+=/CMD+- (always crisp, no blurry option) or sit on new dedicated keys alongside the defaults (both crisp and WezTerm's normal blurry step stay available)?
- [ ] A: Replace the defaults — CMD+=/CMD+- always land on a crisp size
- [ ] B: New dedicated keys (e.g. CMD+SHIFT+=/CMD+SHIFT+-); leave CMD+=/CMD+- as WezTerm's normal step

## Task List

1. [ ] Add font-pixel-grid constants (`P = 40`, `upm = 1000`, matching `design/fonts/src/build.py`) and pure functions `crisp_sizes(scale, lo, hi)` / `step(current, scale, dir, lo, hi)` to a new `config/wezterm/readability.lua`.
2. [ ] Add pure functions `is_solid(overrides)` / `toggle_override(overrides, palette)` to the same module, with a safe fallback when `palette` is `nil`.
3. [ ] Add `palette_entries()` returning the 3 command-palette descriptors (toggle, size up, size down), sharing the same action objects used by the key bindings.
4. [ ] Add `M.apply(config, palette)` in `readability.lua`: appends the toggle + size-up/size-down bindings to `config.keys` (per the `toggle-key`/`size-keys` decisions above, once answered) without clearing any pre-existing entries, and registers the `augment-command-palette` handler backed by `palette_entries()`.
5. [ ] Wire `readability.lua` into `marvin.lua`'s `M.apply()`, inside its own `pcall` (same defensive pattern as `helper_tabs_marvin`, marvin.lua:68), passing the palette table already read by `read_palette()`.
6. [ ] Write `lib/tests/test_wezterm_readability.py` covering tests 1–12 above, following the existing real-WezTerm-with-skip pattern from `test_wezterm_look.py`.
7. [ ] Run the new test file plus the full existing `test_wezterm_look.py` (and the full repo suite, per the hand-merge/full-suite rule) before opening the PR.
8. [ ] Open the PR ("Closes #1073") carrying the Decisions section above; `marvin-show` the `marvin.lua`/`readability.lua` diff once the owner's key choices are known.