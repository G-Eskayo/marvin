Confirmed by research: consolidating into one `plan` subcommand (matching the ticket's literal "`lib/footprint.py` (plan command)," singular) rather than the two separate subcommands I'd sketched. Revising the plan accordingly.

## North-star fit (revised)

Reuses `lib/footprint.py`'s `Footprint`, `ticket_footprint()`, `overlap()`, ignore-list/`generated_paths.rules_for`, and `_gh()`/`_issue_body()`; `lib/ticket_policy.py::parse_blocked_by()` and `claim_of()` for reading existing edges and claim state instead of re-deriving them; the dry-run-by-default/`--apply` CLI shape already established by `lib/migrate_ticket_stages.py`; and `to-issues`' existing "publish in dependency order, reference real identifiers" mechanism. One pure function, `chain_plan()`, serves both call sites — no new file, no new store, one edge per newly-joined slice (N slices on one file cost N-1 edges). The stdin mode (`to-issues`'s own use) makes zero `gh`/network calls. The one-off sweep calls `gh` only to read/write real issues, once per PRD, and writes only under `--apply`.

## Decisions

None — same conclusion as before. Design calls made directly from the ticket's own text and existing convention: unknown-footprint wildcard is a chaining-only rule, kept separate from `overlap()`'s own "`**` is unknown, never silently overlapping" guarantee (#1677); "unstarted" = open and `ticket_policy.claim_of is None`; a PRD's siblings = open issues whose `## Parent` section contains `#<prd>`; plan order for real tickets = ascending issue number (to-issues already publishes blockers first).

## Tests first (`lib/tests/test_footprint.py`)

Ticket's break-cases:
1. Two slices sharing a file chain in plan order.
2. A third slice overlapping both A and B (already chained) chains only to B (the tail), not a second edge to A.
3. 15 slices on one file → 14 edges, one chain.
4. A pair already chained (existing_edges seeded) proposes no new edge — literal cycle-guard case.
5. Unknown-footprint slice chains after an overlapping sibling in both orderings (unknown first, unknown second) — direction always follows plan order, never before.
6. Two unknown slices chain to each other too.
7. A slice in another repo is never chained, even with an identical path.

Acceptance-criteria coverage:
8. General invariant: the blocker always precedes the blocked item in plan order.
9. Two independent overlap clusters in one plan stay separate chains.
10. `plan` CLI stdin mode prints chains as JSON with the shared paths as the reason.
11. Stdin mode makes no `gh` calls (monkeypatch `_gh`/`_prd_siblings` to raise if invoked).
12. `--prd` mode lists open, unstarted siblings only (excludes a claimed sibling and a closed one).
13. `--prd` mode is dry-run by default — `_issue_edit` never called without `--apply`.
14. `--prd --apply` calls `_issue_edit` with the correctly merged body.
15. `--prd` mode skips a sibling already chained by hand (seeded via `parse_blocked_by`).
16. `_insert_blocked_by` replaces the "None - can start immediately" placeholder.
17. `_insert_blocked_by` appends a bullet to an existing populated section.
18. `_insert_blocked_by` creates the `## Blocked by` section when a legacy ticket lacks one.

Misuse not named by the ticket:
19. Empty plan → no chains, no crash.
20. Malformed stdin JSON → refused cleanly, no traceback.
21. Duplicate slice ids in one plan → refused (a drafting mistake).
22. `gh` listing failure in `--prd` mode (dependency failure) → exits cleanly, no partial state.
23. Re-running `--prd --apply` after a prior apply is idempotent (reads edited bodies back, proposes zero new edits) — repeats/concurrency case against real state, not just an in-memory scenario.
24. A drafted slice's glob matching everything (`**`) is `unknown`, not silently treated as overlapping every sibling — confirms the planning-layer wildcard rule is deliberate and distinct from `overlap()`'s own `**`-handling guard (#1677's existing test).
25. `--apply` where `gh issue edit` is refused for one sibling (permissions/token scope) reports that failure and continues the rest of the batch rather than aborting.

## Task List

1. Add `chain_plan(items, existing_edges=None, rules=None)` to `lib/footprint.py`: processes `(id, repo, Footprint)` triples in given order, unions same-repo overlapping (or unknown-wildcard) items into clusters via a per-cluster tail pointer, returns one new edge (`{blocked_by, shared_paths}`) per newly-joined item, skipping any pair already connected in `existing_edges`.
2. Add `_insert_blocked_by(body, blocker_ref, reason)` to `lib/footprint.py`: replaces the "None" placeholder, appends to an existing section, or creates the section.
3. Add stdin mode to a single `plan` CLI subcommand: reads a JSON array of `{id, repo, files_section, existing_blocked_by?}`, parses each with the existing `_paths_from_lines`/`ticket_footprint` machinery, runs `chain_plan`, prints JSON edges — no `gh` calls.
4. Add `--prd <n> [--apply]` to the same `plan` subcommand: a new mockable `_prd_siblings(repo, n)` lists open issues with `## Parent` referencing `#n`, filtered to `ticket_policy.claim_of is None`; builds `existing_edges` from `parse_blocked_by` on each body; runs `chain_plan`; prints proposed chains; `--apply` re-fetches each target's live state and calls a new mockable `_issue_edit(repo, n, body)` via `bin/gh issue edit --body-file` (never inline heredoc), reporting rather than aborting on a per-ticket `gh` failure.
5. Write all tests above first (red), then implement to green.
6. Update `skills/to-issues/SKILL.md`: insert a step between drafting (3) and quizzing (4) that pipes drafted slices through `footprint.py plan` (stdin mode), merging returned edges into each slice's Blocked-by list with the shared-files reason, labelled distinctly from hand-authored dependencies; note in step 4 that the breakdown shows both; note in step 5 that footprint-derived edges are rendered into the real `## Blocked by` section alongside hand-authored ones when publishing in dependency order.
7. Run `footprint.py plan --prd 1676` (dry run only) against the PRD's current siblings as part of verifying this ticket; leave `--apply` for a reviewed follow-up.
8. `CONTEXT.md`: short note under the ticket-pipeline section describing plan-time chaining and the `--prd` sweep.
9. Run the full `lib/tests/test_footprint.py` suite plus the full repo test suite before treating this as done (per "full suites before a hand-merge").