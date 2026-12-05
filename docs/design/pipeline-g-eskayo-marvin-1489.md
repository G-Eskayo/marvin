## North-star fit

**Reused patterns** (no new machinery invented where one already exists):
- `config/wezterm/marvin.lua:read_palette()` (`config/wezterm/marvin.lua:18-26`) already reads a palette JSON at a fixed path and extracts a `.terminal` sub-object at runtime — I re-point it at `config/palette/marvin.json` instead of writing a new WezTerm code-gen step.
- `lib/contrast.py` (`check()`/`ratio()`) already enforces the 7:1-pixel / 3:1-ui rule on any `{"levels","pairs"}` JSON; `lib/tests/test_wezterm_look.py:66-77` already calls `contrast.check(PALETTE)` — I extend that same pattern to the merged `marvin.json` instead of writing a second contrast checker.
- `lib/tests/test_no_hardcoded_home.py` is the repo's existing "forbid a pattern, with a frozen allowlist for what's already there" shape — the new hex-literal lint reuses that shape (frozen baseline + fail on anything outside it), but implemented as a Vitest check under `dashboard/test/` (see below) rather than a Python `lib/tests/` file.
- `.github/required-checks.json`'s `dashboard` check already runs the whole `npm test` (vitest) suite whenever anything under `dashboard/**` changes (`.github/run-check.sh`, `dashboard-tests` job in `.github/workflows/ci.yml`). Putting the hex-lint there means it's exercised on every PR that touches `dashboard/src`, for free — no change to `lib/affected_tests.py`'s file-name-matching selection needed. A Python version under `lib/tests/` would risk being skipped on PRs that only touch `dashboard/src/*.jsx`, since that selector matches on literal file-name references in source, not directory globs.
- Vite/Rollup (electron-vite) and Node's `fs.readFileSync`+`JSON.parse` already support reading JSON at both build time (Tailwind config, a Node script) and runtime (a React import) — no new build step, bundler plugin, or code-generation tool is needed to make `marvin.json` the "one source" for CSS vars and the Tailwind theme.

**Why this is the simplest sufficient approach:** the only genuinely new file is `config/palette/marvin.json` (plus its frozen hex-baseline fixture). Everything else is: point three existing readers (Tailwind config load, a tiny runtime var-setter, WezTerm's Lua) at it, and add one new check (hex lint) using the one new mechanism this ticket needs (a frozen baseline) rather than inventing a second one.

**Resource cost:** one new JSON file, one small Node bootstrap module, one small Tailwind-config read, one Vitest file, a handful of edits to existing Lua/CSS/JS files. No new dependency, no new CI job (reuses the existing `dashboard` and `rules`/python checks). Net token/compute cost is low; it removes a duplicate palette file (`wezterm.json`) and a second hand-maintained set of colours.

**Phone-OS direction:** tokens-first is explicitly this ticket's stated purpose ("every later dashboard ticket gets the look for free") — directly serves north star 2 by making the *next* UI changes cheaper, and north star 1 by refining toward one definition instead of many.

**More capable or more passive:** this is infrastructure Gil already decided the visual outcome of (2026-12-02); it doesn't change what Gil does, it removes a future source of drift/rework for whoever (human or agent) touches dashboard colours next. Net: more capable, not more passive — no human judgment is being replaced, only duplicate hand-maintenance.

**Correction to the ticket's own stated scope:** the Purpose section's "amber everywhere (stock blue goes)" is the *parent* ticket's full picture, but this ticket's own acceptance criteria pin the visible change to "the background, font and corners where a component already uses the theme" — so repainting the 222 existing `rounded-*` usages or Tailwind `blue-*`/`amber-*` utility classes across 50+ components is **out of scope for this slice**. I'm treating that AC line as authoritative over the looser Purpose prose.

## Investigation note (not a Gil decision, but worth flagging)

The two "today's" colours the AC names, dim label `#8d7a4e` (5.0:1) and number colour `#9c8758` (6.0:1), do not appear as literal strings anywhere in this repo's history (checked `git log --all -S` for both, and `git grep` on `main` and `design/celestial-navigation` — zero hits). They are almost certainly *rendered/sampled* values (e.g. a Tailwind opacity-reduced amber/gray utility composited over the dashboard's current `#0f1117` background), not literal source constants. Implementation will need to find the live styling rule that produces them (most likely in `HealthDashboard.jsx`/`MetricsPage.jsx`/`MetricsScorecard.jsx`, the Vitals-number/label area) by rendering the dashboard and sampling, then replace that rule's effective colour with an AAA-passing amber already proven in `config/palette/wezterm.json`'s "secondary text, ANSI bright black (AAA fix)" pair (`#b89235`), reused for the dashboard role too — one amber, not two.

