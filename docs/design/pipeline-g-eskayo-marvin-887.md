## North-star fit

**Reuses:** `owner()` from `dashboard/electron/main/instance.js:63` (already built for ADR 0071, already consumed with the exact same import-and-call-at-use-site pattern by `dashboard/webhook-server/merge_facts.js:98` — `owners = () => [owner()]`). No new derivation logic, no new file, no new test infrastructure: `instance.js`'s existing `reset()` and the `dashboard/test/instance.test.js` `at()`/env-var pattern already cover every rule this ticket needs. The guard test reuses `dashboard/test/ticket_repo.test.js:30`'s `readFileSync(new URL(path, import.meta.url))` + regex source-scan pattern.

**Simplest sufficient approach:** swap four literals for four function calls at their existing use sites. No new parameters, no new watcher, no new config. I confirmed `vitest.config.js` points `HOME` at a throwaway test home with no `~/.agents/instance`, so `owner()` already resolves to `UPSTREAM.split('/')[0]` = `'G-Eskayo'` in every existing test by default — the swap is behavior-preserving for every test that doesn't explicitly override the owner, which is exactly acceptance criterion 3 ("Gil's install unchanged") for free. I believe this default-fallback behavior is what the two earlier automated attempts ("mixed", then "regressed") missed or fought against — most likely either by not registering why the literal strings in tests still needed to match (they do, automatically, via the UPSTREAM fallback) or by mutating `MARVIN_ENGINE_DIR`/`MARVIN_INSTANCE_DIR` globally without restoring them, leaking a fake owner into unrelated tests. This plan touches no test's existing assertions — it only adds new ones.

**Resources:** `owner()` is already O(1) after first call (internal cache in `instance.js`); calling it at each use site instead of a module-level constant adds no measurable cost and exactly matches the ticket's own wording ("each reads `owner()` ... at call time").

