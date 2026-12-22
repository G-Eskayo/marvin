# Show Tabs UI Mock-up (marvin#1162)

**Status:** Mock-up for approval; `dashboard/electron`, `dashboard/src`, and `show_window.js` are unchanged.

## Overview

This is a **static, clickable prototype** of the tab management UI for MARVIN's show window. The first PR (this one) is mock-ups only — no real feature is built until you have chosen which Decisions you want. Every tab operation (open/close/focus/overflow/keyboard) is tested in `dashboard/test/show_tabs_proto.test.js` before any visual design is applied.

## How to Open It

### In Chrome from your Mac:
```bash
open -a "Google Chrome" "file://$(pwd)/docs/design/1162-show-tabs/index.html"
```

Then use the hash params to link a scene and Decision options:
- `?scene=normal&chrome=a&overflow=scroll&close=hover` (default)
- `?scene=twenty&chrome=b&overflow=menu&close=always`
- etc.

### In MARVIN Dashboard:
Once the PR merges, the "Try the mock-up" button in the dashboard's MockupLauncher will open this page (the button is auto-wired to all mock-ups in `docs/design/*`).

## Scenes

Each scene tests a specific behavior or edge case:

1. **normal** (3 tabs) — typical state; 3 file tabs open, one active
2. **twenty** (20+ overflow) — stress test; many tabs to exercise overflow logic
3. **duplicate** (re-show) — tab refocus; opening a tab that's already open focuses it without duplicating
4. **deleted** (deleted file) — error state; a tab whose file was deleted stays open (not force-closed)
5. **loading** (close while loading) — pending state; closing a tab while it's still loading
6. **long** (long filename) — layout stress; a 150+ char filename that truncates without breaking the UI
7. **focus-ring** (keyboard focus) — arrow keys move focus left/right; Cmd+W closes the active tab

## Decisions

Three orthogonal choices that the PR will show visually:

### chrome: Which frameless window-chrome style?
- **A: Fully redrawn** — no native traffic lights; close/minimise/full-screen are flat MARVIN-palette controls drawn in the header itself
- **B: Native traffic lights inset** — keep at their native position but styled on MARVIN colours (`titleBarStyle: 'hiddenInset'`)

### overflow: How do 20+ open tabs stay reachable?
- **A: Horizontal scroll** — fade-in arrow buttons at either edge once it overflows
- **B: Tabs shrink** — to a minimum width and keep truncating; never scrolls
- **C: "+N more" menu** — tabs past a width cap collapse into a menu

### close-affordance: How does a tab show its close control?
- **A: On hover/focus** — the × only appears on hover (quieter bar)
- **B: Always visible** — the × is always visible on every tab

(Cmd+W / keyboard close works in every option regardless of the answer here — not itself a question.)

## How It's Made

This mock-up reuses existing patterns and tokens from across the dashboard:

- **`show_window.css` tokens**: `--bg`, `--amber`, `--green`, `--line`, `--dim`, `--moon`, `--mute` — the same celestial-navigation palette already in `dashboard/src/components/show_window.css` and other design mock-ups (#864, #847).
- **`show_window.js` model**: The real show window already has the per-project window, history strip, and `pickShowBounds` for multi-screen placement. This mock-up doesn't touch that file; it only has to look consistent visually.
- **`projects_shipped.js` / `show_tabs.js` pattern**: Pure-logic modules (no DOM) so the behaviour is testable before the visual design exists. `projects_shipped.js` (#864) is the template for this structure.
- **`projects_shipped.mjs` / `shoot.mjs`**: Screenshot convention — 1440px, 860px, and phone width (<900px, per `feedback-gil-views-mockups-narrow-on-mini.md`), hash-param scenes, and sideways-scroll warnings.

## Test Coverage

All tab operations are tested before the mock-up's visual layer exists:
- **28 tests** in `dashboard/test/show_tabs_proto.test.js`
- Covers: open/close/focus/move/overflow logic, edge cases (long names, error states, pending tabs), and keyboard navigation
- Run locally: `npm test -- show_tabs_proto.test.js` from the `dashboard/` directory

## Keyboard Controls

Inside the mock-up:
- **← / →** — move focus left or right along the tab bar
- **Cmd+W** (or Ctrl+W on Linux) — close the active tab
- Click the × on any tab — close that tab
- Click any tab — focus it

## Screenshot Guide

Run `node docs/design/1162-show-tabs/shoot.mjs <outDir>` to generate the screenshots: every Decision option at 1440, 860 and 390px in the scene that shows it, plus every scene at 860 and 390px, with no shot taken twice. The PR will show one representative shot per Decision option.
