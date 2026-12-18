## North-star fit

**Reuses:** `dashboard/electron/main/ticket_refs.js`'s `prTicketRefs()` (already the correct, tested "Closes vs Part of" parser per marvin#1004 — `parseTicketRef` in `mr_review.js:152` is a *third*, incomplete reimplementation that only matches `Closes|Fixes|Resolves`, which is the exact root cause filed against #1735). Reuses `lib/rework_status.py` + `pr.rework` (already answers "who picks it up and when" — no new code needed for that half of AC2). Reuses `webhook-server/decisions.js`'s `decisionsComment`/`submitDecisions` pipeline to record a picked option "like a normal Decision" instead of inventing a second recording path. Reuses the existing `bin/gh` → `lib/decisions_check.py` → `decisions_cli.js` → `decisions.js` gate chain (rule I2) for the pipeline-build check in AC3, rather than adding a new gate. Reuses `ApproveDenyActions` in `MrReview.jsx` (already shared by `WorkshopItem.jsx`), so one edit covers both surfaces. Reuses the `tagForReengagement` "create label on first use" pattern for the new ticketless PR label.

**Simplest sufficient approach:** the dashboard-side "pick-one from captions" writes a real `## Decisions` block (ticked) into the PR body and then hands off to the *existing, already-tested* `submitDecisions`, rather than teaching the merge gate a second "answer" format it must also recognize. Costs one extra `gh api PATCH` call versus a single combined write; that's negligible next to the complexity of a parallel answer-recording path.

**Where it spends/saves:** mostly token/compute-neutral — regex and label checks, a couple of extra `gh` calls only on the already-rare "send back" / "pick an option" clicks. No new background polling, no new persistent service.

