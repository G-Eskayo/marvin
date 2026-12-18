## North-star fit

**Reuses before adding anything new:**
- `vagueness()` / `parseDecisions()` / `summarizeDecisions()` / `applyAnswers()` / `decisionsComment()` (`dashboard/webhook-server/decisions.js`) — the one Decisions parser/writer, already shared by the dashboard, the merge gate and `bin/gh` via `decisions_cli.js`.
- `submitDecisions()`'s PATCH-then-comment shape (`dashboard/electron/main/decisions_submit.js`) — the new pick-one control's submit path is a thin variant of it (same `validateAnswers`/`applyAnswers`/`parseIncluded`/`recordAnswers` tail), not a parallel implementation.
- `parsePrImages()` (`dashboard/electron/main/pr_images.js`) already extracts each image's `caption` — captioned-option detection reads that field instead of re-parsing markdown.
- `Decisions.jsx` already takes a `decisions` prop and a pluggable `submit` prop (built for the Workshop item page, marvin#863) — the pick-one control reuses this component verbatim with a synthetic `decisions` object and a different `submit` function, not a new UI.
- `tagForReengagement`'s create-label-if-missing pattern (`dashboard/webhook-server/deny.js`) is the precedent for the new `options-requested` PR label's create-on-first-use fallback.
- `lib/decisions_check.py`'s existing `DECISIONS_NOT_ASKABLE` gate (bin/gh, rule I2) is extended, not duplicated, to also catch captioned-options-without-a-block.
- Precedent for `webhook-server` importing from `electron/main` (already does, extensively: `parseTicketRef`, `mr_repos.js`, etc.) means `decisions_cli.js` can reuse `pr_images.js`'s caption parsing for the gate check without inventing a second parser.

**Why simplest sufficient:** no new state store, no new label-tracking subsystem, no new form component. One new PR-level label (`options-requested`) replaces an ephemeral React-only "done" flag with a GitHub-backed fact the card can re-derive on every load — exactly how `sentBack`/`needs-reengagement` already works for tickets. The pick-one control is "write a synthetic Decisions section into the body, then run the existing submit path" rather than a bespoke recording mechanism.

**Resources:** no new services, no polling; same `gh api`/webhook calls already made today, just made idempotent (one comment per request, not N) and the existing dashboard refresh cycle picks up the new label/body state.

**Phone-OS direction:** the PR card becomes a true source of truth read from GitHub (label + body), not transient renderer state — which is the "offline-capable, works-from-anywhere" property this north star rewards.

**User capability:** directly fixes a case where the owner was forced to approve blind and lose his real choice. After this, he picks from buttons and his choice is the permanent record — strictly more capable, not more passive.

## Current-state correction

The ticket's root-cause section already correctly describes the code (`parseTicketRef`, `sendBackForOptions`, `prState.js`) — verified against `mr_review.js:152`, `decisions_submit.js:117-124`, `prState.js:140-149`. One addition the ticket doesn't mention: the "done" message shown after a press (`MrReview.jsx:420-423`, `optionsAsk === 'done'`) is **local React state only** — it explains exactly why leaving and returning shows the button again even once a comment did post: nothing server-side changes today to make the card's own `describePrState` persist a "sent back" fact.

Fetched the two real PRs named in the ticket to ground detection:
- **#1745** (`1087-a/b/c.png`): captions are literally `"Option A mock-up: …"`, `"Option B mock-up: …"`, `"Option C mock-up: …"` — plain text lines directly above each image, already captured verbatim by `parsePrImages()`'s `caption` field. No prose heading, no "A, B or C" phrase anywhere else in the body, so `vagueness()` returns `null` today — confirming this is a genuinely new detection gap, not a dup of the existing prose check.
- **#1735**: captions are `"Direction A, …"`, `"Direction B, …"`, `"Direction C, …"` (not "Option"), and the body *also* contains the prose `"Picking A, B or C is still open"`, which **already** trips `vagueness()` today. So #1735's "needs-options" card already renders correctly; its bug is purely in `parseTicketRef` not recognizing `Part of G-Eskayo/marvin#714`, which is what breaks the send-back action for it.

## What to build

1. **Captioned-options detection + pick-one control** (new capability, fix item 1)
   - `detectOptionCaptions(images)` in `pr_images.js`: scans each image's `caption` for a leading label word (`Option|Direction|Choice|Approach|Mock-?up`) + a single letter/digit token; returns `[{label, caption, url}]` deduped by label, only when ≥2 distinct labels are found.
   - `syntheticOptionDecisions(captions)` and `buildOptionDecisionsSection(captions)` in `decisions.js`: the former builds a `Decisions.jsx`-shaped object (`{present, questions:[{id:'picked-option', kind:'single', options:[{label:caption}]}]}`) for display; the latter serializes a real `## Decisions` / `<!-- marvin:decisions -->` section from the same captions, for writing back.
   - `mr_review.js`: compute `pr.optionCaptions` and `pr.decisionsForCaptions` (null unless `!hasEvidenceSchema`... actually: null unless `!summarizeDecisions(body)` and `optionCaptions.length >= 2`) alongside the existing `images`/`mockups` fields.
   - New backend fn `submitOptionCaptionChoice({repo, number, answers}, {exec})` in `decisions_submit.js`: re-reads the body fresh, refuses if a real Decisions section now exists (stale reload) or if captions no longer parse to ≥2, appends `buildOptionDecisionsSection`, then reuses `validateAnswers`/`applyAnswers`/the PATCH-and-`recordAnswers` tail verbatim (refactored out of `submitDecisions` into a shared helper rather than copy-pasted).
   - Wire: `ipcMain.handle('decisions:submitOptionChoice', …)`, `preload`'s `window.api.decisions.submitOptionChoice`.
   - `MrDetail.jsx`: when `!pr.decisions?.present && pr.decisionsForCaptions && !pr.readOnly`, render `<Decisions decisions={pr.decisionsForCaptions} submit={(p) => window.api.decisions.submitOptionChoice(p)} .../>` — same component, no new markup.
   - Once submitted, the real Decisions section (with the owner's pick ticked) is now the PR body; the next poll's `summarizeDecisions()` sees it as a normal answered Decision — no extra plumbing needed for "recorded like a normal Decision."

2. **Persistent, non-repeating "Send back for options"** (fix items 2, and the root-cause's bugs b/c)
   - Fix `parseTicketRef` (`mr_review.js:152`) to also match `Part of` (with or without `owner/repo`), alongside `Closes|Fixes|Resolves`.
   - `sendBackForOptions` (`decisions_submit.js`): before doing anything, read the PR's current labels; if `options-requested` is already present, return `{sentBack:true, commented:false, alreadyPending:true}` without posting another comment (fixes "5 presses → 1 comment" and "refuse a second send-back while pending"). Otherwise do the existing dual path (deny() when `ticketNumber` resolves; bare `gh pr comment` otherwise) **and then, in both cases**, add the PR label `options-requested` (create-on-first-use fallback, same pattern as `deny.js`'s `tagForReengagement`).
   - `prState.js` `describeState`: new branch, ranked **above** the existing `pr.vague || dec?.problems?.length` check: `if (pr.optionsRequested && !dec?.present) → kind 'options-sent', headline 'Sent back, rework queued', detail explaining the pipeline will rebuild it with a Decisions section, approve/deny hidden/enabled like the existing sent-back state, no actions`. This is checked whether or not `parseTicketRef` resolved a ticket, so the ticketless case and the "Part of" case behave identically.
   - Once a real Decisions section lands in the body (`dec.present` true), this branch stops matching and the card naturally falls through to the existing `decisions-pending`/`ready` branches — satisfies "the card moves to 'Answer the decisions'" with no new code.
   - `mr_review.js`/`listPipelinePrs`: add `pr.optionsRequested = (pr.labels||[]).includes('options-requested')` to the returned PR shape.
   - `MrReview.jsx`: keep `optionsAsk` only for in-flight/error display; the persistent "Sent back, rework queued" text now comes from `view.headline` (server-derived), so it survives leaving and returning the Workshop, and a reload (which re-reads GitHub, not memory).

3. **Gate check on the pipeline's own builds** (fix item 3)
   - `decisions_cli.js`: also run `parsePrImages(body, {})` → `detectOptionCaptions` and include `captionedOptions` (array of labels, or `[]`) in its stdout JSON.
   - `lib/decisions_check.py` `refusal()`: new branch — `not r["present"] and r["captionedOptions"]` (≥2) → refuse with the same `DECISIONS_NOT_ASKABLE` code family (same remediation text style, naming the detected labels), through the exact same `bin/gh` gate rule I2 already enforces on `pr create|edit|comment` / `issue create|edit|comment`, same `MARVIN_DECISIONS_OK` override.

## Decisions
<!-- marvin:decisions -->
### vocab: How wide should "labelled options" detection be, in both the dashboard trigger and the pipeline gate?
- [ ] A: Narrow — only captions starting with "Option <letter>" (exactly what #1745 used, lowest false-positive risk, misses #1735-style "Direction A/B/C" captions that have no other prose ask)
- [ ] B: Broader — "Option|Direction|Choice|Approach|Mock-up <letter/digit>", case-insensitive (covers both real PRs seen; some risk of a false trip if a caption happens to start with one of these words for an unrelated reason)
- [ ] C: B, plus a documented escape hatch — a caption can suppress detection with a trailing `(not a choice)` marker, for the rare false positive

## Tests to write first

From "How we'll try to break it":
1. `parseTicketRef('Part of G-Eskayo/marvin#714')` → `'714'`; `'Part of #1735'` → `'1735'`; existing `Closes/Fixes/Resolves` forms still work (regression).
2. `sendBackForOptions` on a PR with a resolvable ticket (`Part of #N`): after send-back, `describePrState` returns kind `options-sent`/headline `Sent back, rework queued`; reloading the list (fresh `gh api` reads, no memory) shows the same state, button gone.
3. `sendBackForOptions` on a PR with `Part of owner/repo#N` (cross-repo form) — same as above.
4. `sendBackForOptions` on a PR with **no** ticket reference at all — same persisted state via the `options-requested` label alone (no ticket-label path available).
5. Calling `sendBackForOptions` 5 times back-to-back (simulating 5 fast presses) on the same PR → exactly one `gh pr comment` (and one `gh issue comment`/`needs-reengagement` edit when ticketed) call; the 2nd–5th calls see the already-applied label and short-circuit.
6. A PR already carrying `options-requested`: `describePrState` never re-offers the `sendBackForOptions` action.
7. After rework lands — body now has a real `## Decisions` section (ticketed or not) — `describePrState` returns `decisions-pending`, not `options-sent`.
8. `detectOptionCaptions` on #1745's real body (fixture) → `[{label:'A',…},{label:'B',…},{label:'C',…}]`; the pick-one control (`pr.decisionsForCaptions`) is non-null and `Decisions.jsx` renders 3 buttons for it.
9. `submitOptionCaptionChoice` on that fixture: choosing "C" → the PATCHed body contains a new `## Decisions` section with only C's box ticked; a `decisionsComment` is posted; return shape matches what `Decisions.jsx`'s `submitOutcome` expects.
10. `submitOptionCaptionChoice` refuses (stale-reload style error, not a silent no-op) when the body already has a real Decisions section by the time it re-reads it (race: rework landed between page-load and submit).
11. `lib/decisions_check.py` / `bin/gh` refuses `pr create`/`pr edit`/`issue comment` whose new body captions ≥2 options and has no `<!-- marvin:decisions -->` block (using #1745's real body as the fixture), with `DECISIONS_NOT_ASKABLE`; `MARVIN_DECISIONS_OK="<reason>"` still lets it through, logged.
12. Gate does **not** refuse a body with captioned options that already has a valid Decisions block (#1735's real body, post-fix, would no longer trip this — only the prose "A, B or C" phrase would, which is pre-existing behavior).

Misuse the ticket's list didn't name, covering the required categories:
13. **Malformed/huge input:** a caption containing markdown/brackets/pipe characters round-trips through `buildOptionDecisionsSection` → `parseDecisions` without breaking the option-list grammar; a body with 60+ images (the `MAX_ITEMS` cap in `parsePrImages`) still detects captions correctly from whatever subset comes back.
14. **Empty/degenerate:** a PR with exactly 1 captioned option (no second label) never triggers the pick-one control or the gate refusal (needs ≥2, matching "a choice needs at least two" elsewhere in `decisions.js`).
15. **Dependency failing:** `exec('gh', ['pr', 'edit', …, '--add-label', 'options-requested'])` fails because the label doesn't exist yet → falls back to `gh label create` then retries, same as `tagForReengagement`; if that also fails, the comment still posted and the function reports the label failure rather than claiming full success silently.
16. **Wrong permissions / can't merge from here:** `ipcMain.handle('mr:sendBackForOptions', …)` still goes through `assertActsHere()`/`assertMergeable(url)` guards already present — add a test that a read-only/can't-merge-here PR never reaches the exec calls.
17. **Stale state:** the pick-one control detects fresh captions at submit time (test 10) rather than trusting the client's possibly-stale `pr.decisionsForCaptions` prop.
18. **A person's mistake:** owner double-submits the pick-one control (clicks a different option after the first PATCH is in flight) — second submit either is blocked by `editing`/`dirty` state (existing `Decisions.jsx` behavior) or produces a second valid PATCH that correctly re-ticks only the new choice; add a test asserting the second submission doesn't corrupt the section (idempotent `applyAnswers`).
19. **Real collaborator, not a mock:** `decisions_check.py` tests run the real `decisions_cli.js` through `node` (as `lib/tests/test_decisions_check.py` already does for the prose check), not a stubbed JSON, so a change to one side can't silently diverge from the other.

## Task List

1. [ ] `parseTicketRef` (`dashboard/electron/main/mr_review.js`): extend the regex to accept `Part of` alongside `Closes|Fixes|Resolves`; add tests (bare `#N`, `owner/repo#N`, repo-filtered lookup).
2. [ ] `detectOptionCaptions(images)` in `dashboard/electron/main/pr_images.js`, exported, with unit tests against #1745's and #1735's real caption text (as fixtures).
3. [ ] `syntheticOptionDecisions(captions)` and `buildOptionDecisionsSection(captions)` in `dashboard/webhook-server/decisions.js`; round-trip test (`buildOptionDecisionsSection` output through `parseDecisions`/`applyAnswers` produces the expected ticked box).
4. [ ] `mr_review.js`: wire `pr.optionCaptions`, `pr.decisionsForCaptions`, `pr.optionsRequested` (from the `options-requested` label) into `listPipelinePrs`'s returned shape; tests via the existing `mr_review.test.js` / `mr_list_parallel.test.js` patterns.
5. [ ] Refactor `submitDecisions`'s PATCH-and-record tail in `decisions_submit.js` into a shared helper; add `submitOptionCaptionChoice` using it, with the stale/refuse checks (tests 9, 10, 17, 18).
6. [ ] `sendBackForOptions` in `decisions_submit.js`: add the already-labelled short-circuit and the `options-requested` label-apply-with-create-fallback, for both the ticketed and ticketless branches (tests 2–6, 15, 16).
7. [ ] `prState.js`: add the `options-sent` branch (ranked above `needs-options`), literal headline "Sent back, rework queued"; update `SAID_BY_HEADLINE`/merge-queue-line suppression map if needed; tests 2, 4, 6, 7.
8. [ ] `MrReview.jsx`: stop relying on local `optionsAsk === 'done'` for the persisted message; render `view.headline`/`detail` for the `options-sent` kind, keep `optionsAsk` only for the in-flight spinner and failure text.
9. [ ] `ipcMain`/`preload` wiring for `decisions:submitOptionChoice` (`index.js`, `preload/index.js`), guarded by the same `assertActsHere`/`assertMergeable` calls `mr:sendBackForOptions` already uses.
10. [ ] `MrDetail.jsx`: render the pick-one control (`<Decisions decisions={pr.decisionsForCaptions} submit={...}/>`) above the Images section when triggered, mutually exclusive with the real Decisions block.
11. [ ] `decisions_cli.js`: add `captionedOptions` to its stdout JSON (reusing `detectOptionCaptions`/`parsePrImages`); update its own tests.
12. [ ] `lib/decisions_check.py`: extend `refusal()` with the captioned-options branch (per the chosen vocabulary option above); extend `lib/tests/test_decisions_check.py` with the #1745-body fixture (tests 11, 12) and the override-still-works case.
13. [ ] Update `docs/agents/decisions-format.md` with a short note on the new captioned-options gate case, so a future chat/agent sees the rule before hitting the refusal.