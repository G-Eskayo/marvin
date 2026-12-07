## North-star fit

Reuses `owner()` from `dashboard/electron/main/instance.js:63` — already the dashboard's single source of truth for "whose GitHub account is this" (ADR 0071, same rules as `lib/instance.py`), already battle-tested in `dashboard/test/instance.test.js` for fork origins, org-owned forks, and config overrides. This ticket's four files are the **first consumers** of `owner()` outside `instance.js` itself — no existing pattern to generalize beyond "import it and call it", so nothing new is built, only a wire-up. Simplest sufficient approach: swap each file's `const GH_OWNER = 'G-Eskayo'` for a call to `owner()` at the top of each function that needs it (call-time, not module-load-time, so a later `instance.reset()` is picked up without restarting anything). No new caching, no new config surface, no file-watcher — out of scope per the ticket's four-file list. Token/compute cost is unchanged (same `gh` calls, same number of them); this only changes which account's name gets substituted into the API path string. North star 5 (every machine works, none hardcoded to the owner's own account): a friend's install now lists and opens *their* repos in the Docs tab instead of failing against `G-Eskayo`'s. Leaves the user more capable: a second install just works, no manual patching required (as the friend already had to do once by hand).

## Tests to write first

All new tests live in the existing `dashboard/test/docs.test.js`, `docs_local.test.js`, `docs_search.test.js`, `docs_service.test.js`, plus one new guard test file. Pattern for setting `owner()` under test, reused from `dashboard/test/instance.test.js`'s `at()` helper (temp git engine dir + optional `instance.json`, then `inst.reset()`), imported directly rather than re-implemented.

1. **Fork origin, no instance.json** (docs.js, docs_local.js, docs_search.js, docs_service.js): `MARVIN_ENGINE_DIR` origin `pat-example/marvin`, no config → each file's GitHub calls/fallback ids use `pat-example`, not `G-Eskayo`.
2. **Org-owned fork + instance.json names the person**: origin `some-org/marvin`, `instance.json: {owner: 'pat-example'}` → config wins, same four files.
3. **`owner()` changes mid-run**: call a docs function with owner A, then rewrite `instance.json` and call `inst.reset()` (simulating the app's own cache invalidation, e.g. after `setFeature`), call the same docs function again → it now uses owner B. Proves the four files don't cache their own copy of the owner (the actual way a hardcoded `GH_OWNER` constant failed before, and the way a naive `const own = owner()` at module scope would still fail).
4. **Repo id that already has an owner (`someone/repo`) is left alone, not double-prefixed**: `docs.js fetchFileContent` (existing coverage, keep passing), `docs_search.js buildDocsIndex` with `repo.repo` set under a non-default owner, `docs_service.js find()`'s `.repo` field used via `content()`.
5. **Gil's install unchanged**: with no `instance.json` and no usable origin (the real default in this test harness — `MARVIN_TEST_HOME` has no `.agents` git repo), `owner()` falls back to `UPSTREAM`'s owner, `'G-Eskayo'` — i.e. every *existing* test in these four files keeps passing unmodified. (Verified by running the untouched suite after the change, not a new test.)
6. **Misuse not in the ticket's list — corrupt/unreadable `instance.json`**: malformed JSON (already a case `instance.js` itself handles as a blank instance) exercised through one docs call (e.g. `docs_service.js`'s `find()` fallback path) to confirm the docs layer doesn't throw or silently keep a stale owner — it falls back the same way `instance.owner()` does on its own.
7. **Guard test** (new file, e.g. `dashboard/test/docs_owner_literal_guard.test.js`): reads the source text of `docs.js`, `docs_local.js`, `docs_search.js`, `docs_service.js` from disk and asserts none contains the literal string `G-Eskayo`. This is the one test designed to fail if the literal ever comes back (including a future edit that reintroduces it in a new spot).

No concurrency/repeat case is meaningful here beyond #3 — `instance.js`'s `load()` is synchronous (sync `readFileSync`/`execFileSync`), so there's no interleaving window within a single process tick, and that module's own race behavior is already covered by its own test file, not by these four.

## Decisions

None — the ticket is concrete and the design is a direct application of an existing, tested function (`owner()`). No owner input needed.

## Task List

1. `docs.js`: drop `const GH_OWNER = 'G-Eskayo'`; import `owner` from `./instance.js`; replace each use (`fileExists`, `discoverDocFirstRepos`, `listRepoDocTree`, `fetchFileContent`) with a call to `owner()` taken at the top of that function.
2. `docs_local.js`: drop `const GH_OWNER = 'G-Eskayo'`; import `owner` from `./instance.js`; compute it inside `resolveLocalClone` when building `originRe`.
3. `docs_search.js`: import `owner` from `./docs.js`'s sibling `./instance.js`; replace the `` `G-Eskayo/${repo.name}` `` fallback in `buildDocsIndex` with `` `${owner()}/${repo.name}` ``.
4. `docs_service.js`: import `owner` from `./instance.js`; replace the `` repo: `G-Eskayo/${id}` `` fallback in `find()` with `` repo: `${owner()}/${id}` ``.
5. Add the fork-origin, org-fork+config, and mid-run-owner-change test cases (#1–#3 above) to `docs.test.js`, `docs_local.test.js`, `docs_search.test.js`, `docs_service.test.js`, reusing `instance.test.js`'s temp-engine-dir helper.
6. Add/extend the explicit-owner-not-double-prefixed case (#4) in `docs_search.test.js` and `docs_service.test.js` where not already covered.
7. Add the corrupt-`instance.json` misuse case (#6) against one of the four files.
8. Add the new guard test file (#7) scanning all four files for the literal `G-Eskayo`.
9. Run the full existing test suite for these four files unmodified to confirm Gil's install behavior is unchanged (#5), then the full dashboard suite before considering this done (per the repo's full-suite rule for anything touching shared files).