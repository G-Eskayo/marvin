## North-star fit

**Reuses before adding anything new:**
- `Decisions.jsx` + `decisions_submit.js:submitDecisions` + `decisions.js` (`parseDecisions`/`applyAnswers`/`decisionsComment`) for recording a pick "like a normal Decision" — no parallel answer-recording mechanism gets built; a synthesized Decisions section is fed through the *same* form and submit path.
- `MrReview.jsx:clearSentBack`'s `onApproved?.(null)` refresh-after-write pattern (line 358) — the missing immediate refresh after `sendBackForOptions()` (line 344-352) is the direct cause of the state looking like a no-op; this is a one-line fix reusing code already in the same file.
- `mr_review.js:markSentBack`/`sentBackKeys` + `mr_actions.js:denied` + `rework.js` (ticket-label-sourced "sent back" state, already GitHub-backed, already survives reload) — extended to also read the **PR's own** label for the no-ticket case, instead of inventing a second state-tracking mechanism.
- `clearSentBackLabel`'s "re-read fresh from GitHub before acting" pattern (`mr_review.js:474-488`) — reused for the "refuse a second send-back while one is pending" guard.
- The existing write-time Decisions gate (`lib/decisions_check.py`, `decisions_cli.js`, rule I2/ADR 0080) — extended with one more refusal case rather than a second gate.
- `pr_images.js:parsePrImages`'s caption extraction (already computed into `pr.images`) — the pick-one detector reads captions from this, it doesn't re-parse the body.
- `merge.js:partOfToCloses`'s regex already treats `Part of <ref>` and `Closes <ref>` as naming the *same* ticket — confirms extending `parseTicketRef` to recognise `Part of` is consistent with existing semantics, not a new convention.

**Simplest sufficient approach:** every piece above is an extension of an existing, already-tested mechanism (labels, Decisions form, write-time gate) rather than a new subsystem. The one genuinely new piece — detecting "Option A/B/C" captioned images — is one small pure function, consumed by both the dashboard and the gate so they can't disagree (Colton check: same underlying question, "does this body ask for a choice with no way to answer," one implementation).

**Resources:** no new services, no new polling, no new label needs provisioning on any repo (reuses `needs-reengagement`, already present everywhere the pipeline runs). The one added cost is a fresh `gh` read before acting on a send-back (same cost `clearSentBackLabel` already pays).

**Phone-OS fit:** n/a (dashboard-only bug fix).

**User capability:** directly restores the owner's ability to actually make and record a choice instead of being forced into a no-op or a buried free-text comment — this is the ticket's whole point.

**No Decisions block needed** — the ticket specifies root causes and fixes concretely enough that the remaining gaps are engineering calls, not product choices. The one real fork I resolved myself: reusing `needs-reengagement` directly on a ticketless PR (rather than a new label) is safe because every consumer of that label (`ticket_policy.py`, `board.js`, `rework_status.py`) operates on `gh issue list` results, which excludes PRs — so a PR carrying it is invisible to ticket-dispatch logic. Noted here rather than asked, since it's reversible and low-risk.

## Tests first

**`parseTicketRef` (mr_review.js) — AC4 + root cause:**
1. `Part of G-Eskayo/marvin#714` → `714`; bare `Part of #714` with a repo filter → `714`; case-insensitive `part of`.
2. Malformed: `Part of G-Eskayo/marvin#` (no number) → `null`, no throw.
3. A body with both `Closes #1` and `Part of #2` → existing "first match in document order" behaviour is preserved and tested explicitly.
4. All existing Closes/Fixes/Resolves tests still pass (regression).