## Tests to write first

From the ticket's acceptance criteria (no "How we'll try to break it" / Attacks section exists in this issue or its comments — there are no comments at all), plus the misuse cases the ticket omitted:

**Token file / generation (`config/palette/marvin.json`):**
1. `marvin.json` parses and has `colours`, `type`, `spacing` sections plus `contrast.py`-compatible `levels`/`pairs`.
2. `contrast.check(marvin.json)["ok"]` is `True` — every pair (terminal + dashboard) passes its required level (7:1 pixel for MARVIN-Term/mono text, 3:1 for UI parts) against `#000`.
3. No pair in `marvin.json` uses the old dashboard background `#0f1117` as its `bg` (the merge must re-target every pair at `#000`, not just add new ones).
4. Malformed `marvin.json` (missing `pairs`, a pair missing `fg`, a non-hex colour string) — `contrast.check` fails loudly (already covered generically by `lib/contrast.py`'s existing `check()`; add one assertion against the real file to catch a bad merge).
5. `config/palette/wezterm.json` no longer exists (folded in) — a stray leftover file would mean the "one place colours live" criterion is false.

**WezTerm (`config/wezterm/marvin.lua`, `lib/tests/test_wezterm_look.py`):**
6. `marvin.lua` reads `config/palette/marvin.json`'s `.terminal` section correctly (update existing `test_the_palette_and_glass_really_apply_in_wezterm`, `test_every_terminal_text_colour_is_a_checked_pair`, `test_the_glass_levels_are_the_ones_gil_chose` to the new path — these already exercise a real WezTerm binary when installed, so keep that real-collaborator coverage, don't mock it).
7. `test_a_broken_palette_file_keeps_the_font_and_skips_the_colours` — same adversarial case, now writing broken JSON to `marvin.json` instead of `wezterm.json`.
8. Missing `marvin.json` entirely (not just malformed) — WezTerm still starts with its own defaults (extend the existing "broken file" coverage to "absent file").

**Dashboard CSS vars / Tailwind (new):**
9. The runtime var-setter writes every `colours` entry from `marvin.json` onto `document.documentElement.style` as `--marvin-*` custom properties (a focused unit test on the setter function, not a full render).
10. Tailwind config's theme read of `marvin.json` fails loudly (throws at config-load) on a missing/malformed file rather than silently falling back to Tailwind defaults — a broken token file must not quietly ship the wrong look.
11. `theme.borderRadius.DEFAULT` resolves to `0` (square by default) while an explicit `rounded-lg`/`rounded-md` class elsewhere still resolves to Tailwind's normal values (no regression to the 222 existing explicit usages).

