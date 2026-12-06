## North-star fit

**Reuses before adding anything new:**
- `lib/contrast.py` + its glob-based test `lib/tests/test_contrast.py::test_every_marvin_palette_meets_the_rule` — already checks *every* `config/palette/*.json` against the AA/AAA rule. Dropping `marvin.json` into that folder gets it checked for free; zero test changes needed.
- `config/palette/wezterm.json`'s existing shape (`levels`, `pairs`, `terminal`) and `config/wezterm/marvin.lua`'s `read_palette()` runtime-JSON-read pattern — reused wholesale, just repointed at the merged file.
- Tailwind's own `theme.extend` mechanism and its preflight (`html`'s `font-family` comes from `theme('fontFamily.sans')`, `rounded-*` from `theme('borderRadius')`) — lets one config edit cascade app-wide with zero component edits, instead of touching the 54 files that use `rounded-*` or every component's font.
- The existing "DO NOT EDIT / generated" comment convention (25 files already use it, e.g. `lib/generated_paths.py`, `brain-map/enrichment.json`) — reused as a doc-comment guard, not a new mechanism.
- `electron/*` already has one pattern for "main process reads a file, exposes a value" (the `ipcMain.handle` family in `index.js`) — but that's async and would flash the old background before paint, so for this single boot-critical value I use a plain synchronous Node read shared by the three Electron entry points instead (see below), not IPC.