**Send-back, ticketed path — visible state + no silent re-press:**
5. After a successful send-back, the UI calls the same refresh the `clearSentBack` success path calls (component-level assertion that a refresh callback fires) — closes the "state resets on leave/return" bug.
6. `sendBackForOptions` re-reads the ticket's labels fresh before acting; if `needs-reengagement` is already present, it refuses to post again or call `deny` again, and says so.
7. Concurrency: firing `sendBackForOptions` multiple times concurrently results in at most one comment/deny call (documented residual race window if the pre-check and the write aren't atomic — noted honestly, not hidden).

**Send-back, no-ticket path — the root-cause gap:**
8. A genuinely ticketless PR (no Closes/Fixes/Resolves/Part of anywhere): send-back adds `needs-reengagement` directly to the PR, posts the comment once, and returns `sentBack: true`.
9. Re-pressing on the same PR (label already present, freshly checked) refuses a second comment/label-add.
10. `markSentBack`/`ownBlocker`/`describeState` treat a ticketless PR carrying its own `needs-reengagement` label as sent-back: the button disappears, and the card says plainly that nothing rebuilds this PR automatically (no ticket), rather than reusing the ticketed copy that implies an automatic rework is coming.
11. `clearSentBackLabel` extended: clears the label directly from a ticketless PR via `gh pr edit --remove-label`, with the existing "a rework is running" guard correctly not applying (no ticket to claim).
12. The fresh-label pre-check itself failing (GitHub read error, dependency failing) doesn't crash the handler and doesn't claim a false "already sent back" — it proceeds, never throws.
13. The label-add failing after a successful comment is non-fatal: the comment still posted, and the result says the persisted marker failed (mirrors `recordAnswers`'s comment/label split-failure handling).
14. End-to-end replay of the actual bug: feed `describePrState` a PR object built purely from what a fresh `listPipelinePrs()` would return after a send-back (no local-first/component state at all) and confirm it already shows "sent back," proving the fix doesn't depend on the renderer remembering anything.

**Pick-one control from labelled-option images — AC1, the #1745 scenario:**
15. #1745's real PR body (3 images captioned "Option A mock-up: …", "Option B…", "Option C…", no Decisions block) → the detector returns 3 options with correct labels/captions.
16. Only one captioned option → no control (needs ≥2).
17. A real Decisions block present *and* captioned option images present → the real block wins; no synthesized control.
18. Caption variants ("option a:", "Option B -", "OPTION C.") still group correctly.
19. Picking "B" writes a real Decisions section into the body (via `applyAnswers`), PATCHes once, and posts a `decisionsComment`-shaped record — "recorded like a normal Decision."
20. After recording, the same PR's next read has `decisions.present === true` and no more `optionPick` (no duplicate control).
21. Picking a label that no longer matches the current captions (stale screen) is refused with a "reload" message, mirroring `validateAnswers`'s existing stale-option error.
22. A body with many ordinary (uncaptioned) screenshots → no control, no change to existing gallery/`needsImages` behaviour (regression guard).
23. Duplicate labels (two images both captioned "Option A") handled without exploding the option count or crashing.

**Write-time gate — AC3:**
24. A pipeline-style body with ≥2 captioned options and no Decisions block → `bin/gh`'s write-time check refuses `pr create|edit|comment` with a new code pointing at `docs/agents/decisions-format.md`.
25. The same body with a valid Decisions block → allowed.
26. Only one captioned option → not refused (same threshold as the dashboard detector; both call the identical shared function, asserted directly).
27. `MARVIN_DECISIONS_OK="<reason>"` override still lets this new refusal through, logged like the existing one.
28. Node unavailable → fails open with a note, same as the existing heading-based check.

**Permissions / wrong state:**
29. `pr.canMerge === false` (not mergeable from the dashboard): neither the pick-one control nor Send-back render (existing early-return card is untouched).
30. Missing `headRef` on the synthesis path doesn't crash `submitDecisions` — it just finds no options to synthesize rather than throwing.

## Task List

1. Extend `parseTicketRef` (`dashboard/electron/main/mr_review.js`) to also match `Part of` alongside `Closes|Fixes|Resolves`, with its tests.
2. `MrReview.jsx`: call the existing refresh callback (same one `clearSentBack` uses) after a successful `sendBackForOptions()`, so the state change is visible at once instead of waiting for the next poll/remount.
3. Extract the `needs-reengagement` label name into one shared constant (currently duplicated in `mr_actions.js`); add a fresh-state pre-check (re-read labels via `gh`) to `sendBackForOptions` (`decisions_submit.js`) for both the ticketed and ticketless branches, refusing a repeat send-back when the label is already present.
4. Ticketless branch of `sendBackForOptions`: add `needs-reengagement` directly to the PR (best-effort; a failed label-add doesn't block the comment, and is reported), return `sentBack: true`.
5. `mr_review.js`: extend `markSentBack`/the `listPipelinePrs` mapping so a ticketless PR carrying its own `needs-reengagement` label counts as `sentBack`, alongside the existing ticket-keyed path.
6. `prState.js`: give the `sent-back` card ticketless-aware copy (no "a reworked version will update this PR" claim when there's no ticket to rebuild it).
7. Extend `clearSentBackLabel` (`mr_review.js`) to also clear the label directly from a ticketless PR.
8. Add `detectOptionCaptions(images)` (pure) to `dashboard/webhook-server/decisions.js`: groups image captions matching `Option <label>` (≥2 distinct labels) into a Decisions-shaped `{present:false, synthesized:true, questions:[...]}` object.
9. Wire it into `listPipelinePrs` (`mr_review.js`) as `pr.optionPick`, computed from the already-parsed `pr.images`, only when `!decisions.present`.
10. `MrDetail.jsx`: render the existing `<Decisions>` component against `pr.optionPick` when `!pr.decisions?.present && pr.optionPick`, with card copy explaining it's built from the screenshots above.
11. Extend `submitDecisions` (`decisions_submit.js`) to accept an optional `headRef`; when the body has no Decisions section but `detectOptionCaptions` finds options, synthesize the section into the body (via `applyAnswers` after appending it) before proceeding through the existing PATCH + `decisionsComment` flow. Thread `headRef` through the `decisions:submit` IPC handler and preload bridge.
12. `decisions_cli.js`: add `optionsWithoutDecisions` to its JSON output using the same `detectOptionCaptions` + `parsePrImages(body, {})`.
13. `lib/decisions_check.py`: add a new refusal branch/code (`DECISIONS_OPTIONS_UNASKABLE`) for `optionsWithoutDecisions` without a Decisions block, pointing at the format doc; respects the existing `MARVIN_DECISIONS_OK` override.
14. Run the full test list above plus existing suites (`decisions_submit.test.js`'s "hand-made PR gets the request as a comment" test will need its expected return value updated to match the new, no-longer-silent behaviour).