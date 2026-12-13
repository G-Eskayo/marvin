## North-star fit

**Reuses:** the engine/instance split is already half-built — `lib/instance.py` and `dashboard/electron/main/instance.js` (ADR 0071 steps 1–2, PRs #633 and the follow-up) already derive `engine_repo()`/`owner()`/`tickets_repo()`/`ownerName()`/`featureEnabled()`, and 19 files already import them correctly (`lib/support.py`, `dashboard/electron/main/profiles.js`, etc. — verified via grep). This ticket is purely the sweep PR #633 deferred, plus the "fail loudly when unset" extra AC added 2026-10-25. Nothing new is invented at the derivation layer. The test-isolation defect from the last failed attempt is fixed by generalizing a pattern **already in this repo**: `lib/tests/conftest.py`'s autouse-fixture-with-module-opt-out (`_full_node_by_default`, `_no_real_snapshots_or_attempts`) and, on the JS side, `dashboard/test/instance.test.js`'s own save/restore-env approach, generalized into the existing global `setupFiles` entry (`dashboard/test/support/assert_temp_home.js`). The plist fix reuses `lib/launchd/com.marvin.code-sync-push.plist`'s `__HOME__` template and `install_code_sync.sh`'s `sed`/`plutil`/`bootstrap` block, and the plist *test* reuses `lib/tests/test_no_hardcoded_home.py` (just missing `*.plist` from its glob today — confirmed: that's the entire reason 18 plists still hardcode `/Users/gileskayo` without failing anything). The IPC pattern for `instance:get` reuses the existing `createInstanceHandlers()`/`ipcMain.handle('instance:features'...)`/preload cluster verbatim.

**Simplest sufficient approach:** no new test infrastructure, no new install mechanism beyond the one genuinely missing (9 `config/launchd/*.plist` with no installer at all — verified directly, not inherited from the stale prior-attempt text embedded in this issue's comments, some of which no longer matches current code, e.g. `boot_data.js:23` has no `gileskayo` string today).

**Resources:** this is a correctness/portability sweep, not new capability — it spends tokens (82+ file edits) to buy a real property (a friend's clone never touches `G-Eskayo/marvin`), and the repeated past failures were verification **timeouts** on the whole-suite gate, not logic defects, so the plan is ordered into small, independently-testable commits per the issue's own "one commit per logical cluster" line, which I verified is sound advice rather than blindly inheriting it.

**User capability:** this is infra for a second person's install; it doesn't change what Gil does day to day, but it's the blocking piece for "another person can run MARVIN" (ADR 0071 build-order step 3), which several roadmap items wait on.

**Machine:** no machine-specific concern; plan-only work happens here in the worktree.

---

## Current state (verified, not assumed)

- `lib/instance.py` / `dashboard/electron/main/instance.js`: present, working, no `is_configured`/`require_configured` yet.
- `lib/tests/instance_grandfathered.txt`: 82 files, unchanged — nothing from a prior failed attempt survived in this tree.
- Blockers (#636 push guard, #633 ratchet test) are both merged.
- The ratchet's `IDENTITY` regex only flags **quoted string literals**, never comment lines or docstring prose — so the many `(G-Eskayo/marvin#NNN)` ticket citations in docstrings/comments across the codebase are **not** offenders and must not be touched.
- The prior failed attempt's embedded plan (visible in the issue's retry comments) contains at least one stale claim (`boot_data.js:23`'s `-Users-gileskayo` slug — not present in the file today) and an inflated plist count (9 vs. the actual 18). I verified the real scope directly instead of inheriting it.
- Real plist scope: **18 files** hard-code `/Users/gileskayo` (verified by grep); 3 already use `__HOME__` correctly (`code-sync-push`, `mail-sorter.ACCOUNT`, `mobile-backend`) and are out of scope.
- Real install-script scope: of the 18, **6** are already routed through one Python function (`lib/brief_fallback.py:install()`, covers the daily-digest/research-colony/morning-brief pairs) that copies the plist **verbatim with no substitution** — the actual bug location; **3** go through `brain-map/install.sh` / `brain-map/scripts/install-snapshot-jobs.sh`, also naive `cp`; **9** (`config/launchd/*.plist`: cleanup-sweep, usage-scan, seal-beta-ingest, peer-care-ipn, peer-care-im-back, nightly-reset, main-health-nightly, history-load, aerial-watch) have **no installer at all** and say "cp this by hand" in their own header comment (verified on `cleanup-sweep.plist`).
- `lib/tests/test_no_hardcoded_home.py` already asserts zero `/Users/gileskayo` hits repo-wide, but its `git grep` glob (`*.py *.sh *.json *.js *.jsx *.ts`) omits `*.plist` — that single omission is why the ratchet never caught the 18 plists.

## Decisions

<!-- marvin:decisions -->
### author-identity: How should the pipeline's commit author (`mr_raiser.AUTHOR`) be derived for a non-Gil instance?
- [ ] A: New `instance.json` fields `author_name`/`author_email`; `AUTHOR` built from them, falling back to `owner()`-derived noreply address when unset
- [ ] B: Derive from the engine checkout's own `git config user.name`/`user.email` at import time (what the original code deliberately rejected for Gil's own multi-Mac consistency, but is the normal case for a different owner's own machine)
- [ ] C: Keep `AUTHOR` Gil-specific as a `UPSTREAM`-only default inside `instance.py`, require every other instance to set `author_name`/`author_email` explicitly (no config → `require_configured`-style loud error on first MR raise, never a silent generic value)

### banner-scope: When an instance has no repo configured, where does the dashboard's "not set up" state show?
- [ ] A: A single global banner that replaces the whole dashboard shell until configured
- [ ] B: Per-tab empty states only on the tabs that read `ticketsRepo()`/`engineRepo()` (MR Review, Activity, Docs, Proposals, Boards), everything else usable
<!-- /marvin:decisions -->

## Tests to write first

Python (`lib/tests/test_instance.py`, extended):
1. `is_configured()` is `False` with no origin and an empty/missing `instance.json`; `True` once origin resolves OR `instance.json` sets `engine_repo`/`owner`/`tickets_repo`.
2. `require_configured()` raises a typed `NotConfiguredError` (not a bare `Exception`) when unconfigured, with a message naming what's missing.
3. `require_configured()` does **not** raise once any one of the three config paths is set.
4. Mirror 1–3 for `isConfigured()`/`requireConfigured()` in `instance.js`.
5. **Regression test for the exact must-fix from the last failed review**: a test that calls `claim_next_ticket`/`run_ticket.run`/`mr_raiser.raise_mr`/`purpose_metrics.run` with injected fakes and an *unconfigured* `MARVIN_INSTANCE_DIR`, asserting it still succeeds (proves the new conftest-level autouse fixture, not the call site, is what satisfies the guard for unit tests) — this is the test the prior attempt lacked.
6. A fake instance `acme/marvin` (`at(origin="https://github.com/acme/marvin.git")`): run each of `ticket_pipeline`, `ticket_claim`, `run_ticket`, `mr_raiser`, `purpose_metrics`, and the dashboard's `activity.js`/`mr_repos.js`/`ticket_stages.js` (webhook) with injected fakes capturing every outbound `gh`/subprocess argv, and assert no captured call contains `"G-Eskayo"` anywhere.
7. `test_the_grandfathered_list_only_shrinks` and `test_no_new_engine_file_hard_codes_an_owner_account_or_machine` both pass with an **empty** `instance_grandfathered.txt`.
8. `lib/tests/test_no_hardcoded_home.py`: add `"*.plist"` to the grep glob; assert zero hits (covers all 18, forces the templating to actually land, not just be claimed).
9. `brief_fallback.install()`: with a fake `home=tmp_path`, assert the installed plist's bytes contain `str(tmp_path)` and never `__HOME__` nor the real machine's home — this is the actual substitution-bug regression test (today it writes the source bytes unchanged).
10. Project: `lib/launchd/install_plist.sh` (or equivalent shared helper): given a template with `__HOME__` and a target `$HOME`, the installed file at the destination has `__HOME__` replaced and passes `plutil -lint`.
11. Decisions-format lint: the Decisions section above itself round-trips through `dashboard/webhook-server/decisions.js`'s parser (sanity check before posting the PR), per `docs/agents/decisions-format.md`.

Adversarial / "how we'll try to break it" cases (ticket's own list plus misuse not named there):
12. Corrupt/non-dict `instance.json` → `is_configured()` is `False` (never crashes), `require_configured()` raises the same typed error as "missing", not a `json.JSONDecodeError`.
13. `instance.json` present but every field is an empty string / whitespace → treated as unset (reuses `_str()`'s existing `.strip()` guard — add a test, don't change the guard).
14. Concurrent calls into `claim_next_ticket`/`run_ticket.run` from two machines against the same (configured) instance — confirm the new guard adds no new shared mutable state (it's a pure read), so no new race is introduced.
15. Wrong permissions: `instance.json` unreadable (chmod 000) → same as corrupt/missing, never an uncaught `PermissionError` (extend `_config()`'s existing `except (OSError, ValueError)`).
16. A machine whose `origin` remote is missing entirely (fresh clone, no push yet) vs. one whose origin is a non-GitHub host (e.g. a self-hosted gitea mirror) → both read as unconfigured, not a regex `AttributeError`.
17. Repeats: calling `require_configured()` thousands of times in the dispatcher's scan loop costs nothing new (reuses the already-`lru_cache`d `_config()`/`_origin_repo()`; add a test asserting call count to the underlying `git remote get-url` stays O(1) across a loop).
18. A person's mistake: `instance.json` has `tickets_repo` set but `engine_repo`/`owner` left at the `UPSTREAM` default (half-configured) → still resolves `tickets_repo()` correctly and is NOT treated as "unconfigured" (ticket writers must target the ticket repo even if the engine repo check-out itself has no origin, e.g. a tarball download).
19. Stale state: an instance that *was* configured, then `instance.json` is deleted mid-process → `reset()` is required to see the change (documented O(1)-per-process behavior); test that a *new* process (not a cached one) picks up "now unconfigured" immediately.
20. JS-side equivalent of 12–16, since `instance.js` has its own independent parse/cache path (`readConfigFile`, `load()`).

## Task List

1. **`instance.py`/`instance.js` primitives.** Add `is_configured()`/`isConfigured()` and `require_configured()`/`requireConfigured()` (raising a typed `NotConfiguredError` / `Error` subclass) to `lib/instance.py` and `dashboard/electron/main/instance.js`. Tests 1–4, 12–13, 15–16, 19–20.

2. **Test-isolation fix (root cause of the last rejection).** Add an autouse fixture to `lib/tests/conftest.py` (same shape as `_full_node_by_default`/`_no_real_snapshots_or_attempts`: configures a valid temp instance by default, opts out for `test_instance.py` and any test module that explicitly exercises unconfigured behavior) and a symmetric addition to `dashboard/test/support/assert_temp_home.js`'s `setupFiles` (generalizing `instance.test.js`'s own save/restore-env `beforeEach`/`afterEach`) so every other test gets a safe, fake-but-configured instance by default. Test 5.

3. **Wire the guard at real entry points**, informed by step 2 so existing dependency-injected unit tests are unaffected: `lib/ticket_pipeline.py` (dispatch/claim entry), `lib/ticket_claim.py` (`claim_next_ticket`), `lib/run_ticket.py` (`run`), `lib/mr_raiser.py` (`raise_mr`), `lib/purpose_metrics.py` (`run`), and the `decisions:submit`/`mr:ticketContext`/`mr:sendBackForOptions` IPC handlers in `dashboard/electron/main/index.js`. Tests 3, 5, 14, 17.

4. **Swap the core pipeline literals**: `REPO = "G-Eskayo/marvin"` → `REPO = instance.tickets_repo()` in `ticket_pipeline.py`/`ticket_claim.py`/`run_ticket.py`; `REPOS = (...)` likewise in `purpose_metrics.py`; confirm `ticket_coordination.REPO = ticket_claim.REPO` still resolves. Resolve the **author-identity** Decision above and apply it to `mr_raiser.AUTHOR` (keep `CO_AUTHOR` as-is — it names the bot, not a person, and doesn't match the ratchet regex). Test 6.

5. **Sweep the remaining `lib/*.py` and `skills/**/scripts/*.py` grandfathered files** (full list: `lib/tests/instance_grandfathered.txt`, 82 entries minus the ones handled in steps 4/6/9) — one commit per cluster: ticket-pipeline support files, board/merge-policy files, portfolio/project files, skills scripts, brain-map scripts. Each swaps its literal for the matching `instance.*()` call.

6. **Sweep `dashboard/electron/main/*.js`** (`activity.js`, `boards.js`, `deliverables.js`, `docs*.js`, `mr_repos.js`, `ticket_input.js`) and **`dashboard/webhook-server/*.js`** (`changelog.js`, `deny.js`, `rebuild_check.js`, `ticket_stages.js` — including replacing `KNOWN_OWNERS = { 'g-eskayo': 'G-Eskayo' }` with a lookup derived from `owner()`) to import from `instance.js` instead of redefining `MARVIN_REPO` locally.

7. **`instance:get` IPC**, reusing the existing cluster exactly: add a `get` handler to `createInstanceHandlers()` returning `{owner, engineRepo, ticketsRepo, configured}`, register `ipcMain.handle('instance:get', handlers.get)` beside the existing `instance:features`/`instance:setFeature` lines in `dashboard/electron/main/index.js`, expose as `window.api.instance.get()` in `preload/index.js` beside `instance.features`.

8. **Sweep renderer components**: `ProposalsSection.jsx:220`, `MrReview.jsx:547`, `IssueBody.jsx:59`, `Markdown.jsx:64`, `PortfolioHub.jsx:635`, `ProjectBoard.jsx:664` — each via `window.api.instance.get()`. Add the "not set up" state per the **banner-scope** Decision above. Update `dashboard/scripts/*_evidence.mjs` the same way.

9. **Plist templating**: replace `/Users/gileskayo` with `__HOME__` in all 18 affected plists (listed above), matching `com.marvin.code-sync-push.plist`'s exact format. Add `*.plist` to `test_no_hardcoded_home.py`'s grep glob. Test 8.

10. **Fix the actual substitution bug**: `lib/brief_fallback.py:install()` currently writes the source plist's bytes verbatim — add `__HOME__` → `str(home)` substitution before `write_bytes` (fixes daily-digest/research-colony/morning-brief pairs, 6 files in one place). Extract the `sed`/`plutil -lint`/`bootout`/`bootstrap` block already in `install_code_sync.sh` into one small shared helper (`lib/launchd/install_plist.sh LABEL SRC`); update `brain-map/install.sh` and `brain-map/scripts/install-snapshot-jobs.sh` to call it instead of a plain `cp`; add one new install script for the 9 orphaned `config/launchd/*.plist`, replacing each one's "cp this by hand" header comment with the real command. Tests 9, 10.

11. **Close-out gate**: empty `lib/tests/instance_grandfathered.txt`; run `lib/tests/test_instance.py`, `dashboard/test/instance.test.js`, every touched module's own test file, and the two ratchet tests (`test_no_new_engine_file_hard_codes_an_owner_account_or_machine`, `test_the_grandfathered_list_only_shrinks`) as the final gate before raising the PR.