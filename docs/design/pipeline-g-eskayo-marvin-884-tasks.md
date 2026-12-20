1. Add `docWatchTargets(dir)` to `dashboard/electron/main/docs_local.js`: returns the four watch targets for one project dir — root (`CONTEXT.md`/`README.md`), `docs/` (recursive, `.md` match), `.git/refs/heads`, `.git/refs/remotes/origin`.
2. Write the unit tests for `docWatchTargets` in `docs_local.test.js` (tests 1-4 above).
3. Write the integration tests in new `docs_watch_live.test.js` against real `fs.watch` (tests 5-9 above), confirming test 5 is red against the *old* shape before touching `index.js`.
4. Add the `localDirs()` missing-path test to `docs_service.test.js` (test 10).
5. Update `index.js`'s `watchSources()` to call `docWatchTargets(dir)` per project dir instead of its inline `watch(...)` calls, forwarding each target's `recursive` flag through the existing `watch` helper into `triggerHub.watchFiles`.
6. Run the full test suite (per `feedback-full-suites-before-hand-merge`) and confirm tests 5-9 now pass against the real fix.
7. `marvin-show` the diff (and this plan) to Gil per `docs/agents/showing-things.md` before opening the PR; PR body names `Closes #884`.