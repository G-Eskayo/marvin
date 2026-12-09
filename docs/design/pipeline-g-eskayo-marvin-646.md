## North-star fit

- **Reuses before adding anything new:** `lib/instance.py`'s existing `engine_repo()`/`owner()`/`tickets_repo()` chain (ADR 0071) and `lib/tests/test_instance.py`'s `at()` temp-instance fixture; the dashboard's already-wired `createInstanceHandlers()` + `instance:features`/`instance:setFeature` IPC pair (`dashboard/electron/main/index.js:481-483`, `preload/index.js:146-147`) as the template for the new `instance:get`; `dashboard/webhook-server/deny.js:4`'s existing cross-package `import … from '../electron/main/mr_repos.js'` as the template for every webhook-server file that needs `instance.js`; `lib/launchd/install_code_sync.sh`'s sed/plutil/backup/bootout/bootstrap block as the template for the new shared installer; `lib/tests/conftest.py`'s 20+ existing autouse-monkeypatch isolation fixtures as the template for the one new fixture this needs.
- **Simplest sufficient approach:** two small accessor pairs (`is_configured`/`require_configured` in each twin module) plus literal-for-accessor swaps across already-identified files. No new state, no new infra. Checked against Gil's own real `~/.agents/instance/instance.json` (no `owner`/`engine_repo`/`tickets_repo` keys at all — he relies purely on `origin`): "configured" has to mean *an origin resolves OR instance.json sets one of the three keys*, not "instance.json is non-empty." Getting this wrong would lock Gil's own machine out, so this was verified against real state rather than guessed.
- **Resource cost:** `is_configured()` reads the same already-`lru_cache`d `_config()`/`_origin_repo()` calls — O(1) after first call, no new network/subprocess calls. The plist/install work is pure text templating.
- **Capability:** this is leak-closing plumbing (a second user's MR Review already showed Gil's public PRs) — it doesn't change what anyone does by hand, so north star 3's "more capable or more passive" test doesn't apply; it's a precondition for north star 2 (another person's MARVIN must never silently touch Gil's accounts).

**Corrections to the ticket as written:** the "~9 remaining plists" in the 2026-10-25 comment is stale — `Grep` for `/Users/gileskayo` across the repo finds **18** hardcoded plists (11 under `config/launchd/`, 3 under `brain-map/launchd/`, plus the `-fallback` variants in `skills/improve/` and `skills/research-colony/` that the comment omitted), and the comment's named `config/launchd/com.marvin.open-loops.plist` **does not exist** in this tree. The plan below fixes the real set found by search, not the stale list. `lib/portfolio_elements.py:122`'s `"© Copyright {{YEAR}} Gil Eskayo"` is also a personal-data offender the issue didn't name explicitly but the AC's "names… moved to the instance" line covers; it's folded into Decision `identity-field` below.

## Why the last attempt was rejected, and the fix

Code review on the prior attempt found: `require_configured()` was called first thing inside `claim_next_ticket`, `run_ticket.run`, `mr_raiser.raise_mr`, `purpose_metrics.run` — *before* any of those functions' injected `list_claimed=`/`open_pr=`/etc. fakes get used. Every existing unit test of those four functions calls them directly (no CLI), so on a clean checkout/CI (`instance.is_configured()` false) they all now raise instead of exercising their fakes. Moving the guard to each CLI `main()` doesn't fix it either — several of these are also called as library functions from `ticket_pipeline.build()`/cron, not only from a CLI.

**Resolution:** add one new autouse fixture to `lib/tests/conftest.py` (same shape as its existing `_isolate_*` fixtures) that defaults every test to a *configured* temp instance, reusing `test_instance.py`'s `_engine()`/`at()` machinery (extracted into a small shared `lib/tests/instance_support.py` so both files import it instead of duplicating it). The guard then stays at the real logical entry point inside each function — which is what "every writer fails loudly" actually requires — and the hundreds of existing fake-injecting tests are protected the same way `_no_real_github`/`_no_real_gh_token`/etc. already protect other global state, with no per-test-file changes needed. Tests that need the *unconfigured* path override the fixture locally, exactly like `test_pull_only_node` already overrides `_full_node_by_default`.

## Tests to write first

