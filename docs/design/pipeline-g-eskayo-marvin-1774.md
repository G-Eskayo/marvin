## North-star fit

**Reuses:** the capped-selection logic extends `brain-map/scripts/category_pass.py`'s existing `find_gaps()`/`to_inbox_item()`/`main()` (already in the PR, commit `342cab90`) rather than a new module — same file, same `Finding` shape, same `lib/inbox.py` `add_many()`/`list_items()` write path already wired. The seeded-RNG pattern (`random.Random(seed)` passed explicitly, not global `random` state) follows the precedent in `lib/s2_client.py` and `bench/aesthetics_ab.py`. No new dependency, no new store: "already answered" dedup reuses `inbox.py`'s own `key` mechanism (`list_items()` → existing keys) instead of inventing a second ledger.

**Simplest sufficient approach:** one new pure function, `select_for_run(findings, existing_keys, cat_text, cap=25, random_slots=3, seed=None) -> list[Finding]`, called from `main()` between `find_gaps()` and `to_inbox_item()`. No new files, no new abstraction layer — the round-robin/rank/random logic is ~40 lines on top of structures `find_gaps` already builds.

**Where it spends, not saves, tokens/resources:** this is the one place I'm *not* following Gil's relay note exactly as written. His algorithm's rank signal #2 is "recency (both nodes changed recently ranks higher)," but `tree-data.json` nodes carry `{id, cat, desc, children}` only — no modified/updated timestamp exists anywhere in `generate.py`'s node builders (checked all of them: skills, agents, infra, projects, dashboard, cross-machine — none stamp a date; only the unrelated `projects.*.json` catalog *file* mtime is used, and only to pick which catalog file to read, not per-node). Computing real recency would mean either (a) extending `generate.py`'s ~8 node-builder functions to stamp a `modified` field (scope well beyond this pass), or (b) having `category_pass.py` reverse-map each node id back to a source file and `stat()`/`git log` it live — fragile, duplicates logic `generate.py` already owns, and no other brain-map pass does a live lookup like this. I'm not guessing silently on which to pick — see Decision `recency` below. Either way, round-robin + similarity + seeded exploration ship now; recency is either added properly or explicitly deferred, never faked.

**More capable, not more passive:** turns a 906-item flood Gil would have to triage by hand into a steady, explorable 25-per-run trickle he picked himself (option 3) — the ranking/round-robin/exploration mix is exactly the judgment he spelled out, not a default dumped on him.

## Decisions

A genuine open question survives from the fit section above — not something to guess on, since it changes this PR's size materially:

```markdown
## Decisions
<!-- marvin:decisions -->
### recency: `tree-data.json` nodes have no last-modified timestamp today, so true recency ranking (as described in the relay note) can't be computed as written. How should this PR handle it?
- [ ] Extend `generate.py`'s node builders to stamp a `modified` field (file mtime / git log date where derivable, omitted where not — e.g. synthetic dashboard-tab nodes) now, in this PR, so recency ranking is real from the start
- [ ] Ship this PR with similarity + round-robin + seeded exploration only; recency contributes nothing (neutral tie-break) until a follow-up ticket adds `modified` to `generate.py`
```

Everything else below proceeds regardless of this answer — recency is one ranking input among three, and the round-robin/similarity/exploration/dedup logic doesn't depend on it.

## Earlier answers to the same question (ticket's checklist)

Checked all 5 against the actual file content (not the bare `#30` match):

1. `~/.agents/instance/docs/plans/storage-and-distribution-2026-10-06.md` (marvin-instance repo) — genuinely about this ticket: flags an orphaned, no-PR `marvin #30` worktree for review ("rescue or drop"). **Amend**: note it was later rescued and shipped as PR #1744, now mid-Decisions — no drop needed. (Cross-repo file; amendment lands as a small separate commit in `marvin-instance`, not in PR #1744's diff — noted in the PR reply, not silently skipped.)
2. `~/.agents/instance/docs/plans/ticket-triage-2026-10-07.md` (marvin-instance repo) — genuinely about this ticket: held #30 pending "Map v2," asked "are the brain-map passes (#30, #31, + decision #45) still wanted after Map v2? If not → not planned." **Amend**: "Amendment (2026-12-16): answered — Gil engaged with PR #1744's Decisions on 2026-12-14 and chose an option, confirming #30 is still wanted; not parked." Same cross-repo caveat as above.
3. `feedback-avoid-bare-numeric-ids.md` — uses `#30` only as its own illustrative example of the anti-pattern it warns against (quoting an old `dispatch-state.json` field), not a restated answer about this ticket's content. **Keep, no amendment** — say why in the reply (self-referential example, not a decision).
4. `project-marvin-voice.md` — `PR #30` there is in the **private MARVIN Voice repo** (ADR 0002, Voice window), a different numbering space entirely. **Keep, no amendment** — different repo, say so.
5. `project-veterans-day-deals-map.md` — `PR #30` there is in **G-Eskayo/portfolio-website-updater**, also a different repo/number. **Keep, no amendment** — different repo, say so.

## Tests to write first

From the owner's relay note's own "Tests this needs" list, plus the standard adversarial checklist applied to the new `select_for_run()`:

