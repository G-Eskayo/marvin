# Ticket #1489: MARVIN Term dashboard-wide font

1. ✓ `dashboard/src/main.jsx`: add `import '@fontsource/share-tech-mono/400.css'` (the single entry point for both the main window and `marvin-show` windows), completing the one actually-missing piece of Option C (MARVIN Term dashboard-wide).
2. ✓ `dashboard/src/components/BootSequence.jsx`: remove the now-duplicate `import '@fontsource/share-tech-mono/400.css'`.
3. ✓ `dashboard/src/components/ShowWindow.jsx`: remove the now-duplicate `import '@fontsource/share-tech-mono/400.css'`.
4. ✓ `dashboard/test/main_entry_font.test.js`: assert `main.jsx` imports the mono font and that `BootSequence.jsx`/`ShowWindow.jsx` no longer do.
5. ✓ Run dashboard Vitest suite to confirm nothing else moved.
6. ✓ **Tasks 6–9 (Option C visual effects) already satisfied:** The window background and corner radius from Options A/B were already dashboard-wide before this ticket; only font-loading was component-scoped.
7. ✓ **Task 10 (font import):** Completed — font import moved from components to app root.
