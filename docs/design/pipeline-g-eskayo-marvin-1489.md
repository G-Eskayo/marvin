## Scope: Dashboard-wide terminal font

**Decision:**
- [x] C: `font-mono` renders Share Tech Mono everywhere (BootSequence, ShowWindow, App tabs)

**Resolved (2026-12-15):** C, per the owner's answer on PR #1594

## Background

Option C (Option A: boot/show scoped, Option B: `tailwind.config.js` only, Option C: dashboard-wide root import) was chosen to give the terminal typeface equal visual weight on every surface — the boot screen, session viewer, and dashboard tabs.

## What was already built

The design required three independent pieces:
1. **Window background:** `bg-[#000]` on the `body` (dashboard/index.html) ✓ already dashboard-wide
2. **Corner radius:** `borderRadius` override in `tailwind.config.js` ✓ already dashboard-wide
3. **Terminal font:** `@fontsource/share-tech-mono/400.css` import — was component-scoped (BootSequence, ShowWindow), now moved to root

The first two were already complete before this ticket; only the third required a code change.
