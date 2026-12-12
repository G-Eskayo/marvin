## North-star fit

Reuses `lib/footprint.py` (marvin#1677, closed) — `ticket_footprint()`, `pr_footprint()`, `overlap()`, `Footprint` — as the only source of "which files does this slice/ticket touch," and `lib/ticket_policy.parse_blocked_by()` for reading existing `## Blocked by` edges (cycle/duplicate guard) and `is_parent_prd()` for finding a PRD's children. `to-issues`' own existing publish ordering ("Publish issues in dependency order (blockers first) so you can reference real issue identifiers in the 'Blocked by' field," `skills/to-issues/SKILL.md`) already assumes blocker order is known before publish — this ticket just makes that computation deterministic instead of left to the drafting model's judgement. The ticket's own `## Files` says only `skills/to-issues/SKILL.md` and `lib/footprint.py` change; I found nothing else to touch (checked `lib/ticket_claim.py`, `lib/ticket_pipeline.py`, `dashboard/electron/main/board.js`'s `deriveColumn`/`openDependencies` — none of these need edits, since chaining happens at plan/publish time and at a one-off review time, not in the pipeline's own scan).

North star 1: a wrong "Blocked by" chain costs nothing (it's text in a ticket body, caught in the step-4/review-first confirm); a real merge conflict after 24 of ~60 PRs collided (PRD #1676's own numbers) costs rebuilds. North star 4: this is the plan-time half of a reusable conflict-prevention primitive (`footprint.py`) the pickup-time sibling (marvin#1682, still open, *not yet built* — confirmed no `lib/footprint.py`/`SKILL.md` collision with it) will also lean on. Leaves the user (owner) more capable: it removes a manual judgement call during drafting/review, but the chain is *shown* for approval before publish and the one-off pass is *listed for review* before any existing ticket is edited — the owner still decides, just without having to spot file collisions by eye.

No new store, no new service: `chain()` is a pure function computed on demand from bodies already fetched by `footprint.py`'s existing gh calls.

## Design

**`lib/footprint.py`** — add one pure function and one CLI subcommand, no new network calls:

```python
def chain(items: list[tuple[Any, str, Footprint]],
          existing: dict[Any, set] | None = None,
          rules: list[dict] | None = None) -> list[tuple[Any, Any]]:
    """items already in plan/publish order: (id, repo, footprint). Returns new (blocked_id, blocker_id) edges.
    existing: id -> set of ids it already states as a blocker (parsed, open or closed) -- never re-added, and
    guarded against so no edge reverses one of them into a cycle."""
```

Rules (each maps directly to a test below):
- Only consider pairs with the **same repo** — cross-repo pairs are never compared at all.
- For each item `i`, scan backwards over earlier items `j` (nearest first) in the given order. The first `j` such that `i` and `j` "interact" (see below) becomes `i`'s one new blocker; stop scanning once found. This is what turns 15 mutually-overlapping slices into one 14-edge chain instead of a C(15,2) mesh, and is also "a slice already blocked by another overlapping one isn't chained twice."
- "Interact": `overlap(i.footprint, j.footprint, rules)` is non-empty, **or** `i.footprint.unknown` is true (an unknown-files slice is assumed to be able to touch anything, so it's conservatively chained after its nearest predecessor — never the reverse, since the scan only ever looks backward, so an unknown slice can never become another slice's blocker by this rule).
- Before adding edge `(i, j)`: skip it if `j` is already reachable from `i` via `existing` (transitive closure, both directions considered since `existing` may itself be incomplete/manual) — this is the cycle guard ("A overlaps B, B is already blocked by A: no new edge"). Also skip if `(i, j)` is already in `existing[i]`.
- Never touches or removes anything in `existing` — additions only.

CLI: `footprint.py chain --prd <n> [--repo ...]` — the one-off-pass entry point. Finds open issues whose `## Parent` section references `PRD #<n>` (via `gh issue list --search "PRD #<n> in:body"`, same pattern already used above to read #1681's own siblings), filters to **unstarted** (no `claimed:*` label — the same test `ticket_claim.py`'s `_default_list_unclaimed_ready` already uses, so "unstarted" means the same thing here as everywhere else in the pipeline), builds `(number, repo, ticket_footprint(body))` ordered by issue number, computes `existing` via `ticket_policy.parse_blocked_by` on each body, and prints the proposed new edges as JSON (`[{"blocked": n, "blocker": m}, ...]`). **It never calls `gh issue edit`** — applying is a reviewed, separate step the skill documents (plain `gh issue edit --body` append, the same primitive `ticket_claim.py`/triage already use for mutations), matching "applies only after review."

**`skills/to-issues/SKILL.md`** — two additions to the existing numbered process:
1. Between step 3 (draft slices) and step 4 (quiz user): after every slice has a `## Files` entry, run `footprint.py`'s `chain()` over the drafted slices in plan order (in-process — the drafts aren't on GitHub yet, so this calls `ticket_footprint`/`chain` directly on slice titles+bodies, not the CLI, since the CLI only resolves `ticket:<n>`/`pr:<n>` refs that require a published issue number) and write the resulting edges into each slice's `## Blocked by` field, referencing the *other slice's title* (no number exists yet). Step 4's existing "Blocked by" column in the presented breakdown now shows these computed chains, not just human judgement.
2. Step 5 already says "Publish issues in dependency order (blockers first)" — add one sentence: that order *is* the chain from step 3.5, topologically sorted, and each slice's `## Blocked by` is rewritten from title-reference to the real issue number as each earlier one publishes.
3. A new documented step ("One-off pass: chain existing PRD siblings") describing the on-demand (never scheduled — "one-off" in the ticket's own words) procedure: run `footprint.py chain --prd <n>`, present the proposed edges for approval exactly like step 4's breakdown, and only on explicit approval, edit each affected ticket's `## Blocked by` section via `gh issue edit --body`.

**`CONTEXT.md`** (ticket's own Docs line: "merge queue, ticket pipeline") — one short entry under the existing decision-log style (near the "Merge queue" section) once built, naming the new `chain()` rule and that `to-issues` now computes "Blocked by" instead of guessing it.

No Decisions section: every open question above (unknown-handling direction, one-off pass being on-demand not scheduled, applying via plain `gh issue edit` rather than new tooling) is already answered by the ticket's own "How we'll try to break it" bullets or by the existing publish-order sentence in `SKILL.md` — nothing here needs the owner's judgement call.

## Tests (written first)

In `lib/tests/test_footprint.py`, following the file's existing style (`fp.Footprint(...)` fixtures, parametrize where the ticket gives a list):

1. `test_a_cycle_is_never_created` — A, B, C in order, C overlaps B, B already states `Blocked by #A` (via `existing`); chaining C must not also reverse A→B or create B→A.
2. `test_an_unknown_footprint_slice_is_chained_after_its_nearest_sibling_never_before_it` — slice 2 unknown, slice 1 and slice 3 both known with no file overlap to slice 2's (none, since unknown has no paths); assert slice 2 is blocked-by slice 1 (nearest predecessor, conservative), and slice 1 and slice 3 are never blocked-by slice 2.
3. `test_fifteen_slices_on_one_file_make_one_chain_not_a_mesh` — 15 items all touching `lib/hotspot.py`; assert exactly 14 edges, each `(i, i-1)`.
4. `test_a_slice_in_another_repo_is_never_chained` — same file, different `repo` value; assert no edge.
5. `test_no_items_or_one_item_produces_no_edges` (empty-input / single-item misuse).
6. `test_a_slice_already_blocked_by_an_overlapping_one_is_not_chained_twice` — A, B, C each overlapping A; B blocked-by A already in `existing`; C must get exactly one new edge (to B, its nearest overlapping predecessor), never also to A.
7. `test_refused_or_malformed_paths_never_create_an_overlap` — a slice whose only "overlap" is a refused path (`../outside.py`) does not chain.
8. `test_chain_never_removes_or_reorders_existing_edges` — `existing` already has a human-added edge that no longer overlaps in files; `chain()`'s output never references removing it (only additions are returned).
9. `test_the_one_off_pass_cli_lists_only_prd_siblings_that_are_unstarted` (CLI, monkeypatched `gh` list) — issues with a `claimed:*` label or not referencing the given PRD are excluded.
10. `test_the_one_off_pass_cli_is_idempotent` — running it twice over the same (unchanged) data proposes the same edges each time, and running it after the proposed edges are already reflected in bodies (`existing`) proposes zero.
11. `test_the_one_off_pass_cli_fails_closed_when_gh_fails` (dependency failing) — monkeypatched `gh` raising `SystemExit`/non-zero; assert no edges are printed/applied, the CLI surfaces the error (reusing `footprint.py`'s existing `_gh` pattern of raising `SystemExit` on a non-zero `gh` call, same as `_resolve`'s existing behavior).
12. `test_chain_order_is_explicit_not_input_order` — items passed in shuffled order but each carrying its true plan-order position; assert the same edges result regardless of list order (guards against "concurrency/wrong order": two Macs listing issues in different API-returned orders must not change the outcome).

In `skills/to-issues/SKILL.md`'s own template test (extends existing `test_the_to_issues_template_has_a_files_section` style in `test_footprint.py`):

13. `test_the_to_issues_skill_documents_the_one_off_pass` — the one-off-pass process text and the `chain`/`footprint.py chain --prd` reference are present in `SKILL.md`.

## Task List

1. Write the 13 tests above in `lib/tests/test_footprint.py` (red).
2. Add `chain()` to `lib/footprint.py`: nearest-predecessor backward scan, same-repo filter, unknown-conservative rule, transitive cycle guard against `existing`.
3. Add the `chain --prd <n> [--repo ...]` CLI subcommand to `lib/footprint.py`: fetch open PRD-sibling issues via `gh issue list --search`, filter unstarted (`claimed:*` label absent), build ordered `(number, repo, Footprint)` + `existing` from `ticket_policy.parse_blocked_by`, print proposed edges as JSON, fail closed (raise) on a `gh` failure.
4. Run tests to green; refactor for clarity without changing behavior (verify: no test should need to change for step 2/3 code to pass).
5. Update `skills/to-issues/SKILL.md`: insert the plan-time chaining step (3.5) between drafting and quizzing, update step 4's breakdown description to show chains, extend step 5's publish-order sentence, and add the one-off-pass process step with the review-then-apply instruction.
6. Add `test_the_to_issues_skill_documents_the_one_off_pass` content check (if not already covered in step 1) and confirm it passes against the updated `SKILL.md`.
7. Add the short `CONTEXT.md` entry (near "Merge queue") documenting the new chaining rule and that `to-issues` now computes "Blocked by" deterministically.
8. Run the full `lib/tests/` suite (not just `test_footprint.py`) to confirm no regression, per the full-suite-before-hand-merge convention.