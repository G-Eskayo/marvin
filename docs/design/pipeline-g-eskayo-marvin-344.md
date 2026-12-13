## North-star fit

**Reuses, before adding anything new:**
- `lib/auto_merge_executor.py`'s `RealIO.open_revert` — the git-worktree-revert-and-push mechanics (fetch → worktree → `git revert -m 1 --no-edit` → push) already exist for the *automatic* revert-on-red-main path. The manual dashboard Revert reuses the same git plumbing, just pushing straight to `main` instead of opening a PR.
- `lib/trust_ramp.py::record(repo, pr, "revert", reason=...)` — the ramp-reset primitive already exists and already lists `"revert"` in its `RESETS` set; nothing calls it for a PR revert yet (see Task 8 — a real pre-existing gap, not new scope).
- `dashboard/webhook-server/deny.js`'s `tagForReengagement` / `releaseClaim` / PR-and-ticket comment pattern — exactly "send the ticket back with a reason," just reworded for a revert instead of a denial.
- `dashboard/electron/main/ticket_refs.js::prTicketRefs` (JS) and `lib/pr_ticket_check.py::ticket_refs` (Python, same regex, same fixture) — already resolve a PR's ticket from its body; reused for the Auto-merged list's "ticket" column and for picking which ticket to send back.
- `auto_merge_shadow.py::mutation_score(body)` — already parses the mutation-score section MARVIN itself writes into PR bodies; reused (and mirrored in JS) for the list's "mutation score" column.
- `dashboard/webhook-server/merge_history.js` / `electron/main/mr_history.js::buildRows` — the `by: 'auto'` field already distinguishes MARVIN's own merges in the existing Merged view; the "Auto-merged" list is a filtered, enriched view of the same rows, not a new data model.
- `dashboard/src/lib/merge_motion.js::revertedBy` — already detects a later "Revert …" PR by title; informs how the list shows "reverted," though this feature's own revert needs its own explicit record since it's a direct push, not a PR (see Decision 1).
- `lib/project_profile.py verify <repo> <dir>` — the same cross-project "run this project's trusted checks" entrypoint `merge.js` already calls for every non-marvin project; reused as the Revert's "quick test run" rather than inventing a second test runner.
- `lib/notify.py::notify()` (→ `mr_notification._fire`) — "the one alert path," already used by `auto_merge_executor.py` for the red-main push; reused for the revert/ramp-reset push rather than adding a second notification channel.
- `morning_brief.py`'s existing `auto_merge` source/render slot (`brief['auto_merge']`) — reused rather than adding a new brief section; only the function behind it changes behavior once `mode()=="on"`.
- `session_start_report.py::check_auto_merge_report` — reused and extended rather than adding a parallel check, consistent with the file's existing one-check-per-concern shape.

