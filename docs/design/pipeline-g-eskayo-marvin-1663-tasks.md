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