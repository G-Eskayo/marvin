I now have enough grounding to write the full plan.

## North-star fit

Reuses the exact peer-read-over-ssh pattern already proven in `lib/usage_report.py::report`/`lib/plan_usage.py::report` (local rows + `ssh(host, "cat ~/.claude/logs/<file>")` for a peer's file, `reachable`/`problem` flags on failure) for finding 6, and `lib/health_checks.py::merge_machines`'s `kind == "desktop"` registry lookup for "the sweep owner" (findings 6 and 7), instead of inventing a new cross-machine mechanism. It also reuses `accounts.py`'s existing `Ctx.primary`/`Ctx.pull_only` flags (already computed in `_ctx_here`, already used for `needed=lambda ctx: ctx.primary` on `marvin-bot`/`ngrok`) rather than adding new state. No new service, daemon, or storage format is introduced — all fixes are small, targeted edits to the two files the audit already named (`lib/accounts.py`, `dashboard/src/lib/accounts_view.js`) plus their direct collaborators (`lib/health_checks.py`, `dashboard/electron/main/accounts.js`, `dashboard/src/components/AccountsPanel.jsx`).

It is the simplest sufficient approach: each finding gets a local, mechanical fix at its root cause (a wrong gate, a missing honesty label, a missing peer-read) rather than a redesign of the Accounts card. It spends a little more disk/CPU only where truth requires it (one ssh `cat` for a peer-read, already cheap and already done elsewhere); it saves resources by *removing* a duplicate full network sweep + duplicate alert pass that the MacBook currently runs needlessly (finding 7) — net resource reduction, not increase. It runs on whichever machine the dashboard is open on (Mac Mini or MacBook); the sweep-owner gate (`ctx.primary`) is evaluated per-machine already, so no machine-specific code is needed.

It leaves Gil more capable, not more passive: the whole point (per his own purpose statement) is that a credential problem surfaces *before* work fails, on whichever machine he's looking at, with an honest "I don't know" instead of a comforting lie — this is corrective truthfulness, not automation that does something for him.

## What I read

- `lib/accounts.py` (full) — `Ctx`, `ACCOUNTS` inventory, `check_one`, `check_here`, `sweep`, `sweep_and_alert`, `check_remote`, `rejudge_remote`, `judge`.
- `dashboard/src/lib/accounts_view.js` (full) — `accountsSummary`, `STATE_VIEW`, `ORDER`.
- `dashboard/electron/main/accounts.js` (full) — `readAccountsStatus`, `mergeLocal`, `renewPlan`, `createAccounts`.
- `dashboard/src/components/AccountsCard.jsx`, `AccountsPanel.jsx` (full) — rendering, where `problem`/`checkedAt` would surface.
- `lib/health_checks.py` (relevant sections) — `merge_machines` (the `kind == "desktop"` primary lookup), `react_to_accounts` (the 15-min sweep hook).
- `lib/machine_profile.py` (relevant sections) — `registry_id`, `pull_only`, `remote_devices`, `_load_registry`.
- `lib/usage_report.py` / `lib/plan_usage.py` (relevant sections) — the peer-read-over-ssh pattern to copy.
- `lib/mail_sorter.py` (relevant sections) — for finding 8, confirmed there is **no** durable health/status file today, only a one-shot `notify.notify` + `error_log.record` on auth failure.
- `lib/tests/test_accounts.py`, `dashboard/test/accounts_view.test.js`, `dashboard/test/accounts.test.js`, `dashboard/test/accounts_panel.test.jsx` (test names only) — existing coverage and naming conventions.
- Issue #1419 body and all 3 comments (triage defaults, two prior automated-run failure notes — both environment/timeout issues, not design feedback).
- `docs/agents/decisions-format.md` for the Decisions block syntax.

**Correction to the ticket's framing:** finding 6/7's "only the Mini runs the sweep" is described as today's *observed* behavior, but reading `sweep_and_alert` shows it's gated only on `ctx.pull_only`, not on being the sweep owner — so the MacBook (a full node) running its own competing sweep is a live bug waiting to happen, not just a latent one. The fix (below) makes the gate match the owner's stated invariant exactly.

## Design, finding by finding

**1–2 (false green: empty/all-unreachable rows, no staleness check)** — fix together in `accountsSummary` (`dashboard/src/lib/accounts_view.js`), the single root cause being the headline/severity fallback defaulting to `'works'`/green:
- `worst` must default to `null` (→ severity `'unmonitored'`) when `all.length === 0`, not `'works'`.
- Headline: after the existing `failed`/`expiring` branches, add — `live.length === 0` (no rows beyond `not_set_up`/`not_needed`) → *"Nothing checked yet"*; `live.every(r => r.state === 'unreachable')` → *"Couldn't verify any accounts"*; else fall through to the staleness check before `'All signed in'`.
- Staleness: add `generatedAt`/`now`/`staleAfterMs` params (default `2 * 15 * 60_000` ms — twice the 15-minute sweep interval `react_to_accounts` runs on, per the ticket's own purpose metric). Per machine-group, take the newest `checked_at` among its rows; a group whose newest `checked_at` is older than `staleAfterMs` (or unparsable) is `stale`. If any group with rows is `stale` and nothing is failed/expiring, headline becomes *"Last checked Xh ago — may be stale"* and severity is forced to at best `'unmonitored'` (never green).

**3 (ngrok false green on a config check)** — add a new state `"configured"` (honest: "a config check, not a live login") to `STATES`/`ALERTABLE` exclusion in `lib/accounts.py`, and have `check_ngrok` return `state: "configured"` instead of `"works"`. In `accounts_view.js`: add `STATE_VIEW.configured = { severity: 'unmonitored', word: 'Configured (not verified live)' }`, insert `'configured'` into `ORDER` right after `'unreachable'`, and treat it like `'unreachable'` in the finding-1 "all unverified" headline check (both go in a shared `UNVERIFIED` set). `ngrok`'s `alert: false` is already set, so no alerting change needed.

**5 (false red: Mac keychain checks over SSH)** — add `via_ssh: bool` to `Ctx` (computed in `_ctx_here` as `"SSH_CONNECTION" in os.environ`, injectable for tests). At the top of `check_claude_login` and `check_gh_login`, when `ctx.platform == "darwin" and ctx.via_ssh`, short-circuit to `{"state": "unreachable", "detail": "can't verify over SSH: the login keychain is locked for this session"}` before touching the keychain or shelling to `gh`. This is general (any Mac, any keychain-backed check run over SSH), matching the finding's own generalization, and costs nothing extra (it skips the call rather than making one that would fail anyway).

**6 (MacBook can't see other machines)** — add `lib/accounts.py::peek(ssh=None)`: finds the registry's sweep owner the same way `health_checks.merge_machines` does (`next(i for i, info in registry.items() if info.get("kind") == "desktop")`), and if that owner isn't this machine, does exactly what `usage_report.default_ssh`/`plan_usage.report` already do for a peer file — `ssh(host, "cat ~/.claude/logs/accounts-status.json")`, parsed — returning `{generated_at, by, accounts, problem}`. Exposed as a new `peek` CLI subcommand (`--json`). In `dashboard/electron/main/accounts.js::createAccounts().list()`: when the local `readAccountsStatus` read comes back with a `problem` (missing/unreadable), attempt `execFile(PY, [ACCOUNTS_PY, 'peek', '--json'])` and use its result **only on success**; on failure, leave `saved.problem` exactly as today (already correct — it's just never rendered). In `AccountsPanel.jsx`, render `view.problem` (e.g. *"Can't see the other machines' accounts right now (missing)"*) alongside the existing `view.freshProblem` note — today it's computed but silently dropped.

**7 (false second sweep + duplicate alerts)** — one-line root-cause fix: change `sweep_and_alert`'s guard in `lib/accounts.py` from `if ctx.pull_only: return {}` to `if not ctx.primary: return {}`. `ctx.primary` is already exactly "this machine is the `kind == desktop` sweep owner and not pull-only." Because `electron/main/accounts.js::renewPlan`'s on-exit hook already just runs `accounts.py sweep` unconditionally, no JS change is needed: on a non-primary Mac (MacBook) this now safely no-ops instead of running a full network sweep + alerting from a second memory file. Also fix `health_checks.py::react_to_accounts`'s "skipped" message, which currently says "a pull-only node" even when the real reason is "not the sweep owner" — update wording to match the real gate.

**8 (mail app passwords)** — add two new `Account` entries, `mail-gmail-app-password` / `mail-icloud-app-password`, each a presence-only keychain check (`security find-generic-password -s marvin-mail-<x>`, same `ctx.run`/`ctx.platform == "darwin"` pattern as `check_claude_login`): missing → `failed` ("no `marvin-mail-<x>` entry: the app password is missing or was revoked"); present → `works` with a detail noting it's presence-only ("mail_sorter reports a live sign-in failure separately via notify, not here"). No live IMAP re-auth: `mail_sorter.py` already holds a live, persistent IMAP connection per account and already detects `_is_auth_failure`, so a second independent login from `accounts.py` would duplicate that work and risk provider rate-limiting/lockout — against north star 1. **Needs a one-line implementation check, not an owner decision:** confirm from `lib/launchd/install_mail_sorter.sh` whether mail_sorter runs on all Macs or only the primary, and set `needed=` accordingly (I expect `needed=lambda ctx: ctx.primary`, matching the `marvin-bot`/`ngrok` singleton-service pattern, but this is a fact to verify, not a choice).

**9 (Claude-in-Chrome bridge)**, **10 (setup-token mtime reset)**, **11 (fine-grained token scope header)** — see Decisions below; #10 and #11 have a concrete direction but a judgment call on scope for this ticket, #9 has a real open question about what's observable at all.

## Decisions

## Decisions
<!-- marvin:decisions -->
### scope_8_11: How much of "accounts the card doesn't track / smaller fixes" (findings 8–11) ships in this pass?
- [ ] A: All of it now — implement 8 (mail keychain presence, as designed above), 10 (setup-token creation-time sidecar written by `marvin-renew`, immune to touch/copy), and 11 (note when `x-oauth-scopes` is absent, likely a fine-grained token, instead of silently skipping the repo-scope check) in this same PR sequence; 9 gets its own follow-up ticket since it needs investigating what the Claude-in-Chrome native host actually exposes to check.
- [ ] B: Ship 1–7 now (the truthful-headline + cross-machine-visibility fixes the audit actually reproduced), and file one follow-up ticket for 8–11 together, since the triage comment gave no concrete defaults for them the way it did for 5–7.

### scope_9: Claude-in-Chrome bridge check (finding 9) — what should it actually check?
- [ ] A: Presence only — the native host process/socket is running (whatever MARVIN can observe locally), labelled `configured`/unreachable-style, with a "reconnect" hint; no attempt to verify Claude Code's own sign-in state through it.
- [ ] B: Skip it for this ticket entirely (close finding 9 as "needs product investigation, not an accounts-card bug") and track it as a standalone idea.

## Tests to write first

One file per layer, extending the existing test modules by name (no new test files unless noted):

**`lib/tests/test_accounts.py`:**
1. `test_empty_rows_and_all_unreachable_rows_are_never_a_green_headline` *(JS, see below — listed here for traceability to the audit's own repro steps)*
2. `test_ctx_primary_computed_from_kind_desktop_matches_merge_machines` — `_ctx_here`'s `primary` agrees with `health_checks.merge_machines`'s notion of "the" primary for the same registry fixture.
3. `test_sweep_and_alert_noops_on_a_non_primary_full_node` — a full node (`pull_only=False, primary=False`) calling `sweep_and_alert()` returns `{}` and writes nothing and alerts nothing (directly targets finding 7; today's bug is that this currently runs).
4. `test_sweep_and_alert_still_runs_and_alerts_on_the_primary` — regression guard so the fix doesn't also silence the real sweep owner.
5. `test_claude_login_over_ssh_on_a_mac_is_unreachable_not_failed` — `Ctx(platform="darwin", via_ssh=True)`; keychain call never even attempted (assert the fake `run` was not called).
6. `test_gh_login_over_ssh_on_a_mac_is_unreachable_not_failed` — same for `check_gh_login`, `gh` never invoked.
7. `test_claude_login_and_gh_login_still_work_locally_on_a_mac_not_over_ssh` — regression guard (`via_ssh=False` keeps today's real check).
8. `test_ngrok_valid_config_is_configured_not_works` — `check_ngrok`'s state is `"configured"`, not `"works"`; `judge()`/`check_one` pass it through unchanged (not reclassified as `unreachable`).
9. `test_peek_reads_the_primarys_status_file_over_the_same_ssh_pattern_as_usage_report` — fake `ssh` records the exact `cat ~/.claude/logs/accounts-status.json` call on the primary's `tailscale_hostname`, same shape as `usage_report`/`plan_usage`'s existing peer tests.
10. `test_peek_on_the_primary_itself_returns_no_primary_configured` — this machine *is* `kind == "desktop"`, nothing to peek.
11. `test_peek_when_ssh_fails_or_returns_garbage_is_a_problem_not_a_crash` — ssh raising, non-JSON stdout, JSON without an `accounts` list.
12. `test_a_secret_never_reaches_peek_output_or_argv` — extends the existing secret-leak test (#193) to the new code path.
13. (if scope_8=A) `test_missing_mail_keychain_entry_is_failed`, `test_present_mail_keychain_entry_is_works_presence_only`, `test_mail_keychain_not_needed_on_a_machine_that_isnt_the_mail_sorter_host`.
14. (if scope_8=A) `test_setup_token_created_sidecar_survives_touch_and_copy_but_a_genuinely_new_token_resets_it` (and `bin/marvin-renew`'s write path, under whatever test harness that script already has).
15. (if scope_8=A) `test_fine_grained_token_with_no_scopes_header_notes_it_cant_verify_repo_scope_instead_of_silently_passing`.

**`dashboard/test/accounts_view.test.js`:**
16. `test_zero_rows_is_never_green_or_all_signed_in` — the audit's literal repro #1.
17. `test_every_row_unreachable_is_never_green_or_all_signed_in` — repro #2 (today's actual bug: `worst` defaults to `'works'`).
18. `test_a_status_more_than_twice_the_sweep_interval_old_is_never_green` — repro #3 (2-hour-old file).
19. `test_a_fresh_status_well_inside_the_interval_still_says_all_signed_in` — regression guard, so the staleness fix doesn't make everything perpetually "maybe stale."
20. `test_configured_state_renders_grey_not_green_and_counts_as_unverified_in_the_headline`.
21. `test_mixed_unreachable_and_works_rows_still_say_all_signed_in` — guards against over-correcting finding 1 (one truly-unreachable optional row shouldn't block an honest green for everything that *was* verified) — **this is the one place the fix needs a judgment call**: confirms "all unverified" only fires when **every** live row is unverified, not when any one is.

**`dashboard/test/accounts.test.js`:**
22. `test_peek_is_tried_only_when_the_local_file_is_missing_or_unreadable` — a present, fresh local file never spawns the extra process (cost control, north star 1).
23. `test_a_successful_peek_replaces_the_missing_local_view_with_the_primarys_rows`.
24. `test_a_failed_peek_leaves_the_original_missing_problem_untouched` — repro #6's "shows `problem: 'missing'` when it can't [see them]."

**`dashboard/test/accounts_panel.test.jsx`:**
25. `test_pressing_renew_twice_on_a_non_primary_machine_triggers_at_most_one_on_exit_sweep_attempt_and_it_noops` — repro #4 (network-wide, exactly one alert per real change) — this is really an integration assertion that #3's Python-side no-op is what the on-exit hook relies on; written here as a characterization test of the existing on-exit argv plus a stub `sweep_and_alert` returning `{}`.
26. `test_a_problem_reading_accounts_status_is_shown_in_the_panel_not_silently_dropped` — today `view.problem` is computed and never rendered; this is the regression test for that half of finding 6.

**Misuse not explicitly in the ticket's list, added per the instructions:**
27. `test_a_corrupted_or_truncated_peer_status_file_over_ssh_is_a_problem_not_a_crash` (huge/malformed input from a dependency).
28. `test_peek_called_concurrently_by_two_renders_does_not_double_ssh` *(only if `createAccounts().list()` doesn't already serialize — check against the existing `usage_report.js` inflight-dedup pattern; add the same dedup here if missing, since two panel mounts firing `peek` at once is a real repeat/concurrency case).*
29. `test_a_misconfigured_registry_with_no_desktop_kind_machine_fails_closed_not_loud` (wrong state: nobody is marked primary → `sweep_and_alert` no-ops everywhere rather than crashing or double-running; characterizes the fail-closed choice `merge_machines` already makes elsewhere).
30. `test_renew_pressed_by_someone_without_permission_to_run_marvin_renew_still_cannot_write_argv_outside_the_fixed_table` (a person's mistake / wrong permissions) — regression guard on the existing `renewPlan` allow-list, since new accounts (#8) are being added to the inventory and must not accidentally become renewable-by-argv.

## Task List

1. **Group A — truthful headline (findings 1, 2, 3, 5).**
   - [ ] 1.1 `lib/accounts.py`: add `via_ssh` to `Ctx`/`_ctx_here`; short-circuit `check_claude_login`/`check_gh_login` to `unreachable` over SSH on darwin.
   - [ ] 1.2 `lib/accounts.py`: add `"configured"` to `STATES`; change `check_ngrok` to return it.
   - [ ] 1.3 `dashboard/src/lib/accounts_view.js`: fix `worst`/severity default for empty `all`; add the "all unverified" (`unreachable`+`configured`) headline branch; add staleness (`generatedAt`/`now`/`staleAfterMs`, 2×15 min) with a forced non-green headline/severity; add `STATE_VIEW.configured`, extend `ORDER`.
   - [ ] 1.4 Write tests 2–8, 16–21 first (red), then make them pass.
   - [ ] 1.5 Open as its own PR per the triage comment's ordering.

2. **Group B — cross-machine truth (findings 6, 7).**
   - [ ] 2.1 `lib/accounts.py`: change `sweep_and_alert`'s gate to `ctx.primary`; add `peek()` + `peek` CLI subcommand reusing `usage_report.default_ssh` and `health_checks.merge_machines`'s `kind == "desktop"` lookup.
   - [ ] 2.2 `lib/health_checks.py`: fix `react_to_accounts`'s "skipped" message to name the real gate.
   - [ ] 2.3 `dashboard/electron/main/accounts.js`: call `peek` only when the local read has a `problem`; merge on success only.
   - [ ] 2.4 `dashboard/src/components/AccountsPanel.jsx`: render `view.problem` alongside `view.freshProblem`.
   - [ ] 2.5 Write tests 3, 4, 9–12, 22–26, 29 first, then implement.
   - [ ] 2.6 Open as its own PR, after Group A merges.

3. **Group C — new accounts + smaller fixes (findings 8–11), gated on `scope_8_11`/`scope_9` decisions.**
   - [ ] 3.1 If `scope_8_11: A` — verify `install_mail_sorter.sh`'s footprint, add `mail-gmail-app-password`/`mail-icloud-app-password` presence checks to `ACCOUNTS`.
   - [ ] 3.2 If `scope_8_11: A` — add a creation-time sidecar for the setup-token, written only on genuine renewal by `marvin-renew`; read it in `check_claude_setup_token` in preference to `_mtime`.
   - [ ] 3.3 If `scope_8_11: A` — in `_github_live`, distinguish an absent `x-oauth-scopes` header (likely fine-grained) from an empty one; note it instead of silently passing.
   - [ ] 3.4 If `scope_9: A` — investigate what the Claude-in-Chrome native host actually exposes locally (new spike, not assumed), then add the check; if `scope_9: B`, file the standalone follow-up ticket instead and close finding 9 here.
   - [ ] 3.5 Write tests 13–15, 27–28 first, then implement.
   - [ ] 3.6 Open as its own PR, after Group B merges.