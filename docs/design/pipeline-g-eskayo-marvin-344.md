Now I have a complete, concrete picture. Here's the plan.

## North-star fit

**Reuses before adding anything new** (north star 1, composability):
- `lib/auto_merge_executor.py::RealIO.open_revert` (git revert → branch → push → PR, naming any open `main-red` tickets so the gate lets it through while main is red) — the one-click Revert reuses this verbatim instead of re-implementing git-revert mechanics.
- The merge gate's existing `/approve` endpoint (`dashboard/webhook-server/index.js:318-382`) and `lib/affected_tests.py`'s quick-test selection already wired into "the normal gate" — queuing the revert PR through `/approve` with `by:'you'` gives us "a revert commit after a quick test run, no Approve wait" for free; no new test-running code.
- `lib/trust_ramp.py::record(repo, pr, "revert", reason=...)` already resets the streak to 0 on a `"revert"` event — the ramp-reset bullet needs zero new logic, just a call.
- `dashboard/webhook-server/deny.js::sendFeedback`'s shape (comment PR+ticket, release claim, label `needs-reengagement`) is the existing "send the ticket back with a reason" pattern (`decisions_submit.js::sendBackForOptions` already reuses it the same way) — the Python port of this for the revert path mirrors it rather than inventing new ticket-feedback wording.
- `dashboard/src/lib/merge_motion.js::revertedBy(rows)` already detects "Revert #N" titles among merged rows — reusing `open_revert`'s exact title convention (`Revert #{number}: ...`) means the Merged view, the Auto-merged list and the morning-brief line all get "reverted" status for free, no new detection code.
- `dashboard/electron/main/mr_review.js::parseEvidence`/`parseMutationSection`/`parseTicketRef` — already parse mutation score and ticket ref out of a PR body; reused for each Auto-merged row instead of writing a second parser.
- `dashboard/webhook-server/auto_merge_recheck.js`'s `execFile(python, [script, ...])` shape is the existing JS→Python trigger pattern; the new `/revert` and `/revert-impact` endpoints follow it instead of porting git logic into JS.
- `notify.notify()` (→ `mr_notification._fire`, ADR 0083's one alert path) is already called by `auto_merge_executor.py` for red-main pushes; the revert path reuses the same call, so "push only on trouble" needs no new alert plumbing, and per-channel failure tolerance (the "push channel down" break-case) is already built in.
- `lib/auto_merge_executor.py`'s `_locked`/`read_state` pattern (fcntl-locked JSON, corrupt-file-fails-closed) is reused for the new `reverted` flag instead of a second state file.

**Simplest sufficient approach:** everything that decides *whether/how* to revert lives in one new Python module (`lib/auto_merge_revert.py`), matching where ADR 0064's other logic already lives (`auto_merge_executor.py`, `auto_merge_shadow.py`, `trust_ramp.py` are all Python, invoked by the hourly scan and by thin JS triggers). The dashboard stays a trigger, never the executor (G-Eskayo/marvin#11, restated in `mr_review.js`'s own header comment). No caching layer is added for mutation score/ticket-ref on the Auto-merged list — it's a short, slow-growing list, so a live `gh pr view` per row (the same cost `historyDetail` already pays per click) is the minimal sufficient fetch; a cache can be added later if the list grows.

**Resource cost:** no new recurring job, no new LLM calls — this is pure plumbing triggered by one click. The one new per-session cost is a handful of `gh pr view` calls to render the Auto-merged list, bounded by the (short, capped-at-50) `merges` list.

**Phone-OS direction:** the Revert action and the Auto-merged list are exactly the kind of "see it, act on it from anywhere" surface north star 2 wants; today it's dashboard-only because MARVIN Mobile's push isn't built (#153/#162) — the ADR itself says the session-start report stands in until then, so this ticket does not touch `session_start_report.py` (not in its acceptance criteria, and duplicating the real-time desktop+dashboard channels there would be premature).

