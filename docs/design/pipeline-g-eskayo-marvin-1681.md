## North-star fit

**Reuses**: `lib/footprint.py`'s existing `ticket_footprint()`, `overlap()`, `is_ignored()`, `Footprint`, and CLI scaffolding (`_gh`, `_issue_body`, `main()`'s subparser pattern) from marvin#1677 — no new footprint math, only a new `plan` subcommand that calls the existing `overlap()` across many footprints instead of two. Reuses `lib/ticket_policy.py:parse_blocked_by()` for reading existing "Blocked by" edges (cycle/dup guard in the one-off pass) instead of re-deriving the regex that `dashboard/electron/main/relations.js:blockedByNumbers()` already owns. Reuses `lib/pr_ticket_check.py:ticket_refs()` to detect an open PR against a ticket ("unstarted" check) instead of writing a new Closes/Part-of matcher. Reuses the `## Parent` convention (`lib/ticket_claim.py`) to scope the one-off pass to one PRD's siblings. Reuses `docs/agents/decisions-format.md`'s existing Blocked-by body format (`## Blocked by` + `#N` lines) — chains are written exactly like a human-authored blocker, so every downstream reader (`board.js` column 3, `relations.js`, `ticket_policy.parse_blocked_by`) already understands them with zero changes there.

**Simplicity**: the ticket's own Files list is two files. I'm keeping it there: the one-off pass's "review before applying" gate is a plain comment + a second explicit `--apply` invocation, not a new Decisions-UI wiring — it's a one-off, human-driven operation, and the ticket's wording ("listed for review first... applied only after review") doesn't require the dashboard's button UI, just a hard stop before any edit. Building that UI would be scope creep the ticket didn't ask for.

**Cost**: the chain computation is pure, in-memory string/set work (same cost shape as `overlap()` already is) — no new GitHub calls beyond what publishing and the one-off scan already need (one `issue list` + one `pr list` for the scan, each already a single call, never N calls for N tickets).

