## North-star fit

**Reuses:** the existing `marvin-decisions` answer format already recorded on PR #1553 (`docs/agents/decisions-format.md`), the existing shared-GitHub-state pattern in `lib/shared_github_state.py` (`FEED_KINDS`, `_from_feed`, `FALLBACK_TOLERANCE_S["merged PRs"]` already present) and `dashboard/webhook-server/github_feed_writer.js`'s `readRepo()`/`refresh()` coalescing, and the existing size-cap convention (`dashboard/electron/main/timing.js`'s 5 MiB precedent) for the copy-route cap. Nothing new is architected — both changes slot into code paths built for exactly this (part 3 of marvin#1499 already names "merged PRs" as the one list still read directly, and the copy route already has one `MAX_BYTES` constant per side).

**Simplest sufficient approach:** for merged PRs, add one more narrow (`number,body,headRefName`-only) `gh pr list --state merged` call to the writer's existing per-repo refresh, and teach the reader to check the feed first for that kind too — no new cache layer, no new file. For the cap, just raise the two existing `MAX_BYTES` constants and the matching test fixtures; no redesign of the copy route.

**Resources:** both changes *reduce* resource spend — merged-PR reads currently happen "every 10 min per repo with ready tickets" from every queue/rework caller on both Macs; folding them into the webhook server's existing change-ping cadence turns many redundant direct reads into the webhook server's own cheap, already-amortized call. The cap raise spends a little more disk/network per copy (the feed is ~2.6 MB; merged PRs add a little more) but removes the standby's current forced fallback to a non-HTTP ssh read.

**Phone-OS direction:** neutral — backend plumbing, not user-facing.

**More capable or more passive:** neutral for Gil directly; it's MARVIN doing its own documented follow-through on its own decisions, which is what #1663 exists to enforce (marvin#607).

**Risk found during planning, not asked about in the ticket:** PR #1553's base branch is `ticket/1501-etag-reads`, the head of **closed** (not merged) PR #1552. The real #1501 work landed on `main` through a different PR, **#1554** (`e54e421a`, "GitHub calls, part 2… (#1501)"), six days before this check. `git diff origin/main origin/ticket/1499-shared-state -- lib/gh_etag_cache.py` is empty — the two versions of that dependency are byte-identical, so there's no real conflict — but `git log origin/main...origin/ticket/1499-shared-state` is 108 commits behind main, and PR #1553 is still pointed at the orphaned branch. Left as-is, merging PR #1553 would never reach `main`. This needs a rebase of `ticket/1499-shared-state` onto current `main` and retargeting the PR's base to `main`, done as task 1 below — not a Decision, since there's only one sane fix, not a real choice.

## Tests to write first

From PR #1553's existing suites plus the two decisions' "how we'll try to break it" (none stated on the issue itself beyond the two generic lines, so the adversarial cases below are carried over from the ticket's standing contract):

**merged-prs (Python, `lib/tests/test_shared_github_state.py`):**
1. Update `test_merged_prs_never_come_from_the_feed_but_are_still_read_once_per_window` → new behavior: a fresh feed carrying a `merged` entry answers `sgs.prs(REPO, "merged")` with **no** direct read (mirrors `test_a_fresh_feed_answers_open_prs_with_the_fields_the_evidence_check_reads`).
2. A feed whose `merged` entry is missing, malformed (non-list, non-dict items, missing `number`), or has the wrong shape → falls through to the existing direct-read/peer path exactly like a repo missing from the feed (mirrors `test_a_malformed_repo_entry_is_a_direct_read_not_a_partial_list`).
3. Ten concurrent callers on a stale feed for merged PRs → still exactly one direct read + one log line (mirrors `test_a_stale_feed_with_ten_callers_makes_one_logged_direct_read`, parametrized onto "merged PRs").
4. Open, merged and open-issues stay separate facts/caches (extend `test_open_and_merged_and_issues_are_separate_facts_with_separate_reads` — already asserts this at the write-back layer; add the feed-hit case too).
5. A feed that has `prs` and `board` but no `merged` key at all (the old feed shape, written before the rollout) must not crash — treated as "not in the feed", not as malformed.
6. Producer-offline / standby-mirror cases for merged PRs specifically (mirror `test_producer_offline_ten_callers_one_peer_attempt_one_direct_read` and `test_a_producer_whose_own_copy_is_stale_is_not_trusted`, parametrized).

