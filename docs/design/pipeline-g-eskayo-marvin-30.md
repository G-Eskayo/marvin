## North-star fit

**Reuses:** `brain-map/scripts/shared_resource_pass.py` (#32's sibling pass) is the pattern — same `tree-data.json` shape (`{"tree":..., "synapses":[{"a","b",...}]}`), same `combinations()`-over-a-grouping approach, same `Finding` TypedDict shape. I reuse its `has_direct_edge()` function directly (import it, don't re-implement) and mirror its `find_gaps()` structure with the grouping key swapped from "resource toucher sets" to "same `cat` value." Its own docstring already names the three-way split: `kind="shared-resource"` for itself, "`#30` category-match, `#31` embedding-similarity" for the others — so `kind="category-match"` isn't a guess, it's the value the existing code already expects from this ticket. Test shape reused from `brain-map/scripts/test_shared_resource_pass.py` (synthetic tree fixture, since `tree-data.json` is gitignored and not available to tests). Inbox write path reuses `lib/inbox.py`'s `add_many`/`add` (per-item validation, key-based dedup, never-fatal-per-item `problems` list) rather than inventing a second store.

**Destination decided, not guessed:** issue #45 ("Decision: where brain-map connection-candidate findings should land") closed 2026-11-11 with "Findings go to the one inbox, `lib/inbox.py`." `shared_resource_pass.py` (#32) predates that close by 6 weeks and still writes its own `reports/*.json`/`.md` — that's now stale precedent, not the one to copy for the *destination*, only for the *algorithm*. I'm writing to a new pile `brain-map-gaps` (fits `PILE_RE`; no existing pile reserves it — checked `docs/design/1123-loop-kernel.md`'s pile table and PR #1138's diff) — no local JSON/MD rollup file, since AC3 only asks for the inbox format and a second output surface isn't requested (minimise, north star 1).

**Scope boundary, resolved from sibling tickets, not guessed:** the ticket's motivating example (research/research-colony) is actually a *cross*-category gap under the live schema — `research` (skill) is `cat="research"`, `research-colony` (agent) is `cat="agents"` (every live-derived agent gets `cat="agents"` uniformly, `brain-map/generate.py:230`). A literal same-`cat` check can never re-flag that exact pair. But #31 ("semantic-similarity-without-edge pass") is explicitly the cross-category catch via embeddings — #30 and #31 are a designed pair, same-category vs. cross-category. So AC2 is satisfied the way the ticket itself allows ("a synthetic test case otherwise"): a synthetic same-category gap, not a literal replay of the real historical pair. This isn't a blocking decision — it's what #31's own acceptance criteria already confirm the split is meant to be.

**Noise filter (my call, not a Decision):** `cat` is also used by every structural container (`Memory`, `Infrastructure`, category-bucket nodes like `Research`) and *its own children* share that `cat` by construction — comparing a container against its descendant would flag "Memory ↔ qa-knowledge" as a gap, which is just tree containment, not a missed connection. I exclude ancestor/descendant pairs (cheap: build a `parent_of` map while walking). Sibling leaves under the same bucket (e.g. three scripts under `qa-knowledge`) still get compared — that's real signal the ticket asks for, same breadth #32 already uses.

**Cost/capability:** one new ~120-line script + test file, no new dependency, no cron wiring (matching #32's own precedent — it's a script a person/agent runs on demand, not a scheduled job; nothing in the ticket asks for scheduling). Leaves Gil more capable: a manual "eyeball the map" pass becomes a repeatable check he can re-run after any brain-map edit, surfaced in the one inbox he already checks, not a new file to remember to open.

No Decisions section: destination, `kind` value, and same-vs-cross-category scope were all resolved from existing, closed, in-repo decisions rather than open design choices.

## Tests to write first

The ticket has no "How we'll try to break it" or Attacks section — tests below are the acceptance criteria plus the standard adversarial checklist.

1. `test_find_resources`-equivalent — **walk_nodes**: flat list of `(id, cat, parent_id)` correctly built from a nested synthetic tree (mirrors `test_find_resources`).
2. **Core finding**: two leaf nodes, same `cat`, no synapse → one finding, `kind="category-match"`, both ids present, has a `reason`.
3. **Direct edge excluded**: same-`cat` pair *with* a synapse between them → no finding (mirrors `test_find_gaps_with_one_direct_edge`).
4. **Cross-category excluded**: two nodes, different `cat`, no synapse → not flagged (confirms this pass doesn't overreach into #31's territory).
5. **Ancestor/descendant excluded**: a container node and its own child share `cat` with no synapse → not flagged (the noise filter above; this is the one new rule vs. #32, needs its own test).
6. **Sibling leaves still flagged**: two leaf children of the same bucket, same `cat`, no synapse → flagged (confirms the filter isn't overbroad).
7. **Empty tree / single-node category** → no findings, no crash (mirrors `test_find_gaps_empty_tree`).
8. **Malformed node** — a node dict missing `id` or `cat` → skipped, no crash (bad/malformed input).
9. **Malformed synapse** — a synapse entry missing `a`/`b` → treated as no edge, no crash (dependency input robustness; `tree-data.json` is generator-controlled but still worth a floor here since `has_direct_edge` is reused as-is, so this exercises the shared function too).
10. **Missing `tree-data.json`** → clear `stderr` message + exit 1, no traceback (mirrors `shared_resource_pass.main`'s existing guard).
11. **Invalid JSON in `tree-data.json`** (a person's mistake, hand-edited) → clear error, not a raw traceback.
12. **Huge input** — ~50+ nodes in one category, no edges → completes and returns the exact `C(n,2)` count (bounded stress check, same style as #32's combinatorial assertions, not a perf benchmark).
13. **Repeats / idempotency** — running the pass twice over identical input writes the same inbox item once, not duplicated (via `key` dedup through `inbox.add`).
14. **Stale state** — an existing finding already acted on (`status.state="dismissed"`) is *not* reset to `open` on a re-run (exercises `inbox.add`'s existing dedup-returns-existing behavior, `lib/inbox.py:263-271`, against this script's own `key` construction).
15. **Wrong permissions** — inbox pile directory not writable (or pre-existing as a symlink, which `inbox.py` already refuses) → the script's top-level error handling surfaces `InboxError`/`OSError` cleanly, exit 1, not a crash.
16. **Partial failure, never fatal** — one pathological finding (e.g. a node id long enough to blow `LIMITS["title"]`) among many good ones → `add_many`'s `problems` list captures it, the rest still get added (mirrors `inbox.add_many`'s documented contract, `lib/inbox.py:291-295`).

## Task List

1. Write `brain-map/scripts/test_category_pass.py` with all 16 tests above against not-yet-written functions (red first).
2. Write `brain-map/scripts/category_pass.py`:
   - Import `has_direct_edge` from `shared_resource_pass` (same directory) rather than duplicating it.
   - `walk_nodes(tree) -> list[dict]`: flatten the tree into `{id, cat, parent}` records, skipping nodes missing `id` or `cat`.
   - `group_by_category(nodes) -> dict[str, list[str]]`.
   - `is_related(a, b, parent_of) -> bool`: true if `a` is an ancestor of `b` or vice versa.
   - `find_gaps(tree, synapses) -> list[Finding]`: for each category group, `combinations()` over pairs, skip ancestor/descendant pairs, skip pairs with a direct edge, emit `Finding(kind="category-match", cat=..., node_a=..., node_b=..., reason=...)`.
   - `to_inbox_item(finding) -> dict`: build the inbox item (`title`, `body`=reason, `fields={kind, cat, node_a, node_b}`, `source="brain-map/scripts/category_pass.py"`, `key="category-match:" + sha256(sorted pair)[:16]`).
   - `main()`: load `tree-data.json` (same `TREE_DATA_PATH` convention as `shared_resource_pass.py`, same missing-file guard), compute findings, call `inbox.add_many("brain-map-gaps", items)`, print a short summary (count added/already-there/problems), non-zero exit on a top-level `InboxError`/`OSError`.
3. Run the new test file and confirm all 16 pass; run `brain-map/scripts/test_shared_resource_pass.py` and the full `lib/tests/test_inbox.py` suite unchanged, to confirm no regression in the function being reused or the store being written to.
4. Run the project's full test suite once (per the merge-gate convention already in place) before opening the PR.
5. `marvin-show` the new `category_pass.py` and its test file to Gil in the PR description; name the ticket ("Closes G-Eskayo/marvin#30") per the every-PR-names-its-ticket convention.