**Why simplest sufficient:** every piece above already exists for a close sibling of this exact problem (the automatic revert, the deny flow, the shadow-mode report line, the Merged history). The only genuinely new logic is: (a) a direct-push revert path with a pre-flight test run and dependents warning, (b) enriching two existing JS data points (ticket, mutation score) that are both one-line regex/lookup reuses, and (c) a trouble-only line for the two reporting surfaces once auto-merge is live. No new storage format is strictly required except one small append-only log for revert events (mirroring `merge-history.jsonl`'s own shape) since a direct push leaves no PR for the existing history reader to find.

**Where it spends/saves:** zero model-run cost (this is pure plumbing/UI, per north star 1, same as the rest of ADR 0064's machinery). It spends a small amount of git/GitHub API time per revert click (one `verify` run, a few `gh` calls) — bounded and only on an explicit Gil action, not a background loop.

**Phone-OS direction:** the push stays behind the single `notify()` path so it already reaches the phone the moment Mobile's push lands (#162 open), with no code change needed here — exactly the kind of "reachable from anywhere" seam north star 2 asks for.

**More capable or more passive?** This is pure visibility and a safety valve over work MARVIN already does autonomously (ADR 0064's auto-merge); it makes Gil *less* exposed to busywork approvals while keeping a one-click override, which is squarely "coach, don't just automate blindly" — he stays in control of the thing that actually goes wrong.

## Lesson from the earlier failed attempt

The last automated run on this ticket timed out after 1800 s in verification (comment above, retry-after 2026-12-13T14:04:46Z). The codebase's own convention for exactly this kind of feature (`auto_merge_executor.py`'s `RealIO`/`io` injection, `deny.js`'s `exec` injection, `merge.js`'s `exec`/`run` injection) is to keep all git/`gh`/subprocess calls behind an injectable seam so tests run against fakes, never real git clones or real `gh` calls. The plan below follows that seam throughout — this is very likely why the prior attempt blew the time budget (real subprocess work in the test suite), and I'm treating "no real git/gh/network calls in any new test" as a hard constraint, not just a style preference.

## Tests first

Each maps to a break-list item (B) or an added misuse case (M):

1. **(B) Revert clicked twice** — second call on the same PR url (while the first is mid-flight, and after it has already completed) returns "already reverted" / is a no-op; never double-reverts, never double-resets the ramp, never double-sends the ticket back. (Mirrors `trust_ramp`'s `seen` dedup and `merge_history`'s lock pattern.)
2. **(B) Revert whose revert conflicts** — `git revert` exits non-zero on conflict → falls back to opening a revert PR (reusing `open_revert`'s PR-creation path) instead of failing silently or half-pushing.
3. **(B) Revert while main is red** — the revert itself is not blocked by the executor's red-main pause (it's the fix, not a new auto-merge); but it still fetches `origin/main` fresh immediately before reverting and fails loudly (no partial push) if that red state means the merge-base has moved underneath it.
4. **(B) Reverting something a later PR built on** — a later commit on `main` touches a path the revert would also touch → the response includes a non-blocking "dependents" list (the later PR numbers/titles) shown before Gil confirms; the revert still proceeds once confirmed.
5. **(B) An empty reason** — reason is optional; empty/whitespace-only reason records no requirement text and no comment line for it, never a blank "> reason:" artifact.
6. **(B) The push channel down** — `notify()` raising/failing never blocks or rolls back the revert, ticket send-back, or ramp reset; the revert's own result still reports success, with the notify failure visible only in its own return value (same contract as `notify.notify()` already documents: "never raises").
7. **(M) Bad/malformed input** — a `pr_url` that isn't a GitHub PR URL, a PR url for a PR not recorded as `by:'auto'` in `merge-history.jsonl`, a PR that was merged `by:'you'`: all refused with a clear reason, nothing touched.
8. **(M) Huge reason text** — a reason far past a sane length is truncated before being stored/posted (mirrors `trust_ramp.record`'s existing `reason[:300]`).
9. **(M) Each dependency failing** — `gh` unreachable during ticket reopen/label/comment; git push rejected (non-fast-forward); the "quick test run" (`project_profile.py verify`) itself erroring (not just failing) — each is surfaced as a distinct, non-silent failure; a push/gh failure *after* a successful revert commit does not hide the fact that main was already changed (the response says plainly "reverted on main; sending the ticket back failed: …").
10. **(M) Repeats / concurrency** — two different PRs reverted at once are independent (no accidental cross-lock); the per-PR lock does not block an unrelated PR's revert.
11. **(M) Wrong machine** — Revert refuses (with a clear reason) on a Mac that isn't the primary / doesn't hold the merge server's repo clone, mirroring `auto_merge_executor.RealIO.is_primary()`.
12. **(M) Stale state** — the PR was already reverted on GitHub directly (outside MARVIN) since the Auto-merged list was last read: Revert detects this (fresh `gh pr view`/git check) and reports "already reverted elsewhere" rather than reverting a revert.
13. **(M) A person's mistake** — a reason string that itself looks like a Decisions-format heading (`## Decisions`, ends in `?`) is still stored as plain text, never mis-parsed as a new Decisions block on the ticket.
14. **Ticket-relation cases** — PR named `Closes #N` (ticket auto-closed by the merge; revert must reopen it), `Part of #N` (ticket still open; no reopen needed, just label+comment), and no ticket ref at all (code still reverts; response says plainly there's no ticket to send back).
15. **Mutation-score / ticket enrichment** — PR body with a score section, without one, and with a malformed one (e.g. ">150%") each render correctly in the Auto-merged list (unknown rather than garbage).
16. **Morning-brief line** — `_auto_merge_live_summary`: 0 merges since yesterday ("quiet"), N merges all clean ("all green"), N merges with a revert/ramp-reset/red-main-pause in the window ("trouble: …", naming it) — each a pure function over fixture state, no GitHub/git calls.
17. **Session-start trouble line** — same three states, but only the trouble case produces output (quiet and all-green produce nothing — this channel is explicitly "push-equivalent," not a duplicate of the morning brief's always-on line).
18. **Existing-automatic-revert ramp reset (Task 8 fix)** — `auto_merge_executor.py`'s red-main automatic revert now also calls `trust_ramp.record(..., "revert", ...)`; a test confirms the ramp streak is reset after that path runs, which it currently is not.

## Decisions

<!-- marvin:decisions -->
### list-placement: Where does the "Auto-merged" list live in the dashboard?
- [ ] A: A new top-level view/tab next to Open · Merged · Proposals in MR Review
- [ ] B: A dedicated section at the top of the existing Merged view (MrHistory), above the day-grouped list
- [ ] C: A banner/strip on the Open view (like today's shadow-mode AutoMergeBanner), expandable to the full list

### test-failure-fallback: If the revert's own "quick test run" fails (not a git conflict), what happens?
- [ ] A: Fall back to opening a revert PR for Gil (never push a revert whose own tests fail), same as the conflict case
- [ ] B: Push the revert anyway (undoing the regression matters more than a clean test run) and flag it loudly
</br>

## Task List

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