**Leaves the user more capable**: this removes a class of conflict Gil currently discovers only after a PR fails to merge (five Workshop PRs, five WezTerm PRs in #1676's evidence) — it moves that judgment call earlier, where it's free, without taking away any judgment Gil wants to keep (the one-off pass never auto-applies).

## Design

### 1. `lib/footprint.py`: new `plan` subcommand

```
footprint.py plan [--repo owner/name]              # stdin: JSON array of {id, repo?, body} in plan order
footprint.py plan --repo owner/name --prd N         # one-off pass: scan, print proposed edges, do nothing
footprint.py plan --repo owner/name --prd N --apply # write the edges a prior run proposed, into each ticket's body
```

New pure function, unit-testable without any `gh` call:

```python
def compute_chains(slices: list[tuple[str, str, Footprint]],
                    existing: dict[str, set[str]] | None = None,
                    rules: list[dict] | None = None) -> list[tuple[str, str]]:
```
- `slices`: `(id, repo, footprint)` in plan order (the order they'll be filed in, or — for the one-off pass — issue-number order).
- Walks slices in order; for slice `i`, finds predecessors `j<i` in the **same repo** whose footprint overlaps `i`'s (via the existing `overlap()`/`is_ignored()`, so the shared ignore list still applies) — or whose footprint is `unknown` (an unknown footprint is treated as conservatively overlapping everything, per the ticket's break-it case; direction is still always "later in plan order is blocked by earlier", so it's never chained *before* a sibling).
- Groups those predecessors by connected component (union-find over edges already added) and picks only the **nearest** one per component as the blocker — this is what turns a 15-slice/one-file set into one 14-edge chain instead of 105 edges, and is exactly "a slice already blocked by another overlapping one isn't chained twice."
- `existing` (only used by the one-off pass): the real "Blocked by" graph already on the tracker (`ticket_policy.parse_blocked_by` per candidate). Before adding `(dep, blocker)`, checks whether `blocker` is already reachable **from** `dep` in `existing ∪ edges-added-so-far`; if so, skips — "A overlaps B, B already blocked by A: no new edge."
- Cross-repo pairs are filtered out before any overlap check, never chained.
- Returns only **new** edges (plan-draft call site has no `existing`, so every edge it finds is new).

CLI wiring:
- No `--prd`: read the JSON array from stdin, call `ticket_footprint()` on each `body`, run `compute_chains()`, print `{"footprints": {...}, "chains": [{"id": ..., "blocked_by": ...}, ...]}`.
- `--prd N`: `gh issue list --state open --json number,body,labels` filtered to bodies whose `## Parent` references `#N`/`owner/repo#N`; drop any with a `claimed:*` label; drop any ticket number appearing in `pr_ticket_check.ticket_refs()` of any open PR's body (already has a PR = started). Build `(id, repo, footprint)` from each survivor's real body (`ticket_footprint`, no design doc — none exists pre-build), `existing` from `ticket_policy.parse_blocked_by` per survivor, run `compute_chains()`, print the proposed edges as JSON (same shape) — **and nothing is written**.
- `--prd N --apply`: re-runs the same scan (so a since-closed/since-claimed ticket drops out on its own — never a stale write) and, for each edge still proposed, fetches the dependent's current body, inserts the blocker under its existing `## Blocked by` section (creating the section if absent, matching the template's existing "None - can start immediately" convention — replace that line rather than appending under it), skips if that `#N` is already present (idempotent re-run), and `gh issue edit --body-file`.

### 2. `skills/to-issues/SKILL.md`

- **Step 3** ("Draft vertical slices"): each drafted slice must include its `## Files` guess before step 4, not only at step 5 — the chain computation needs it earlier than it's currently produced.
- **Step 4** ("Quiz the user"): after drafting, pipe the slices (local numbering as `id`, drafted body as `body`) to `footprint.py plan` and merge its `chains` into the **Blocked by** column already shown in the breakdown table (additive to any dependency the drafting step already decided — footprint overlap never removes a manually-judged blocker).
- **Step 5** ("Publish"): when writing each slice's `## Blocked by` section, include both the manually-decided blockers and the footprint-chain edges resolved to real issue numbers (already required to publish blockers-first, in order — unchanged).
- **New step** (one-off pass recipe, run on request against an existing PRD, not part of the per-plan flow): `footprint.py plan --repo <repo> --prd <N>` → post its output as a plain review comment on the PRD issue (bin/gh, `--body-file`) → human reviews → `footprint.py plan --repo <repo> --prd <N> --apply` to write it.

### Decisions

None required. The ticket's own break-it list and the PRD's recorded decisions ("Breakdown: approved as listed", 2026-12-09) already settle the behavior; the remaining choices (nearest-predecessor-per-component chaining, unknown-as-conservative-overlap, review-via-comment-then-explicit-`--apply`) are implementation details with a single reasonable reading, not taste calls — so no `## Decisions` block.

## Tests first

All in `lib/tests/test_footprint.py` (existing file, extends it — no new test file). This tool takes no outside/public input (an internal CLI driven by `gh`-authenticated calls and the skill itself), so no Attacks list applies.

1. **Cycle**: three slices where C's existing Blocked-by graph already has `A blocked-by B`; proposing B overlaps A must add no edge (`A overlaps B, B already blocked by A`).
2. **Unknown footprint**: a slice with no `## Files` section is chained *after* an overlapping sibling that precedes it, and never chained *before* a sibling that follows it (plan-order direction always holds).
3. **15 slices, one shared file**: `compute_chains` returns exactly 14 edges forming one linear chain, not the 105 pairwise edges a naive all-pairs check would give.
4. **Cross-repo slice**: a slice in another repo sharing the same path string as a same-repo sibling gets no edge.
5. **Already blocked by an overlapping sibling, not chained twice**: slice 3 overlaps both slice 1 and slice 2 (1 and 2 already chained to each other) — slice 3 gets exactly one edge, to slice 2 (nearest), not also to slice 1.
6. **Bridging two independent overlapping clusters**: slice overlaps two siblings in two components that don't overlap each other — it gets one edge to each component's nearest tail (no cycle, no silent drop of either).
7. **Empty / no `## Files`, and a plan of all-unknown slices**: no false overlap is invented beyond the "chained after" rule above; `plan` doesn't crash on an all-unknown plan.
8. **Huge plan** (50+ slices on a mix of overlapping and disjoint files): completes, edge count stays linear in overlapping-cluster size, not quadratic in plan size.
9. **Malformed stdin to `plan`** (not JSON, missing `id`, missing `body`, duplicate `id`): fails closed with a clear error, not a silent partial result.
10. **`gh` failing** during the `--prd` scan (`issue list` or `pr list` non-zero exit): `plan --prd` raises `SystemExit` with a clear message, same pattern as `_gh()` today — never silently proposes against a stale/partial fetch.
11. **`--prd` excludes started siblings**: a candidate with a `claimed:*` label is dropped; a candidate referenced by an open PR's `Closes #N`/`Part of #N` (via `pr_ticket_check.ticket_refs`) is dropped; both via mocked `gh` output, not a live repo.
12. **`--apply` is idempotent / safe against repeats**: running `--apply` twice in a row (simulating two agents or a retry) does not duplicate the `#N` line in a ticket body, and re-scans rather than trusting a cached proposal — a ticket that got claimed or closed between propose and apply is silently dropped, never edited.
13. **`--apply` preserves a manually-written blocker**: a ticket whose `## Blocked by` already names another ticket for an unrelated (non-file) reason keeps that line when the new edge is inserted.
14. **A design-doc contradicting `## Files`** (inherited from #1677's `ticket_footprint(body, design_doc)`): the `plan` draft-mode call site doesn't pass a design doc (none exists pre-build) — test that `plan` without one still works and doesn't require it.
15. **Existing test unaffected**: `test_the_to_issues_template_has_a_files_section` and all of #1677's existing tests still pass unchanged (no regression to `overlap`/`ticket_footprint`).

## Task List

1. Add `compute_chains()` to `lib/footprint.py` (union-find over `overlap()`, nearest-predecessor-per-component, cross-repo exclusion, unknown-conservative-overlap, `existing`-graph cycle guard).
2. Add the `plan` subparser to `footprint.py main()`: stdin-JSON draft mode (no `--prd`) printing `{"footprints", "chains"}`.
3. Add `--prd N` scan mode: fetch open issues, filter by `## Parent` reference, exclude `claimed:*` and PR-referenced (via `pr_ticket_check.ticket_refs`) candidates, build footprints + `existing` (via `ticket_policy.parse_blocked_by`), run `compute_chains()`, print proposed edges — no writes.
4. Add `--apply`: re-scan, write each still-valid proposed edge into its dependent ticket's `## Blocked by` section via `gh issue edit --body-file` (idempotent insert, preserves existing blockers).
5. Write the tests in the list above in `lib/tests/test_footprint.py`.
6. Update `skills/to-issues/SKILL.md`: move the `## Files` guess earlier (step 3), run `footprint.py plan` before presenting the breakdown (step 4) and fold its chains into the shown Blocked-by column, carry them into the published body (step 5), and document the one-off-pass recipe (`plan --prd N` → review comment → `plan --prd N --apply`) as a new step.
7. Run the full `lib/tests/test_footprint.py` suite (and the existing `to-issues` template test) green before calling this done.