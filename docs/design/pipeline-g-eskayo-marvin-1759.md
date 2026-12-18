## North-star fit

**Reuses, before adding anything:**
- `dashboard/webhook-server/decisions.js` — the one pure Decisions parser (`parseDecisions`, `applyAnswers`, `decisionsComment`), already shared by the dashboard, `decisions_cli.js` and the merge gate. I extend it rather than parsing decisions text a second time anywhere.
- `dashboard/electron/main/deny.js`'s `tagForReengagement`/`releaseClaim` (currently private) — the exact mechanics #1754's "send-back" queue already uses to put a ticket back in play. I export and reuse them instead of inventing a second queue.
- The **refeed** step (`docs/CONTEXT.md:1214`, run by the hourly ticket-agent scan) already restores `ready-for-agent` for *any* ticket carrying `needs-reengagement` and feeds the ticket's own comments to the planner. Tagging the ticket with `needs-reengagement` and posting the brief as a comment is therefore enough to get it rebuilt — no Python/pipeline change needed at all.
- `mr_review.js`'s `parseTicketRef`/`sentBackKeys`/`markSentBack` (how a PR's "sent back" state is already derived, label-only, zero extra GitHub calls) and `mr_actions.js`'s `denied()` (the local-first pattern: set the label locally, confirm in the background) — both reused, not duplicated.
- `lib/owner_decisions.py`'s existing "answers not built yet" merge-time check stays untouched — it is the *slow, before-merge* safety net; this ticket adds a *fast, on-submit* trigger for the specific case of a request hiding in a text answer. The two are complementary, not overlapping.

