I have everything needed to produce the plan.

## North-star fit

Reuses, rather than adds: `markSentBack`/`sentBackKeys`/`describePrState` (`dashboard/electron/main/mr_review.js`, `dashboard/src/lib/prState.js`) already derive "sent back" purely from GitHub labels on every fresh list fetch — the bug is that `parseTicketRef` fails to recognize the house `Part of` format, so this machinery never engages. `sendFeedback()` (`dashboard/webhook-server/deny.js`) already does the label/claim/comment work end to end once it gets a ticket number. `recordStage()` (`dashboard/webhook-server/ticket_stages.js`, pattern copied from `restack.js:205`) is the existing way a webhook-side action leaves an Activity trail. `vagueness()`/`parseDecisions()` (`dashboard/webhook-server/decisions.js`) is the one shared, import-free parser already consumed by the merge gate (`decisions_gate.js`), the dashboard card (`prState.js`), and `bin/gh`'s write gate (via `decisions_cli.js` → `lib/decisions_check.py`) — extending it once automatically reaches all three. The `<Decisions>` component (`dashboard/src/components/Decisions.jsx`) already renders a pick-one control and calls a pluggable `submit` prop — reused as-is for the new "pick from labelled images" control instead of writing a second button UI.

The actual root cause of the reported bug is not "no code records the send-back" — `optionsAsk` in `ApproveDenyActions` (`dashboard/src/components/MrReview.jsx:239,344-352`) is **local React state**, reset to `null` on every remount, which is exactly "leaving and re-entering the Workshop." The fix is to stop trusting that state for anything persistent and make the button's visibility depend only on GitHub-sourced `pr` fields, as every other card state already does.

Token/resource cost: the whole fix is ~5 small, pure functions plus one regex extension and one new webhook call; no new services, no polling, no new dependencies. It leaves the owner more capable (one click records his real choice instead of a lossy free-text comment, and he's never fooled into thinking a button worked when it didn't).

## Tests (written first)

**`dashboard/test/mr_review.test.js` — `parseTicketRef`**
1. `Part of G-Eskayo/marvin#714` → `'714'` (repo-qualified).
2. `Part of #714` (bare) → `'714'`.
3. Existing `Closes/Fixes/Resolves` cases unchanged (regression — already-present tests must still pass).
4. #1735's real body (fetched verbatim) with `repo='G-Eskayo/marvin'` → `'714'`.
5. A body with no ticket reference at all → `null` (already covered, re-assert).

**`dashboard/test/decisions.test.js` — `labelledOptions` / `vagueness`**
6. #1745's real PR body (fetched verbatim, A/B/C image captions, no Decisions block) → `labelledOptions()` returns 3 options with ids `A,B,C` and full captions as labels.
7. A body with only one captioned image → `null` (need ≥2 to count as "options").
8. A body with a real `<!-- marvin:decisions -->` block *and* captioned images → `labelledOptions()` returns `null` (a real block always wins; never show a synthetic control over a real one).
9. Captions inside a fenced code block are ignored (reuses `unfencedLines`).
10. `vagueness()` on #1745's body is non-null and carries `labelledOptions` with the 3 options; its existing prose-ask behavior (checklist question, "A, B or C" phrase, asking heading) is unchanged (regression).
11. A body with ordinary screenshots captioned "Before" / "After" (not "Option X") → `labelledOptions()` returns `null` — never flagged as needing a pick.

