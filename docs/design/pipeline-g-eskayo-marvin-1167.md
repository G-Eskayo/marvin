## North-star fit

**Reuses, not rebuilt:**
- **`lib/instance.py` / `dashboard/electron/main/instance.js`** (ADR 0071): the checklist's state lives at `instance/config/sbir/registration.json`, read through the same `instancePath()` helper every other instance file already uses (`profiles.js`, `instance.js`). Nothing owner-specific touches engine code.
- **`skills/research-colony/scripts/sbir_monitor.py`**'s own precedent (#1165, already merged): the research-desk pack's "is it set up" signal is the *presence* of `instance/config/sbir/profile.json` — no new `instance.json` "features" flag is needed (`KNOWN_ADDONS` stays untouched). The card renders nothing at all when that file is absent — true to "an add-on, not the default run," with zero new gating machinery.
- **`dashboard/webhook-server/decisions.js`** (`parseDecisions`, `applyAnswers`) and **`dashboard/src/components/Decisions.jsx`**: the two owner choices (entity type, state) are written as a literal Decisions-format markdown block inside the stored state and rendered with the *existing* `<Decisions>` component, using its already-overridable `submit`/`onRecorded` props to write the answer locally instead of to a GitHub PR. This is the component's designed reuse seam (`submitSlot`/`submit` injection already exists for the Workshop item page, #863) — no new choice-picker UI is built.
- **`dashboard/src/components/ProjectReadinessPanel.jsx`**'s `PieceChip`/`ActionRow` shape (colored state chip, click-to-expand reason, busy/error state around an async `window.api.*` call) is the visual/interaction pattern for each step row — not copied verbatim, but the same shape, so the dashboard doesn't grow a second "chip with state" idiom.
- **`profiles.js`**'s read/write convention (plain `writeFileSync`, per-file try/catch so "one broken file never hides the rest") is followed as-is rather than inventing a new atomic-write helper — consistent with how every other instance JSON file in this dashboard is handled.
- **`triggers.js`**'s file-watch + topic pattern (`watchFiles('goals', ...)`) is reused for a new `'sbir'` topic on `registration.json`, so the card updates with no polling, matching every other home-screen card.

