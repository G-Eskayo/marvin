I have everything needed to write the plan.

## North-star fit

**Reuses** (no duplicate logic): `dashboard/electron/main/decisions_submit.js`'s `recordAnswers()` — the exact move-label(`needs-info`→`ready-for-agent`)-and-post-record-comment step the dashboard's Submit button runs — will be exported and called directly from the new code, so the dashboard path and the GitHub-tick path produce byte-identical labels and comments (ticket's AC5). The pure parser `dashboard/webhook-server/decisions.js` (`parseDecisions`, `pendingDecisions`, `decisionsComment`) is used unmodified. The trigger reuses the existing choke point `ping(repo)` in `dashboard/webhook-server/index.js:539` (fed by `gh_watch.js`'s already-free ETag change detector) — no new loop or timer, matching ADR 0080 I3 ("fired by the GitHub change watcher"). The rate-limit-cooldown skip reuses `gateCooldownUntil()`, already used the same way for `startCheckWatch` in `index.js:532`. Cross-Mac dedupe reuses `lib/owner_decisions.py`'s "act, then re-list, keep the lowest id" pattern (there applied to issues; here ported to comments) and its "owner login = the repo's org/user segment, lowercased" convention (`owner_decisions.py:151,231`) for deciding whose edit counts.

**Simplest sufficient approach:** one bounded GraphQL search per real repo change (same shape/cost as `owner_decisions.py.fetch()`'s existing query), an in-memory `updatedAt` cache purely as a cost optimization (not correctness — GitHub stays the only source of truth, so a process restart just re-evaluates idempotently, same philosophy as the rest of this subsystem). No new database, no new file, no new background job.

**Resources:** spends nothing on a timer; the search is only run when `gh_watch` already detected a real change on that repo, and the per-issue detail work (comments, edit history) only runs for issues whose `updatedAt` actually moved.

**Phone-OS fit:** makes answering MARVIN location-transparent — ticking boxes from GitHub's own mobile web/app now works the same as the dashboard, directly serving "reachable from anywhere."

**User capability:** the owner answers however is fastest in the moment without learning a second surface or losing the automatic hand-off to `ready-for-agent`; MARVIN still does all the mechanical work either way — more capable, not more passive.

No owner Decisions needed: the ticket is fully specified. The two implementation judgment calls I made (both by reusing existing conventions rather than inventing new ones):
- **Idempotency** ("claimed per issue + answer hash"): implemented as exact-text-match of the generated record comment against existing comments (since `decisionsComment()` is pure and deterministic, identical answers always produce identical text — no separate hash needed), plus a post-act re-list-and-delete-duplicates pass for the two-Mac race, mirroring `owner_decisions.py._dedupe`.
- **"Owner unticks after move"** (misuse list): handled without widening the needs-info-only scope, by comparing the currently-pending required questions against the latest `### Decisions from the owner` comment already being fetched for the idempotency check — if one was previously answered there and now isn't, post a note; if it was simply never answered, do nothing (AC2).

## Tests to write first

One file, `dashboard/test/decisions_github_watch.test.js`, fakeGh-style like `decisions_submit.test.js`:

1. **All required boxes ticked on GitHub** → `recordAnswers` is invoked once; label moves `needs-info`→`ready-for-agent`; one record comment posted (AC1).
2. **One required question still unticked** → no label edit, no comment at all (AC2).
3. **Two boxes ticked on a one-answer question** → exactly one clarification comment naming the question id, tick count and its options; label stays `needs-info`; no record comment (AC3, the #1201 `owner-first` case).
4. **Two webhooks race on the same edit** → both run `onRepoChange`; exactly one record comment survives (the earlier-id duplicate is deleted), label edit is harmlessly idempotent (AC4).
5. **Dashboard-submit vs GitHub-tick parity** → given the same final ticked state, the GitHub-tick path's comment text and label edit equal what `submitDecisions` produces for the same answers (AC5; proves the shared function, not a parallel implementation).
6. **Owner unticks a required box after the move** → the ticket is already `ready-for-agent` and the current state is plain "pending, never answered before" vs. "pending, but this id was answered in the last record comment": only the latter posts a note; neither moves a label back.
7. **Body's last edit is by a non-owner account** (agent/bot editor) → fully-ticked body produces no action at all, even though it parses clean and is complete.
8. **No `userContentEdits` at all** (never edited since creation) → falls back to the issue's `author.login`; proceeds normally when that's the owner.
9. **Malformed decisions block** (bad id / duplicate id / single-option question) → no move, one comment with the existing `DECISIONS_UNPARSED` wording (`docs/agents/decisions-format.md` referenced), reusing the `decisions_check.py` template text.
10. **A PR, not an issue, with Decisions ticked** → the search (`is:issue`) never returns it; defensively, `recordAnswers` still refuses to touch labels when `issue.pull_request` is set.
11. **GitHub read fails (rate limit / network / mac-mini-2012 has no credential)** → the scan for that repo is skipped this round, logged, nothing thrown, no partial action; next ping tries again (fails closed, never retries in a loop).
12. **Cooldown active** (`gateCooldownUntil()` in the future) → `onRepoChange` returns immediately without calling GraphQL.
13. **Same repo pinged twice before the first scan finishes** → the second call is dropped/coalesced (in-flight guard), never runs two overlapping mutations on the same issue.
14. **Stale label by action time** (issue moved off `needs-info` between the cheap search and the write, e.g. raced by a concurrent dashboard Submit) → re-read the issue fresh immediately before acting; if it's no longer `needs-info`/no longer pending, skip rather than double-act.
15. **No decisions block at all** on a `needs-info` issue that still turns up in the label search → skip silently, no comment, no error.

## Task List

1. Export `recordAnswers` from `dashboard/electron/main/decisions_submit.js` (visibility-only change; existing tests must still pass unchanged).
2. Add pure helpers to `dashboard/webhook-server/decisions.js` *or* a new sibling module — whichever avoids duplicating parsing: `overTickedQuestions(parsed)` (single-kind questions with >1 ticked), `answersFromParsed(parsed)` (builds the `{id: {choices, text, note}}` shape `recordAnswers`/`decisionsComment` expect from the already-ticked body).
3. Create `dashboard/webhook-server/decisions_github_watch.js`:
   - `latestRecordComment(comments, ownerLogin)` — the most recent `### Decisions from the owner` comment by the owner account, parsed.
   - `clarifyComment(overTickedQs)`, `unparsedComment(problems)`, `regressedComment(ids)` — the three comment-text builders.
   - `handleIssue({ repo, issue, ownerLogin }, { exec })` — re-reads the issue fresh, runs editor/author check, then the decision tree (unparsed → over-ticked → fully answered via `recordAnswers` → regressed-note → nothing), with the exact-text idempotency check and the post-act dedupe-delete pass.
   - `createOwnerDecisionsWatch({ exec, skip })` → `{ onRepoChange(repo) }`: cooldown skip, in-flight guard per repo, the bounded GraphQL search (`is:issue is:open label:needs-info repo:<repo>`, `updatedAt`, `body`, `labels`, `userContentEdits(last:1){editor{login}}`, `author{login}`, `comments(last:20)`), the in-memory last-seen-`updatedAt` cache, calling `handleIssue` per changed candidate.
4. Wire it into `dashboard/webhook-server/index.js`: construct `createOwnerDecisionsWatch({ exec: <gh exec helper>, skip: () => Date.now() < gateCooldownUntil() })` alongside the other watchers, and call `ownerDecisionsWatch.onRepoChange(repo)` (caught, logged, never thrown) inside the existing board-repo branch of the `ping` callback.
5. Write `dashboard/test/decisions_github_watch.test.js` covering all 15 cases above.
6. Update `docs/agents/decisions-format.md`'s "Tickets:" line to note that ticking the boxes directly on GitHub does the same move, with a pointer to `decisions_github_watch.js`.
7. Run the dashboard test suite (`npm test` in `dashboard/`) and confirm no regressions in `decisions_submit.test.js`, `gh_watch.test.js`, `decisions.test.js`.