**Boot hand-off background:**
12. `boot.css`'s `--dash` value is `#000` (not `#0f1117`).
13. Electron's `BrowserWindow` `backgroundColor` in `dashboard/electron/main/index.js` is `#000` (hex-for-hex match, not `#000000`-vs-`#000` string drift — pick one canonical form and assert it).
14. Boot sequence still renders readably on `#000` (the other boot vars — amber/orange/red/green — still meet their existing contrast levels against the new, darker background; a pass that was fine against `#0f1117` isn't automatically fine against pure black).

**Hex lint (new, `dashboard/test/`):**
15. A file with a hex literal already in the frozen baseline passes.
16. A file with a brand-new hex literal (not in the baseline, anywhere in `dashboard/src`) fails with a clear file:line message — this is the lint's whole job; test it adversarially against a planted temp fixture, not just "it currently passes."
17. A hex literal inside an excluded path (`dashboard/src/vendor/**`, `dashboard/node_modules/**`) is ignored even if new.
18. Short-form hex (`#fff`) and both cases (`#ABC123` vs `#abc123`) are detected and matched against the baseline case-insensitively (don't let case variation bypass the lint).
19. A hex-like string inside a comment or a string literal that isn't actually CSS (e.g. a GitHub colour in a JSX prop vs. a code comment mentioning a colour) — decide once whether comments are scanned too; test whichever rule is chosen so it's enforced, not accidental.
20. Lint runs against the *whole* `dashboard/src` tree, not just changed files (a PR that doesn't touch the offending file but whose CI run would otherwise miss a pre-existing violation introduced by a bad merge — i.e. run full-tree every time, not diff-only).
21. Empty/missing baseline file — lint fails closed (treats every existing literal as "new") rather than silently passing everything.

**Dependency failures:**
22. `lib/contrast.py` itself raising on a pair (bad colour string) must fail the check, not get swallowed (already partly covered by existing `check()` behaviour — add a regression test tied to the merged file specifically).
23. WezTerm binary not installed on the CI runner — existing tests already `pytest.skip`; confirm that skip path still triggers correctly once the path changes (nothing silently reports "pass" when it actually skipped).

## Decisions

None needed. The visual design (pure black, MARVIN Term/Share Tech Mono, amber, flat, solid, boxy) was already decided and approved by Gil on 2026-12-02 per the parent ticket (#428), and this issue is labeled `ready-for-agent`. The remaining open points (where the two "today's" colours actually render, how the hex-lint baseline is maintained) are implementation-detail calls within this ticket's existing approved scope, not design choices — resolved above rather than punted.

## Task List

1. Create `config/palette/marvin.json`: merge `config/palette/wezterm.json`'s `levels`/`pairs`/`terminal` content, re-target every pair's `bg` from `#0f1117`/`#05040A` to `#000`, add `colours` (semantic roles: background, amber/accent, ok/green, error/red, orange, dashboard dim-label, dashboard number-colour — fixed to an AAA-passing amber such as `#b89235`), `type` (font family stack `"Share Tech Mono", ui-monospace, monospace`, with a comment/field marking it as the #1054 placeholder), and `spacing`/`radius` (`DEFAULT: 0`). Delete `config/palette/wezterm.json`.
2. Update `config/wezterm/marvin.lua`'s `read_palette()` to read `config/palette/marvin.json` and extract `.terminal`.
3. Update `lib/tests/test_wezterm_look.py`: change `PALETTE` to load `marvin.json`; update `test_a_broken_palette_file_keeps_the_font_and_skips_the_colours` to write to `marvin.json`; add the "missing file entirely" case.
4. Add `lib/tests/test_marvin_palette.py`: assert `contrast.check()` passes on the full merged file, assert no pair's `bg` is the old background, assert the two previously-failing dashboard roles now pass 7:1.
5. Locate the live dashboard element(s) currently rendering the dim-label/number-colour tones (render `MetricsPage`/`HealthDashboard`/`MetricsScorecard` or sample the running app) and repoint their styling at the new fixed amber token/CSS var.
6. Add a small runtime module (e.g. `dashboard/src/lib/apply_tokens.js`) that imports `config/palette/marvin.json` and writes each `colours` entry onto `document.documentElement.style` as `--marvin-<name>`; call it once at the top of `dashboard/src/main.jsx` before `ReactDOM.createRoot(...).render(...)`.
7. Update `dashboard/tailwind.config.js` to `readFileSync`+`JSON.parse` `config/palette/marvin.json` and build `theme.extend.colors`/`theme.extend.fontFamily` from it (or reference the `--marvin-*` vars), and set `theme.borderRadius.DEFAULT = '0'`.
8. Update `dashboard/src/index.css` / `boot.css`: `boot.css`'s `--dash` → `#000`; verify the other boot vars still clear their contrast levels against `#000` (adjust only if a test from item 14 fails).
9. Update `dashboard/electron/main/index.js`: `backgroundColor: '#000'`.
10. Import `@fontsource/share-tech-mono/400.css` once at the app root (`App.jsx` or `main.jsx`) instead of per-component, and set it as the dashboard's base `font-family` via the Tailwind theme/CSS var from step 7 (the "whole interface at once" placement already decided in #1054).
11. Write the hex-literal baseline: run a first draft of the lint script in "list" mode over `dashboard/src/**/*.{js,jsx,css}` (excluding `vendor/`) *after* steps 1–10 land, and freeze that output as `dashboard/test/fixtures/hex_baseline.json`.
12. Write `dashboard/scripts/check_hex_literals.mjs` (or inline helper) + `dashboard/test/hex_lint.test.js`: walk `dashboard/src`, extract hex literals, fail on any `(file, hex)` pair not in the frozen baseline; exclude `vendor/`; case-insensitive matching.
13. Run the full existing dashboard Vitest suite and the relevant `lib/tests/` suite locally to confirm no unrelated regression from the background/font/radius change (per AC: "no visible change beyond background, font, corners where a component already uses the theme").
14. Update any doc referencing `config/palette/wezterm.json` by name (e.g. comments in `lib/contrast.py`'s docstring reference `config/palette/*.json` generically — fine as is) so nothing points at a deleted file.