**Simplest sufficient form:** one new main-process module (step catalog + state read/write + computed flags), one new card component, and the minimal IPC/preload/trigger wiring the existing patterns already require — no new tab, no new feature flag, no proposal/budget logic (that's #1168/#1169), no morning-brief wiring (that's #1166, not yet built — this ticket only needs to leave the per-step `renewsOn` dates in a shape #1166 can read later, not wire them in itself).

**Resources:** zero model calls, zero network calls (all links/lead-times are static reference data in engine code); the only I/O is local JSON reads/writes triggered by owner clicks. Runs wherever the dashboard runs (no machine placement question).

**Human experience:** the owner opens the dashboard and sees, without asking, which registration step is next, what it needs, and how long it typically takes — exactly north star 3. MARVIN never fills in, submits, or infers government-form data; it only renders what the owner records, so the owner stays the one deciding and acting, never more passive.

No Decisions section is needed in this plan — the only real choices in this ticket (where the card mounts, how it's gated) are resolved by direct precedent from #1165/#1166/ADR 0071, not matters of owner taste; the two choices the ticket calls out (LLC vs C-corp, which state) are exactly the in-app Decisions feature being built, not a question for this plan.

## Tests (written first)

Against `dashboard/electron/main/sbir_registration.js` (plain Vitest, temp dirs, no mocks of the real `decisions.js`/`instance.js` — call the real pure functions):

1. **Disabled by default**: `isEnabled()` is false and `get()`/the IPC handler returns `{enabled: false}` with no file created, when `instance/config/sbir/profile.json` doesn't exist (research-desk pack off).
2. **First run**: with `profile.json` present but no `registration.json`, `load()` returns every catalog step defaulted to `not_started` plus the default Decisions markdown block — no crash, no file written until the owner changes something.
3. **Corrupted checklist file**: `registration.json` containing `{nope` (or literal `<<<<<<< HEAD` / `=======` / `>>>>>>>` conflict-marker text, standing in for "two Macs editing it at once") makes `load()` fall back to the same safe defaults as case 2, never throwing — one shared guard covers both the "corrupted file" and "concurrent edit leaves conflict markers" break-it cases.
4. **Forward compatibility**: a saved file missing a step the current catalog defines (an older save, or a catalog that grew) merges in that step's defaults rather than dropping or crashing on it.
5. **Unknown/invalid input rejected**: `setStep('not-a-real-step', ...)` throws; `setStep(id, {status: 'bogus'})` throws; these never write the file.
6. **Malformed/person's-mistake dates**: `setStep(id, {doneOn: 'not-a-date'})` throws a clear error rather than silently storing an unparseable value or crashing later date math.
7. **Huge/malformed notes**: an oversized `notes` string is length-capped on save (bad/huge-input defense), mirroring `profiles.js`'s existing `text(v, max)` pattern.
8. **Step marked done out of order**: marking `sam` done while `llc`/`ein` are still `not_started` is saved as given (never blocked, never silently reordered) and the computed view flags that step `outOfOrder: true`.
9. **A step the owner skips on purpose**: `setStep(id, {status: 'skipped'})` saves cleanly, and the `isNext` computation treats a skipped step as satisfied for dependents (doesn't keep pointing at a step the owner deliberately bypassed).
10. **Renewal date passing**: a step with `renewsOn` in the past computes `renewalOverdue: true`; one in the future does not; no `renewsOn` set never flags.
11. **"Next" step computation**: with every catalog step `done` or `skipped`, `isNext` is `null` (nothing to flag); with a mixed set, it's the first unmet step in catalog order whose dependencies are all done/skipped.
12. **Decisions round-trip**: `submitDecisionAnswers()` calls the real `applyAnswers`/`parseDecisions` from `decisions.js` against the stored `decisionsBody`, persists the ticked/typed answer, and a second `load()` reflects it — proves the reused parser/writer, not a reimplementation, is doing the work.
13. **IPC handler disabled short-circuit**: `createSbirRegistrationHandlers().setStep(...)` and `.submitDecisions(...)` also return a clear "not enabled" result (never touch the filesystem) when `profile.json` is absent, matching `get()`.

Against `dashboard/src/components/SbirRegistration.jsx` (Vitest + Testing Library, `window.api.sbirRegistration.*` stubbed — the real dependency-injection seam, not a hidden mock of business logic):

14. Renders nothing when `get()` resolves `{enabled: false}`.
15. Renders one row per step with its chip state, lead time, official/help links, and the "MARVIN never fills in or submits" banner when enabled.
16. A step edit that fails (`setStep` rejects) shows an inline error and leaves the prior state on screen, not a crash (mirrors `ProjectReadinessPanel`'s `ActionRow` error handling).
17. The reused `<Decisions>` panel renders the entity/state questions from the stored `decisionsBody` and calls `window.api.sbirRegistration.submitDecisions` on submit (proves the reuse wiring, not a second bespoke choice UI).

## Task List

1. `dashboard/electron/main/sbir_registration.js`: step catalog (llc, ein, bank, sam, cage, sbaRegistry (the SBA Company Registry on SBIR.gov, which gives the SBC Control ID), dsip (DoD's portal at dodsbirsttr.mil) — names, `depends`, `leadTimeDays` [min,max], `officialUrl`, `renewable`, short "what's needed" text), shared `HELP_LINKS` (APEX Accelerator, SBDC), default Decisions markdown body (entity-type choice, state as a `(text)` question), `isEnabled()`, `setStep()` (states pending, in-progress, completed, skipped), `submitDecisionAnswers()`, `view()` (computes `outOfOrder`, `renewalOverdue`, `isNext`), `createSbirRegistrationHandlers()`.
2. Write the Task List 1–13 tests above in `dashboard/test/sbir_registration.test.js` against that module.
3. Wire IPC in `dashboard/electron/main/index.js`: `sbirRegistration:get` / `:setStep` / `:submitDecisions` handlers, plus `triggerHub.watchFiles('sbir', [{ dir: instancePath('config','sbir'), match: n => n === 'registration.json' }])` beside the existing `'goals'`/`'support'` watches.
4. Add the `sbirRegistration` namespace to `dashboard/electron/preload/index.js` (`get`, `setStep`, `submitDecisions`).
5. `dashboard/src/components/SbirRegistration.jsx`: fetch-on-mount + refetch on the `'sbir'` trigger topic; render nothing when disabled; step rows (chip + lead time + links + inline edit form) in the `ProjectReadinessPanel` idiom; the reused `<Decisions>` panel wired to `submitDecisions` via its `submit`/`onRecorded` prop overrides; the "never fills in or submits" banner.
6. Write Task List 14–17 tests in `dashboard/test/SbirRegistration.test.jsx`.
7. Mount `<SbirRegistration />` in `dashboard/src/components/DashboardHome.jsx` alongside `<NeedsYouList />`.
8. Run the full dashboard test suite and confirm no existing `instance.js`/`decisions.js`/`DashboardHome` tests regress.