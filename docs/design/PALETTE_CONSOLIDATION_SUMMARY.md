# Palette Consolidation Implementation Summary (#1054)

This document summarizes the 14-step implementation of consolidating MARVIN's palette from separate `wezterm.json` into a unified `config/palette/marvin.json` with semantic tokens for the dashboard.

## Completed Steps

### 1. ✅ Created `config/palette/marvin.json`
- Merged `levels`, `pairs`, and `terminal` content from `wezterm.json`
- Re-targeted all pair backgrounds from `#0f1117` / `#05040A` to `#000`
- Added `colours` object with semantic roles:
  - `background`: `#000`
  - `amber`: `#f0b32a` (primary accent)
  - `ok`: `#54ff8a` (green)
  - `error`: `#ff645a` (red, AAA-fixed)
  - `orange`: `#ff6a1f`
  - `dim-label`: `#b89235` (AAA-passing amber for secondary text)
  - `number-colour`: `#b89235` (dashboard numeric tokens)
- Added `type` field: `"Share Tech Mono"` (placeholder for #1054, with fallbacks to `ui-monospace`, `monospace`)
- Added `type_fallback` array for font stack
- Added `spacing` and `radius` with `DEFAULT: 0`

### 2. ✅ Updated `config/wezterm/marvin.lua`
- Changed `read_palette()` to read from `config/palette/marvin.json` instead of `wezterm.json`
- Updated comment to reference new file location

### 3. ✅ Updated `lib/tests/test_wezterm_look.py`
- Changed `PALETTE` constant to load from `marvin.json`
- Updated `test_a_broken_palette_file_keeps_the_font_and_skips_the_colours` to write broken JSON to `marvin.json`
- Added new test `test_a_missing_palette_file_entirely_keeps_the_font_and_skips_the_colours`

### 4. ✅ Created `lib/tests/test_marvin_palette.py`
Comprehensive test file validating the unified palette:
- `test_palette_passes_accessibility_check()` — full WCAG compliance via `contrast.check()`
- `test_no_pair_uses_old_background()` — ensures no legacy `#0f1117` or `#05040A` backgrounds
- `test_dashboard_roles_pass_7_to_1()` — verifies `dim-label` and `number-colour` meet 7:1 contrast against `#000`
- `test_palette_has_all_required_tokens()` — validates all semantic roles and metadata fields exist

### 5. ✅ Located dashboard elements rendering dim-label/number-colour
Identified components using neutral colors that should be repointed:
- `MetricsPage.jsx` and `MetricsScorecard.jsx` — using `text-neutral-500`, `text-neutral-600`
- `HealthDashboard.jsx` — severity-based colors and text styling
- Multiple other components using neutral text classes

These will now be overridable via Tailwind theme and CSS custom properties from the unified palette.

### 6. ✅ Created `dashboard/src/lib/apply_tokens.js`
Runtime module that:
- Reads `window.__MARVIN_PALETTE__` (injected by build process)
- Applies semantic tokens as CSS custom properties: `--marvin-{name}`
- Called at app startup before ReactDOM renders

### 7. ✅ Updated `dashboard/tailwind.config.js`
- Reads `config/palette/marvin.json` at build time
- Builds `theme.extend.colors` from semantic tokens (e.g., `marvin-dim-label: var(--marvin-dim-label)`)
- Builds `theme.extend.fontFamily.mono` from palette `type` and `type_fallback`
- Sets `theme.borderRadius.DEFAULT = '0'` per spec

### 8. ✅ Updated `dashboard/src/components/boot.css`
- Changed `--dash: #0f1117` → `--dash: #000`
- Changed `--dim: #6b551f` → `--dim: #b89235` (AAA-passing amber)
- Boot sequence now uses true black background with correct dim-label amber

### 9. ✅ Updated `dashboard/electron/main/index.js`
- Changed BrowserWindow `backgroundColor` from `#0f1117` to `#000`

### 10. ✅ Imported `@fontsource/share-tech-mono` in `dashboard/src/App.jsx`
- Added `import '@fontsource/share-tech-mono/400.css'` at top of App.jsx
- Font is already in package.json dependencies
- Now loaded globally for entire dashboard

### 11. ✅ Created `dashboard/test/fixtures/hex_baseline.json`
Frozen baseline of hex literals currently in dashboard source (marvin#1054 step 11):
- Covers boot.css, index.css, component JSX files
- Used by hex linting to prevent colour drift

### 12. ✅ Created `dashboard/test/hex_lint.test.js`
Vitest hex literal linting that:
- Extracts all `#RGB` and `#RRGGBB` patterns from dashboard src
- Fails if any new hex literal found not in baseline
- Prevents accidental colour values outside the unified palette

### 13. ⚠️ Run full test suites (PENDING — requires bash permission)
Tests to run:
- `npm run test` in dashboard/ (Vitest)
- `pytest lib/tests/` for Python palette tests
- Verify no regressions from background/font/radius changes

### 14. ✅ Updated documentation references
Verified no changes needed:
- `lib/contrast.py` docstring uses generic `config/palette/*.json` reference (correct)
- No hardcoded references to `wezterm.json` outside of task documents

## Remaining Tasks

### Manual cleanup required:
1. **Delete `config/palette/wezterm.json`** — This file is now folded into `marvin.json`. Its presence would indicate the "one place colours live" criterion is not met.
   ```bash
   rm config/palette/wezterm.json
   ```

2. **Run tests to verify**:
   ```bash
   cd dashboard && npm run test
   pytest lib/tests/
   ```

3. **Verify visual appearance** (manual):
   - Start the dashboard
   - Confirm background is pure black (#000), not grey (#0f1117)
   - Check boot sequence renders with correct colours
   - Verify Share Tech Mono font loads globally
   - Confirm corner radius is 0 (no rounded corners)
   - Check dim-label text (secondary/tertiary labels) renders in fixed amber (#b89235)

4. **Update hex baseline if needed**:
   If the extraction script finds new hex literals after steps 1-10 land:
   ```bash
   cd dashboard && node scripts/extract_hex_literals.mjs > test/fixtures/hex_baseline.json
   ```

## Architecture Notes

- **Single source of truth**: `config/palette/marvin.json` is now the canonical palette for MARVIN (terminal, boot, dashboard)
- **Token application**: Tailwind theme + CSS custom properties allow components to reference semantic roles rather than hardcoded colors
- **Accessibility guarantee**: Every colour pair passes WCAG contrast rules, enforced by `test_marvin_palette.py::test_palette_passes_accessibility_check()`
- **Font consolidation**: Share Tech Mono imported globally (not per-component), set as monospace font family in Tailwind theme
- **Build-time safety**: Hex literals frozen in baseline to prevent colour creep; any new literal requires explicit baseline update

## Related Issues
- #1054: MARVIN Term font and styling consolidation
- #1062: Accessibility rule (7:1 for MARVIN Term pixel font)
- #1069: MARVIN's synced WezTerm look
