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