**`dashboard/test/decisions.test.js` — synthetic Decisions block**
12. Appending a synthetic block for options A/B/C with "B" chosen, then `parseDecisions()` on the result, has `present:true`, one question `picked`, option B ticked, others unticked, `pendingDecisions()` empty.
13. Appending onto a body that ends with no trailing newline / ends with an HTML comment marker (`<!-- /marvin:shots -->`) still parses correctly (idempotent on the body's existing trailing content).

**`dashboard/test/decisions_submit.test.js` — `submitLabelledOption`**
14. Given #1745's body and `optionId:'B'`, PATCHes a body containing the ticked Decisions block for B only, then posts a `decisionsComment`-shaped comment; returns a `submitOutcome`-compatible shape.
15. `optionId` not among the detected options (stale reload) → throws a "reload" error, no PATCH, no comment (mirrors `validateAnswers`'s existing stale-reload behavior).
16. Body no longer has labelled options at submit time (author edited it between list and click) → throws, no PATCH (never record an answer to options that moved).
17. GitHub returns a body other than what was sent (same "disagreed" race `submitDecisions` already handles) → result says so, no comment is posted claiming an answer GitHub doesn't have.

**`dashboard/test/decisions_submit.test.js` — `sendBackForOptions` idempotency/state**
18. `ticketNumber` given, ticket **not yet** labelled `needs-reengagement`: calls `deny` once, returns `sentBack:true`.
19. `ticketNumber` given, ticket **already** labelled `needs-reengagement` (a concurrent/second press): skips `deny` and skips the comment entirely — asserts `deny` and `exec('gh',['issue','comment',...])`/`['pr','comment',...]` are each called **zero** additional times. This is the "5 fast presses → one comment" case at the unit level (second call = this case).
20. `ticketNumber` is `null`/`undefined` (no ticket at all), PR not yet labelled: posts the comment, adds a `needs-reengagement` label directly to the **PR**, creating the label first if missing (mirrors `tagForReengagement`'s create-on-first-use fallback) — returns `sentBack:true`.
21. `ticketNumber` is `null`, PR **already** labelled: skips the comment and the label call — zero new `gh` calls that mutate anything, just the one read.
22. `exec` for the read-before-check call fails (GitHub API hiccup): fails closed by going ahead and sending (never silently drops a real press because a status check failed) — documents the fail-open-to-send choice so a flaky read never eats a legitimate click.

**`dashboard/test/mr_review.test.js` / a new `prState` test file — card state**
23. PR with `ticketRef` whose ticket carries `needs-reengagement` → `markSentBack` → `sentBack:true` → `describePrState` kind `'sent-back'`, `approve:'hidden'`, and **no** `sendBackForOptions` action in `view.actions` (the button is actually gone, not hidden by local state) — this is the direct regression test for the reported bug.
24. PR with no `ticketRef` but the PR's own labels include `needs-reengagement` → same outcome via a new `ownBlocker`/`markSentBack` path for the ticketless case.
25. Same PR, freshly reconstructed from plain data (no shared object, no cache) in a second, independent call → identical result — documents "comes from GitHub, not memory" as a property of pure functions, not a hope.
26. PR whose ticket was sent back and has since been rebuilt with a real Decisions section, required question still unanswered → kind `'decisions-pending'` (not `'sent-back'`, not `'needs-options'`) — "the rework comes back with a Decisions block, and the card moves to 'Answer the decisions'."
27. `pr.rework` populated (queue position/claim info) while sent back → `view.rework.headline/detail` present (already-existing `rework_status.py` plumbing; regression guard that fix doesn't drop it).

**`dashboard/webhook-server/test/deny.test.js` (or wherever `deny.js` is tested) — Activity entry**
28. `sendFeedback()` with a `ticketNumber` calls `recordStage(ticketNumber, 'gate', 'failed', <message mentioning options>, {repo})` exactly once.
29. `recordStage` throwing (Activity write fails) does not prevent the comment/label/claim-release work from completing — fail-soft, matching `restack.js`'s existing `try {} catch {/* fail-soft */}` pattern.
30. `sendFeedback()` with **no** `ticketNumber` never calls `recordStage` (there is no ticket to attach an event to).

**`dashboard/webhook-server/test/decisions_gate.test.js` — merge-time gate**
31. `assertDecisions(prUrl, exec)` on #1745's exact body (fetched verbatim) throws `DECISIONS_UNSTRUCTURED`, mentioning the captioned options.
32. Same body, but with the owner's synthetic Decisions block already appended and answered → does **not** throw (Approve unblocks immediately after a pick, no round trip).

**`lib/tests/test_decisions_check.py` — `bin/gh` write gate**
33. A body with 2+ `Option X` captioned images and no `<!-- marvin:decisions -->` block → `refusal()` returns a message (not `None`) naming the option ids — a pipeline write that would create such a PR/comment is refused before it ever reaches GitHub.
34. Same body, with a real Decisions block present → `refusal()` returns `None`.
35. A body with only 1 captioned option image → `refusal()` returns `None` (not flagged; matches test 7's threshold).
36. `MARVIN_DECISIONS_OK="<reason>"` override still lets this new refusal class through too (existing override mechanism must cover the new check, not just the old heading check).

**Misuse / edge cases beyond the ticket's own list**
37. `labelledOptions()` on an empty string / `null` / a 200KB+ body → returns `null` without throwing or hanging (bounded regex scan, no catastrophic backtracking — `Option\s+([A-Za-z0-9]+)` is linear).
38. `submitLabelledOption` called concurrently twice for two *different* options on the same PR (race) — the second PATCH's `parseIncluded` sees GitHub's stored body already has `picked` answered to the first choice; result is `disagreed:true` like `submitDecisions` already handles, so a stale second record is never claimed as saved.
39. A PR body with `Option A` captioned twice (duplicate image) → `labelledOptions()` dedupes by id, still only 1 unique option — stays below the 2-option threshold and returns `null` (not falsely flagged).
40. A malicious/odd caption like `Option <script>alert(1)</script>` — `labelledOptions()` only captures plain text already passed through existing markdown-stripping conventions; no HTML is ever interpreted (React escapes text content by default) — a test asserting the raw captured label string is rendered as text, not markup, wherever the pick-one UI shows it.
41. A ticket already `needs-reengagement` for an unrelated reason (e.g. a real conflict, via `restack.js`) when "Send back for options" is pressed — test 19's logic already treats "already labelled" as "don't double-send," which is correct here too: never re-tag or duplicate-comment onto a ticket that's already queued for *any* rework reason.

## Decisions

<!-- marvin:decisions -->
### gate-scope: Where should "pipeline builds always include a Decisions block when they present options" be enforced?
- [ ] A: Only at `bin/gh`'s existing write gate (extend `lib/decisions_check.py` via `labelledOptions()`) plus the existing merge-time gate (`decisions_gate.js`) — both already shared via `decisions.js`, zero changes to the Python ticket/MR-raiser pipeline itself. (Recommended, built here)
- [ ] B: Also change `lib/mr_raiser.py` so it synthesizes a real Decisions block itself whenever it writes labelled-option screenshots, instead of relying on the gate to bounce it back for a retry.

### stage-name: What stage/status should the Activity entry for a send-back use?
- [ ] A: Reuse `'gate'` / `'failed'`, the same stage `restack.js` already uses for its own automatic send-backs. (Recommended, built here)
- [ ] B: A new, more specific stage name (e.g. `'owner-review'`) so an owner-initiated send-back is visually distinct from an automatic one in the Activity timeline.

### no-ticket-label: Which label marks a ticketless PR as "sent back for options"?
- [ ] A: Reuse `needs-reengagement` directly on the PR (same vocabulary as the ticket-level label; `clearSentBackLabel` gets a small extension to also clear it from a PR with no ticket). (Recommended, built here)
- [ ] B: A distinct new label (e.g. `needs-options-sent-back`) to avoid any chance of a ticketless PR being swept up by code that scans issues for `needs-reengagement` expecting a ticket.

<!-- /marvin:decisions -->

## Task List

1. `dashboard/electron/main/mr_review.js`: extend `parseTicketRef`'s regex to also match `Part\s+of` (with and without an `owner/repo` prefix), alongside `Closes|Fixes|Resolves`.
2. `dashboard/webhook-server/decisions.js`: add pure `labelledOptions(body)` (≥2 distinct `Option <id>` captioned images, via markdown-image alt text; `null` if a real Decisions section is present or fewer than 2 found); fold its result into `vagueness()`'s return value as a `labelledOptions` field; add pure `appendDecisionsForOptions(body, options, chosenId)` building the synthetic one-question Decisions block.
3. `dashboard/webhook-server/decisions_cli.js`: include `labelledOptions: labelledOptions(body)` in the stdout JSON.
4. `lib/decisions_check.py`: in `refusal()`, add a branch for `r.get("labelledOptions")` when no real section is present, returning a `DECISIONS_NOT_ASKABLE`-style message naming the detected option ids; respects the existing `MARVIN_DECISIONS_OK` override automatically (no change needed there).
5. `dashboard/electron/main/decisions_submit.js`: add `submitLabelledOption({repo, number, optionId}, {exec, writeTemp})` (fetch → re-derive `labelledOptions` → validate `optionId` → `appendDecisionsForOptions` → PATCH via the existing `parseIncluded`/temp-file pattern → post `decisionsComment`-shaped record comment), returning a `submitOutcome`-compatible result.
6. `dashboard/electron/main/decisions_submit.js`: rewrite `sendBackForOptions` to (a) read current labels (ticket's, or the PR's own when `ticketNumber` is falsy) before acting and short-circuit if already sent back; (b) for the no-ticket path, add a `needs-reengagement` label directly to the PR (creating the label first if missing, mirroring `deny.js`'s `tagForReengagement`) instead of only posting a bare comment.
7. `dashboard/webhook-server/deny.js`: in `sendFeedback()`, after tagging for reengagement, call `recordStage(ticketNumber, 'gate', 'failed', <message>, {repo})` fail-soft (try/catch, matching `restack.js`), only when `ticketNumber` is present.
8. `dashboard/electron/main/mr_review.js`: extend `markSentBack`/`ownBlocker` (or a small sibling function) so a ticketless PR carrying `needs-reengagement` on its own labels is also classed `sentBack`, independent of any ticket lookup.
9. `dashboard/electron/main/mr_review.js`: extend `clearSentBackLabel` to also handle the ticketless case (clear the label from the PR itself when there's no ticket to clear it from).
10. `dashboard/electron/main/index.js` + `dashboard/electron/preload/index.js`: wire a new IPC channel (e.g. `mr:pickLabelledOption`) to `submitLabelledOption`, mirroring the existing `decisions:submit` wiring.
11. `dashboard/src/components/MrReview.jsx` (`ApproveDenyActions`): when `view.kind === 'needs-options'` and `pr.vague?.labelledOptions`, render the existing `<Decisions>` component fed a synthetic `decisions`-shaped object built from the detected options, with a `submit` prop calling the new IPC instead of `window.api.decisions.submit`; on success, call `onApproved?.(null)` (the existing reload idiom used by `clearSentBack`) instead of setting ephemeral local "done" state.
12. `dashboard/src/components/MrReview.jsx`: stop treating `optionsAsk === 'done'` as a persistent state — keep it only for the in-flight "Sending…"/error UI, and call `onApproved?.(null)` on success so the next render reflects the real, GitHub-sourced `pr.sentBack` state (removes the stale-after-remount bug at its root).
13. Write and run all tests listed above (items 1–41) before/alongside each corresponding change, per TDD.
14. Update `docs/agents/decisions-format.md` with a short note on the labelled-options pick-one control and its gate coverage, since it's now a second way a Decisions answer gets recorded.