1. `test_round_robin_small_category_not_starved` — 406 project-category pairs + 10 infra-category pairs in the candidate pool; a capped run still includes infra pairs (round-robin, not just-take-the-biggest-category).
2. `test_fixed_seed_is_deterministic` — same inputs + same seed → identical 25 items across repeated calls.
3. `test_different_seed_only_changes_random_slots` — two runs, same inputs, different seeds: the round-robin+ranked portion (first `cap - random_slots` picks) is byte-identical; only the random-slot picks differ.
4. `test_dismissed_pair_never_repicked` — a finding whose computed `key` already exists in the pile (any state: `open`, `dismissed`, `done`) is excluded from the candidate pool before ranking/selection, not just skipped later by `add_many`'s own dedup.
5. `test_fewer_than_cap_returns_all_no_crash` — 10 total candidates, cap 25 → all 10 returned, no error, no attempt to force 3 random slots that don't exist.
6. `test_within_category_ranked_by_shared_words` — a category with more candidates than its round-robin quota for one pass; the pair with more shared id/desc words is picked before a lower-overlap pair in the same category (deterministic, no randomness involved).
7. `test_empty_candidate_pool` — zero gaps after filtering → `select_for_run` returns `[]`, `main()` reports 0 added, no crash (mirrors existing `test_find_gaps_empty_tree` style).
8. `test_malformed_existing_item_ignored_not_fatal` — `inbox.list_items()` returns a `problems` entry for one corrupted pile file; selection still runs using whatever keys *were* readable, no crash (dependency partially failing).
9. `test_consecutive_runs_progress_through_backlog` — run once (writes up to 25), run again immediately on the same findings set: the second run's selection excludes the first run's keys and picks different pairs, not the same 25 again (repeats/idempotency at the selection level, distinct from `inbox.add`'s own key dedup which only stops double-writes, not re-*selection*).
10. `test_wrong_permissions_surfaces_cleanly` — pile directory unwritable → existing top-level `InboxError`/`OSError` → exit 1 path (already covered by current code; add one assertion that it still fires with the new selection step in front of it).
11. *(conditional on the `recency` Decision, if "extend generate.py" is chosen)* `test_recency_breaks_ties_within_category` — two same-category candidates with equal similarity score; the one with a more-recent `modified` on both nodes ranks first.
12. *(same conditional)* `test_missing_modified_field_treated_as_oldest_not_crash` — a node with no `modified` field (e.g. a synthetic dashboard-tab node) doesn't crash recency scoring; it's treated as a neutral/oldest tie-break input, never raises.

Verify-fails-without-a-test-changing is satisfied because each behavior above (round-robin fairness, seed determinism, dedup-before-ranking, ranking tie-break, graceful degradation on too-few-candidates, corrupted-item resilience) has its own assertion tied to a specific input shape, not one end-to-end blob test.

## Task List

1. Add `select_for_run(findings, existing_keys, cap=25, random_slots=3, seed=None) -> list[Finding]` to `brain-map/scripts/category_pass.py`: filter out findings whose `to_inbox_item(f)["key"]` is in `existing_keys`; group remaining by `cat`; rank within each category by shared-word count between the two nodes' `id`+`desc` text (descending, ties broken by sorted node ids for determinism); round-robin across categories (sorted category names, one pick per active category per round) to fill `cap - random_slots` slots; fill the remaining slots via `random.Random(seed).sample()` over whatever candidates round-robin didn't pick; if total candidates ≤ `cap`, skip the random carve-out and return everything.
2. Add a small word-overlap helper (lowercase, split on non-alphanumerics, drop tokens under length 3) — no existing utility to reuse in `lib/` or `brain-map/scripts/`, confirmed by search.
3. Wire `main()`: call `inbox.list_items("brain-map-gaps")["items"]` to build `existing_keys` (ignore `problems` entries — a corrupted file just can't be excluded, it doesn't block the run); call `select_for_run()` on `find_gaps()`'s output; pass only the selected subset to `to_inbox_item`/`add_many`; update the printed summary to show total gaps found vs. this run's capped additions vs. remaining-for-later-runs count (per the chosen option's own wording).
4. Write `brain-map/scripts/test_category_pass.py` additions (the 10 unconditional tests above) first, red, then make them pass; this is additive to the existing 16 tests already in the file, which stay unchanged.
5. Resolve the `recency` Decision; if "extend `generate.py` now" is chosen, add `modified` stamping to its node builders (file mtime / git log date where a node maps to a real file; omitted for synthetic nodes) plus `test_recency_breaks_ties_within_category` / `test_missing_modified_field_treated_as_oldest_not_crash`, and fold the signal into the within-category ranking as a secondary sort key after shared-word score. If "ship without it" is chosen, skip this step and file the follow-up ticket instead.
6. Amend `~/.agents/instance/docs/plans/storage-and-distribution-2026-10-06.md` and `ticket-triage-2026-10-07.md` (separate small commit in the `marvin-instance` repo, outside PR #1744's diff) with "Amendment (2026-12-16)" notes per the earlier-answers section above.
7. Run `brain-map/scripts/test_category_pass.py`, `brain-map/scripts/test_shared_resource_pass.py`, and the full project test suite (pytest + vitest) to confirm no regression, matching the PR's existing merge-gate convention.
8. Post the PR reply on #1744 carrying `<!-- marvin:decisions-addressed -->`: name the commit, state the earlier-answers disposition (2 amended cross-repo, 3 kept with reasons), and say explicitly no new screenshots are needed (backend-only change, no UI; the existing volume-options comparison screenshots stay pinned at `marvin-instance@9f102071` as the historical record of the now-resolved decision-aid page). Carry the `recency` Decision in that reply if it wasn't pre-answered by the time this work lands.
9. Close out ticket #1774 once the reply is posted and every acceptance criterion is met.
## Amendment (2026-12-17): agents dropped

The owner chose to leave the `agents` category out of the pass, on top of the cap (option 3). `find_gaps` skips it via `SKIPPED_CATEGORIES`. On the 2026-12-17 map this takes the backlog from 906 pairs to 636. A new agent now adds nothing to the pile.
