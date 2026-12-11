## North-star fit

**Reuses:** `lib/shared_github_state.py`'s existing feed-kind pattern (`FEED_KINDS`, `_from_feed`, `FALLBACK_TOLERANCE_S`, the lock/write-back/mirror machinery already built for `open issues`/`open PRs`) — merged PRs become a third member of that same pattern instead of a new mechanism. On the JS side, reuses `github_feed_writer.js`'s existing `readRepo`/coalescing logic and `atomicWrite`, and `copy_route.js`/`peer_copy.js`'s existing `MAX_BYTES` constant (resized, not replaced).

**Simplest sufficient approach:** no new cache layer, no new file, no new module for either decision — one more field in the feed's existing per-repo entry, one more `gh pr list --state merged` call folded into the refresh the writer already coalesces, and a one-line constant change for the cap.

**Resources:** net savings (NS1). The merged-PRs decision removes a recurring direct `gh pr list --state merged` call every 10 min per repo with ready tickets (today's `_one_direct_read` fallback, per PR #1553's own numbers) by folding it into the single change-ping read the feed writer already does. The copy-cap decision spends a little more payload (feed grows with merged PR bodies) to avoid the ssh/direct-read fallback path standbys hit today — also a net win, and it stays bounded (not removed), so it isn't "spend without limit."

**User capability:** pure infrastructure; no user-facing behavior changes. It protects NS5 ("every machine works") by keeping GitHub API budget available for other callers, and keeps the shared-state system (part of the multi-Mac "one system") correct rather than silently drifting from what the owner approved.

**Existing-decision check:** the ticket's premise matches the PR exactly — I re-read PR #1553 and its Decisions comment; both chosen options are as stated, nothing contradicts them, and neither branch (#1553 or #1499) changed since the decision was recorded 5 hours ago.

## What I found

PR #1553 (`ticket/1499-shared-state`, head `315bc101`) has two owner decisions, both from the "Follow-ups found while building this" list, no further prose questions:

1. **copy-cap** → chosen: *"Raise the cap in copy_route.js and peer_copy.js (small separate ticket)"*. The parenthetical is part of the owner's own option text — this explicitly routes the work to a **new ticket/PR**, not this branch.
2. **merged-prs** → chosen: *"Have the feed writer carry merged PRs too (one more call per change ping on the Mini)"*. No "(separate ticket)" qualifier → this belongs **on `ticket/1499-shared-state`** itself.

Neither has been acted on: `ticket/1499-shared-state`'s head is unchanged since the original PR commit, and no new ticket for the cap exists (checked `gh issue list`/`gh pr list` for anything mentioning the copy-route cap). A prior automated attempt at *this* ticket (#1663) failed verification after 3 iterations ("mixed" verdict) and was requeued — no code trace of it survived (clean worktree, unchanged branch), so there's nothing to recover or avoid repeating beyond the comments already read.

Current state of the two touched areas, confirmed by reading the files (not assumed):
- `dashboard/webhook-server/copy_route.js:24` and `dashboard/electron/main/peer_copy.js:13`: both `MAX_BYTES = 2 * 1024 * 1024`, independently defined, currently in sync.
- `lib/shared_github_state.py`: `FEED_KINDS = ("open issues", "open PRs")` deliberately excludes merged PRs; `_from_feed` has no `"merged PRs"` branch; `FALLBACK_TOLERANCE_S["merged PRs"] = 10*60` already exists for the direct-read fallback and should stay as the fallback window, unchanged.
- `dashboard/webhook-server/github_feed_writer.js`'s `readRepo` fetches only the open PR list (`prListArgs`, hardcoded `--state open`) and the board; no merged-PR fetch exists anywhere in the writer.
- Existing tests **assert the behavior this decision changes**: `lib/tests/test_shared_github_state.py::test_merged_prs_never_come_from_the_feed_but_are_still_read_once_per_window` and `lib/tests/test_shared_state_callers.py` (lines 128, 147, 155, 225, 280-289) all assert merged PRs *never* come from the feed. These are the tests that must change, by design — their rewritten intent is the proof the decision was carried out.
- `dashboard/test/github_feed_writer.test.js`'s `fakeGh` stub answers any `pr list` call with the same fixture regardless of `--state`, and two tests assert exact `pr list` call counts (1, then 2 for a coalesced burst) that will change once a merged-PR call is added — must be updated, not left to silently drift.
- `CONTEXT.md:2108-2116` (added by PR #1553 itself) says "merged PRs, which the feed never carries" — needs correcting once the feed does carry them.

## Tests (written first)

**On `ticket/1499-shared-state` — merged PRs in the feed:**
1. Writer: one `refresh()` call issues the existing open-PR list call **and** one `gh pr list --state merged`, writes `merged_prs: {at, value}` into the repo's feed entry (extends `github_feed_writer.test.js`'s first test).
2. Writer: a burst of N coalesced change pings still costs the same small number of calls as today's open-list coalescing, now ×2 (open + merged) — rewrite the "burst... costs one running read plus one queued" count rather than leave it silently wrong.
3. Writer: the merged-PR call fails while the open-PR call succeeds (GitHub partial outage) — the last good `merged_prs` entry is kept, `alive_at` doesn't move for a failed round, and it's logged once (extends the existing "GitHub down" test to an asymmetric failure).
4. Writer: a repo with zero merged PRs writes `merged_prs.value: []`, never missing/undefined.
5. Writer: malformed `gh` output for the merged call specifically (not JSON, not a list) is caught the same way existing parse failures are, without taking down the open-PR/board write.
6. `shared_github_state.prs(repo, "merged")` answers straight from a fresh feed with **zero** direct `gh` calls when `merged_prs` is present and well-formed (rewrite of `test_merged_prs_never_come_from_the_feed...` → "...now come from the feed when fresh").
7. Feed present but `merged_prs` missing, non-dict, `value` missing/non-list, or entries with non-numeric `number` (string/bool) → falls back to `_one_direct_read`/peer exactly like malformed `open PRs` does today (reuses `_from_feed`'s existing hardening, extended).
8. 10 concurrent callers for merged PRs against a stale/missing feed → exactly one direct read, one log line, every caller gets the same answer (mirrors the existing concurrency test, now for "merged PRs" as a real `FEED_KINDS` member).
9. Producer-offline path for merged PRs: standby asks the peer once, gets served from the mirror on repeat (mirrors existing `open PRs`/`open issues` producer-offline tests, extended to merged).
10. Rewrite `test_open_and_merged_and_issues_are_separate_facts_with_separate_reads`: with a fully fresh feed, **zero** direct reads for any of the three kinds (today merged always cost one); with a stale feed, three separate reads as before.
11. Rolling-deploy / stale-producer edge case: feed has fresh `open issues`/`open PRs` but no `merged_prs` key at all (an old-format feed from before this change) — only merged PRs falls back to direct read; the other two still come from the feed.
12. Mutation check: with the new `"merged PRs"` branch in `_from_feed` removed (forced back to always-direct), the rewritten tests (6, 8, 9, 10) must fail — proves they actually exercise the new path, matching this repo's existing mutation-check discipline (PR #1553 itself reports one).

**New small PR — raise the copy-route cap:**
13. `copyRoute` still enforces *some* cap (not removed): a file just over the **new** default is 413, not streamed — extend `copy_route.test.js`'s oversized-file test to also check the real default `MAX_BYTES`, not only an injected tiny override (today's test never exercises the real constant).
14. A file sized like the feed will realistically be after decision 2 lands (current ~2.6 MB + merged-PR bodies) is served at 200 under the new cap — the case the current suite has no coverage for at all.
15. `fetchCopyFrom` in `peer_copy.js`: a reply over the new `MAX_BYTES` is aborted/truncated (`req.destroy()`, resolves `null`) — add a test that drives the real byte-counting code path, since today's `peer_copy.test.js` only exercises `createPeerCopies` with a stubbed `fetchCopy` that bypasses it entirely.
16. Client (`peer_copy.js`) and server (`copy_route.js`) caps stay numerically equal after the change — a direct assertion (or shared constant) so the two files can't drift again.
17. Existing LAN/forbidden/404/malformed-JSON/method tests in `copy_route.test.js` are unchanged by the cap change (confirms only the size threshold moved, nothing else widened).