**merged-prs (JS, `dashboard/test/github_feed_writer.test.js`):**
7. One `refresh(repo)` makes exactly one `pr list --state open` call and exactly one `pr list --state merged` call (extend the existing "one `pr list` call" assertion at line 43 — it must now say "exactly one open + one merged", not forbid the second).
8. The merged call fetches only `number,body,headRefName` (no `title`/`url`/`files`), keeping the feed small.
9. A `prsOnly: true` ping (coalesced refresh) still reads merged PRs — the ticket's "(one more call per change ping on the Mini)" is every ping, not just full refreshes.
10. GitHub failing on the merged-PR call specifically: the open-PR entry and board still save; `merged` keeps its last good value and the log line says which list failed (mirrors the existing "GitHub down" test at line 55, parametrized onto the merged call failing alone).
11. The written file still has mode 0600 and no token leaks with the new field present (extend the existing canary test).
12. `createFeedSource`/`createRemoteFeedSource` round-trip: a feed with a `merged` entry is read back unchanged by whatever JS consumer needs it (none currently does — confirm none silently breaks on the new key, e.g. `JSON.stringify` size and the box's 2-minute copy script still succeed).

**copy-cap (JS, `dashboard/test/copy_route.test.js`, `dashboard/test/peer_copy.test.js`):**
13. A file between the old 2 MiB and the new cap is served 200, not 413 (the whole point of the change) — extend whatever existing "too large" test exists to assert the *new* boundary, both at the route and at the peer-copy fetch size guard.
14. A file still over the *new* cap is still refused 413 server-side and still dropped client-side past `MAX_BYTES` in `peer_copy.js`'s `fetchCopyFrom` (don't regress the "fails closed" contract from the file's own header comment).
15. Exactly-at-the-new-cap vs one-byte-over, both sides (route and fetch), mirroring the existing boundary-testing style in this codebase (e.g. `test_the_feed_exactly_at_its_limit_is_still_fresh_and_one_second_past_is_not`).
16. The real `github-feed.json` (2.6 MB today, slightly larger once merged PRs are added) fits comfortably under the new cap — a sanity assertion, not a live network test.

**Misuse not stated in the ticket, added per "tests try to break it":**
17. `gh pr list --state merged` returning zero results (new repo, nothing ever merged) → feed carries an empty `merged.value: []`, and `_from_feed` returns `[]`, not `None`/an error.
18. A huge merged-PR list (hundreds of entries) doesn't blow the feed past the new cap on its own — bounds check, not a live test, informs the cap number chosen.
19. Two processes raising the cap constant inconsistently (`copy_route.js` changed, `peer_copy.js` left at the old value, or vice versa) — a repo-wide grep test asserting both files' `MAX_BYTES` match, so they can't drift apart silently (new; no existing test enforces this today).

## Decisions

No owner choice is needed — both Decisions on PR #1553 already picked a single option each, and the only open question found during planning (the orphaned base branch) has one correct fix, not a real choice, so it's handled as a task rather than asked about.

## Task List

1. **Fix PR #1553's orphaned base.** Rebase `ticket/1499-shared-state` onto current `origin/main` (the overlapping dependency, `lib/gh_etag_cache.py`, is byte-identical to what landed via PR #1554, so this should be close to mechanical) and retarget PR #1553's base branch to `main` so it can actually merge. Do this before adding new commits, so the new work lands on a branch that will really reach `main`.
2. **merged-prs — writer side:** in `dashboard/webhook-server/github_feed_writer.js`, add a `mergedPrListArgs(repo)`-style helper (new, minimal `number,body,headRefName` fields, alongside `prListArgs` in `dashboard/electron/main/mr_repos.js`) and call it unconditionally inside `readRepo()` (not gated by `prsOnly`), writing `feed.repos[repo].merged = { at, value }`.
3. **merged-prs — writer tests:** update `dashboard/test/github_feed_writer.test.js`'s `fakeGh` to branch on `--state merged` vs `--state open`, and add tests 7–11 above.
4. **merged-prs — reader side:** in `lib/shared_github_state.py`, add `"merged PRs"` to `FEED_KINDS`, add a `kind == "merged PRs"` branch to `_from_feed()` reading `entry.get("merged")`, shaped like the existing `"open PRs"` branch, and update the module docstring's "merged PRs, which it never carries" line (now stale).
5. **merged-prs — reader tests:** rewrite `test_merged_prs_never_come_from_the_feed_but_are_still_read_once_per_window` and add tests 1–6, 17 above in `lib/tests/test_shared_github_state.py` (and the fixture-comparison test in `test_shared_state_callers.py` if it encodes the old "merged always direct" assumption).
6. **merged-prs — CONTEXT.md:** extend the `**Shared GitHub state, Python readers**` entry (and the `**GitHub feed copy**` entry) to say merged PRs are now in the feed too, not just open issues/PRs.
7. **copy-cap — new ticket:** file a new GitHub issue (`project:marvin`, task/purpose template per `docs/agents/issue-tracker.md`) for "Raise the copy-route size cap in copy_route.js and peer_copy.js," per the owner's chosen option's own "(small separate ticket)" wording; its PR carries `Part of #1663` plus a link back to PR #1553.
8. **copy-cap — implementation:** in that new PR (branched from `main`, not from the #1499 stack), raise `MAX_BYTES` in both `dashboard/webhook-server/copy_route.js` and `dashboard/electron/main/peer_copy.js` to the same new value (propose 5 MiB, matching `timing.js`'s existing precedent and comfortably covering the feed's current ~2.6 MB plus the merged-PRs addition), add tests 13–16 and 18–19, and add a one-line CONTEXT.md note next to the existing `**GitHub feed copy**` entry.
9. **Reply on PR #1553:** once both are done (or the copy-cap ticket is filed and linked, if not yet merged), post a PR comment carrying `<!-- marvin:decisions-addressed -->` stating: the merged-prs commit (with its SHA) on the rebased `ticket/1499-shared-state`; the new copy-cap ticket/PR number and link; and "no screenshots retaken — neither change touches UI."