**A. `instance.is_configured()`/`require_configured()` (and the JS twins)**
1. `is_configured()` is True when only `origin` resolves (Gil's real-world case: no instance.json keys at all).
2. `is_configured()` is True when `instance.json` sets `engine_repo`/`owner`/`tickets_repo` with no origin.
3. `is_configured()` is False with no origin and an empty/missing `instance.json` — the exact 2026-10-25 audit scenario.
4. `require_configured()` raises `NotConfiguredError` in case 3; no-ops in cases 1/2.
5. The raised error's message never contains `G-Eskayo` or any real owner string (generic "no engine repo is configured" text).
6. Malformed `instance.json` (invalid JSON, a list, a directory, zero bytes) behaves as case 3, reusing `_config()`'s existing catch.
7. Mirror 1–6 in `instance.js` (`isConfigured`/`requireConfigured`, including `readConfigFile()`'s `parseFailed` branch).

**B. The exact prior regression**
8. `claim_next_ticket`, `run_claim_cycle`, `run_ticket.run`/`build`, `mr_raiser.raise_mr`, `purpose_metrics.run`, `ticket_pipeline.main` — their full *existing* test suites still pass unmodified under the new default-configured fixture (no call reaches real `gh`/`git`).
9. The same six entry points, with the fixture overridden to an *unconfigured* instance, raise `NotConfiguredError`/throw **before** their injected fake/mock is ever called — assert the fake recorded zero calls, not just that an exception happened.

**C. "every `gh` call reads from the instance" (the literal AC)**
10. With `at(origin="https://github.com/acme/marvin.git")`, every constructed `subprocess`/`exec` argv and URL from `ticket_claim`, `run_ticket`, `mr_raiser`, `purpose_metrics`, `ticket_pipeline`, and the `mr:ticketContext`/`decisions:submit`/`mr:sendBackForOptions` IPC handlers contains `acme/marvin` and never contains `G-Eskayo`.
11. Same assertion for `activity.js`, `mr_repos.js` (`MARVIN_REPO`), `ProposalsSection.jsx`'s issue URL, `MrReview.jsx`'s repo compare, `IssueBody.jsx`/`Markdown.jsx`'s bare-name resolution, `ProjectBoard.jsx`'s `hasTimeline`, `boot_data.js`'s memory-dir slug, and webhook-server's `changelog.js`/`deny.js`/`rebuild_check.js`/`ticket_stages.js` (incl. `KNOWN_OWNERS`).

**D. The ratchet**
12. `test_no_new_engine_file_hard_codes_an_owner_account_or_machine` passes with zero offenders.
13. `test_the_grandfathered_list_only_shrinks` passes against an empty grandfathered file (`set("".split())` → `set()`, no crash).
14. A newly-added file with a literal `"G-Eskayo"` still fails the ratchet (misuse: a future person's mistake of hardcoding again) — mirrors the existing `test_the_ratchet_catches_a_quoted_owner_but_not_a_comment`.

**E. Plist/install (bad input, repeats, stale state, wrong permissions)**
15. `install_plist.sh` run twice in a row is idempotent and both runs succeed (reuses `install_code_sync.sh`'s backup+lint+bootout+bootstrap shape).
16. `install_plist.sh` given a missing/unreadable source plist fails loudly, writing nothing to `LaunchAgents`.
17. `install_plist.sh` given a plist that fails `plutil -lint` aborts before touching the real `LaunchAgents` file (the existing `.new`-then-`mv` pattern already protects this).
18. Every one of the 18 real offending plists is templated with `__HOME__` and contains zero literal `/Users/gileskayo` afterward (grep-based test, same style as the ratchet).
19. No `install.sh` under `skills/improve/`, `skills/research-colony/`, `brain-map/`, or a new `config/launchd/` installer contains a bare `cp .*\.plist` call.

**F. Personal names (AC4) — Decision-dependent, see below**
20. `mr_raiser.AUTHOR`/`_author_args()` reflect the configured identity with a fake instance; with none configured, fall back per the chosen Decision option — never literally "Gil Eskayo".
21. `portfolio_elements.py`'s copyright rule renders the configured display name; with none configured, falls back per the chosen Decision option — never literally "Gil Eskayo".

**G. Dependency failure / H. stale cache**
22. `git remote get-url origin` failing (not a repo, no git, timeout) still resolves correctly to "unconfigured" through `require_configured()` rather than crashing it (reuses the existing try/except).
23. A correctly-configured *foreign* instance whose `gh` calls fail/are unauthenticated hits only each module's existing error handling — the new guard adds no new failure mode when the instance **is** configured.
24. `instance.reset()` flips `is_configured()`'s answer too (it's derived from the already-cached `_config()`/`_origin_repo()`, not a separate cache) — mirrors `test_the_config_file_is_read_once_per_process`.

## Decisions
<!-- marvin:decisions -->
### identity-field: How should a non-Gil instance supply the human name/email that `mr_raiser`'s commit author and `portfolio_elements.py`'s copyright line need (`owner()` only gives a GitHub-login slug, not "Gil Eskayo")?
- [ ] A: New optional `instance.json` field (e.g. `"identity": {"name", "email"}`); when unset, `mr_raiser.AUTHOR` falls back to the engine checkout's `git config user.name`/`user.email`, and the portfolio copyright rule is skipped entirely
- [ ] B: Same new field, but when unset both fall back to the GitHub-login string from `owner()` (e.g. "G-Eskayo") instead of reading local git config
- [ ] C: No new field — always derive the commit author from `git config user.name`/`user.email` in the engine checkout, and require the portfolio copyright rule to be configured as a precondition of turning the `portfolio` feature on (not a separate instance field)

## Task List

1. `lib/instance.py` / `dashboard/electron/main/instance.js`: add `is_configured()`/`isConfigured()`, `require_configured()`/`requireConfigured()`, `NotConfiguredError` (Python exception / JS `Error` subclass). Tests A1–A7, H24.
2. `lib/tests/instance_support.py` (new, shared by `conftest.py` and `test_instance.py`) + one new autouse fixture in `lib/tests/conftest.py` defaulting every test to a configured temp instance. Tests B8.
3. Wire `require_configured()`/`requireConfigured()` into the real entry points: `ticket_claim.claim_next_ticket`, `run_ticket.run`/`build`, `mr_raiser.raise_mr`, `purpose_metrics.run`, `ticket_pipeline.main`, and the `decisions:submit`/`mr:ticketContext`/`mr:sendBackForOptions` IPC handlers. Tests B9, C10 (partial), G22–23.
4. Swap `REPO = "G-Eskayo/marvin"` → `REPO = instance.tickets_repo()` in `ticket_claim.py`/`run_ticket.py`/`ticket_pipeline.py`; `REPOS = (instance.tickets_repo(),)` in `purpose_metrics.py`; confirm `ticket_coordination.REPO` still resolves. Resolve `identity-field` and update `mr_raiser.AUTHOR`/`CO_AUTHOR`. Tests C10 (rest), F20.
5. Sweep the remaining ~75 `lib/*.py` and `skills/**/scripts/*.py` files on `lib/tests/instance_grandfathered.txt`, replacing each literal with the matching `instance.*()` call; fix `lib/portfolio_elements.py`'s copyright rule per the same Decision. One commit per logical cluster (board/merge/health, portfolio, session/handoff/research, brain-map), not per file. Tests F21.
6. Sweep `dashboard/electron/main/*.js` (`activity.js`, `boards.js`, `deliverables.js`, `docs*.js`, `mr_repos.js`, `ticket_input.js`) and `dashboard/webhook-server/*.js` (`changelog.js`, `deny.js`, `rebuild_check.js`, `ticket_stages.js` incl. `KNOWN_OWNERS`) to import from `instance.js` (webhook-server importing cross-package exactly as `deny.js` already does). Tests C11 (js files).
7. Fix `dashboard/electron/main/boot_data.js`'s hardcoded `-Users-gileskayo` memory-dir slug to derive from `homedir()` directly — a `$HOME`-derivation bug, independent of `instance.js`.
8. Add `get` to `createInstanceHandlers()` returning `{owner, engineRepo, ticketsRepo, configured}`; wire `ipcMain.handle('instance:get', ...)` beside the existing two lines in `index.js`; expose `window.api.instance.get()` beside the existing two in `preload/index.js`.
9. Fix `ProposalsSection.jsx:219`, `MrReview.jsx:446/547`, `IssueBody.jsx`, `Markdown.jsx`, `ProjectBoard.jsx`, `PortfolioHub.jsx`'s placeholder text to read from `window.api.instance.get()`; add the "not set up" banner on `!configured`; update `dashboard/scripts/*_evidence.mjs`. Tests C11 (jsx/evidence files).
10. Extract `install_code_sync.sh`'s and `mobile-backend/install.sh`'s duplicated sed/plutil/backup/bootout/bootstrap block into `lib/launchd/install_plist.sh "$LABEL" "$SRC"`; update both to call it. Tests E15–17.
11. Template the real 18-plist set (`config/launchd/*` ×11, `brain-map/launchd/*` ×3, `skills/improve/com.marvin.daily-digest{,-fallback}.plist`, `skills/research-colony/com.marvin.research-colony{,-fallback}.plist`) with `__HOME__`, matching `com.marvin.code-sync-push.plist`'s format; add install steps calling `install_plist.sh` to `skills/improve/install.sh`, `skills/research-colony/install.sh`, `brain-map/install.sh`, and a new `config/launchd` installer (none exists today). Tests E18–19.
12. Empty `lib/tests/instance_grandfathered.txt`; run the full suite plus both ratchet tests as the final gate. Tests D12–14.