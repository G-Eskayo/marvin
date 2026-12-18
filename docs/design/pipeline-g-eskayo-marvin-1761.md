## North-star fit

**Reuses:** the "create the label on first use, never fail the action" pattern that already exists three times — `lib/mr_raiser.py:_add_label` (lines 517–524, Python), `dashboard/webhook-server/deny.js:tagForReengagement` (lines 49–58, JS), and a looser inline copy in `restack.js` (~lines 228–236). Rather than writing a fourth bespoke copy for `draft_mockup.js`, I'll extract one shared JS helper (`dashboard/webhook-server/gh_label.js:addLabelOrCreate`) modeled directly on `deny.js`'s version (closest existing JS shape: try add-label, on "not found" create then retry) and wire only `draft_mockup.js` to it. `restack.js`/`deny.js` stay as they are — refactoring them too is a separate cleanup, not this bug fix, and keeps this diff's blast radius to the file the ticket is actually about.

**Simplest sufficient approach:** no new dependencies, no new gh calls on the happy path (repo already has the label in the normal case) — one extra create+retry pair only the first time a label is truly missing on a given repo.

**Cost:** pure correctness fix; doesn't add work, just stops two call sites in `draft_mockup.js` from doing the wrong thing.

**Capability:** stops the webhook from silently misrouting a code PR's Approve into "start a mock-up build" (which Gil didn't ask for and had to notice/undo), and stops a missing label from turning a correct Approve into an opaque 500 — both class of failure disappear for any future repo/PR, not just #1744's.

**Machine:** webhook-server code, runs wherever that process runs today (no machine-specific concern).

**Correction to the ticket's own framing:** "whose only changes are design pages" can't mean *literally only `index.html` files* — a real mock-up directory (`docs/design/864-projects-shipped/`, `docs/design/merge-animation-757/`) also has `README.md`, fonts, and JS helpers alongside `index.html`. So the rule I'm implementing is: mock-up path = marked **or** (every changed file is under `docs/design/` **and** at least one of them matches the existing `index.html` pattern). That's what correctly separates #1744 (code elsewhere + one design page → merge) from a real mock-up PR (everything under `docs/design/<slug>/` → mock-up), which a literal "every file is `index.html`" rule would have gotten wrong on real mock-up PRs that ship a README.

## Decisions
None. Nothing here is ambiguous enough to need the owner's call — the file-list rule above is a correctness fix forced by the real directory shape, not a preference, and the label-creation call mirrors `deny.js`'s existing bare `gh label create <label> --repo <repo>` (no color/description) rather than inventing new defaults.

## Tests first

`dashboard/test/webhook_draft_check.test.js` (`draftMockupCheck`):
1. **#1744 repro (AC 1):** draft, no marker, files = a code file + `docs/design/1744-volume-options/index.html` → `{mockup: false}`.
2. **Marked mock-up still mock-up (AC 2):** already covered by the existing "body marks a mock-up" test — keep, re-verify it still passes.
3. **Real mock-up shape, no marker ("only design pages" break-test):** files = `docs/design/864/README.md`, `docs/design/864/fonts/a.woff`, `docs/design/864/index.html` → `{mockup: true}`.
4. **Marker inside a code block doesn't count:** existing test — keep.
5. **Ready (non-draft) PR:** existing test — keep.
6. **gh dependency failures (network/auth/timeout, junk JSON):** existing `it.each` — keep.
7. **Misuse — missing/non-array `files`:** `files: undefined` → no throw, `{mockup: false}` (unless marked).
8. **Misuse — malformed file entries:** `files: [{}, { path: null }]` → no throw, not treated as design pages.
9. **Misuse — design-dir file with no actual `index.html` (e.g. a plan doc PR touching only `docs/design/x/README.md`):** → `{mockup: false}` (no mock-up page present, so it must not hijack Approve).

`dashboard/test/gh_label.test.js` (new, for `addLabelOrCreate`):
10. Add-label succeeds directly → no `label create` call.
11. Add-label fails "not found" → `label create` called → retry add-label succeeds.
12. Add-label fails for an unrelated reason (permissions/network) → rethrows without ever calling `label create`.
13. **Concurrency:** add-label fails "not found", `label create` fails "already exists" (a racing second Approve created it first) → tolerated, retry add-label still runs and succeeds.
14. `label create` fails for a real reason (permission denied) → rethrows (not swallowed as a false "already exists").
15. Retry add-label after a successful create still fails → rethrows.

`dashboard/test/webhook_draft_check.test.js` (`handleDraftMockupApproval`):
16. **Label missing end-to-end (AC 3):** `issue view` returns no `approved-look` label; first add-label call throws "not found"; expect `label create` called, add-label retried, `pr comment` + `trigger` run once, `reply.result(200, …)`.
17. **Label exists with different capitalization ("reuse it, don't fail" break-test):** ticket already carries `Approved-Look` → case-insensitive match skips re-adding entirely → 200, no `label create`/`issue edit`/`pr comment`/`trigger` calls (same idempotency as the existing "approved twice" test).
18. **Stale ticket / dependency failure reading labels:** `issue view` throws → `reply.result(500, { error: "Couldn't label the ticket: …" })` (plain-words message, not "Failed to process approved-look").
19. **Label-create itself fails for real (permissions):** → 500, `error` starts with `"Couldn't label the ticket:"`.
20. **Retry-after-create fails:** → 500, same `"Couldn't label the ticket:"` prefix.
21. **Regression — non-label failure stays generic:** `pr view` throws malformed JSON → 500, `error` still starts with `"Failed to process approved-look:"` (proves the two error paths stay distinct).
22. Existing tests (labels once, approved twice, other-repo ticket, no-ticket-found 400, scan-trigger failure never fails the approval) — keep unchanged as regression guards.

## Task List

1. Add `dashboard/webhook-server/gh_label.js` exporting `addLabelOrCreate(exec, targetArgs, label)`: try `--add-label`; on an error containing "not found" (case-insensitive), run `gh label create` tolerating "already exists", then retry `--add-label`; any other error rethrows.
2. Write `dashboard/test/gh_label.test.js` covering tests 10–15 above.
3. In `draft_mockup.js`, change `draftMockupCheck`'s `page` logic to: `hasDesignPage = files.some(DESIGN_PAGE)` and `onlyDesignFiles = files.length > 0 && files.every(f => /^docs\/design\//.test(f?.path || ''))`; `mockup = marked || (hasDesignPage && onlyDesignFiles)`.
4. Add tests 1, 3, 7, 8, 9 to `webhook_draft_check.test.js`'s `draftMockupCheck` describe block; confirm tests 2, 4, 5, 6 still pass unmodified.
5. In `draft_mockup.js`'s `handleDraftMockupApproval`: import `addLabelOrCreate`; make the existing-label check case-insensitive (`l.name.toLowerCase() === 'approved-look'`); wrap the `issue view` (label read) and the `addLabelOrCreate` call in an inner try/catch that tags the error (`error.labelled = true`) with message `Couldn't label the ticket: ${error.message}`; in the outer catch, use the tagged message verbatim when present, else keep `Failed to process approved-look: ${error.message}`.
6. Add tests 16–21 to `webhook_draft_check.test.js`'s `handleDraftMockupApproval` describe block; confirm the pre-existing tests (22) still pass unmodified.
7. Run the full `dashboard` test suite (not just the new files) to catch any fallout in `pr_state.test.js` / `next_step_draft_mockup.test.js`, which also exercise mock-up/`approved-look` behavior.
8. `marvin-show` the diff (or the updated `draft_mockup.js` + `gh_label.js`) before opening the PR, and link it from the PR body with `Closes #1761`.