**More capable, not more passive:** Gil keeps the final call (one click, optional reason) instead of MARVIN silently fixing or silently waiting; the dependents warning makes sure he isn't surprised by what else breaks.

## Decisions
<!-- marvin:decisions -->
### surface: Where does the "Auto-merged" list live in MR Review?
- [ ] A: Its own 4th tab next to Open / Merged / Proposals
- [ ] B: A section above the existing Merged list (like the shadow-mode banner), expanding only when non-empty

### conflict-fallback: When `git revert` itself conflicts, what should MARVIN do?
- [ ] A: Open a draft PR from an unchanged branch, titled "Revert #N (conflict): needs manual resolution", with the git error in the body, for Gil to resolve locally
- [ ] B: No PR at all — just a push/dashboard/desktop notification naming the conflict, same as today's incident-triggered revert failure path

### timing: Do the ramp reset and "send the ticket back" happen at the moment Gil clicks Revert, or only once the revert PR actually merges?
- [ ] A: At click time (fire-and-forget, matches CONTEXT.md's phrasing of Revert as one action)
- [ ] B: Only after the revert PR's merge is confirmed (slower feedback, but never resets/sends-back on a revert that ultimately fails the gate)

## Tests first (one per break-case, plus required misuse categories)

`lib/tests/test_auto_merge_revert.py` (pure logic + `FakeIO`, mirroring `test_auto_merge_executor.py` — no real git/gh in tests, which is almost certainly why earlier attempts on this ticket timed out verification at 1800s):

1. **Revert clicked twice** — second call on an already-reverted merge returns "already reverted" and creates no second PR, no second ramp reset, no second ticket comment.
2. **Revert of a PR whose revert conflicts** — `open_revert` (injected) raises a conflict error; falls back per the `conflict-fallback` decision above; never silently succeeds.
3. **Revert while main is red** — the revert PR is built with `fixes = io.open_red_tickets(repo)` just like the incident path, so the gate lets it through; test asserts those ticket numbers are passed through.
4. **Reverting something a later PR built on** — a pure `dependents(files, later_merges)` function returns the overlapping later PR numbers; revert still proceeds (warns, doesn't block) — tested with file-overlap fixtures, no real git.
5. **An empty reason** — optional reason omits the "Reasons:" line in the ticket/PR comment (mirrors `formatFeedback`'s existing empty-comment handling); not an error.
6. **The push channel down** — `io.notify` raises; `revert()` still completes and reports success for the revert itself (notify failure never blocks or fails the action).
7. **Bad/empty/huge/malformed input** — non-GitHub-PR `pr_url`, a reason of absurd length (truncated, not rejected, mirroring `trust_ramp`'s `reason[:300]`), a non-existent PR number.
8. **Each dependency failing** — `gh`/git push fails inside `open_revert`: no ramp reset and no ticket-back happen (ordering test: PR-creation-or-fallback must precede the side effects).
9. **Repeats/concurrency** — two simultaneous `revert()` calls for the same PR under the same lock: exactly one proceeds, the other sees "already reverted" or "in progress."
10. **Wrong permissions/machine** — `io.is_primary()` false refuses with a clear reason (no push attempted), same guard `auto_merge_executor.run` uses.
11. **Stale state / adversarial input** — a `pr_url` not present in `auto-merge-executor.json`'s `merges` list is refused ("not a MARVIN auto-merge") even if otherwise well-formed — the server never reverts an arbitrary PR just because a client asked.
12. **A person's mistake: reverting a revert** — because revert PRs are queued via plain `/approve {by:'you'}` and never pass through `auto_merge_executor`'s own enqueue step, they are never added to `merges`; test that a revert-PR's own URL is therefore refused by test 11's same guard.
13. **Command-injection / argv safety** — `reason` containing shell metacharacters (`` `;$(...)` ``) is passed only as an argv element to `gh`, never interpolated into a shell string (assert the exec call shape, not just the output).

`dashboard/test/revert.test.js` (mirrors `deny.test.js`):
14. **`/revert` and `/revert-impact` reject a non-GitHub-PR `pr_url`** at the HTTP layer (400), same as `assertGithubPrUrl` in `deny.js`.
15. **`dependents`/impact precheck surfaces later-PR file overlap** to the dashboard before the actual revert runs (read-only, never mutates).

`lib/tests/test_morning_brief.py` additions:
16. Once `auto_merge_shadow.mode() == "on"`: brief opens with "auto-merged since yesterday: N, all green" when `merges` in the last 24h have no `reverted` flag.
17. Same window, one merge marked `reverted`: the opening line names it instead of claiming "all green."
18. Still in shadow mode (not yet "on"): the existing shadow-report line behavior is unchanged (regression guard).

## Task List

1. `lib/auto_merge_executor.py`: add `mark_reverted(url, by, reason, path=STATE_PATH, now=None)` and `is_reverted(url, path=STATE_PATH)` operating on the existing locked `merges` list (no new state file).
2. `lib/auto_merge_revert.py` (new): pure `dependents()`, `already_reverted()`, `revert(io, pr_url, reason)` orchestration (lookup in `merges` → conflict-safe `open_revert` reuse → queue via `/approve` → `trust_ramp.record(..., "revert", ...)` → Python port of ticket-back comment/label (mirrors `deny.js::sendFeedback`'s wording and label) → `notify.notify(...)` naming the revert and the ramp reset) plus a `RealIO`; CLI: `revert <pr_url> [--reason TEXT]`, `impact <pr_url>`.
3. Write and pass the tests in section above for `auto_merge_revert.py` (red → green, `FakeIO` only).
4. `dashboard/webhook-server/index.js` + new `dashboard/webhook-server/auto_merge_revert.js`: `GET /revert-impact?pr=`, `POST /revert` (thin triggers shelling to the CLI from step 2, following `auto_merge_recheck.js`'s pattern); add `dashboard/test/revert.test.js`.
5. `dashboard/webhook-server/index.js` + new small reader: `GET /auto-merge-executor` (mirrors the existing `/auto-merge-shadow` read-only handler at line 207) serving `auto-merge-executor.json`.
6. `dashboard/electron/main/index.js`: `getAutoMergeExecutor()` fetcher (mirrors `getAutoMergeShadow`); `ipcMain.handle('mr:autoMerged', ...)` building each row via `gh pr view` + `parseEvidence` (ticketRef, mutation score) + `revertedBy`; `ipcMain.handle('mr:revertImpact', ...)` / `ipcMain.handle('mr:revert', ...)` calling the new webhook endpoints.
7. `dashboard/electron/preload/index.js`: expose `autoMerged`, `revertImpact`, `revert`.
8. `dashboard/src/components/AutoMergedList.jsx` (new, modeled on `MrHistory.jsx`/`HistoryList`, reusing `groupByDay`/`pageOf`/`age()`): PR, ticket, when, mutation score per row; a Revert button that first shows `revertImpact`'s dependents warning (if any), takes an optional one-line reason, then calls `revert`.
9. `dashboard/src/components/MrReview.jsx`: wire the new list per the `surface` decision (new tab vs. banner-section); add a component test alongside existing MrReview tests.
10. `lib/morning_brief.py`: new source reading `auto_merge_executor` state for the last 24h once `auto_merge_shadow.mode() == "on"`, rendered as the opening line per the ticket; update `render()` and the tests in section above.
11. Full targeted test run (`lib/tests/test_auto_merge_revert.py`, `test_auto_merge_executor.py`, `test_morning_brief.py`, the new `dashboard/test/revert.test.js`, plus `affected_tests.py`'s own selection for anything else these files touch) — not the full suite, consistent with why earlier attempts on this ticket likely timed out verification.
12. `marvin-show` the new Auto-merged list view and the Revert confirm/reason flow to Gil before considering this done (UI change, per `docs/agents/showing-things.md`).