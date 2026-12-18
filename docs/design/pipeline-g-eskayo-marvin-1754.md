## North-star fit

**Reuses before adding anything new:**
- `vagueness()` / `parseDecisions()` / `summarizeDecisions()` (`dashboard/webhook-server/decisions.js`) — the one, dependency‑free Decisions parser already shared by three independent callers: `decisions_gate.js` (merge-time gate), `dashboard/src/lib/prState.js`'s `ownBlocker`/`describePrState` (the card), and `bin/gh`'s write gate via `decisions_cli.js` → `lib/decisions_check.py` (`refusal()`). Extending `vagueness()`'s return shape once (adding a `labelledOptions` field) reaches all three automatically instead of writing three separate checks.
- `<Decisions>` (`dashboard/src/components/Decisions.jsx`) — already a generic pick-one/pick-any/text form over `{questions: [{id, question, kind, options}]}` with a pluggable `submit` prop. A synthetic one-question version of that same shape (built from the detected `Option A/B/C` captions) renders through this component unchanged, instead of a second bespoke button UI.
- `submitDecisions`'s PATCH-then-comment shape (`dashboard/electron/main/decisions_submit.js:73-105`, using `parseIncluded`, `writeTempJson`, the "GitHub's reply is the source of truth, disagreement is reported not hidden" pattern) — the new `submitLabelledOption` follows the identical shape rather than inventing a new write path.
- `recordStage()` (`dashboard/webhook-server/ticket_stages.js:79`) with the exact fail-soft `try { recordStageFn(...) } catch { /* fail-soft */ }` idiom already used by `restack.js:205,240` — reused verbatim for the new Activity entry in `deny.js`'s `sendFeedback()`.
- `tagForReengagement`'s create-label-on-first-use fallback (`dashboard/webhook-server/deny.js:49-58`) — reused for the ticketless-PR label path instead of a new label-creation helper.
- `markSentBack`/`sentBackKeys`/`describePrState` (`mr_review.js`, `prState.js`) already derive "sent back" purely from a GitHub label read on every list fetch (not from component state) — this machinery is correct; the bug is only that `parseTicketRef` (`mr_review.js:152`) doesn't recognize `Part of`, so it never engages for #1735/#1774-style PRs, and that a ticketless PR has no label path at all yet.

