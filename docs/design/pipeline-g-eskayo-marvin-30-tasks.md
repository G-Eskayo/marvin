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