**Why this is the simplest sufficient approach:** the whole feature is a classifier plus wiring into code paths that already exist (decisions.js, decisions_submit.js, deny.js, prState.js). No new queue, no new label, no new Python, no new network calls on the read side — the "being worked on" / "ready" state is derived entirely from data already fetched for every other Decisions card (the PR body and the ticket's labels).

**Resources:** net-new cost is one extra `gh issue comment` + one `gh issue edit --add-label` per genuine request, and zero added GitHub calls on every read (the request state rides on the PR body and label data already fetched). No model/token cost — the classifier is a plain regex plus an explicit owner toggle, exactly as the ticket specifies.

**Capability:** this stops the owner's request from going nowhere (the failure on #1744) without taking over the actual decision — the owner still picks the option once they've seen what they asked for. It leaves the owner more able to get what they need from the dashboard, not more passive.

No open design question needs Gil's input here — the ticket's own "What to build" and the existing `send-back`/`refeed`/`decisions.js` machinery between them answer every structural choice I ran into. No `## Decisions` section below.

## One correctness risk found and resolved in this plan

`needs-reengagement` already drives `prState.js`'s **blocking** "Sent back for rework — nothing to approve" card. If a decision-request reused that signal unmodified, asking "show me the differences" would make the card falsely claim the PR was rejected, and would hide the *other* open decisions the owner still needs to answer. Fix: persist *why* `needs-reengagement` was set — a new `> **Requested:** yes` line under the answered question, written by `applyAnswers`, read back by `parseDecisions` as `q.requested` — and branch on it in `prState.js` so a decision-request gets its own honest copy ("You asked for this — being worked on" / "Your examples are ready") instead of the denial wording, while a real send-back keeps today's behavior.

## Tests to write first

Pure-function layer (`dashboard/webhook-server/decisions.js`, fast, no `gh` mocking):
1. `isRequestText` / `requestsFromAnswers`: #1744's real note ("It would help me if I could see the differences to help me decide") is detected (**AC1** basis).
2. `requestsFromAnswers`: "I prefer fewer items" is not detected (**AC2** basis).
3. `requestsFromAnswers`: a mixed note "B, but show me C too" on a choice question — the choice (`B`) is unaffected, the request text is extracted verbatim (**break-it: mixed**).
4. `requestsFromAnswers`: an answer with `isRequest: true` but empty/whitespace-only text — not queued (**person's mistake / bad input**).
5. `applyAnswers`: writes `> **Requested:** yes` under a question whose submitted answer is a request (rule-matched or `isRequest`-flagged), for both text-kind and choice-kind questions.
6. `applyAnswers`: a question previously marked `> **Requested:** yes` that is resubmitted with a plain (non-request) answer loses that line (flag clears on genuine re-answer).
7. `parseDecisions`: recognizes `> **Requested:** yes` into `q.requested`; absent for a question with no such line (**malformed input**: a stray `> **Requested:**` outside a question block is ignored, same as existing Answer/Note handling).
8. `parseTicketRef` (`mr_review.js`): still matches `Closes/Fixes/Resolves #N`; now also matches `Part of G-Eskayo/marvin#714` and bare `Part of #714`; returns `null` for a body with no ticket reference at all (**break-it: the `#1754 Part of` bug**).

`decisions_submit.js` (gh-mocked, mirrors the existing `fakeGh` harness in `decisions_submit.test.js`):
9. Submitting #1744's real note end-to-end queues a job: `gh issue comment` on the resolved ticket with that text, `gh issue edit --add-label needs-reengagement` (**AC1**, integration level).
10. Submitting "I prefer fewer items" makes none of the reengagement-related `gh` calls (**AC2**, integration level).
11. Submitting the identical answers twice: the second call is `unchanged` (existing early-return) and makes zero reengagement calls — one job, not two (**break-it: double-submit**).
12. A PR body with `Part of G-Eskayo/marvin#714` (no `Closes/Fixes/Resolves`) still resolves the ticket and queues on it (**break-it: Part-of bug**).
13. A PR body with *no* ticket reference at all: queuing falls back to a PR-only comment (`gh pr comment`), returns `{queued: false, commented: true}`, never throws (**break-it: no ticket, robustness**).
14. The mixed note case end-to-end: the PATCH ticks `B`, and the ticket gets the reengagement comment/label with the "show me C too" text (**break-it: mixed, integration level**).
15. `result.disagreed === true` (GitHub kept something other than what was sent): no reengagement call is made — never claim a rework for an answer GitHub didn't actually store (**stale state**).
16. The ticket-comment or label-add `gh` call fails (network/permissions): the answer is still saved, `submitDecisions` doesn't throw, and the result carries a warning, mirroring the existing `failComment` test (**dependency failing / wrong permissions**).
17. A request note far over any reasonable length (tens of KB): the brief posted to GitHub is bounded to a sane length, no malformed/oversized API call (**huge input**).
18. An `answers` id that no longer exists in the current description: `validateAnswers` still throws before any request detection runs — no crash on stale client state (**person's mistake**, extends existing `validateAnswers` coverage).

`mr_actions.js` / local-first:
19. Two concurrent `submitDecisions` calls for the same PR with the same new request: `localFirst.serialize` (already keyed by `repo#number`) makes the second call see the first's already-applied body, so only one reengagement job is queued (**repeats and concurrency**).
20. After a request queues, `denied()`'s local-first pattern is mirrored: the ticket's `needs-reengagement` label is set locally at once, confirmed in the background (reuses existing `setTicketLabel`/`confirmLabel`).

`prState.js`:
21. `describeState`/`describePrState`: a PR whose `decisions.questions` include one `requested: true` and whose ticket is `sentBack` (has `needs-reengagement`) renders a `decision-request` headline ("being worked on") — not the denial "Sent back for rework" wording — and still never offers Approve (**AC3**, derived purely from the passed-in PR object: body-sourced `decisions` + label-sourced `sentBack`, nothing in-memory).
22. Same fixture with `sentBack: false` (label cleared) and `requested: true` still present: the card's note says the examples are ready (**AC3**, "after reload, read from GitHub").
23. A real send-back (`sentBack: true`, no `requested` question) keeps today's "Sent back for rework" denial wording unchanged — the new branch must not regress the existing #1754 flow.

UI (`Decisions.jsx`):
24. `initialDraft` seeds `isRequest` from `q.requested`; toggling the new "This is a request" checkbox with no other change still marks `changedAnswers` dirty (so Submit enables) and is included in the submitted payload.

## Task List

1. `dashboard/webhook-server/decisions.js`: add `isRequestText`, `requestsFromAnswers(parsed, answers)` (scans both `.text` and `.note`, honors an explicit `isRequest` flag); add `REQUESTED_RE`/`q.requested` to `parseDecisions`; extend `applyAnswers` to write/clear `> **Requested:** yes` per question.
2. `dashboard/electron/main/mr_review.js`: extend `parseTicketRef`'s regex to also match `Part of` (with or without `owner/repo`), alongside `Closes/Fixes/Resolves`.
3. `dashboard/electron/main/deny.js`: export `tagForReengagement` and `releaseClaim` for reuse (no behavior change).
4. `dashboard/electron/main/decisions_submit.js`: compute `requestsFromAnswers` after validation; add `queueDecisionRework({ repo, n, issue, requests }, exec)` — resolves the ticket via `parseTicketRef`, posts the brief to the ticket + PR and tags `needs-reengagement` (reusing #3), or falls back to a PR-only comment when no ticket resolves; truncate the brief to a bounded length; wire it as a third parallel step in `recordAnswers`, skipped entirely when `result.disagreed`; surface `rework` on the result, with a non-fatal warning on failure.
5. `dashboard/electron/main/mr_actions.js`: after `submitDecisions`, when `result.rework?.ticketNumber` is set, mirror `denied()`'s local-first `setTicketLabel`/`confirmLabel(NEEDS_REWORK, true)`.
6. `dashboard/src/lib/prState.js`: in the `pr.sentBack` branch, check `pr.decisions?.questions` for `requested`; render a distinct `decision-request` headline/detail when present (today's denial wording otherwise, unchanged); after the normal branch resolves, append a "Your examples are ready" note when `requested` is true and `sentBack` is false.
7. `dashboard/src/lib/next_step.js` / `workshop_item.js`: add a `decision-request` verb (e.g. "Building your examples") to `prStep`'s branches and to `BUILD_VERBS`.
8. `dashboard/src/components/Decisions.jsx`: add the "This is a request" checkbox (text answers and the note box), thread `isRequest` through `initialDraft`/`changedAnswers`/the submitted payload.
9. Write all tests in the list above, confirming each fails before its corresponding production change and passes after.
10. Update `docs/agents/decisions-format.md` with the new optional `> **Requested:**` marker and the toggle, so the format doc stays the single source of truth.