**Root cause, confirmed against current code (not assumed from the ticket):** I read every file the ticket names. `parseTicketRef`'s regex is literally `/\b(?:Closes|Fixes|Resolves)\s+(...)?#(\d+)/gi` — no `Part of`, even though CONTEXT.md (line 918) already documents `Part of #n` as the house format for a non-closing PR. That's a bug against a recorded decision, not a style choice. `sendBackForOptions` (`decisions_submit.js:117-125`) has two branches: with a ticket it defers to `deny()` (which does label/claim/comment but calls `recordStage` nowhere), and with no ticket it *only* posts a PR comment — no label, nothing a reload can see. Separately, `ApproveDenyActions` in `MrReview.jsx:239,344-352` keeps the "done" state in local React state (`optionsAsk`), which is exactly what resets on remount — the second half of the "every press looks like a no-op" bug. And `vagueness()` has no concept of "captioned Option A/B/C images" at all today (I confirmed against PR #1745's real body: no asking heading, no `A, B, or C` phrase match, so today's `vagueness()` returns `null` for it) — so AC #1 (a pick-one control for that exact shape) needs a genuinely new detector, not a tweak to an existing one.

**Simplicity:** no new services, no polling, no new dependencies. The whole fix is a handful of small pure functions (one regex extension, one new detector, one synthetic-block builder, one PATCH function mirroring an existing one) plus making the button's visibility depend on GitHub-sourced fields instead of local state. `decisions.js` stays import-free (its header explicitly says why: shared by the page, the app and the merge server) — rather than importing `pr_images.js`'s caption parsing, `labelledOptions()` does its own minimal text scan, accepting a small duplication in exchange for keeping that zero-dependency property, which is the more valuable invariant here.

**Resource cost:** no change to token/compute spend of pipeline runs; this is dashboard/gate logic only. It runs on whichever Mac hosts the Electron dashboard, same as every other MR Review feature.

**User capability:** directly reverses the "I gave up and approved blind" failure — the owner's real choice (C) becomes a recorded, GitHub-durable answer instead of a lossy comment, and every button now either does what its label says or doesn't appear.

## Tests (written first)

**`dashboard/test/mr_review.test.js` — `parseTicketRef`**
1. `Part of G-Eskayo/marvin#714` → `'714'`.
2. `Part of #714` (bare, no repo) → `'714'`.
3. Existing `Closes/Fixes/Resolves` cases still pass unchanged (regression).
4. #1735's real fetched body, repo `'G-Eskayo/marvin'` → `'714'` (the literal ticket in the "break it" list).
5. A body naming no ticket at all → `null` (unchanged).

**`dashboard/webhook-server/test/decisions.test.js` (or sibling of `decisions.js`) — `labelledOptions`**
6. #1745's real fetched body (Option A/B/C captioned images, no Decisions block) → 3 options, ids `A`/`B`/`C`, label = caption text.
7. Only one captioned option → `null` (need ≥2 to count as "options").
8. A real `<!-- marvin:decisions -->` block *and* captioned images both present → `null` (a real block always wins; never shadow it with a synthetic one).
9. `Option A` caption text inside a fenced code block → ignored (reuse `unfencedLines`).
10. Duplicate caption (`Option A` twice) → dedupes by id, stays at 1 unique option → `null`.
11. Ordinary "Before"/"After" screenshot captions → `null` (never falsely flagged).
12. `vagueness()`'s own existing reasons (asking heading, checklist question, `A, B, or C` phrase) are unchanged by the new field (regression guard).

**`decisions.test.js` — synthetic Decisions block**
13. Appending a synthetic block for options A/B/C with B chosen, then parsing the result: `present:true`, one question, B ticked, others not, no pending.
14. Same append onto a body with no trailing newline / ending in an HTML comment → still parses correctly (idempotent).

**`dashboard/electron/main/decisions_submit.test.js` — `submitLabelledOption`**
15. #1745's body + `optionId:'B'` → PATCH with B ticked, a `decisionsComment`-shaped record comment, `submitOutcome`-compatible return.
16. `optionId` not among the detected options (stale screen) → throws "reload", no PATCH, no comment.
17. Body no longer has labelled options at submit time (author edited it between list and click) → throws, no PATCH.
18. GitHub's stored body disagrees with what was sent (same race `submitDecisions` already handles) → reports disagreement, posts no comment.

**`decisions_submit.test.js` — `sendBackForOptions` idempotency and state**
19. Ticket given, not yet `needs-reengagement` → calls `deny` once, `sentBack:true`.
20. Ticket given, already `needs-reengagement` (second/concurrent press) → skips `deny` and the comment entirely; assert zero additional mutating `exec` calls. This is "5 fast presses → 1 comment" at the unit level.
21. No ticket at all, PR not yet labelled → posts the comment, adds `needs-reengagement` directly to the PR (creating the label on first use, mirroring `tagForReengagement`), `sentBack:true`.
22. No ticket, PR already labelled → skips comment and label add; only the one read call.
23. The read-before-check call itself fails (GitHub hiccup) → fails *open* to sending (never silently eats a real click because a status read glitched) — documented as a deliberate choice, not a bug.

**`mr_review.test.js` / `dashboard/test/pr_state.test.js` — card state**
24. PR whose ticket carries `needs-reengagement` → `markSentBack` → `describePrState` kind `'sent-back'`, no `sendBackForOptions` action in `view.actions` — the button is actually gone from the derived state, not hidden by local component state. Direct regression test for the reported bug.
25. Ticketless PR whose own labels include `needs-reengagement` → same outcome via the new no-ticket path.
26. Same PR, rebuilt fresh from plain data twice independently → identical result (no cache, no hidden mutable state — "comes from GitHub, not memory" as a property, not a hope).
27. A sent-back PR whose rework has since landed with a real Decisions section, required question unanswered → kind `'decisions-pending'`, not `'sent-back'` — "the card moves to Answer the decisions."
28. `pr.rework` populated while sent back → `view.rework.headline/detail` still present (regression guard: fix doesn't drop existing rework-status plumbing).

**`dashboard/webhook-server/test/deny.test.js` — Activity entry**
29. `sendFeedback()` with a ticket → calls `recordStage(ticket, 'gate', 'failed', <msg>, {repo})` exactly once.
30. `recordStage` throwing → doesn't block the comment/label/claim-release work (fail-soft, matching `restack.js`).
31. `sendFeedback()` with no ticket → never calls `recordStage` (nothing to attach an Activity event to).

**`dashboard/webhook-server/test/decisions_gate.test.js` — merge-time gate**
32. #1745's exact body → `assertDecisions` throws `DECISIONS_UNSTRUCTURED` naming the options (now reachable once `vagueness()` carries `labelledOptions`).
33. Same body, synthetic block appended and answered → does not throw.

**`lib/tests/test_decisions_check.py` — `bin/gh` write gate**
34. Body with ≥2 `Option X` captioned images, no block → `refusal()` returns a message naming the option ids (new `DECISIONS_NOT_ASKABLE`-style branch; this is the actual AC #3 gate, since today's heading-only check misses this shape entirely — verified: PR #1745's body has no asking heading, so the current gate would *not* have caught it).
35. Same body, real Decisions block present → `refusal()` returns `None`.
36. Only 1 captioned option → `None` (matches the 2-option threshold).
37. `MARVIN_DECISIONS_OK="<reason>"` override still lets this new refusal class through (no special-casing needed if it's wired through the same `gate()` path).

**Misuse beyond the ticket's own list**
38. `labelledOptions()` on `null`/empty string/a 200KB+ body → `null`, no throw, no hang (bounded, non-backtracking regex).
39. Two concurrent submits of *different* options on the same PR → second PATCH's stored body already shows the first choice answered → reported as disagreed, never silently overwritten.
40. A caption like `Option <script>alert(1)</script>` → captured as plain text only; a render test asserts the pick-one button shows it as text, not markup (React's default escaping, but assert it explicitly here since this is new UI surface).
41. A ticket already `needs-reengagement` for an unrelated reason (e.g. a real conflict via `restack.js`) when "Send back for options" is pressed → treated as "already sent back," never double-tagged or double-commented.
42. `sendFeedback`'s `gh` calls fail partway (comment posts, label-add throws) → `handleDenyRequest`'s existing try/catch still returns a 500 with the real error, and `recordStage` (new) still only fires after the rest of `sendFeedback` succeeds — a half-failed send doesn't fabricate an Activity entry.

## Decisions

<!-- marvin:decisions -->
### gate-scope: Where should the "pipeline builds always include a Decisions block when they present options" check live?
- [ ] A: Only at `bin/gh`'s write gate (`lib/decisions_check.py` via the new `labelledOptions()`) plus the existing merge-time gate (`decisions_gate.js`) — both already share `decisions.js`, zero changes to the Python ticket/MR-raiser pipeline itself. (Recommended, built here)
- [ ] B: Also change `lib/mr_raiser.py` to synthesize a real Decisions block itself whenever it writes labelled-option screenshots, instead of relying on the gate to bounce a retry.

### stage-name: What stage/status should the new Activity entry use for an owner-initiated send-back?
- [ ] A: Reuse `'gate'` / `'failed'`, the same stage `restack.js` already uses for its own automatic send-backs. (Recommended, built here)
- [ ] B: A new, more specific stage (e.g. `'owner-review'`) so an owner-initiated send-back reads differently from an automatic one in the Activity timeline.

### no-ticket-label: Which label marks a ticketless PR as "sent back for options"?
- [ ] A: Reuse `needs-reengagement` directly on the PR itself (same vocabulary as the ticket-level label; `clearSentBackLabel` gets a small extension to clear it from a PR with no ticket too). (Recommended, built here)
- [ ] B: A distinct new label (e.g. `needs-options-sent-back`) so a ticketless PR is never swept up by other code that scans issues for `needs-reengagement` expecting a ticket number.
<!-- /marvin:decisions -->

## Task List

1. `dashboard/electron/main/mr_review.js`: extend `parseTicketRef`'s regex to also match `Part\s+of` alongside `Closes|Fixes|Resolves`, with and without an `owner/repo` prefix.
2. `dashboard/webhook-server/decisions.js`: add pure `labelledOptions(body)` (≥2 distinct `Option <id>`-captioned images via caption-line text, `null` if a real Decisions section is present or fewer than 2 found); fold its result into `vagueness()`'s return as a `labelledOptions` field; add pure `appendDecisionsForOptions(body, options, chosenId)` building the synthetic one-question block.
3. `dashboard/webhook-server/decisions_cli.js`: include `labelledOptions: labelledOptions(body)` in the stdout JSON.
4. `lib/decisions_check.py`: in `refusal()`, add a branch for `r.get("labelledOptions")` (no real section present) returning a message naming the detected option ids; `MARVIN_DECISIONS_OK` already covers it via the existing `gate()` override check.
5. `dashboard/electron/main/decisions_submit.js`: add `submitLabelledOption({repo, number, optionId}, {exec, writeTemp})` — fetch, re-derive `labelledOptions`, validate `optionId`, build and PATCH the synthetic block via `parseIncluded`/the existing temp-file pattern, post a `decisionsComment`-shaped record comment, return a `submitOutcome`-compatible result.
6. `dashboard/electron/main/decisions_submit.js`: rewrite `sendBackForOptions` to read current labels first (the ticket's, or the PR's own when ticketless) and short-circuit if already sent back; for the ticketless path, add `needs-reengagement` to the PR itself (creating the label on first use, mirroring `tagForReengagement`) instead of only commenting.
7. `dashboard/webhook-server/deny.js`: in `sendFeedback()`, after tagging for reengagement, fail-soft call `recordStage(ticketNumber, 'gate', 'failed', <message>, {repo})` — only when a ticket number is present.
8. `dashboard/electron/main/mr_review.js`: extend the sent-back detection (`markSentBack`/`ownBlocker` or a small sibling) so a ticketless PR carrying `needs-reengagement` on its own labels is also classed `sentBack`.
9. `dashboard/electron/main/mr_review.js`: extend `clearSentBackLabel` to also clear the label directly from a ticketless PR.
10. `dashboard/electron/main/index.js` + `dashboard/electron/preload/index.js`: wire a new IPC channel (e.g. `mr:pickLabelledOption`) to `submitLabelledOption`, mirroring the existing `decisions:submit` wiring (including the `assertActsHere`/`assertMergeable` guards already on `mr:sendBackForOptions`).
11. `dashboard/src/components/MrReview.jsx` (`ApproveDenyActions`): when the card's `view.kind === 'needs-options'` and `pr.vague?.labelledOptions` is present, render `<Decisions>` fed a synthetic `decisions`-shaped object from the detected options, `submit` calling the new IPC; on success call `onApproved?.(null)` (the existing reload idiom used by `clearSentBack`) instead of local "done" state.
12. `dashboard/src/components/MrReview.jsx`: stop treating `optionsAsk === 'done'` as persistent — keep local state only for in-flight "Sending…"/error UI, and call `onApproved?.(null)` on success so the next render reflects the real GitHub-sourced `pr.sentBack`, removing the stale-after-remount bug at its root.
13. Write and run all tests above (items 1–42), TDD-style alongside each corresponding change.
14. Update `docs/agents/decisions-format.md` with a short note on the labelled-options pick-one control and its gate coverage, since it's now a second way a Decisions answer gets recorded.