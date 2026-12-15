## North-star fit

- **Reuses:** `lib/footprint.py`'s existing `ticket_footprint()`, `overlap()`, `is_ignored()` and the shared `config/footprint-ignore.json`/`generated_paths.rules_for` (marvin#1677, already merged) for every file-overlap judgment — no new parsing of `## Files`, no new ignore list. Reuses `lib/ticket_policy.py:parse_blocked_by`/`open_blockers` as the one way the pipeline already reads "Blocked by" (`dashboard/electron/main/relations.js:50-57` mirrors it in JS) — new code only ever *writes* text those readers already understand, never a parallel mechanism. Reuses `lib/migrate_ticket_stages.py`'s dry-run-by-default/`--apply`-second CLI shape (`lib/migrate_ticket_stages.py:5,48-61`) for the one-off pass, and `lib/pr_shots.py:146`'s `gh issue edit --body-file <tmp>` pattern for the one write path. `dashboard/webhook-server/merge_order.js:19,283`'s documented "base before what's built on it (topological), then existing order" is the house style this mirrors for files instead of PR stacks, though it's JS/PR-shaped and not directly callable from Python.
- **Simplest sufficient approach:** one pure function (`chain_edges`) shared by both call sites (fresh-plan chaining at publish time, and the one-off backfill over an existing PRD's open siblings) rather than two separate algorithms. Connected-component chaining (one linear chain per overlapping cluster) instead of all-pairs comparison is what keeps 15 slices on one file to 14 edges, not 105.
- **Cost:** a few ms of local string/set work per plan (same order of work #1677 already measured as "cheap check before building"); the one-off pass makes exactly one `gh issue list` + N `gh issue edit` calls (N = edges actually added), not one call per pair.
- **Phone-OS / capability:** this is backend planning hygiene — invisible to the end user, but it removes a recurring failure mode (siblings merging into each other's conflicts) that currently costs Gil manual review/rebuild time; it leaves him reviewing fewer broken PRs, not doing less thinking — a tool, not a crutch.
- **Ticket's own stated fit** ("Reuses the Footprint module and the existing Blocked-by relation the board already reads") checks out exactly against the code as it stands; no correction needed.

## Existing code already satisfying part of this ticket

`skills/to-issues/SKILL.md` already has the `## Files` section in its template (step 5, lines 89-91) and the `## Blocked by` section (lines 130-134), both shipped by #1677. What's missing is: (a) the overlap *check* and auto-chaining logic itself (`lib/footprint.py` has no `plan`/`chain` subcommand today — only `ticket`, `pr`, `overlap`), (b) an instruction in SKILL.md step 4 to run it and show the result before the user approves, and (c) the one-off backfill script. Nothing to reuse-and-stop-here; the gap is real.

## Design

**1. `lib/footprint.py`: new pure function `chain_edges`**

```
chain_edges(footprints: list[Footprint], existing: dict[int, set[int]] | None = None, rules=None) -> list[tuple[int, int]]
```
Takes footprints in plan order (0-based index = plan position), `existing` = any already-known blocked-by edges (index→set of indices) so the one-off pass can skip/guard against what's already written. Returns `(blocked_idx, blocker_idx)` pairs.

- Build an overlap adjacency among indices with *known* (non-`unknown`) footprints: `i < j` and `overlap(footprints[i], footprints[j], rules)` non-empty.
- Group into connected components (union-find over that adjacency).
- Within each component, sort by plan order and emit one linear chain: index `k+1` blocked-by index `k`. This is what keeps one 15-way file cluster to 14 edges, and is why a slice "already blocked by another overlapping one isn't chained twice" (it's blocked by exactly one predecessor, not every overlapping sibling).
- Each `unknown`-footprint slice gets one edge from the **last-by-plan-order member of every component that has at least one member**, i.e. it's conservatively scheduled after every identified overlapping cluster in the plan — but an unknown slice is *never* used as the blocker side of any edge (it only ever appears as `blocked_idx`). This is the literal reading of "chained after any overlapping sibling, never before it."
- Before accepting any edge `(b, k)`, check reachability in `existing ∪ accepted-so-far`: if `k` is already reachable *from* `b`, adding `b→k` would close a cycle — skip it. This guards the one-off pass (which may see hand-written "Blocked by" text in either direction already) even though fresh-plan chaining can't produce a cycle on its own (edges only ever point from later plan-position to earlier, or from unknown to known-tail).
- Cross-repo: never computed by this function at all — the caller partitions slices by target repo first and calls `chain_edges` once per repo group, so a slice in another repo is structurally excluded, not filtered after the fact.

**2. `lib/footprint.py`: new CLI subcommand `plan`**

`footprint.py plan --repo R` reads a JSON array from stdin, one object per drafted slice in plan order: `{"files": "<## Files section text>", "repo": "owner/name"|null}` (repo defaults to `--repo`). For each, runs the existing `_paths_from_lines`/`ticket_footprint`-style parse (reusing the parser, not duplicating it — refactor `ticket_footprint` so it can take the section text directly as well as a full ticket body, since at plan time there is no full ticket body yet, just the drafted `## Files` text). Partitions by repo, calls `chain_edges` per group, prints JSON: `[{"blocked": i, "blocker": j, "shared": [...]}]` plus each slice's own `{paths, unknown}` for display. Used by the `to-issues` skill at step 4, before presenting the breakdown — index-based so the skill maps edges back to slice titles (no issue numbers exist yet).

**3. `lib/footprint.py` + `lib/ticket_policy.py`: new CLI subcommand `chain` (one-off pass)**

`footprint.py chain --prd <n> --repo R [--apply]`:
1. `gh issue list -R R --state open --json number,body,labels`.
2. Keep issues whose body's `## Parent` section references PRD `n` — new `ticket_policy.parent_number(body) -> int | None`, a regex parser parallel to `parse_blocked_by` (same file, same style — matches `#1676` or `owner/repo#1676` after a `## Parent` heading or inline "PRD #1676"). A ticket with no `## Parent` section or prose instead of a reference is simply excluded.
3. Keep only **unstarted** issues: `ticket_policy.claim_of(issue) is None` (reuses the existing claim reader — the same test `dashboard/electron/main/board.js:138-147` uses to put a claimed ticket in the "progress" column).
4. Sort by issue number ascending (creation order, used as the plan-order proxy since the original drafted order isn't recoverable from GitHub) and run `ticket_footprint` per issue body, then `chain_edges`, passing `existing = {idx: parse_blocked_by(body)}` mapped through the same index scheme, so edges already present are skipped and cycles against hand-written edges are caught.
5. **Dry run by default:** print each proposed edge as `#<blocked> blocked by #<blocker> (shared: <paths>)`. **`--apply`:** for each proposed edge, re-fetch the blocked issue's current body immediately before writing (guards against a hand-edit or a claim landing between listing and applying — re-check `claim_of` too and skip with a note if it started in the meantime), splice a `- #<blocker>` line into its `## Blocked by` section (replacing the "None - can start immediately" placeholder if that's all that's there), and `gh issue edit <n> --body-file <tmp>` (the `pr_shots.py` pattern). Never touches any other section, so it can never accidentally introduce an unparseable `## Decisions`-style heading. Runs idempotently: a second pass sees the edge already in `parse_blocked_by` and proposes nothing new.

**4. `skills/to-issues/SKILL.md`**

- Step 3→4: after drafting slices (with `## Files` filled per slice), pipe them to `~/.agents/venv/bin/python ~/.agents/lib/footprint.py plan --repo <repo>` and merge the returned edges into each slice's "Blocked by" display line before presenting the breakdown (step 4's bullet list already shows "Blocked by" per slice — extend it to include the auto-detected chains, merged with any already identified for other reasons, deduplicated).
- Step 4's user questions gain one line: computed file-overlap chains are shown as such (e.g. "Blocked by: #2 (shares `dashboard/src/components/WorkshopTab.jsx`)") so the user can see *why*, not just *that*.
- Step 5: no change needed beyond what's there — "Publish issues in dependency order... so you can reference real issue identifiers" already covers writing the real `#N` once blockers are published first; the computed chains are just more entries feeding that same step.

**5. `CONTEXT.md`**

One short bullet under the ticket-pipeline section documenting: planning-time chaining exists, where (`lib/footprint.py chain_edges`, `to-issues` step 4), and that it's a one-off backfill for existing PRDs, not a recurring job — so a future reader doesn't go looking for a cron trigger that doesn't exist.

## Decisions

None needed. The two judgment calls in this ticket (how "chained after, never before" composes with connected components; using issue-number order as the plan-order proxy for already-published siblings) are mechanical, testable implementation details, not subjective choices — I've made the call above and written tests that pin the behavior down, per the "make the most reasonable call yourself and note it" instruction.

## Tests (written first)

From #1681's own "How we'll try to break it":
1. A overlaps B, B already blocked by A (existing edge) → no new reverse edge; no cycle.
2. An unknown-footprint slice is chained after an overlapping sibling's component tail, and never appears as a `blocker_idx` anywhere in the output.
3. 15 slices all touching one file → exactly 14 edges (one linear chain), not 105.
4. A slice targeting a different repo never appears in the same `chain_edges` call as this repo's slices (repo partitioning test).

Additional misuse, not in the ticket's list:
5. Empty plan (0 slices) and a single-slice plan → `[]`, no crash.
6. A plan where every slice's Files text is the literal placeholder prose ("the scan and the workshop feed") → all resolve `unknown`, zero components exist, zero edges (never "everything overlaps everything").
7. A plan of ~100 slices with several independent overlap clusters → completes well under a second; edge count stays linear per cluster.
8. Two slices overlapping only on `package-lock.json`/`VERSION` → no edge (reuses `is_ignored`/the shared ignore list end-to-end through `chain_edges`, not just `overlap()` in isolation).
9. `gh issue list` failing (network/API error) in the one-off pass → prints an error, proposes nothing, applies nothing (fails closed).
10. `--apply`: the blocked issue's body changed (a hand-edit, or it got claimed) between listing and writing → re-check immediately before write; skip and note rather than clobber.
11. A ticket with no `## Parent` section, or prose instead of a number, under a PRD scan → excluded from that PRD's sibling set.
12. An existing `## Blocked by` section names a *closed* ticket not in the scanned open set → treated as external for reachability purposes, never crashes the cycle check.
13. Running `footprint.py chain --prd N --apply` twice → second run proposes zero new edges, no duplicate lines, no duplicate comment.
14. The generated body edit never introduces a line matching a Decisions-style heading (`## Decisions`/`## Choose`/`## Open questions`) — asserts `bin/gh`'s `DECISIONS_NOT_ASKABLE` rule can never be tripped by this code path.
15. A glob matching everything (`**`) inside one slice's Files text, mid-plan → that slice resolves `unknown` (not "touches everything"), confirming #1677's guarantee holds through the new `plan`/`chain` commands too.
16. `footprint.py plan` CLI: malformed stdin (not JSON, missing `files` key, non-string) → refuses cleanly (`SystemExit`), consistent with the existing CLI's ref-validation test (`test_the_cli_refuses_a_bad_ref`).

## Task List

1. Refactor `ticket_footprint` in `lib/footprint.py` so the Files-section parsing (`_paths_from_lines`) is callable directly on a section's raw text (for `plan`, which has no full ticket body yet), without changing existing `ticket_footprint(body, design_doc)` behavior or its tests.
2. Write `lib/tests/test_footprint.py` additions for `chain_edges` (tests 1-8, 15 above) against a new pure function `chain_edges(footprints, existing=None, rules=None) -> list[tuple[int, int]]`.
3. Implement `chain_edges` in `lib/footprint.py`: connected-component grouping on known-footprint overlap, linear chain per component, unknown-footprint slices attached after every component's tail only, cycle guard via reachability over `existing ∪ accepted`.
4. Add the `plan` CLI subcommand to `lib/footprint.py` (stdin JSON in, repo-partitioned, prints edges + per-slice footprints); add test 16 and a CLI-level test mirroring the existing `test_the_cli_prints_json_for_overlap` style.
5. Add `ticket_policy.parent_number(body) -> int | None` in `lib/ticket_policy.py`, parallel in style to `parse_blocked_by`; add `lib/tests/test_ticket_policy.py` cases including test 11.
6. Add the `chain --prd <n> [--apply]` CLI subcommand to `lib/footprint.py`: list → filter by `parent_number` + `claim_of` unstarted → footprint each → `chain_edges` with `existing` from `parse_blocked_by` → dry-run print; `--apply` path writes via `gh issue edit --body-file` (temp file, `pr_shots.py` pattern), re-checking body/claim immediately before write. Covers tests 9, 10, 12, 13, 14.
7. Update `skills/to-issues/SKILL.md` steps 3-4: invoke `footprint.py plan` after drafting slices, merge computed chains into the breakdown's "Blocked by" display before quizzing the user.
8. Add/extend a SKILL.md-text assertion test (alongside the existing `test_the_to_issues_template_has_a_files_section`) confirming step 4's instructions mention running the footprint plan check.
9. Add one `CONTEXT.md` bullet documenting planning-time chaining and that the PRD-sibling pass is one-off, not scheduled.