## Decisions

None needed — both owner choices are unambiguous, and the one implementation detail left to me (the new cap's exact byte value) is a routine engineering call, not a design fork: I'll size it with real headroom over the feed's current (~2.6 MB) plus projected post-merged-PR size, document the number and reasoning in the new ticket/PR, and flag re-measuring it after deploy (this repo's existing practice, e.g. PR #1553's own "Calls before and after" table) rather than asking the owner to pick a number.

## Task List

1. On `ticket/1499-shared-state`: add a `"merged PRs"` branch to `_from_feed` in `lib/shared_github_state.py` reading `entry.get("merged_prs")` the same way `"open PRs"` reads `entry.get("prs")`; add `"merged PRs"` to `FEED_KINDS`; leave `FALLBACK_TOLERANCE_S["merged PRs"]` (10 min) as the fallback-path window, unchanged.
2. In `dashboard/webhook-server/github_feed_writer.js`'s `readRepo`, fetch merged PRs via one more `gh pr list --state merged ...` call (extend `prListArgs` in `mr_repos.js` to take a `state` param, or add a sibling `mergedPrListArgs`) and write it to `entry.merged_prs = { at, value }`, on the same coalesced refresh as the open list.
3. Update `dashboard/test/github_feed_writer.test.js`: fix the two call-count assertions that the new merged call changes, and add tests 1–5 above (writer-side merged-PR behavior, including the asymmetric-failure and malformed-output cases).
4. Rewrite/extend `lib/tests/test_shared_github_state.py` and `lib/tests/test_shared_state_callers.py` per tests 6–12 above, replacing the two tests whose names now assert the opposite of the new behavior.
5. Run the mutation check (test 12) by hand: temporarily revert the `_from_feed` merged-PR branch and confirm the rewritten tests fail.
6. Update `CONTEXT.md:2108-2116` to drop "merged PRs, which the feed never carries" and describe the new third feed kind.
7. Run the full suite (Python + dashboard) before committing, per the repo's hand-merge rule.
8. Commit on `ticket/1499-shared-state` and push — this answers the merged-prs decision on PR #1553.
9. File a new small GitHub issue ("Raise the 2 MiB copy-route cap in copy_route.js and peer_copy.js"), `project:marvin` label, `## Task and purpose`, referencing `#1499` and PR `#1553` as the source of the decision.
10. Create a branch off `main` for that issue; raise `MAX_BYTES` in both `dashboard/webhook-server/copy_route.js` and `dashboard/electron/main/peer_copy.js` to the same new value, with a one-line comment on why (feed size headroom post-merged-PRs).
11. Write tests 13–17 above in `copy_route.test.js`/`peer_copy.test.js`.
12. Run the full suite, open the PR (`Closes #<new>`, body links PR #1553 and issue #1499), include the real before/after feed-size numbers if measurable.
13. Reply on PR #1553 with `<!-- marvin:decisions-addressed -->`: name the merged-prs commit, link the new copy-cap issue/PR, and state plainly that no screenshots exist to retake (this PR has no UI-visible change).
14. Verify issue #1663 closes itself once PR #1553 carries the reply (per its own "closes itself" note) — don't close it by hand.