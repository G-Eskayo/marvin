Now I have everything needed to write the plan.

## North-star fit

**Reuses before adding anything new:** the existing `github-feed.json` the webhook server already maintains (marvin#954) and its freshness envelope `lib/stamped.py` (`stamp`/`read`/`from_data`/`producer`/`newer`, marvin#1223) — the exact pattern already used by the dashboard's own copy of this trick, `createRemoteFeedSource`/`github_reads.js`/`copy_route.js` (marvin#1466, CONTEXT.md:2097-2102), just extended from JS to Python. `lib/machine_profile.py::_load_registry`/`registry_id` supplies "who is the producer." `lib/gh_etag_cache.py::cached_issue_list`/`GhListError` (marvin#1501, PR #1552) is reused as the one-direct-read fallback so there is **no second cache of the same list** — PR #1553's own stated design goal. `lib/brief_fallback.py::read_remote` is reused for the ssh hop around the dashboard's 2 MiB copy-route cap. This matches `feedback-check-for-reuse-before-building.md` and the "one-reader-per-fact" rule the ticket itself names.

**Simplest sufficient approach:** a single new module, `lib/shared_github_state.py`, with three public names (`open_issues`, `prs`, `SharedStateError`), read by the two callers that need it (`ticket_queue.py`, `rework_status.py`). The hourly scan keeps its own direct dispatch path untouched — it claims tickets, so it stays the authority (no new abstraction added there).

**Where it spends/saves:** saves ~470 gh calls/30 min across both Macs (measured baseline in the ticket); spends one ssh hop (~2.6 MB) on the laptop every ~5 min instead of GitHub calls — not counted against the limit. Token/compute cost of the work itself is one new ~450-line module plus two small call-site edits, not a rewrite.

**Capability, not passivity:** this is pure backend plumbing Gil never interacts with directly; it protects a shared resource (GitHub's rate limit) that everyone's dispatch, queue and rework views depend on, so it leaves every dependent view more reliable, not Gil more passive.

**Machine:** built in this worktree and runs identically on both Macs (laptop as standby, Mini/box as producer) — the design already reasons about `kind == "desktop"` vs the box vs the laptop in `_this_mac_is_producer`.

**A prior attempt already exists and is usable, not disposable.** PR #1553 (branch `ticket/1499-shared-state`, stacked on PR #1552/marvin#1501) is a complete, well-reasoned implementation of this exact design, already reviewed and already covering the ticket's "how we'll try to break it" list with 70 tests. It has been sent back 3 times on **"Python tests"** failing. I traced the actual CI logs (not just the ticket's summary):

- Every failing run (on PR #1553 **and independently on its base PR #1552, with none of #1499's code present**) fails the exact same two tests: `lib/tests/test_scan_unreadable_queue.py::test_real_path_a_gate_deferral_waits_and_then_reads` and `::test_running_out_of_wait_budget_still_records_why`.
- Both tests spawn a real subprocess (a fake `gh` on `PATH`) through `gh_env.run(..., timeout=60)`, which on POSIX makes CPython's `subprocess.Popen._wait` poll for child-exit using `time.sleep` with its own internal exponential backoff (0.0005s doubling, capped at 0.05s). Both tests also do `monkeypatch.setattr(tp.time, "sleep", slept.append)` — but `tp.time` **is** the process-global `time` module, so this also intercepts `subprocess`'s internal polling sleeps, turning them into free list-appends. Under CI load the child takes long enough in real wall-clock time that thousands of these internal polling "sleeps" land in `slept` before the assertion checks it, so `slept == [tp.LIST_WAIT_S]` / `"rate limit" in why` fails.
- This is a **pre-existing test-isolation defect in PR #1552** (marvin#1501's own tests), not something #1499's code introduces — it reproduces on #1552 alone, with no #1499 diff present. But since #1553 stacks on #1552, it inherits the same red CI and cannot go green until it's fixed, and three straight resends without diagnosing it is exactly the repeated-mistake pattern `feedback-catch-repeated-mistakes.md` says to fix at the root.

So: reuse PR #1553's design and diff as-is (it already matches the ticket and the reuse goals above), and additionally fix the two `real_gh` tests' sleep-patching so a real subprocess's internal polling isn't captured. Minimal fix: let `fake_sleep` pass through to the real `time.sleep` for sub-second durations (so `subprocess`'s own polling behaves normally and isn't starved into a tight loop) and only intercept/record durations that are the test's own intentional wait; loosen the equality assertions to check the intended duration is present rather than that it's the *only* recorded sleep.

## Tests (write first)

From "How we'll try to break it" (already proven out by PR #1553's suite — reuse `test_shared_github_state.py` and `test_shared_state_callers.py` verbatim, verifying each maps to one of these):

1. Shared state older than `FEED_TOLERANCE_S` → exactly one direct read, logged; 10 concurrent callers in that window get the one fresh answer (`_locked` + write-back record).
2. A failed direct read → one attempt, all 10 callers get `SharedStateError` (never `[]`); the gate's exit-75 rate-limit code is preserved on the error.
3. Exactly at the freshness limit reads as fresh; one second past reads as stale.
4. Producer Mac offline → standby's 10 callers make one ssh attempt total (`_from_peer`'s `tried_key` lock) and one direct read; a second wave a minute later makes zero calls (still within `PEER_RETRY_S`); the producer coming back is asked again after the wait; a producer whose own copy is itself stale isn't trusted (`_feed_age` check on the fetched copy).
5. Fixture comparison: one canonical ticket/PR set, shaped both as the feed's `gh`-CLI shape and as REST pages — the queue built from the feed equals the queue from the direct fallback equals the scanner's own direct order; the rework list matches too.
6. Measurement: a fake `gh` on `PATH` logging one line per call (as the real gate does) — 10 queue runs go from the old per-run call count to 1; 10 queue + 10 rework runs make 3 calls total (one per list).
7. Hostile input: torn/empty/never-alive feed; malformed repo entries (string/bool "numbers", missing lists, non-dicts); `__proto__`-style repo name; feed dated in the future (rejected; small skew tolerated); garbage/empty/huge/wrong-shape peer replies; peer fetch raising; unwritable cache dir (read still returns); corrupt write-back record; two repo names colliding as filenames; bounded log file; unknown machine identity (treated as standby).
8. Misuse the ticket's list didn't name, already covered by the existing suite: concurrency (10 callers racing the lock), repeats (10 queue runs reusing one write-back), wrong/stale state (future-dated feed, stale mirror), a person's mistake (hand-edited/corrupt cache or record file).
9. **New, to close the CI gap:** a regression test proving `test_real_path_a_gate_deferral_waits_and_then_reads` and `test_running_out_of_wait_budget_still_records_why` pass when `gh_env.run`'s real subprocess takes a non-trivial, injected wall-clock delay to exit (simulate CI load) — i.e. test the *test harness's* sleep-patching, not just the feature.
10. Mutation check (already proven in #1553): removing either lock (`peer-feed` or the per-`(repo,kind)` lock) must fail at least one of the concurrency tests.

## Decisions
<!-- marvin:decisions -->
### reuse-1553: PR #1553 already implements this design and passes review — reuse its diff as the base rather than rewriting from scratch?
- [ ] A: Yes — take PR #1553's commits as-is, only fix the two flaky tests, and resubmit
- [ ] B: No — rebuild from scratch independently (slower, duplicates already-reviewed work)

### fix-1552-test: The blocking CI failure is actually in PR #1552's own tests (marvin#1501), not in #1499's code. Fix it as part of unblocking #1499?
- [ ] A: Fix the two `real_gh`-based tests in `test_scan_unreadable_queue.py` now, as a prerequisite, even though they belong to #1501
- [ ] B: Leave #1552 alone; wait for #1501 to be fixed separately and keep resending #1499 until it is (repeats the same failure)

### merged-prs (from #1553, optional): Merged PRs are still read directly every 10 min per repo, since the feed never carries them
- [ ] Leave it
- [ ] Have the feed writer carry merged PRs too (one more call per change ping on the Mini)
- [ ] An ETag read of closed PRs

### copy-cap (from #1553, optional): `github-feed.json` (2.6 MB) is over the 2 MiB `/copy/github-feed` cap, so this PR goes around it with ssh instead
- [ ] Raise the cap in `copy_route.js`/`peer_copy.js` (small separate ticket)
- [ ] Trim the feed (drop PR files / issue bodies readers don't need)
- [ ] Leave it (ssh fallback is fine)

## Task List

1. Resolve the `reuse-1553` and `fix-1552-test` decisions above (defaults to A/A if the owner doesn't answer in time, since both are the lower-risk, root-cause-fixing options).
2. In PR #1552's branch (or a small standalone fix if #1552 is reused as-is): make the two `real_gh`-based tests in `lib/tests/test_scan_unreadable_queue.py` tolerate `subprocess`'s internal polling sleep without capturing it — pass real `time.sleep` through for sub-threshold durations, assert the intentional wait is *present* rather than the sole entry. Confirm `test_real_path_a_gate_deferral_waits_and_then_reads` and `test_running_out_of_wait_budget_still_records_why` pass under `pytest -n 4` run back-to-back at least 3 times (this exact flake only shows under load).
3. Get PR #1552 (marvin#1501) green and merged first — #1499 cannot be reviewed as mergeable while its base is red.
4. Rebase branch `ticket/1499-shared-state` (or recreate its diff) onto merged main: add `lib/shared_github_state.py` (`open_issues`, `prs`, `SharedStateError`, the feed/mirror/write-back/lock machinery as in PR #1553).
5. Add the `_isolate_shared_github_state` autouse conftest fixture (own temp folders, stubbed peer fetch and identity — no test may touch the real feed or ssh anywhere).
6. Write `lib/tests/test_shared_github_state.py` and `lib/tests/test_shared_state_callers.py` first (reusing PR #1553's suites), covering items 1–8 and 10 above; add the new regression test for item 9.
7. Wire `lib/ticket_queue.py`'s `current_queue`/`_fetch_open` and `lib/rework_status.py::collect` to read through `shared_github_state` instead of `tp._open_issues` / their own direct `gh` calls; leave the hourly scan's dispatch path untouched.
8. Thread an optional `list_prs` through `ticket_pipeline._unclaimed_ready_tickets`/`_evidence_facts` and `ticket_evidence.gather` so the queue/rework pass the shared PR list and the scan keeps reading GitHub directly.
9. Update `CONTEXT.md` with the "Shared GitHub state, Python readers" entry (marvin#1499), matching PR #1553's wording.
10. Run the full suite (`pytest lib/tests -n 4`) at least twice; confirm no failures beyond the known `test_portfolio_parity.py` ones, and specifically re-confirm tests from step 2 stay green.
11. Measure before/after on both Macs with `~/.agents/venv/bin/python lib/github_usage.py recent --minutes 30` per the ticket's acceptance criterion, and include the numbers in the PR body.
12. Open the PR against main (not stacked, now that #1552 is merged), naming `Closes #1499`, carrying the Decisions section above for the two optional follow-ups (`merged-prs`, `copy-cap`) that remain open.