**Capability:** this closes the actual gap (the owner's real choice got lost on #1745 and he had to approve blind). The fix lets him answer in one click instead of bouncing the PR back and giving up — strictly more capable, not more passive.

**Verified gap:** I confirmed by reading `vagueness()`/`prState.js` that **no code today detects captioned "Option A/B/C" images at all** — so AC1 is genuinely new, not a wiring bug. I also confirmed the client-side "Sent back: …" message in `MrReview.jsx:422-423` is ephemeral `useState`, which is the actual reason the button reappears — fixing `parseTicketRef` makes `pr.sentBack` durable (GitHub label), which fixes this for free for the ticketed case.

**One correction to the ticket's own framing:** broadening `parseTicketRef` to recognize "Part of" is *not* safe everywhere — `board.js:218`'s `buildCompleted` uses it to decide which merged PR "completed" a ticket, and a `Part of` PR must never get credit for that (it already correctly uses `ticketLinked` elsewhere in the same file for the open-PR case). This needs its own small fix alongside the broadening, or it's a new regression.

## Decisions made unilaterally (low blast radius, noted rather than bounced)

- New PR label for the ticketless "send back for options" state: `sent-back-for-options` (mirrors `needs-reengagement`'s naming and "create on first use" pattern). No existing label collides.
- Tie-break when a body names two *different* tickets as both "Closes" and "Part of": closes wins (matches `ticket_refs.js`'s own dedup convention and every existing passing test).
- If the GitHub "already sent back?" status check itself fails (API hiccup), `sendBackForOptions` fails **open** (proceeds with the send) rather than blocking the owner's retry — consistent with this codebase's established "a broken check must not stop all GitHub work" precedent (`decisions_check.py`'s node-missing fallback).
- The pick-one control normalizes a captioned-options PR into a *real* answered Decisions section (body PATCH + existing `submitDecisions`) rather than inventing a parallel "comment-only" answer format the gate would also need to learn.

## Tests I will write first

**`parseTicketRef` (mr_review.js), reuse of `ticket_refs.js`:**
- `Part of G-Eskayo/marvin#714` → `'714'` (AC4, #1735's real body); bare `Part of #714` → `'714'`.
- `Part of #4\nCloses #5` and `Closes #5\nPart of #4` → `'5'` both ways (closes wins regardless of order — new case beyond the 8 existing passing tests, which must still pass unchanged).
- Empty body, no-ticket body, huge body, ref inside a fenced code block (reuses `prTicketRefs`'s own fencing/size behavior — confirm no regression through the new delegation).
- `board.js`'s `buildCompleted`: a merged `Part of #N` PR does **not** get credited as completing ticket N; a merged `Closes #N` PR still does (regression guard for the fix in board.js).

**Ticketed send-back durability/no-spam (decisions_submit.js / deny.js):**
- Using #1735's real body: after one `sendBackForOptions` call, a fresh, independent `listPipelinePrs` read (no client state) reports `pr.sentBack === true` — proves it's GitHub-sourced, not memory (break-it bullets 1 & 4).
- 5 concurrent `sendBackForOptions` calls on the same PR → exactly one `gh issue comment`/`gh pr comment` call (break-it bullet 2, single-flight dedup).
- A later, independent call when the ticket already carries `needs-reengagement` → no new comment (cross-session dedup via GitHub, not the in-flight map).
- `deny()` rejecting (webhook down) still propagates the error and releases the in-flight lock (doesn't wedge future presses) — extends the existing "webhook down" test.
- The "already sent back?" status check itself failing → fails open (sends anyway), with a test proving it.

**Ticketless send-back durability (decisions_submit.js / prState.js):**
- `ticketNumber: null` → adds `sent-back-for-options` (creating the label first time, like `tagForReengagement`), posts the comment once; a second call while the label is present posts nothing more.
- `prState.js`: a PR carrying `sent-back-for-options` shows a persistent "Sent back for options" card, not the button.
- Once a human adds a real Decisions block to that same PR, the card moves to "Answer the decisions" regardless of the leftover label (break-it bullet 3, ticketless path).

**Labelled-options pick-one (`decisions.js::labelledOptions`, `prState.js`, `decisions_submit.js::answerLabelledOptions`):**
- #1745's real body → 3 options (A/B/C) with real captions, in order (AC1).
- Only one captioned option → `[]` (not a real choice); a Decisions block already present → `[]` (don't double-flag); captions inside a fenced block → ignored; a repeated letter → first one wins, no crash; empty/HTML-ish alt text → inert, no match, no crash.
- `answerLabelledOptions` happy path on #1745's body: inserts a ticked Decisions block, PATCHes, then records through the *existing* `submitDecisions` → re-parsed body has `pending: []`.
- Stale choice (body changed since the control rendered) → throws, makes no GitHub write.
- Called when a Decisions block already exists (race between two windows) → throws rather than double-inserting.
- The body-PATCH call failing → surfaces the error, never calls `submitDecisions` against an unpatched body.
- Invalid repo string → rejected before any `gh` call (reuses `REPO_RE`).

**Merge-time gate (`decisions_gate.js`) and build-time gate (`lib/decisions_check.py`/`decisions_cli.js`):**
- #1745-shaped body with no Decisions block → merge refused `DECISIONS_UNSTRUCTURED`; once answered, merge proceeds (AC: "gate check refuses a pipeline PR...").
- `gh pr create` with a captioned-but-unblocked body → refused `DECISIONS_NOT_ASKABLE`, naming the letters (AC3); same body *with* a valid block, or with only one caption → not refused; `MARVIN_DECISIONS_OK` override still works; node-missing still fails open.

## Task List

1. `dashboard/electron/main/mr_review.js`: rewrite `parseTicketRef` to delegate to `ticket_refs.js::prTicketRefs` (closes-wins-else-first-in-text-order), dropping the old narrow regex.
2. `dashboard/electron/main/board.js`: fix `buildCompleted` to resolve the completing PR via `prTicketRefs(...).find(r => r.relation === 'closes')` instead of the now-broadened `parseTicketRef`, so a `Part of` PR never gets credited as finishing a ticket.
3. `dashboard/electron/main/decisions_submit.js`: add single-flight de-dup (per `prUrl`) and a GitHub-sourced "already sent back?" check to `sendBackForOptions`; on the ticketless branch, add/create the `sent-back-for-options` PR label alongside the comment.
4. `dashboard/src/lib/prState.js`: recognize `sent-back-for-options` on a ticketless PR and show a persistent blocked card instead of re-offering the button.
5. `dashboard/webhook-server/decisions.js`: add pure `labelledOptions(body)` (≥2 "Option `<letter>`"-captioned images, `[]` once a Decisions block exists).
6. `dashboard/electron/main/mr_review.js`: compute `pr.labelledOptions` in `listPipelinePrs`.
7. `dashboard/src/lib/prState.js`: new top-priority card branch for `pr.labelledOptions?.length`, offering an `answerLabelledOptions` action.
8. `dashboard/electron/main/decisions_submit.js`: add `answerLabelledOptions({repo, number, choice}, {exec})` — validates, synthesizes a ticked Decisions block from the captions, PATCHes the body, then calls the existing `submitDecisions` to record/move labels.
9. `dashboard/webhook-server/decisions_cli.js` + `lib/decisions_check.py`: surface `labelledOptions` and extend `refusal()` to fire `DECISIONS_NOT_ASKABLE` for captioned-but-unblocked bodies.
10. `dashboard/webhook-server/decisions_gate.js`: extend `assertDecisions` to also refuse `DECISIONS_UNSTRUCTURED` when `labelledOptions(body).length` and no Decisions summary.
11. `dashboard/electron/main/index.js` + `dashboard/electron/preload/index.js`: wire `decisions:answerLabelledOptions` IPC + preload exposure.
12. `dashboard/src/components/MrReview.jsx` (`ApproveDenyActions`): render the new pick-one buttons (reused automatically by `WorkshopItem.jsx`).
13. `docs/agents/decisions-format.md`: document the captioned-options fallback (gate refusal + dashboard pick-one), keeping the one source-of-truth doc accurate.
14. Run the full Python + vitest suites before calling this done.