**Capability:** leaves every install (not just Gil's) correctly scoped to its own GitHub account — a friend's Docs tab stops leaking calls at Gil's account and stops silently failing to find their own repos. Fits north star 5 directly (quoted in the ticket).

**Out of scope, flagged rather than guessed at (precedent: `docs/design/pipeline-g-eskayo-marvin-1150.md`'s identical call on its own ticket's Recurrence-check probe):** the ticket's `## Recurrence check` asks for "a probe counting Docs-tab GitHub calls made against an owner other than the install's `owner()`, from the app log." No such app-log-scanning probe mechanism exists yet for the Electron dashboard (the precedent cases found the same for the Python pipeline's `lib/purpose_metrics.PROBES`). Building one needs its own design (what "a GitHub call against the wrong owner" means once the hardcode is gone — there's no code path left that *can* call a different owner, so the probe would always read zero and isn't actually verifying anything new beyond the guard test). Per "What to build" + "Acceptance criteria" being the authoritative scope, I'm not building this probe; the PR will say so plainly, same as that precedent.

## Tests (written first)

Existing test files for these four files are left as-is — their current `'G-Eskayo'`-literal assertions keep passing unmodified because of the UPSTREAM fallback explained above; verify requires this stays true (no change without a corresponding test change).

New/changed:

1. **`dashboard/test/docs.test.js`** — new `describe('owner (ADR 0071): no hard-coded G-Eskayo')`, with a small local `withOwner(owner, fn)` helper (writes a temp `instance.json` to a temp dir, points `MARVIN_INSTANCE_DIR` at it, calls `instance.reset()` before/after, restores the env var — same shape as `dashboard/test/instance.test.js`'s `at()`):
   - `discoverDocFirstRepos`, `listRepoDocTree`, `fetchFileContent` each issue `gh` calls against the *configured* owner (e.g. `'pat-example'`), not `'G-Eskayo'`.
   - Misuse: a repo id that already carries an owner (`'someone/proj'`) passed to `fetchFileContent` is left untouched regardless of what `owner()` resolves to (not double-prefixed) — acceptance criterion 4 / "a person's mistake" case.
   - Stale state: call once with owner A, edit the temp `instance.json` to owner B, call `instance.reset()`, call again — the second call's `gh` args use B, the first call's didn't. Covers "owner() changes while the app runs" and "config edited mid-run."

2. **`dashboard/test/docs_local.test.js`** — new `describe('resolveLocalClone uses the configured owner')`:
   - With owner set to `'pat-example'`, a clone whose origin is `github.com/pat-example/proj` is matched; a same-named clone whose origin is `github.com/G-Eskayo/proj` is *not* matched (proves the owner is read, not assumed) — this is the "org-owned fork / wrong account" misuse case made concrete.

3. **`dashboard/test/docs_search.test.js`** — extend the existing `buildDocsIndex` "through the saved copy" test with a second case: `repos = [{ name: 'marvin', id: 'marvin' }]` (no `repo` field, exercising the fallback branch at line 26) under a configured owner — assert the saved-docs `probe`/`content` calls receive the owner-prefixed full id, not a `G-Eskayo/...` one.

4. **`dashboard/test/docs_service.test.js`** — new test on the no-catalog fallback path (`find()`'s `fallbackRepos` branch, `docs_service.js:58`): with a configured owner and a fake `saved: { content: vi.fn(...) }`, call `.content('marvin', 'CONTEXT.md')` and assert `saved.content` was called with the owner-prefixed id — this is the path that actually depends on `rec.repo` (via `saved.peek`/`saved.revalidate`/`loadRemoteImage`'s raw.githubusercontent.com URL), not just a cosmetic field.

5. **New `dashboard/test/docs_owner_guard.test.js`** — the ticket's required guard test: source-scans `docs.js`, `docs_local.js`, `docs_search.js`, `docs_service.js` (via `readFileSync(new URL(..., import.meta.url))`, reusing `ticket_repo.test.js`'s pattern) and asserts none contains the literal substring `G-Eskayo`, including comments (the stray mention at `docs.js:108` must be reworded, not just the assigned constant).

No Decisions section: nothing here needs the owner to choose — `owner()`, its test-harness fallback, and the source-scan test pattern are all pre-existing, settled patterns.

## Task List

1. `dashboard/electron/main/docs.js`: import `owner` from `./instance.js`; remove `const GH_OWNER = 'G-Eskayo'`; replace its 4 use sites (`fileExists`, `discoverDocFirstRepos`'s `repo list` call, the 3 URLs inside `listRepoDocTree`, and `fetchFileContent`'s `owner()}/${repo}` fallback) with `owner()` calls; reword the line-108 comment to drop the literal `G-Eskayo` mention.
2. `dashboard/electron/main/docs_local.js`: import `owner` from `./instance.js`; remove `const GH_OWNER = 'G-Eskayo'`; build `originRe` in `resolveLocalClone` from `owner()` at call time.
3. `dashboard/electron/main/docs_search.js`: import `owner` from `./instance.js`; change the fallback at line 26 from `` `G-Eskayo/${repo.name}` `` to `` `${owner()}/${repo.name}` ``.
4. `dashboard/electron/main/docs_service.js`: import `owner` from `./instance.js`; change the fallback at line 58 from `` `G-Eskayo/${id}` `` to `` `${owner()}/${id}` ``.
5. Add the new test cases described above to `docs.test.js`, `docs_local.test.js`, `docs_search.test.js`, `docs_service.test.js` (each introducing the small local `withOwner` helper, matching `instance.test.js`'s `at()` save/restore-env-var discipline so no test leaks a fake owner into another file).
6. Add `dashboard/test/docs_owner_guard.test.js` (the literal-`G-Eskayo` source-scan guard across all four files).
7. Run the full dashboard test suite (not just the touched files — per the full-suites-before-merge rule) and confirm no other test's fixed `'G-Eskayo'` expectations broke, before opening the PR. PR body states the Recurrence-check probe is out of scope, per the north-star-fit note above.