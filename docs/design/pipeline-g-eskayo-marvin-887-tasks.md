1. `docs.js`: drop `const GH_OWNER = 'G-Eskayo'`; import `owner` from `./instance.js`; replace each use (`fileExists`, `discoverDocFirstRepos`, `listRepoDocTree`, `fetchFileContent`) with a call to `owner()` taken at the top of that function.
2. `docs_local.js`: drop `const GH_OWNER = 'G-Eskayo'`; import `owner` from `./instance.js`; compute it inside `resolveLocalClone` when building `originRe`.
3. `docs_search.js`: import `owner` from `./docs.js`'s sibling `./instance.js`; replace the `` `G-Eskayo/${repo.name}` `` fallback in `buildDocsIndex` with `` `${owner()}/${repo.name}` ``.
4. `docs_service.js`: import `owner` from `./instance.js`; replace the `` repo: `G-Eskayo/${id}` `` fallback in `find()` with `` repo: `${owner()}/${id}` ``.
5. Add the fork-origin, org-fork+config, and mid-run-owner-change test cases (#1–#3 above) to `docs.test.js`, `docs_local.test.js`, `docs_search.test.js`, `docs_service.test.js`, reusing `instance.test.js`'s temp-engine-dir helper.
6. Add/extend the explicit-owner-not-double-prefixed case (#4) in `docs_search.test.js` and `docs_service.test.js` where not already covered.
7. Add the corrupt-`instance.json` misuse case (#6) against one of the four files.
8. Add the new guard test file (#7) scanning all four files for the literal `G-Eskayo`.
9. Run the full existing test suite for these four files unmodified to confirm Gil's install behavior is unchanged (#5), then the full dashboard suite before considering this done (per the repo's full-suite rule for anything touching shared files).