## North-star fit

- **Reuses `timelineBySeverity`** (`docs/design/714-health-graph/health_graph_view.js`) for the per-module grouping instead of inventing a second ranking algorithm — this *is* "bring C's logic into B" done by composition, not duplication. `groupByModule` will call it once for the whole module list's tier/tie-break key and once per module for the open-module check grouping the owner asked for.
- **Reuses `bin/pr-shots` / `lib/pr_shots.py`** (marvin#735, already wired into this repo) to pin the retaken screenshots to the PR by commit SHA — no new screenshot-posting code.
- **Reuses the sibling scaffold shape** (`docs/design/847-health-card/`, `docs/design/864-projects-shipped/`: `README.md` + `index.html` + logic file + `sample_data.js` + `shoot.mjs`, no `PR_BODY.md`/`IMPLEMENTATION_SUMMARY.md`). Those two extra files are non-standard, specific to this one build, and already stale once A/C are gone — checked against the owner's decision comment, which literally says "The prototype README goes too," so I'm deleting `README.md` and, to match the established pattern, `PR_BODY.md` and `IMPLEMENTATION_SUMMARY.md` too (confirmed nothing else references any of the three — `git grep 714-health-graph` outside this directory is empty).
- **Reuses `getEmptyState()`** for the new "module with 0 checks" named state in the counts-line formatter, rather than inventing a second empty-state shape.
- **Simplest sufficient approach**: a tier/tie-break sort wrapped around the existing severity-bucketing function, plus one small formatter, rather than a new drill-down/data model. Net effect is a *smaller* surface than today: deleting 5 Direction-A-only pure functions, 3 Direction-A-only fixtures, the `DIRECTIONS` export, 3 docs, and shrinking the screenshot matrix from 68 shots to 8 — while adding ~2 constants + 2 small functions.
- **Resource cost**: pure client-side mock-up, no runtime/infra cost either way; the saving is in code and doc surface area (less to review, less to keep honest later).
- **Capability**: this PR has been sitting as a "waiting on MARVIN" owner-decisions follow-up since 2026-12-14 (`docs/agents/decisions-format.md`'s 4-hour grace mechanism, which is why #1769 exists). Finishing it unblocks a later ticket to build the real dashboard health graph, which is what actually raises Gil's ability to see system health (north star 3). No argument from the north stars against doing this.

No owner decision is needed here — PR #1735's comment already recorded the one choice that mattered (B, with C's logic mixed in). Everything below (which extra docs to drop, the exact tie-break key) is an implementation detail I resolved by reusing the established pattern, not something ambiguous enough to bounce back.

## Tests to write first (`dashboard/test/health_graph_view.test.js`)

New/updated `describe('direction B: a tree by module...')` block (replaces the current 2-test block, whose existing assertion on alphabetical-only ordering is exactly the behavior being changed):

1. A module with a failure sorts above a module with none, even when the clean module is newer (proves tier beats recency — ticket's criterion #1, literally).
2. Within the same tier, the module with the more recent event in that tier sorts first (two Failed modules, different failure timestamps).
3. Ties at identical timestamps break by module name, and the result is identical regardless of input node order (feeds the same nodes shuffled two ways) — covers "two modules with identical timestamps: a stable order across reloads."
4. A module whose checks are all stale (or unmonitored) sits in the last group, even with other Fine/Needs-a-look modules present — ticket's criterion #2.
5. Full tier order end-to-end: four modules, one per tier (Failed, Needs a look, Fine, Stale-or-unmonitored), asserts exact resulting order.
6. An open module's own checks come back pre-grouped the same way as the top level (`m.groups`), newest failure first within the red group.
7. Malformed node (no `checked_at`, no `id`) lands in the `(no id)` module's "other" bucket without throwing.
8. `groupByModule(null)` / `groupByModule(undefined)` → `[]`, no throw (misuse case).
9. `groupByModule([])` → `[]` (keep existing test).
10. hundreds-of-nodes fixture: every node is accounted for across all modules' `groups` (none dropped, none duplicated), and it doesn't throw — covers "every module still opens" at the logic layer.

New `describe('module counts line')` block for the new `moduleCountsLine` export:

11. Three non-zero groups render as `"2 failed · 1 needs a look · 14 fine"` — the owner's literal example.
12. A group with zero failures never includes the word "failed" (criterion #3 — the `clusterSummary` discipline, carried over).
13. Empty/undefined groups input → the named empty state (`getEmptyState().message`), not a blank string or a throw — covers "1 module with 0 checks."
14. A caller passing a group with an empty `nodes` array directly (misuse, bypassing the only real caller's guarantee) is skipped, not rendered as "0 x" — defensive, since nothing guarantees callers always go through `timelineBySeverity`.

New `describe('no A or C layout code remains')` block (makes the removal criterion a real, breakable check rather than a one-time manual scrub):

15. `clusterNodes`, `rollupAllRed`, `getClusterRepresentativeState`, `groupRepeatedFailures`, `clusterSummary`, `DIRECTIONS` are no longer exported from `health_graph_view.js` / `sample_data.js`.
16. `index.html`'s source contains no `direction=`, `renderAllStates`, `renderClusteredView`, `renderTimeline`, or `DIRECTIONS` references.
17. `sample_data.js`'s `FIXTURES` no longer has `all-red`, `narrow-boundary`, or `repeat-failures` keys.

Existing tests kept as-is (untouched logic): state classification, empty state, malformed-record fallback, missing-data-sources, staleness gradient, narrow width, drill-down levels, scope boundary, levels 2/3 never invent a node, colour-blind safety (now over 6 `STATE_STYLE` entries instead of 7 — the test doesn't hardcode a count, so it still passes).
Existing tests removed (their subject is deleted): "clustering," "cluster representative state," "all-red rollup," "repeat failure grouping," "cluster card wording says what the cluster holds."

## Decisions

None needed — the owner already made the one real choice (B, with C's logic mixed in, PR #1735 comment, 2026-12-14). Everything else in this plan is an implementation call justified by reuse of the existing pattern, not a fork the owner needs to pick between.

## Task List

1. `health_graph_view.js`: add exported `STATE_GROUP_ORDER` / `STATE_GROUP_LABEL` constants; refactor `timelineBySeverity` to use `STATE_GROUP_ORDER` instead of its inline array (no behavior change).
2. `health_graph_view.js`: rewrite `groupByModule` to sort modules by tier (via each module's own `timelineBySeverity` result) → newest-in-top-tier → module name, returning `{ module, nodes, groups }`.
3. `health_graph_view.js`: add exported `moduleCountsLine(groups)`, built on the existing `getEmptyState()`.
4. `health_graph_view.js`: delete `clusterNodes`, `rollupAllRed`, `getClusterRepresentativeState`, `groupRepeatedFailures`, `clusterSummary`, the now-unused `failedIn` helper, and `STATE.REPEAT_FAILURE_GROUPED_BY_CAUSE` + its `STATE_STYLE` entry.
5. `dashboard/test/health_graph_view.test.js`: write the 17 new/updated tests above (red first), delete the 5 obsolete `describe` blocks for the removed functions, confirm green.
6. `sample_data.js`: remove `DIRECTIONS` export and the `all-red` / `narrow-boundary` / `repeat-failures` fixtures; update the file's top comment.
7. `index.html`: remove the direction switcher UI, the `?direction=` param, `renderAllStates()`, `renderClusteredView()`, `renderTimeline()`; rewrite `renderTree(open)` to render module cards using `moduleCountsLine(m.groups)` for the counts line and group-coloured styling (tier-based, not binary failed/green), and to render an open module's checks under per-tier headers (`STATE_GROUP_LABEL`) using `m.groups`; update imports accordingly; update the page's static header text (no more "3 directions").
8. `shoot.mjs`: replace the 68-shot, 3-direction matrix with `normal` and `hundreds-of-nodes` × levels 0/1 × widths 1180/820 (8 shots), drop `direction` from the URL and filenames (keep the existing `714-b-...` naming already used in the PR's prior screenshots).
9. Delete `README.md`, `PR_BODY.md`, `IMPLEMENTATION_SUMMARY.md` from `docs/design/714-health-graph/` (matches the owner's instruction plus the `847-health-card/`/`864-projects-shipped/` scaffold pattern, which carries neither of the latter two).
10. Run the full dashboard test suite (not just the affected file) and the scope-boundary test specifically, on the PR branch.
11. Run `node docs/design/714-health-graph/shoot.mjs` locally (Mac + Chrome) to generate the 8 screenshots, then `bin/pr-shots --pr 1735` to pin them to the new commit.
12. Push the commit to `pipeline/g-eskayo/marvin#714`, then reply on PR #1735 stating what changed and the commit SHA, carrying `<!-- marvin:decisions-addressed -->`.
13. Close out ticket #1769 referencing the PR.