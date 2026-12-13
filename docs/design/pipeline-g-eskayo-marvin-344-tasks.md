1. **Ticket/mutation-score enrichment (data layer, JS + Python, shared regex fixture)**
   - `dashboard/electron/main/mr_history.js`: add `body` to `mergedPrArgs`'s `--json` fields; extend `buildRows` to attach `ticket` (via `prTicketRefs`) and `mutationScore` (new JS parser mirroring `auto_merge_shadow._SCORE`) to `by:'auto'` rows.
   - Mirror the score regex into a tiny shared module (e.g. `dashboard/electron/main/mutation_score.js`) with a unit test against the same fixture-style cases as `pr_ticket_refs_cases.json`.

2. **Revert record (new small append-only log, mirrors `merge_history.js`)**
   - `dashboard/webhook-server/revert_history.js`: `appendRevert(prUrl, reason, at)` / `readRevertHistory()`, same shape/fail-soft style as `merge_history.js`.
   - `mr_history.js::buildRows` marks a reverted row from this log (not from title-matching), so the Auto-merged list and Merged view show "reverted" deterministically.

3. **Revert engine (new Python module `lib/auto_merge_revert.py`, fake-injectable like `auto_merge_executor.RealIO`)**
   - Validates the PR is a real `by:'auto'` merge not already reverted (idempotent, lock-protected).
   - Checks machine identity (`machine_profile`/primary check, same as `auto_merge_executor.is_primary`).
   - Fetches `origin/main`, finds later commits touching the same paths (the "dependents" warning).
   - `git revert -m 1 --no-edit <sha>` in a scratch worktree; on conflict → falls back to opening a revert PR (reusing `auto_merge_executor.RealIO.open_revert`'s mechanics).
   - Runs `lib/project_profile.py verify <repo> <scratch>` (the "quick test run"); on failure → per Decision `test-failure-fallback`.
   - On success: `git push origin HEAD:main`; appends to the new revert-history log.
   - Resolves the PR's ticket via `pr_ticket_check.ticket_refs`; reopens it if the relation was `closes`, adds `needs-reengagement`, posts the reason as its new requirement (reusing the `deny.js` comment/label pattern, ported to Python/`gh`).
   - `trust_ramp.record(repo, pr_number, "revert", reason=reason)`.
   - `notify.notify(...)`, tolerating its own failure per the "push channel down" test.

4. **Webhook endpoint + IPC wiring**
   - `dashboard/webhook-server/index.js`: `POST /revert` → `lib/auto_merge_revert.py` via `execFile(VENV_PYTHON, …)`, same pattern as `owner_decisions_gate.js`.
   - `dashboard/electron/main/index.js`: `ipcMain.handle('mr:revert', …)` forwarding to the webhook, same shape as `mr:approve`/`mr:deny`.
   - `dashboard/electron/preload/index.js`: expose `window.api.mr.revert(...)`.

5. **UI: Auto-merged list + Revert action**
   - New `AutoMergedList`/section per Decision `list-placement`, rendering PR, ticket (via `TicketLine`-style rendering, reused), when, mutation score, and a Revert button.
   - A `RevertModal` reusing `DenyModal`'s shape: optional one-line reason, shows the "dependents" warning from step 3 before confirming, disables the button mid-flight, surfaces partial-failure messages (ticket-send-back failed but code already reverted) distinctly from full failure.

6. **Morning brief: live-mode line**
   - `lib/morning_brief.py`: new `_auto_merge_live_summary(now)` reading `merge-history.jsonl` (`by:'auto'` since yesterday), the new revert-history log, `auto_merge_executor.read_state()['paused']`, and `trust_ramp.status()`'s `last_reset` — builds "auto-merged since yesterday: N, all green" or names the trouble.
   - `_auto_merge_report()` delegates to this when `auto_merge_shadow.mode()=="on"`, keeps today's shadow-report behavior otherwise; `render()`'s call site (`brief['auto_merge']`) is unchanged.

7. **Session-start report: trouble-only fallback**
   - `lib/session_start_report.py::check_auto_merge_report`: when mode is "on," show output only if there's trouble in the last day (revert, red-main pause, or ramp reset) — mirrors "push only on trouble," stays silent otherwise, explicitly not duplicating the morning brief's always-on line.

8. **Fix: automatic (red-main) revert doesn't reset the trust ramp**
   - `lib/auto_merge_executor.py::_watch_main`'s existing automatic-revert branch also calls `trust_ramp.record(repo, number, "revert", reason=...)`, so "a revert resets the ramp" holds regardless of which revert path fired (ADR 0064 says "a revert of any PR, however old"; today only a future dashboard revert would do this without this fix).

9. **Docs**
   - Note the new `/revert` endpoint, `auto_merge_revert.py`, and the revert-history log file in `docs/adr/0064-auto-merge-low-risk-prs.md`'s "Implementation note" style (like the #343 note already there), and in CONTEXT.md's Decided-so-far list once the two Decisions above are answered.