**Simplest sufficient approach:** no new generated/checked-in artifact and no new build step. `marvin.json` is read at the three points that need it, each in the way that point already reads config:
- Tailwind config (Node, already ESM) → `fs.readFileSync` directly, maps into `theme.extend`.
- WezTerm Lua (already does `io.open` + `wezterm.json_parse`) → same call, new filename.
- Dashboard renderer → one tiny module imported once at app start, sets `--marvin-*` CSS custom properties on `documentElement` from the same JSON (requires widening `electron.vite.config.js`'s dev-server `fs.allow` by one entry; production builds resolve the import at bundle time regardless).
- Electron windows (`index.js`, `show_window.js`, `mockup_window.js`) → one shared synchronous helper, same JSON, with a hardcoded `#000000` fallback only if the read fails (logged), since this runs on every app launch and must not crash the window.

This avoids inventing a generator script, a second checked-in theme file, or new CI wiring.

**Where it spends/saves:** spends a few small, surgical diffs (two already-themed CSS files, three Electron files, one Tailwind config, one new JSON, one new vitest file); saves everywhere downstream — every future dashboard-ux ticket inherits the look instead of re-deriving colors, and the "square corners" and "MARVIN Term" changes land as two single-point config edits instead of N component edits.

**More capable or more passive:** this is infra for Gil's own visual direction he already chose (rendered options, 2026-12-02); it leaves future tickets free to build features instead of relighting the UI each time — compounding leverage, not automation of judgment Gil should keep.

**Scope call (not a Decision — mechanical, not aesthetic):** the AC's "no visible change beyond background, font and corners **where a component already uses the theme**" is read as: *corners* and *font* are genuinely dashboard-wide (Tailwind theme cascade — unavoidable and explicitly asked for: "square corners by default," "MARVIN Term everywhere"); *background* changes only where a component already pulls from the celestial-navigation tokens (`.boot-root`, `.show-root`) plus the literal hand-off chain (Electron `backgroundColor`, `index.html` body). Untouched panels (`ResourcesPanel`, `DiskCategoriesPanel`, `GithubView`, stock Tailwind blue, etc.) keep their current ad-hoc colors — that's the next slice, not this one.

**Today's draft colors, verified:** `#8d7a4e` (5.0:1) and `#9c8758` (6.0:1) both fail the dashboard's 7:1 MARVIN-Term pixel rule against `#000` (black only *raises* contrast vs. the old `#05040A`, so these fail even harder there) — `marvin.json` will not contain them; replacement dim/number tones are picked from the already-AAA-fixed amber family (e.g. `wezterm.json`'s `#b89235` lineage) and must pass `lib/contrast.py` before landing.

---

## Tests to write first

No "How we'll try to break it" section exists on this ticket, so this is derived from the standard misuse checklist plus this feature's actual failure modes:

1. **Malformed/missing token file** — `marvin.json` with a missing `colors`/`terminal`/`pairs` key, or invalid JSON: `lib/contrast.py`'s `check()` already fails loudly on malformed pairs (reused, no new test needed there); add one test that a corrupt/missing JSON makes `dashboard/tailwind.config.js`'s theme build throw instead of silently producing an empty/undefined color and radius theme (a silent fallback would make "square corners" and "pure black" vanish without CI noticing).
2. **Regression guard** — explicit test that `marvin.json`'s dim-label and number-colour values are never `#8d7a4e` or `#9c8758` (the ticket's named-bad drafts), and that every pair in `marvin.json` passes `lib/contrast.py` (reuses `test_every_marvin_palette_meets_the_rule`, which auto-picks up the new file via its glob — just needs the file to exist and pass).
3. **WezTerm palette rename** — retarget `lib/tests/test_wezterm_look.py`'s `PALETTE` load path from `config/palette/wezterm.json` to `config/palette/marvin.json`; its existing broken-palette-file and broken-look-file tests (`test_a_broken_palette_file_keeps_the_font_and_skips_the_colours`, `test_a_broken_look_file_leaves_wezterm_working_on_its_own_settings`, `test_a_missing_font_falls_back_and_still_loads`) are reused unchanged and must still pass — each dependency (palette file, font file) failing independently must leave WezTerm usable.
4. **Tailwind radius override is scoped correctly** — test that `theme.extend.borderRadius.full` (and `none`) are untouched while `DEFAULT`/`sm`/`md`/`lg`/`xl`/`2xl`/`3xl` are `0px`, so circular badges/avatars (`rounded-full`) don't go square by accident.
5. **Renderer CSS-var applier, unit-tested in isolation** — the pure function that turns `palette.colors` into a `{cssVarName: value}` map: empty object input, a key with an invalid/empty value, and a huge/malformed palette object — must not throw on well-formed-but-edgy input, and must produce deterministic, repeat-safe output (calling it twice gives the same map — guards the "repeats" misuse case).
6. **Electron background read, each dependency failing** — the shared helper that reads `marvin.json` for `backgroundColor` in `index.js`/`show_window.js`/`mockup_window.js`: file missing, file unreadable (wrong permissions), file corrupt — each must fall back to a documented, test-covered `#000000` literal and log a warning, never crash window creation (a crash here breaks every launch, not just the look).
7. **Hex-literal lint — malformed/huge/adversarial input to the scanner itself**: 3/6/8-digit hex, a `#`-prefixed non-color string (e.g. a markdown heading or URL hash fragment inside a template literal) that must *not* false-positive, a hex literal inside `dashboard/src/vendor/**` that must be excluded, and a baseline file that is missing or empty (must fail closed, not vacuously pass).
8. **Hex-literal lint — the actual contract**: adding a new hex literal to any scanned file fails the test; removing a baseline-listed literal without updating the baseline also fails (keeps the baseline honest instead of letting it drift stale, matching `lib/contrast.py`'s own "stale exception" rigor); running the scan twice in one run is idempotent.
9. **Person's mistake** — hand-editing the generated Tailwind color/radius block directly instead of `marvin.json`: not testable, so guarded with a "generated from config/palette/marvin.json — edit that file, not this one" header comment, consistent with the repo's existing generated-file convention.

---

No Decisions section: Gil already chose pure black / MARVIN Term / amber / flat / boxy (parent #428, rendered options 2026-12-02); the remaining choices here (exact AAA-safe hex for dim/number, JSON key names) are objectively checked by `lib/contrast.py`, not aesthetic calls for Gil.

## Task List

1. Write `config/palette/marvin.json`: `levels`/`pairs` (background `#000000`; amber/green/orange/red/moon re-verified at pixel level against `#000`; new AAA-safe dim and number-colour tokens, explicitly not `#8d7a4e`/`#9c8758`), `colors` (flat semantic map for CSS vars/Tailwind), `radius` (`none`/`full` only, everything else `0px`), `type` (`mono`: Share Tech Mono stand-in, `display`: Saira Condensed), `terminal` (wezterm.json's block folded in, background updated to `#000000`). Delete `config/palette/wezterm.json`.
2. Update `config/wezterm/marvin.lua`'s `read_palette()` to read `config/palette/marvin.json` (`.terminal` key, unchanged shape).
3. Update `lib/tests/test_wezterm_look.py`'s `PALETTE` path to `marvin.json`; confirm its existing broken-file/missing-font tests still pass under the new filename.
4. Add the regression test(s) for the dim/number colors and confirm `marvin.json` passes the existing `test_every_marvin_palette_meets_the_rule` glob test.
5. Update `dashboard/tailwind.config.js` to read `config/palette/marvin.json` (Node `fs.readFileSync`) and populate `theme.extend.colors`, `theme.extend.borderRadius` (square except `full`/`none`), `theme.extend.fontFamily.sans`/`.mono`; add the "generated from..." header comment; add the Tailwind-theme unit tests (item 4 of the test list).
6. Widen `dashboard/electron.vite.config.js`'s renderer `server.fs.allow` to include the repo root.
7. Add `dashboard/src/lib/apply_theme.js` (pure function + a one-line call in `main.jsx` before render) that sets `--marvin-*` custom properties from `marvin.json`'s `colors`; unit-test the pure function per item 5 of the test list.
8. Add a shared Electron helper (e.g. `dashboard/electron/main/theme.js`) reading `marvin.json`'s background with a logged `#000000` fallback on failure; wire it into `index.js`, `show_window.js`, `mockup_window.js`'s `backgroundColor`; unit-test per item 6.
9. Update `dashboard/src/components/boot.css` (`.boot-root`) and `dashboard/src/components/show_window.css` (`.show-root`) to read `var(--marvin-*)` instead of their locally hardcoded hex, and change their raw `border-radius: 2px` rules to `0`.
10. Update `dashboard/index.html`'s `<body>` class from `bg-[#0f1117]` to the generated `bg-marvin-bg` utility.
11. Write the hex-literal lint as a new vitest file under `dashboard/test/` (scans `dashboard/src/**/*.{js,jsx,css}`, excludes `dashboard/src/vendor/**`, diffs against a checked-in baseline list capturing today's grandfathered literals after steps 1–10 land); write its own adversarial tests (item 7) and the contract tests (item 8).
12. Run the full existing suites this touches (`lib/tests/test_contrast.py`, `lib/tests/test_wezterm_look.py`, the dashboard vitest suite) and confirm nothing else regresses.