## North-star fit

- **Reuses, before adding anything new:**
  - `brain-map/scripts/shared_resource_pass.py` — `has_direct_edge()` (synapse lookup, imported directly, not reimplemented) and the `Finding` shape/`main()`/CLI-summary style for the new pass.
  - `brain-map/scripts/facts.py`'s `REPO = Path(__file__).resolve().parents[2]` + `sys.path.insert(0, str(REPO / "lib"))` import pattern — the only brain-map script that resolves `lib/` relative to the repo (worktree-safe), unlike `skill_activity.py`'s hardcoded `Path.home()/".agents"/"lib"`.
  - `lib/model_registry.py`'s `pulled_models()` + `model_present()` — already-tested Ollama reachability/model-listing check (covers down/timeout/malformed-JSON in its own test suite); no new reachability code needed.
  - `skills/paper-dive/scripts/paper_graph.py`'s `_cosine_similarity()` and its `embed_fn` dependency-injection pattern — same technique for testing similarity logic without hitting a real model.
  - `skills/self-improve/scripts/rebuild-embeddings.py`'s Ollama call shape (`POST /api/embed`, `{"model": "nomic-embed-text", "input": ...}`, `resp.json()["embeddings"]`) — this is literally "the existing nomic-embed stack already running for qa-knowledge" the ticket names.
  - `lib/inbox.py`'s `queue_item()` / `add_many(PILE, items)` — the exact mechanism `improvement_sweep.py` (`PILE = "improvement-queue"`) already uses for automated findings.
  - `Path.home()/".agents"/"var"/<name>` — the established per-machine, never-committed cache location (`lib/cold_store.py`, `sbir_monitor.py`, etc.) for the embedding cache.

- **Correction to the ticket's implied destination:** the drafted break-it bullet "Output matches `shared_resource_pass.py`'s finding shape" is about the *Finding dict shape* (kind/node_a/node_b/reason), not its *destination*. `shared_resource_pass.py` writes to `brain-map/reports/*.json|.md` — but that script predates issue **#45** ("where brain-map connection-candidate findings should land"), which closed 2026-11-11 with "**Findings go to the one inbox, `lib/inbox.py`**." Nothing in `brain-map/` has adopted that decision yet. This pass should be the first to: findings go to the `improvement-queue` pile via `inbox.queue_item()`/`inbox.add_many()`, not a new report file. No report file is written.

- **Simplest sufficient approach:** one pure-function pass over the already-generated `tree-data.json`, no new abstraction layer, no vector store (ChromaDB is qa-knowledge's own concern — a one-shot pairwise scan doesn't need persistent retrieval infra, just vectors held in memory for one run).

- **Resource cost:** one batched Ollama embedding call per run (not one per node — `/api/embed` accepts a list), capped further by skipping empty/too-short `desc` and by a disk cache keyed on `sha256(desc)` so an unchanged tree makes zero model calls on rerun. O(n²) similarity comparisons are cheap (cosine dot products on short vectors, no network).

- **Phone-OS direction:** indirect — this hardens the brain-map's own self-consistency (an input to the dashboard/map that could eventually surface proactively), not itself OS-shaped.

- **More capable or more passive?** More capable: it automates a heuristic Gil used to apply manually (catching the research/research-colony-style gap), surfacing candidates for a human/agent to judge — it flags, it never auto-creates edges or decides anything.

No Decisions section: decision #45 (destination) is already closed, and the similarity threshold is an ordinary implementation constant of the kind this codebase routinely sets unilaterally (`MATCH_THRESHOLD`, `LINE_THRESHOLD`, `DEFAULT_THRESHOLD`, etc.) — tunable later from real scan output, not something that needs to block on Gil's input.

## Tests first

New file `brain-map/scripts/test_embedding_similarity_pass.py`, mirroring `test_shared_resource_pass.py`'s synthetic-tree style, using an injected `embed_fn`/`pulled_fn` so no test hits real Ollama:

