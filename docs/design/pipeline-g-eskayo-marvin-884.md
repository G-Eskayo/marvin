Good, confirmed. I have what I need to write the plan.

## North-star fit

**Reuses:** `triggerHub.watchFiles(topic, targets)` (`dashboard/electron/main/triggers.js:28`), already supporting a `recursive: true` target — the exact mechanism `index.js:837` uses today to watch the whole outbox tree for the `outbox` topic. The renderer side needs **no change**: `DocsExplorer.jsx:678-679` already re-fetches the tree on *any* `docs` trigger, and `listLocalTree`/`walkDocs` (`docs_local.js:55-85`) already walk the *entire* `docs/` folder recursively (confirmed by `docs_local.test.js:141-161`, "everything under docs/, not only docs/adr/" — from #539). So the tree-building and re-render paths are already correct; only the main-process file watcher in `watchSources()` (`index.js:813-831`) is narrower than what it feeds, watching `docs/adr` non-recursively instead of all of `docs/`.

**Simplest sufficient approach:** widen one `watch(...)` call from `join(dir, 'docs', 'adr')` (flat, `.md` only) to a single recursive watch on `join(dir, 'docs')`. This is a one-line-shaped change, not new machinery — it makes the watcher match the tree it already builds, nothing more.

**Resource cost:** one extra native recursive FSEvents watcher per local project clone (replacing, not adding to, the old `docs/adr`-only watcher) — same class of cost already paid for the outbox tree. No new polling, no new IPC channel, no network/CPU/disk cost beyond what one more `fs.watch` handle costs.

**User capability:** closes a real "it worked on a fresh app but not Gil's open one" gap — the Docs tab becomes trustworthy as a live view instead of something that silently needs a restart. Pure reliability fix; doesn't change what the user does.

**Pre-existing, unrelated drift noticed, not in scope:** CONTEXT.md:808 still describes the Docs tab as "`CONTEXT.md` + `docs/adr/*.md` + `README.md`... sourced live from GitHub," which #539/#570 already superseded (local-first, full `docs/` tree). Not touching it here — it's a documentation staleness issue, not part of this ticket's acceptance criteria.

## Tests to write first

In `dashboard/test/docs_local.test.js` (new `docWatchTargets` export, unit, mocked nothing — pure function):
1. For a project dir, the `docs/` target matches `plans/x.md`, `adr/0001-x.md`, `agents/x.md`, `audits/x.md` (any subfolder under `docs/`, not just `adr/`) — the bug's exact gap.
2. That same target rejects non-markdown noise under `docs/` (`plans/.DS_Store`, `plans/image.png`) so it doesn't fire the topic on irrelevant writes.
3. The root target matches `CONTEXT.md`/`README.md` only, rejecting other root files (e.g. `package.json`).
4. The two git-refs targets (`refs/heads`, `refs/remotes/origin`) match any filename, unchanged from today.

In a new `dashboard/test/docs_watch_live.test.js` (integration, **real** `fs.watch` + real `createTriggerHub`, no fake `watch` — the real collaborator here is the OS filesystem-event mechanism, which a mock would hide):
5. **Reproduce the bug first (red before the fix):** watch only the old target shape (`docs/adr`, non-recursive) on a tmp dir, write `docs/plans/new.md`, assert no `docs` trigger fires within the debounce window — this is the "Reproduced, with how it was checked" acceptance criterion, done as an automated check since there's no GUI to click in this headless environment.
6. **Fix verified:** watch via `docWatchTargets(dir)`, write `docs/plans/new.md` into an already-existing `docs/` folder, assert a `docs` trigger fires within a couple seconds.
7. **Attack — 50 files at once:** create 50 files under `docs/plans/` in a tight loop; assert the watcher doesn't throw and exactly one (debounced) `docs` trigger lands.
8. **Attack — add+delete within a second:** write then immediately unlink a file under `docs/plans/`; assert no crash, and that a subsequent `listLocalTree(dir)` call reflects the real end state (the file is gone).
9. **Attack — instance repo missing on this Mac:** `docWatchTargets()` on a path whose `docs/` subfolder doesn't exist yet must not throw when handed to `triggerHub.watchFiles` (exercises the existing missing-directory fallback in `triggers.js:30-35`, confirming it still covers the wider target).

In `dashboard/test/docs_service.test.js` (unit, extends existing `localDirs` coverage at line 162):
10. A catalog project whose `localPaths` all point to a path that doesn't exist on this machine is excluded from `localDirs()` — locks in "the instance repo missing on this Mac" at the call site that decides what even gets watched, not just inside the watcher.

## Decisions

None — the fix is a direct widening of an existing, already-decided watch mechanism to match an already-decided tree-reading mechanism; no new design choice for the owner to make.

## Task List

1. Add `docWatchTargets(dir)` to `dashboard/electron/main/docs_local.js`: returns the four watch targets for one project dir — root (`CONTEXT.md`/`README.md`), `docs/` (recursive, `.md` match), `.git/refs/heads`, `.git/refs/remotes/origin`.
2. Write the unit tests for `docWatchTargets` in `docs_local.test.js` (tests 1-4 above).
3. Write the integration tests in new `docs_watch_live.test.js` against real `fs.watch` (tests 5-9 above), confirming test 5 is red against the *old* shape before touching `index.js`.
4. Add the `localDirs()` missing-path test to `docs_service.test.js` (test 10).
5. Update `index.js`'s `watchSources()` to call `docWatchTargets(dir)` per project dir instead of its inline `watch(...)` calls, forwarding each target's `recursive` flag through the existing `watch` helper into `triggerHub.watchFiles`.
6. Run the full test suite (per `feedback-full-suites-before-hand-merge`) and confirm tests 5-9 now pass against the real fix.
7. `marvin-show` the diff (and this plan) to Gil per `docs/agents/showing-things.md` before opening the PR; PR body names `Closes #884`.