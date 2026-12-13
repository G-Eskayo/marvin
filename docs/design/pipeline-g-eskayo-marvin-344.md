## North-star fit

**Reuses before adding anything new:**
- `lib/auto_merge_executor.py::RealIO.open_revert` (git-revert-in-a-scratch-worktree logic, already built for #343's automatic red-main revert) — extracted into a shared helper so the new manual Revert and the existing automatic revert call the same code, instead of a second copy.
- `lib/conflict_repair.py::where(repo)` — "(clone on this machine, base branch) for a project, the same answer the merge gate uses." `open_revert` currently hardcodes `~/.agents` as the clone for every repo, which only happens to work today because marvin is the only repo past its trust ramp. `manual_revert` must work for any repo trust_ramp opens next, so it resolves the clone through `where()` instead of copying the hardcode forward.
- `lib/trust_ramp.py::record(repo, pr, "revert", reason=...)` — already defined (`RESETS = {"deny","revert","break"}`) but **nothing in the auto-merge path calls it today** (grepped; only `box_memory_review.py`'s unrelated `_ramp` helper calls `"revert"`/`"break"`). This ticket is literally where ADR 0064's "a revert... resets the trust ramp" gets wired for real PRs.
- `dashboard/webhook-server/deny.js`'s `tagForReengagement` + PR/ticket comment pattern — same shape ("send the ticket back with a reason"), reused for the revert's ticket send-back rather than re-invented.
- `dashboard/electron/main/ticket_refs.js::prTicketRefs` — already the one parser for "Closes/Part of #N" in a PR body; reused to find the Auto-merged list's "ticket" column instead of writing a second parser.
- `dashboard/src/lib/merge_motion.js::revertedBy` — already shows a "reverted by #N" badge on any merged PR whose later merge is titled `Revert #N ...`. Naming the new revert PR the same way means this existing badge picks it up with **no new UI code**.
- `lib/affected_tests.py` — CI already runs only the tests a diff can affect; a revert's "quick test run" is just this existing mechanism doing its normal job on a small diff, not a new test runner.
- `lib/notify.py::notify()` — the one alert path (desktop + dashboard now, phone once MARVIN Mobile/#153/#162 land) — exactly what ADR 0064 describes for "phone push only on trouble." No new push plumbing.
- `dashboard/webhook-server/merge_history.js` (`by: 'auto'`) and `dashboard/webhook-server/auto_merge_recheck.js` — the merge server already tags and distinguishes auto-merges; the "Auto-merged list" is a filtered, enriched view of this existing record, not a new store.
- `auto_merge_shadow.report_line_anywhere()` already returns `None` once mode is `"on"` — so the morning brief/session-start gap the #343 comment flagged is already half-closed; this ticket supplies the replacement line for that now-empty slot.

**Simplest sufficient approach:** no new state store, no new merge mechanism. The automatic revert (#343) and this manual revert both end up as a normal revert-titled PR pushed through the *existing* merge-queue `/approve` call — Gil's click on "Revert" **is** the Approve, so "no Approve wait" needs no bypass of the gate (which would fight the "CI is the one judge" decision), just a skip of the usual human-review step before clicking it.

**Resources:** spends a little (one more git worktree op, one more small PR, one `gh` read for dependents) but each piece is already-paid-for infrastructure; no new daemons, no new polling, no new scheduled job.

**Phone-OS direction:** the push explicitly degrades through the one `notify()` path straight to MARVIN Mobile once #153/#162 land — forward-compatible by construction, not by a later rewrite.

**User capability:** this makes Gil *less* exposed to busywork (no manual revert-by-hand, no manually finding/commenting the ticket) while keeping him the one who decides *whether* to revert and sees exactly why (dependents warned, reason asked) — raises capability, doesn't paper over judgment.

---

## Current-state correction

Issue #343's 2026-11-12 comment says the session-start report/morning brief "still say 'Say switch on auto-merge' while the mode is on." Reading `auto_merge_shadow.report_line_anywhere()` (lib/auto_merge_shadow.py:330-344) today: it already returns `None` once `mode() == "on"`. That specific complaint is already fixed by #345/#349's landed code — what's still missing (and is this ticket's real job) is filling the resulting gap with "what auto-merged instead," per that same comment.

## Decisions

```markdown
<!-- marvin:decisions -->
### quick_test_scope: What counts as the Revert's "quick test run" before it lands?
- [ ] A: Nothing extra — push the revert PR and let the normal merge-gate CI (already scoped to affected tests only, lib/affected_tests.py) be the sole judge, same as any other PR
- [ ] B: Also run `affected_tests.py` locally in the scratch worktree before even pushing, so a failing revert never reaches GitHub at all (adds latency per revert; needs a local Python+deps environment to already exist in that worktree)

### conflict_fallback: When the git revert itself can't apply cleanly (conflict)
- [ ] A: Open a plain (not auto-approved) revert PR with conflict markers left for Gil to resolve by hand on GitHub/locally, and notify him
- [ ] B: Open a draft PR with no commit at all, just a body naming the conflicting files, and leave the actual revert to Gil from scratch

### dependents_gate: Reverting a PR a later merge built on
- [ ] A: Warn only — list the dependents in the confirm dialog and in the PR body, but still let one click go through (matches "warn, list the dependents" literally)
- [ ] B: Require a second explicit confirm step specifically naming the dependents before the revert can fire
```

## Tests first

One file per concern, extending the existing fixtures/fakes rather than inventing new harnesses (`FakeIO` in `lib/tests/test_auto_merge_executor.py`, `deny.test.js`'s `exec` stub style in `dashboard/test/`).

**Python (`lib/tests/test_auto_merge_executor.py`, extended; new `manual_revert`/`brief_line` functions):**
1. Happy path: eligible merged PR, clean `git revert`, PR opened, approved, ticket tagged `needs-reengagement` + commented with the reason, `trust_ramp.record(repo, pr, "revert", reason)` called once, `notify()` called once.
2. **Revert clicked twice** — second call finds the existing "Revert #N" PR (open or merged) and returns `already-reverted` without a second git-revert, a second ticket comment, a second ramp reset, or a second notify.
3. **Revert whose revert conflicts** — `git revert` raises `CalledProcessError`; falls back to opening the plain (unapproved) revert PR per the Decision above, notifies Gil, does NOT call `io.approve`, does NOT reset the ramp (nothing actually reverted yet).
4. **Revert while main is red (for something unrelated)** — `manual_revert` still proceeds (not gated by `auto_merge_executor`'s own `paused` state, which only governs the executor's *own* automatic queuing loop); the queued revert PR still goes through the normal merge gate.
5. **Reverting something a later PR built on** — a fake `git log <merge_sha>..origin/main -- <paths>` returns commits; the dependents list is non-empty, surfaced in the response/notification/PR body, and the revert still proceeds (per Decision A) or is blocked pending a second confirm (per Decision B).
6. **Empty reason** — `reason=""`/`None` is accepted; PR body and ticket comment render sensibly with no "Reason:" line, no crash.
7. **Push channel down** — `notify()` raising/failing never blocks or rolls back the revert itself (same `try/except` discipline `_watch_main` already uses around `io.notify`).
8. Author/ticket not found in the PR body — ticket send-back step is skipped cleanly (not a crash), still revert + ramp reset + notify happen.
9. Wrong repo / non-engine repo — clone path resolves via `conflict_repair.where(repo)`, not a hardcoded `~/.agents`; a repo with no profile and no clone fails closed with a clear reason, no partial state.
10. Stale ramp state file (corrupt JSON) — `trust_ramp.record` already raises `ValueError` on a corrupt file (existing behavior); `manual_revert` surfaces that as a non-fatal "ramp reset failed" note rather than losing the fact that the code was reverted.
11. `brief_line()`/`_auto_merge_report()`: 0 auto-merges in 24h → no line (quiet night, not "0, all green" noise); N auto-merges, no trouble → `"auto-merged since yesterday: N, all green"`; N auto-merges with a revert/ramp-reset/red-main incident among them → a different, trouble-naming line instead of claiming "all green."
12. `mode() != "on"` still returns the existing shadow-report line unchanged (no regression to #341's behavior).

**Node (`dashboard/test/revert.test.js`, new, mirroring `deny.test.js`; `dashboard/test/mr_actions.test.js`, extended; `dashboard/test/mr_history.test.js`, extended):**
13. `mergedPrArgs`/`buildRows` extended with `body` → ticket (via `prTicketRefs`) and mutation score (new regex) correctly attached only to `by === 'auto'` rows; a row with no mutation score (pre-shadow-scoring PR) renders without crashing.
14. Mutation-score regex kept in sync with `auto_merge_shadow._SCORE` via a shared test-case fixture (mirroring `pr_ticket_refs_cases.json`'s cross-language-drift guard).
15. `mr:revert` IPC handler: not-primary/box (pull-only) refuses, same as `mr:deny`/`mr:approve`'s `assertActsHere()`.
16. `mr_actions.reverted({...})` applies the ticket's `needs-reengagement` label locally (mirrors `denied()`), and schedules the usual background confirm — a GitHub disagreement surfaces via the existing `mr:corrected` channel, not a new one.
17. Dialog confirm: dependents list renders in the native confirm `detail` text (same `dialog.showMessageBox` pattern as Drop/Deny) when present; absent when there are none.
18. `revertedBy()` already picks up the new revert PR's title with no changes — a regression test confirming the manual-revert title format (`Revert #N: ...`) still matches `REVERT_NUMBER`.

## Task List

1. Extract `RealIO.open_revert`'s git-worktree-revert core in `lib/auto_merge_executor.py` into a reusable function taking an explicit `clone`/`base`, parameterized by `conflict_repair.where(repo)` instead of the hardcoded `~/.agents`/`"main"`; keep the automatic red-main caller working unchanged against marvin.
2. Add `manual_revert(number, repo, reason, io)` to `lib/auto_merge_executor.py`: idempotency check (existing "Revert #N" PR), dependents computation (`git log <merge_sha>..origin/<base> -- <paths>`, PR numbers parsed from squash-commit subjects), the revert-and-PR step (reusing step 1's helper), conflict fallback per the Decisions above, ticket send-back (comment + `needs-reengagement` label, same shape as `deny.js`'s `sendFeedback`), `trust_ramp.record(repo, number, "revert", reason=reason)`, and the single `notify()` call. Add a `revert`/`revert --dry-run` CLI subcommand to `main()`.
3. Add `brief_line(now=None)` (or extend `auto_merge_shadow`) that reports "auto-merged since yesterday: N, all green" (or the trouble variant) once mode is `"on"`, reading the executor's existing `merges`/`paused`/`incidents` state; wire `morning_brief._auto_merge_report()` and `session_start_report.check_auto_merge_report()` to prefer it over the shadow line once mode is `"on"`.
4. Extend `dashboard/electron/main/mr_history.js`: add `body` to `mergedPrArgs`'s `--json` fields; extend `buildRows` to attach `ticket` (via `prTicketRefs`) and `mutationScore` (new regex, fixture-shared with `auto_merge_shadow._SCORE`) to `by === 'auto'` rows.
5. Add `dashboard/webhook-server/revert.js` (mirrors `deny.js`): shells to `auto_merge_executor.py revert`/`revert --dry-run`, returns `{status, url, dependents, ticket, ramp_reset}`.
6. Wire `mr:revertPreview` (dry-run, for the confirm dialog's dependents list) and `mr:revert` IPC handlers in `dashboard/electron/main/index.js`, with the same `assertActsHere`/`assertMergeable`/native confirm-dialog treatment as `mr:deny`; add `reverted({...})` to `dashboard/electron/main/mr_actions.js` (mirrors `denied()`).
7. Expose `window.api.mr.revertPreview`/`revert` in `dashboard/electron/preload/index.js`.
8. Build the "Auto-merged" list UI: filter the existing `mr:history` rows to `by === 'auto'` and not-yet-reverted (reusing `revertedBy()`), render PR/ticket/when/mutation-score columns and a one-line optional-reason input plus Revert button that calls preview → confirm (listing dependents) → revert.
9. Run the full Python + dashboard suites (not a partial run) before opening the PR, per the standing "full suites before a hand-merge" rule, since this touches the merge gate's own trust-ramp/auto-merge code.