## North-star fit

**Reuses before adding:**
- `dashboard/webhook-server/deny.js`'s `releaseClaim`/`tagForReengagement`/`needs-reengagement` label — the actual "send-back queue" #1759 says to reuse. It isn't built by #1754; it already exists and already drives the rework pipeline. I'll export these two helpers (currently private) instead of duplicating label/claim logic.
- `dashboard/electron/main/decisions_submit.js`'s existing pattern of importing pure helpers from `dashboard/webhook-server/decisions.js` (it already does this for `parseDecisions`/`applyAnswers`) — so the new queuing code runs in-process off the same `exec` the submit already has, no new webhook round-trip needed.
- `dashboard/electron/main/mr_review.js`'s `parseTicketRef` — reused as-is (not reimplemented) to find the PR's ticket; its "Part of" gap is #1754's bug, so my code treats a null ticket as an expected case, not an error.
- The marker-comment + idempotent-skip pattern from `lib/owner_decisions.py` (`_MARKER_RE`, `_file`'s "list first, skip if already filed") — same shape, reused as a design precedent (can't literally import Python into JS, but it's the established convention for "don't file this twice").
- `dashboard/src/lib/prState.js`'s existing `note` field (already used for the auto-merge shadow line) is the right home for "You asked for: …", not a new top-level card state — a decision-request is additive, not a denial, so it must not reuse `pr.sentBack`'s "Sent back for rework" copy/Approve-hiding as-is.

**Simplest sufficient approach:** detect the request with the rule list the ticket already specifies, queue it through the label+comment primitive that already exists and already feeds the pipeline's claim/dispatch machinery, and read the "being worked on"/"ready" state back off that same label+marker rather than inventing new persisted state. No new daemon, no new queue data structure.

**Token/resource cost:** one extra `gh api` list-comments call (to check the idempotency marker) and one or two `gh api` writes (label + comment) per *detected* request, only at submit time — no new polling loop.

**Phone-OS direction:** neutral — a dashboard-only fix, but it's exactly the kind of "nothing goes nowhere" reliability the OS direction depends on.

**User capability:** leaves Gil more capable — he already did the work of asking once in his own words; this stops him from having to notice the silence, re-ask, or go around the dashboard. Pure north-star-3 win, no passivity tradeoff.

---

## Design

**Detection** — new pure module `dashboard/webhook-server/decision_requests.js`:
- `isRequest(text)`: the rule-list regex (show/see/compare/differences/example(s)/explain/demonstrate/"what does X look like"/"walk me through"), false on empty/whitespace.
- `requestHash(text)`: short stable hash for the idempotency marker.
- `queueDecisionRequest({ repo, number, isPr, ticketNumber, questionId, text }, { exec })`: posts a comment carrying `<!-- marvin:decision-request repo=.. number=.. q=<id> hash=<hash> -->` plus the quoted text as the brief, then calls the (now-exported) `releaseClaim`/`tagForReengagement` from `deny.js` against whichever number is the real dispatch target:
  - PR with a resolvable ticket → tag/comment the ticket (mirrors `sendFeedback`'s dual PR+ticket behaviour), plus an ack comment on the PR itself.
  - PR with **no** resolvable ticket, or a bare ticket/issue (Decisions answered pre-build) → tag/comment that same number directly, via `gh api repos/{repo}/issues/{n}/...` (not the `gh issue edit` CLI, which may reject a PR number — the issues REST endpoint already accepts both, confirmed by `decisions_submit.js`'s own `gh api repos/.../issues/{n}` fetch succeeding on PR numbers today).
  - Before writing, list that target's open comments and skip if a marker with the same `hash` already exists and is unresolved (idempotent).

**Wiring into submit** — `dashboard/electron/main/decisions_submit.js`:
- After a successful, *changed* PATCH (`updated !== body`), for each `[id, a]` in `changes`, check `isRequest(a.text) || isRequest(a.note) || requestFlags?.[id]`. Skip if the resulting text is empty even when the toggle is on (AC: a toggle on an empty field queues nothing).
- Resolve PR-vs-ticket via `issue.pull_request` and `parseTicketRef(issue.body, repo)` (imported from `mr_review.js`).
- Queueing is best-effort like `recordAnswers`: a failure there is reported (`queueError`) but never undoes the saved answers or throws from `submitDecisions`.
- `submitDecisions`'s return value gains `queuedRequests: [{ questionId, text, target }]` for the UI's post-submit note.

**UI** — `dashboard/src/components/Decisions.jsx`:
- A small "This is a request" checkbox next to every `(text)` answer box and every choice-question's note box, state kept alongside `draft[q.id]` as `requestFlag`, sent in the submit payload (`requestFlags`), not written into the GitHub body (it only affects queuing, not the recorded answer).
- After submit, when `queuedRequests.length`, show "Queued for rework: <text>" next to the existing "Saved to the description" line.

**Card status, read from GitHub** — `dashboard/electron/main/mr_review.js` + `dashboard/src/lib/prState.js`/`next_step.js`:
- When building `pr.rework` off the ticket's `needs-reengagement` label, inspect which comment carried it: a `decision-request` marker vs. `deny.js`'s plain "Denied by dashboard review." comment. Set `pr.decisionRequest = { text, state }` for the former, and make sure `pr.sentBack` is **not** set from a decision-request-only reengagement (so `describeState()`'s "Sent back for rework" branch, which hides Approve, never fires for this case).
- `state`: `'queued'` while `needs-reengagement` is still present; `'ready'` once it's cleared (same lifecycle every other rework already uses — reuses `rework_status.py`'s label-derived signal, not new persisted state).
- `prState.js`: append a `note` line "You asked for: "<text>" — being worked on" / "— ready", alongside whatever else the card already says, never replacing the real decisions-pending/ready messaging.

---

## Tests to write first

1. `isRequest()`: true for #1744's real text ("It would help me if I could see the differences to help me decide"); true for "B, but show me C too"; false for "I prefer fewer items"; false for empty/whitespace-only text.
2. #1744's exact answer submitted via `submitDecisions` → asserts a comment with the decision-request marker + that text is posted and `needs-reengagement` is applied to the right target (AC1).
3. A plain-preference text answer submitted → asserts no comment/label write happens beyond the normal decisions-record flow (AC2).
4. Submitting the identical answer twice (two `submitDecisions` calls, second with `updated === body`) → only one marker comment/tag exists; the second call's own short-circuit (`unchanged: true`) is hit before request-detection even runs (break-it #1).
5. A PR whose body has no `Closes/Fixes/Resolves` and no parseable `Part of` → `queueDecisionRequest` still tags/comments the PR's own number; result says `target: 'pr'` not `target: 'ticket'`, and nothing throws (break-it #2, decoupled from #1754's fix).
6. "B, but show me C too" on a choice question with a note → the PATCH records `choices: ['B']` and a separate rework job queues with just the note text as the brief (break-it #3).
7. Two near-simultaneous submits of the same new request (race before either's tag write lands) → the second write re-lists comments immediately before tagging and finds the first's marker, so it skips (concurrency misuse).
8. `gh` call failure mid-queue (label or comment write throws) → `submitDecisions`'s saved answers and `commentUrl` are untouched; `queueError` is set; nothing is thrown out of `submitDecisions` (dependency-failure misuse, mirrors `recordAnswers`'s existing tolerance).
9. Toggle ("This is a request") checked on a question whose text/note is empty → queues nothing (person's-mistake misuse).
10. Huge text answer (tens of KB pasted into a note) → detection and comment-posting don't throw or truncate silently in a way that loses the brief; comment body stays within GitHub's limits (quote truncated with an explicit "…" marker if needed) (huge-input misuse).
11. Decisions answered on a bare ticket (not yet built, no PR) carrying a request → asserts the chosen target behavior explicitly (ticket itself is tagged/commented, not skipped) — this is the #1744 shape, not just the PR shape.
12. A PR whose ticket is already `CLOSED` (work landed, ticket closed) → tagging a closed issue is expected to fail or no-op; the fallback comments the PR itself rather than crashing (stale-state misuse).
13. Required decisions still pending (`dec.pending.length > 0`) plus a request detected in an *optional* note answered in the same submit → the pending ones stay pending (not ticked/changed) and the rework still queues (ticket's "without changing the open decisions").
14. Card state: with `needs-reengagement` present + a decision-request marker comment but no deny comment, `describePrState()` does **not** return `kind: 'sent-back'` / does not hide Approve for that reason alone; `note` includes "being worked on". Once the label is cleared, the same fixture flips to "ready" — both read from the fixture's GitHub-shaped data, not from any in-memory flag (AC3).
15. A malformed/edited-away Decisions section between read and submit (another process edits the body mid-flight) → `submitDecisions` throws before reaching request-detection, as it does today; no partial queue is created.

---

## Decisions

None needed — the ticket fully specifies the rule-list wording, the manual toggle, the queue to reuse (send-back's `needs-reengagement`), and the card copy ("You asked for: …, being worked on" / "Your examples are ready"). The one open implementation question (how far to make the no-ticket fallback trigger a real pipeline pick-up, given #1754 hasn't landed yet) is a sequencing call I'm making myself — queue what's queueable now (label the PR/issue directly, post the brief) and let #1754 strengthen it later — not something that needs Gil's input.

## Task List

1. `dashboard/webhook-server/deny.js`: export `releaseClaim` and `tagForReengagement` (no behavior change).
2. New `dashboard/webhook-server/decision_requests.js`: `isRequest`, `requestHash`, `queueDecisionRequest` (marker comment, idempotency check, PR/ticket/no-ticket target resolution), built on step 1's exports.
3. New `dashboard/test/decision_requests.test.js` covering tests 1, 4, 5, 7, 8, 9, 10, 12 above.
4. `dashboard/electron/main/decisions_submit.js`: import `parseTicketRef` from `mr_review.js` and `queueDecisionRequest`; after a changed PATCH, scan `changes` per question (including `requestFlags` from the payload), call `queueDecisionRequest`, fold `queuedRequests`/`queueError` into the return value; never let a queue failure throw past the saved answers.
5. Extend `dashboard/test/decisions_submit.test.js` with tests 2, 3, 6, 11, 13, 15 above.
6. `dashboard/src/components/Decisions.jsx`: add the "This is a request" checkbox to text answers and note boxes, thread `requestFlag` through the draft, send `requestFlags` in the submit payload, show the post-submit "Queued for rework" line.
7. `dashboard/electron/main/mr_review.js`: when computing `pr.rework`/`pr.sentBack` off a ticket's `needs-reengagement` label, distinguish a decision-request marker comment from a deny comment; set `pr.decisionRequest` instead of `pr.sentBack` for the former.
8. `dashboard/src/lib/prState.js`: append the "You asked for: … — being worked on/ready" note from `pr.decisionRequest`, without triggering the `sent-back` branch; extend `dashboard/test/pr_state.test.js` and `dashboard/test/mr_review.test.js` with test 14.
9. Manual check in the dev dashboard: answer #1744's real text in a test fixture ticket/PR, confirm the comment, label, and card note all appear and clear correctly end to end.