From the ticket's "How we'll try to break it":
1. `test_ollama_unreachable_exits_nonzero_never_reports_clean` — `pulled_fn` returns `None` → the pass exits non-zero and prints/returns no "clean"/0-findings result (distinguishable from "ran fine, found nothing").
2. `test_nomic_model_missing_exits_nonzero` — `pulled_fn` returns a list without `nomic-embed-text` → same non-zero, non-"clean" outcome.
3. `test_empty_desc_node_skipped_and_counted` — a node with `desc=""` is excluded from embedding calls and reported in a skipped-count, not silently dropped, not treated as similar-to-everything noise.
4. `test_very_short_desc_node_skipped_and_counted` — e.g. `desc="ok"` under a minimum-length constant, same treatment as above.
5. `test_pair_with_existing_synapse_never_flagged` — two cross-category nodes with high similarity but a synapse between them (via `has_direct_edge`, imported from `shared_resource_pass`) → no finding.
6. `test_same_category_pair_never_flagged_even_if_similar` — two same-category nodes with identical `desc` → no finding (left to #30; the two passes must not double-report).
7. `test_threshold_is_a_named_constant_pinning_behavior` — two nodes with identical `desc` text score at/above `SIMILARITY_THRESHOLD`; two nodes with unrelated `desc` text score below it (using small fixed synthetic vectors through the injected `embed_fn`, not a real model call).
8. `test_cache_hit_on_unchanged_tree_makes_no_model_calls` — run once (populates cache keyed by `sha256(desc)`), run again with an `embed_fn` that raises/asserts-not-called if invoked → second run reads only from cache.
9. `test_cache_miss_when_desc_changes` — change one node's `desc` → only that node re-embeds; the cache entry for unchanged nodes isn't touched.
10. `test_finding_shape_matches_shared_resource_pass_style` — a flagged finding has `kind="embedding-similarity"`, `node_a`, `node_b`, `reason`, plus a `score`/`similarity` field — same keys-pattern as `shared_resource_pass.Finding`, score field added.
11. `test_no_gaps_reports_clean` — a tree where every cross-category high-similarity pair already has a synapse → the pass reports 0 findings (the "confirmed clean" acceptance-criterion path), and this is visibly different from the "Ollama down" non-zero-exit path.

Additional misuse the section didn't spell out:
12. `test_malformed_tree_data_missing_desc_key_does_not_crash` — a node dict with no `desc` key at all (not even `""`) is treated like empty-desc, not a `KeyError`.
13. `test_huge_node_count_is_one_batched_embed_call` — with N synthetic nodes needing embedding, the injected `embed_fn` is called exactly once with a list of N texts (not N calls) — enforces the "one batched call" resource-saving design, not just that it eventually produces vectors.
14. `test_cache_file_corrupted_or_truncated_is_treated_as_empty_not_fatal` — a hand-truncated/invalid JSON cache file causes a full re-embed of everything that run (logged, not a crash), consistent with other MARVIN cache files that "fail closed, never fatal."
15. `test_concurrent_runs_dont_corrupt_the_cache` — the cache is written atomically (temp file + `os.replace`, the same pattern `lib/inbox.py` and `lib/model_registry.py` already use) so a second process reading mid-write never sees a half-written file.
16. `test_self_pair_excluded` — a node is never compared against itself (`node_a != node_b`), and an unordered pair is only emitted once (`(A,B)` not also `(B,A)`), mirroring `shared_resource_pass.find_gaps`'s pair-dedup.
17. `test_inbox_write_is_idempotent_on_rerun` — running the pass twice over the same unchanged tree adds no duplicate inbox items (reuses `queue_item`'s key-by-entry-text dedup — verified at the call site, not re-testing `inbox.py` itself).
18. `test_wrong_permissions_on_cache_dir_logged_not_fatal` — `var/brain-map/` not writable → the pass still runs and reports findings (skips the cache, doesn't crash), since the cache is a performance optimization, not a correctness requirement.
19. **Real-collaborator check (not mocked):** one smoke test, skipped unless Ollama is actually reachable locally, that calls the real `/api/embed` endpoint with two near-duplicate strings and two unrelated strings and asserts the real cosine ordering holds — so the threshold logic is validated against the real nomic-embed-text model at least once, not only against synthetic vectors (per "test against the real collaborator's rules wherever a mock could hide them").

`verify fails when code changes without a test changing` is satisfied because every behavior above (cache format, threshold constant, dedup, exit codes) has its own assertion tied to a specific function, not a single end-to-end blob test.

## Task List

1. Add `brain-map/scripts/embedding_similarity_pass.py`: flatten `tree-data.json`'s tree into `(id, cat, desc)` tuples (new small recursive walk, modeled on `shared_resource_pass.find_resources`'s style); partition into "embeddable" (desc present and ≥ a named `MIN_DESC_CHARS`) vs. "skipped" (counted, reported).
2. Add the Ollama availability check: `model_registry.pulled_models()` + `model_present(available, "nomic-embed-text")` (imported via the `facts.py`-style `REPO/"lib"` sys.path pattern); unavailable → print a clear message and `sys.exit(1)` before anything is reported "clean."
3. Add the embedding cache: `Path.home()/".agents"/"var"/"brain-map"/"embedding-cache.json"`, keyed by `sha256(desc)` → vector, written atomically (temp file + `os.replace`, reusing the pattern already in `lib/inbox.py`); corrupted/missing cache treated as empty, never fatal.
4. Add the batched embed call: one `POST http://localhost:11434/api/embed` with `{"model": "nomic-embed-text", "input": [texts...]}` for every cache-miss text in a single request (via an injectable `embed_fn` for testability, following `paper_graph.py`'s DI pattern).
5. Add `SIMILARITY_THRESHOLD` as a named module constant (initial value documented with rationale: nomic-embed-text cosine similarity, same model family as `lib/intent_classify.py`'s matching use, calibrated by the pinning test's identical-vs-unrelated-desc cases; explicitly flagged in the module docstring as tunable once real scan output is seen).
6. Implement `find_similarity_gaps(tree, synapses, embeddings)`: for every cross-category pair (`cat_a != cat_b`, unordered, `node_a != node_b`) above `SIMILARITY_THRESHOLD`, skip if `has_direct_edge()` (imported from `shared_resource_pass`) is true; emit `Finding{kind="embedding-similarity", node_a, node_b, score, reason}`.
7. Wire findings to the inbox: for each `Finding`, build an `inbox.queue_item(entry, "SIMILARITY", message, path=f"{node_a} ~ {node_b}", project="marvin", added=today, source="embedding-similarity-pass")` and `inbox.add_many("improvement-queue", items)` — no new report file.
8. Add `main()`/CLI entry point mirroring `shared_resource_pass.py`'s structure (reads `tree-data.json`, errors clearly if missing, prints a run summary: embedded N, skipped M, cached K, findings F — and exits non-zero only on the Ollama/model-unavailable path, never on "zero findings").
9. Write `brain-map/scripts/test_embedding_similarity_pass.py` covering all 19 cases above, run first (red), then make them pass.
10. Run the pass against the current real `tree-data.json` (regenerate it via `brain-map/generate.py` first if stale) to satisfy the third acceptance criterion directly: capture whether a previously-unnoticed gap surfaces, or document the scan as confirmed clean, and record which in the PR description.
11. Run the full test suite (`~/.agents/venv/bin/python -m pytest -q`) before opening the PR, per the main-green/full-suite rule — not just the new test file.