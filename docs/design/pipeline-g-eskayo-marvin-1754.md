Good, that decision is already satisfied by the reuse plan (extending `localFirst`/`mrActions.denied` patterns). I have everything needed to write the plan now.

## North-star fit

**Reuses before adding anything new:**
- `Decisions.jsx` + `decisions_submit.js:submitDecisions` + `decisions.js` (`parseDecisions`/`applyAnswers`/`decisionsComment`) for recording a pick "like a normal Decision" — the pick-one control is a synthesized Decisions-shaped object fed through the *same* form (`MrDetail.jsx:299-311`'s `pr.decisions?.present` gate) and the *same* submit path (`decisions:submit` IPC, `index.js:1276`), not a parallel answer-recording mechanism.
- `mr_review.js:markSentBack`/`sentBackKeys` + `mr_actions.js:denied` (GitHub-label-backed "sent back" state that already survives reload, per CONTEXT.md's "local-first" decision at line 1003) — extended to also cover a PR's own label for the no-ticket case, instead of inventing a second state-tracking mechanism.
- `mr_review.js:clearSentBackLabel`'s "re-read fresh from GitHub before acting" pattern (lines 474-488) — reused for the new "refuse a second send-back while one is pending" guard, and extended to clear a ticketless PR's own label too.
- The existing write-time Decisions gate (`lib/decisions_check.py`, `decisions_cli.js`, rule I2) — given one more refusal branch rather than a second gate.
- `pr_images.js:parsePrImages`'s already-computed `caption` field (line 125) — verified against PR #1745's real body (`Option A mock-up: …` as the caption text): the pick-one detector reads captions already parsed into `pr.images`, it never re-parses the body itself.
- `merge.js:partOfToCloses` (line 890) already treats `Part of <ref>` as naming the same ticket a `Closes` does — confirms extending `parseTicketRef` (`mr_review.js:152`) to recognise `Part of` is consistent with an existing convention, not a new one.

**Simplest sufficient approach:** every piece is an extension of an already-tested mechanism (a label, the Decisions form, the write-time gate) rather than a new subsystem. The one new piece — detecting "Option A/B/C" captioned images — is one pure function consumed by both the dashboard and the gate so they can't disagree.

**Resources:** no new services, no new polling, no new label (reuses `needs-reengagement`, already provisioned everywhere the pipeline runs — confirmed it operates only through `gh issue list`-shaped data in `lib/ticket_policy.py:14,237,429`, which excludes PRs, so applying it directly to a ticketless PR is invisible to ticket-dispatch logic). The only added cost is one fresh `gh` read before acting on a send-back, mirroring the cost `clearSentBackLabel` already pays.

**Phone-OS fit:** n/a — dashboard-only bug fix.

**User capability:** directly restores the owner's ability to make and record a real choice instead of a silent no-op or a buried free-text comment, which is the ticket's entire point.

**No Decisions section needed in this plan.** Verified against the current code (not just asserted): the ticket's root-cause analysis matches what's actually in `mr_review.js`/`decisions_submit.js` today — `parseTicketRef` really only matches `Closes|Fixes|Resolves` (line 153), `sendBackForOptions`'s no-ticket branch really is comment-only with no state recorded (`decisions_submit.js:117-125`), and the UI's "Sent back" message (`MrReview.jsx:422-423`) really is local component state (`optionsAsk`) that resets on remount while `prState.js`'s `needs-options` card (line 145-148) keeps re-offering the button because nothing on the PR/ticket changed. The remaining gaps are engineering calls, not product forks.

## Tests first

**`parseTicketRef` (mr_review.js) — AC4 + root cause:**
1. `Part of G-Eskayo/marvin#714` → `714`; bare `Part of #714` with a repo filter → `714`; case-insensitive `part of`.
2. Malformed: `Part of G-Eskayo/marvin#` (no number) → `null`, no throw.
3. A body with both `Closes #1` and `Part of #2` → first-match-in-document-order behaviour preserved, tested explicitly.
4. All existing `Closes|Fixes|Resolves` tests still pass (regression).

**Send-back, ticketed path — visible state, no silent re-press:**
5. `sendBackForOptions` re-reads the ticket's labels fresh (via `exec`) before acting; if `needs-reengagement` is already present, it refuses to call `deny` or post again and says why.
6. Firing it multiple times concurrently (Promise.all of several calls on the same ticket) results in at most one `deny`/comment call — noted as a real residual race window if the pre-check and the write aren't made atomic (honest limit, not hidden).
7. Existing "pipeline PR → deny path" test (`decisions_submit.test.js:125-130`) still passes unchanged when no label is present yet.

**Send-back, no-ticket path — the root-cause gap (AC2, AC5):**
8. A genuinely ticketless PR (no Closes/Fixes/Resolves/Part of anywhere): send-back adds `needs-reengagement` directly to the PR via `gh pr edit --add-label`, posts the comment once, returns `sentBack: true` (changes the existing `{sentBack: false, ...}` contract from `decisions_submit.test.js:137-142` — that test is updated, not just left broken).
9. Re-pressing on the same PR (label already present, freshly checked) refuses a second comment/label-add.
10. `markSentBack`/`ownBlocker`/`prState.js`'s `sent-back` card (line 81-84) treat a ticketless PR carrying its own `needs-reengagement` label as sent-back: Send-back button disappears, and the card's copy doesn't claim "a reworked version will update this PR" (line 82) when there's no ticket to rebuild it — ticketless-aware copy.
11. `clearSentBackLabel` extended to also clear the label directly from a ticketless PR (`gh pr edit --remove-label`), with the existing "a rework is running, don't race it" guard correctly not applying (no ticket to claim).
12. The fresh-label pre-check itself failing (a `gh` read error) doesn't crash the handler and doesn't falsely claim "already sent back" — it proceeds, never throws.
13. The label-add failing after a successful comment is non-fatal: the comment still posted, result says the marker failed to persist (mirrors `recordAnswers`'s existing comment/label split-failure handling at `decisions_submit.js:54-69`).
14. End-to-end replay of the actual bug: feed `describePrState`/`listPipelinePrs` a PR object shaped exactly like a fresh `listPipelinePrs()` read after a send-back (no locally-remembered state) and confirm it already shows "Sent back" — proves the fix doesn't depend on the renderer remembering anything, which is the actual AC5 ("closing and reopening the dashboard keeps the state, because it comes from GitHub").

**UI refresh — closes the visible "button comes back when you leave and return" bug (AC2):**
15. After a successful `sendBackForOptions()` call, `MrReview.jsx`'s handler calls the same refresh callback `clearSentBack`'s success path already calls (`onApproved?.(null)`, line 358) — a component-level test that the refresh fires, not just that local `optionsAsk` state changes.

**Pick-one control from labelled-option images — AC1, the #1745 scenario:**
16. PR #1745's real body (3 images captioned "Option A mock-up: …", "Option B…", "Option C…", no Decisions block) → the detector returns 3 options with correct labels/captions — tested against the actual captured body, not a synthetic stand-in.
17. Only one captioned option → no control (needs ≥2).
18. A real Decisions block *and* captioned option images both present → the real block wins; no synthesized control (no double-asking).
19. Caption variants ("option a:", "Option B -", "OPTION C.") still group correctly.
20. Picking "B" writes a real Decisions section into the body (via `applyAnswers`), PATCHes once, posts a `decisionsComment`-shaped record — "recorded like a normal Decision" (AC1's literal wording).
21. After recording, the same PR's next read has `decisions.present === true` and no more `optionPick` (no duplicate control offered next time).
22. Picking a label that no longer matches the current captions (stale screen) is refused with a "reload" message, mirroring `validateAnswers`'s existing stale-option error (`decisions_submit.js:22-36`).
23. A body with many ordinary (uncaptioned) screenshots → no control; no change to the existing gallery/`needsImages` behaviour (regression guard).
24. Duplicate labels (two images both captioned "Option A") handled without exploding the option count or crashing.

**Write-time gate — AC3:**
25. A pipeline-style body with ≥2 captioned options and no Decisions block → `bin/gh`'s write-time check (`lib/decisions_check.py:gate`) refuses `pr create|edit|comment` with a new refusal code pointing at `docs/agents/decisions-format.md`.
26. The same body with a valid Decisions block → allowed.
27. Only one captioned option → not refused (same ≥2 threshold as the dashboard detector; both call the identical shared function — asserted directly, not just behaviourally).
28. `MARVIN_DECISIONS_OK="<reason>"` override still lets this new refusal through, logged like the existing one (`decisions_check.py:130-133`).
29. Node unavailable → fails open with a note, same as the existing heading-based check (`decisions_check.py:75-78`).

**Permissions / wrong state / misuse (adversarial coverage beyond the ticket's own list):**
30. `pr.canMerge === false`: neither the pick-one control nor Send-back render (the existing early-return card at `MrReview.jsx:328-338` is untouched).
31. Missing `headRef` on the synthesis path doesn't crash `submitDecisions` — it just finds no options to synthesize rather than throwing.
32. Huge/malformed body (hundreds of images, no captions, or captions with no letter after "Option") doesn't hang or crash the detector — bounded by the same `MAX_ITEMS`/`MAX_BODY` caps `pr_images.js` already enforces.
33. Two different people (two dashboard windows) press "Send back" on the same ticketless PR at nearly the same instant — covered by test 9/12's fresh-read-before-write guard; documented as the same best-effort race `clearSentBackLabel` already accepts, not silently assumed safe.

## Task List

1. Extend `parseTicketRef` (`dashboard/electron/main/mr_review.js:152`) to also match `Part of`, alongside `Closes|Fixes|Resolves`, with tests 1-4.
2. `MrReview.jsx`: after a successful `sendBackForOptions()`, call the existing refresh callback (same one `clearSentBack` uses, line 358) so the state change is visible at once (test 15).
3. Extract the `needs-reengagement` label name into one shared constant (currently duplicated in `mr_actions.js:18`); add a fresh-state pre-check (re-read labels via `gh`) to `sendBackForOptions` (`decisions_submit.js:117`) for both the ticketed and ticketless branches, refusing a repeat send-back when the label is already present (tests 5, 6, 9, 12).
4. Ticketless branch of `sendBackForOptions`: add `needs-reengagement` directly to the PR (best-effort; a failed label-add doesn't block the comment, and is reported), return `sentBack: true` instead of `false` (tests 8, 13; updates the existing test at `decisions_submit.test.js:137-142`).
5. `mr_review.js`: extend `markSentBack`/the `listPipelinePrs` mapping so a ticketless PR carrying its own `needs-reengagement` label counts as `sentBack` alongside the existing ticket-keyed path (tests 10, 14).
6. `prState.js`: give the `sent-back` card (line 81-84) ticketless-aware copy — no "a reworked version will update this PR" claim when there's no ticket to rebuild it (test 10).
7. Extend `clearSentBackLabel` (`mr_review.js:474`) to also clear the label directly from a ticketless PR (test 11).
8. Add `detectOptionCaptions(images)` (pure) to `dashboard/webhook-server/decisions.js`: groups image captions matching `Option <label>` (≥2 distinct labels) into a Decisions-shaped `{present:false, synthesized:true, questions:[...]}` object (tests 16-19, 23, 24).
9. Wire it into `listPipelinePrs` (`mr_review.js`) as `pr.optionPick`, computed from the already-parsed `pr.images`, only when `!decisions.present` (test 18).
10. `MrDetail.jsx`: render the existing `<Decisions>` component against `pr.optionPick` when `!pr.decisions?.present && pr.optionPick`, with card copy noting it's built from the screenshots above.
11. Extend `submitDecisions` (`decisions_submit.js:73`) to accept an optional `headRef`; when the body has no Decisions section but `detectOptionCaptions` finds options, synthesize the section into the body (via `applyAnswers` after appending it) before the existing PATCH + `decisionsComment` flow. Thread `headRef` through the `decisions:submit` IPC handler (`index.js:1276`) and preload bridge (tests 20-22, 31).
12. `decisions_cli.js`: add `optionsWithoutDecisions` to its JSON output, using the same `detectOptionCaptions` + `parsePrImages(body, {})`.
13. `lib/decisions_check.py`: add a new refusal branch/code (`DECISIONS_OPTIONS_UNASKABLE`) for `optionsWithoutDecisions` with no Decisions block, pointing at `docs/agents/decisions-format.md`; respects the existing `MARVIN_DECISIONS_OK` override (tests 25-29).
14. Extend the `fakeGh()` test fixture in `decisions_submit.test.js` to handle `pr edit --add-label/--remove-label` (currently throws "unexpected gh" for those), needed by tests 8, 9, 11, 13.
15. Run the full test list above plus existing suites (`decisions_submit.test.js`, `pr_state.test.js`, `mr_review.test.js`, `mr_actions.test.js`) and confirm nothing else regresses.