## North-star fit

- **Reuses:** `doc_paths.js`'s `isDocMarkdown` (the single definition of "which files the Docs tab shows," already generalized from docs/adr-only to every `.md` under `docs/` — see its own docstring) and `triggers.js`'s `watchFiles({ recursive: true, ... })`, the exact mechanism already used for the outbox watch (`index.js:837`). No new watching primitive, no new timer/poll (the repo's `polling_guard.test.js` convention stays satisfied).
- **Root cause, not a patch:** the Docs *tree* builder (`docs_local.js::listLocalTree` → `walkDocs` → `groupDocSections`) already walks all of `docs/` recursively and already renders `docs/plans/*.md`. The *watcher* in `dashboard/electron/main/index.js::watchSources()` never kept up — it still only watches `docs/adr` non-recursively. The two drifted apart. The fix makes the watcher mirror `isDocMarkdown` exactly (by importing it) so they structurally cannot drift again, rather than special-casing `docs/plans`.
- **Simplest sufficient approach:** one new pure function (`docsWatchTargets(dir)` in `doc_paths.js`) replacing four inline, untestable lines in `index.js`. No change to `triggers.js`, `docs_service.js`, or the renderer — I confirmed the renderer side (`DocsExplorer.jsx:674-692`) already listens for the `docs` trigger topic and re-fetches the tree (`loadTree`) and already clears `docsTextCache`/the search index on it (`index.js:839,886,905`). That whole pipeline is correct today; only the file-watch match set was stale. This is why the fix is narrow.
- **Where it spends/saves:** zero new processes, timers, or polling. One more `fs.watch(..., {recursive:true})` handle per local project clone (same cost class as the existing outbox watch), replacing one narrower handle — net cost is unchanged.
- **User impact:** a real reliability fix — Gil's already-open dashboard currently needs a restart to see a freshly-synced plan doc, which is exactly the kind of "breaks silently" a Health-tab user would never diagnose themselves. Fixing it makes the tool more trustworthy without the user doing anything differently (more capable, not more passive — north star 3 is neutral/positive here since nothing is being automated away from the user, a passive refresh is being made actually live).
- **Machine:** this is dashboard/Electron main-process code; it runs wherever the dashboard app runs (Gil's Mac), not chosen per-task.
- **CONTEXT.md check:** `CONTEXT.md:986` ("The Docs tab has its triggers since 2026-10-21: local clones' docs and refs (`docs`)...") is the recorded decision and is generic — it does not pin the watch to `docs/adr` only, so this fix completes that decision rather than contradicting it. `CONTEXT.md:808` ("Docs tab: ... `docs/adr/*.md` ...") is a stale v1 note pre-dating the generalization already visible in `doc_paths.js`'s own docstring; out of scope to fix here (no ADR claims `docs/adr`-only is still deliberate).

## Tests first

All new, in `dashboard/test/doc_paths.test.js` (no existing test imports `doc_paths.js` directly today — it's only exercised indirectly via `docs_local.test.js`). Pure-function tests need no mocking; the trigger-hub tests reuse the exact injectable-`watch` pattern already in `triggers.test.js`.

**`docsWatchTargets(dir)` — pure shape:**
1. Matches `CONTEXT.md` and `README.md` at the project root; rejects a junk root file (`notes.txt`) — person's mistake.
2. Matches markdown anywhere under `docs/` via the same fixture shape as `docs_local.test.js`'s "everything under docs/" block: `plans/new-plan.md`, `adr/0085-x.md`, `agents/issue-tracker.md`, `overview.md` → true; `audits/figure.png` (non-markdown) and `.cache/hidden.md` (hidden folder) → false. This is the direct regression test for the bug.
3. The `docs/` target is `recursive: true` — asserts the specific thing the old code got wrong (it watched only `docs/adr`, non-recursively).
4. Still matches any ref name under `.git/refs/heads` and `.git/refs/remotes/origin` — regression guard, unchanged behavior.
5. Never throws for a directory that doesn't exist, or a path with spaces/unicode — it's pure string-joining; no `existsSync` assumption. Malformed-input case.
6. Calling it twice for the same `dir` produces match functions whose `.toString()` is identical — guards `index.js`'s `watchedDirs` dedup key (`${dir}|${match}`), which relies on stable stringification across repeated `watchSources()` calls (startup, post-`refreshCatalog`, `docs:refresh`).

**Wired into `createTriggerHub` (same fake-`watch` pattern as `triggers.test.js`'s "watches directories and emits only for the named files"):**
7. A file appearing anywhere under `docs/` (e.g. `plans/new-plan.md`, not `docs/adr`) emits one `docs` trigger — the actual acceptance criterion, proven without needing the Electron shell.
8. **50 files added at once** (ticket's attack list) — 50 callback firings inside the debounce window collapse into exactly one `docs` emit.
9. **A file added and deleted within a second** (ticket's attack list) — firing the same name twice (create, unlink) still emits exactly once and never throws.
10. **The instance repo missing on this Mac** (ticket's attack list) — build targets for two dirs; the fake `watch()` throws `ENOENT` only for the missing one. Asserts the existing-dir's targets still watch and trigger normally and nothing escapes (exercises `triggers.js`'s existing per-target try/catch together with the new targets, rather than assuming it).

No existing test changes without a corresponding behavior change (verify requirement): `docs_local.test.js` and `docs_service.test.js` are untouched since `listLocalTree`/`isDocMarkdown` aren't modified, only reused.

## Decisions

None. The fix is a direct, unambiguous match between an already-generalized tree builder and a watcher that lagged behind it; nothing here requires an owner choice.

## Task List

1. Add `docsWatchTargets(dir)` to `dashboard/electron/main/doc_paths.js` (import `join` from `path`), returning the four `{ dir, match, recursive? }` targets: root `CONTEXT.md`/`README.md`, a recursive `docs/` target using `isDocMarkdown`, and the two `.git/refs/*` targets.
2. Write the `docsWatchTargets` pure-shape tests (test list items 1–6) in new `dashboard/test/doc_paths.test.js`.
3. Write the trigger-hub-wired tests (test list items 7–10) in the same file.
4. Run the new test file; confirm all fail against the not-yet-wired `docsWatchTargets` where applicable (red), then confirm green once step 1 lands.
5. In `dashboard/electron/main/index.js`: import `docsWatchTargets` from `./doc_paths.js`; in `watchSources()`, replace the four inline `watch(...)` calls inside the `for (const dir of docsService.localDirs())` loop with `for (const t of docsWatchTargets(dir)) watch(t.dir, t.match, t.recursive)`, extending the local `watch` helper to accept and forward a `recursive` flag to `triggerHub.watchFiles`.
6. Simplify the two now-single-use `watch()` call sites outside the loop (`CATALOG_DIR`, `dirname(MASTER_DOC_PATH)`) to always pass a function (drop the now-redundant string-vs-function branch in `watch`'s match argument).
7. Run the full dashboard test suite (not just the new file) to confirm no regression, per the merge-gate convention.
8. Manually verify the acceptance criterion end to end if an interactive session is available (start the dashboard, add a file under `docs/plans/` in a watched clone, confirm the open Docs tree updates within seconds without restart) — note in the PR if this step was skipped because the session is headless, and rely on tests 7–10 as the evidence instead.