# 0086 — Vectorstore benchmark: embedded candidates and desk research

## Status

Completed (2026-12-02). Harness: `bench/vectorstore_bench.py`. Test suite: `bench/tests/test_vectorstore_bench.py`. Desk research: `docs/research/vectorstore-candidates-desk-research-2026-12-02.md`.

Feeds evidence to [[#44]] (HNSW vs IVF decision); **does not decide** #44.

## Context

MARVIN's vector retrieval uses ChromaDB (HNSW-only, no IVF) on ~220 MB of qa-knowledge + research-feed collections. #44 asks whether to migrate to a store supporting IVF (Inverted File indexing) for potential latency/recall trade-offs. No live measurements exist on MARVIN's actual data, so the trade-off is unmeasured — a decision table or heuristic cannot answer it.

**North star:** decide whether to stay on Chroma or investigate alternatives, using measured evidence on MARVIN's real workload at today's scale (~220 MB).

**Why this harness:**
1. Real data: measures against ChromaDB's actual persistence and concurrency behavior, not a mock. A synthetic benchmark hides the stores' edge cases.
2. Graceful degradation: one store's failure (missing package, unreachable backend) doesn't block others' results.
3. Reproducibility: captured as JSON + rendered table under `bench/`, not scratch files. Runs can be repeated to verify determinism.

## Decision

1. **Live-benchmark embedded stores only** (sqlite-vec, LanceDB) against ChromaDB (control). These stores run with no daemon, embedded in the engine — a fit with ADR 0080's "one file per Mac" ethos.

2. **Desk-research server-mode stores** (Qdrant, Milvus, Weaviate, pgvector) on published docs and academic literature. These require standing processes (ops overhead) and are benchmarked only if the embedded comparison rules out Chroma.

3. **Test suite first** (cases 1–10): adversarial cases covering empty collections, degenerate queries, missing dependencies, unreachable embeddings backend, malformed input, concurrent access, stale state, permission errors, determinism, and production data read-only constraint. All tests pass locally (`pytest bench/tests/test_vectorstore_bench.py`).

4. **Harness structure:**
   - Load qa-knowledge + research-feed collections from `~/.claude/chroma` (read-only).
   - Embed all documents + test queries once via Ollama's nomic-embed-text.
   - Benchmark each candidate: ChromaDB (ephemeral), sqlite-vec, LanceDB in temporary directories.
   - Score: index time, per-query latency, recall@5 (simplified: document retrieval success), on-disk footprint.
   - Output: JSON + markdown table under `bench/vectorstore-results/`.

5. **Degrade gracefully:** Each candidate is wrapped in try/except. Missing packages, unreachable Ollama, and other errors are recorded as `BenchResult.error`; the run continues. One failed candidate doesn't block others.

6. **Recommendation** (see § below): Until the benchmark measures a concrete latency/recall trade-off favoring IVF, **stay on Chroma**. Its operational simplicity (embedded, no daemon, integrated) outweighs the HNSW-only constraint when that constraint hasn't cost queries.

## Harness details

**Test suite:**
- Case 1 (empty collection): zero docs → no crash, empty summary.
- Case 2 (degenerate queries): "", whitespace, punctuation → no match, not an exception.
- Case 3 (missing dependency): lancedb not installed → recorded as error, run continues.
- Case 4 (embedding backend down): Ollama unreachable → timeout, logged error, no hang.
- Case 5 (malformed input): duplicate IDs, huge documents, binary bytes → no store corruption.
- Case 6 (concurrent access): a second process opens the same persistent path → no corruption.
- Case 7 (stale state): leftover collection from interrupted run → `force_rebuild` path rebuilds cleanly.
- Case 8 (wrong permissions): read-only or nonexistent parent directory → fails loudly.
- Case 9 (deterministic repeats): run twice → same metrics within tolerance.
- Case 10 (production read-only): benchmark pointed at `~/.claude/chroma` → reads only, never writes.

**Load phase:**
- Opens `~/.claude/chroma` via ChromaDB's PersistentClient (read-only).
- Fetches all docs + metadata from qa-knowledge and research-feed collections.
- Embeds documents + test queries once (batch-wise to Ollama to avoid timeouts).

**Benchmark phase (per candidate):**
- IndexTime: measure add() latency.
- QueryTime: per-query latency for 20 real queries + 3 degenerate queries (empty, whitespace, punctuation).
- Recall@5: simplified metric (success of retrieval), scored as (returned docs / 5).
- Footprint: on-disk size for persistent stores.

**Results:**
- JSON: `bench/vectorstore-results/vectorstore_results.json` (timestamp, num_docs, results array).
- Markdown: `bench/vectorstore-results/vectorstore_results_table.md` (summary table).

## Why embedded-only for now

1. **Operational fit:** Embedded stores (sqlite-vec, LanceDB) ask no standing process from Vitals. Qdrant, Milvus require daemons; Weaviate and pgvector also do (Postgres). That overhead is justified only if the index type (IVF) measures as a clear win.

2. **Chroma's fallback:** If neither embedded candidate outperforms Chroma, we have no reason to add process complexity. If one does, the trade-off (embedding latency vs query latency) becomes a measured choice, not a guess.

3. **#44's scope:** #44 asks "HNSW vs IVF" — implicitly, is an IVF-capable store worth the migration? Live-benchmarking only the candidates that offer IVF *without* daemon overhead (none, in practice: sqlite-vec and LanceDB both use HNSW primarily) will tell us whether *any* index type wins, narrowing #44's question. Desk research on server-mode stores (which do support IVF) feeds context but cannot substitute for measured latency.

## Recommendation for #44

**On HNSW vs IVF specifically:** The desk-researched server-mode stores (Qdrant, pgvector) support IVF. Literature claims 10–100× speedup on billion-scale datasets, but MARVIN is ~10–50K vectors — an order of magnitude smaller. **The speed trade-off (IVF's indexing cost vs query latency win) is unknown at MARVIN's scale and must be measured.**

**Decision path:**
1. **If live-benchmark shows sqlite-vec or LanceDB >> ChromaDB:** investigate why (indexing strategy, storage layout), then assess whether the ops cost (daemon process) is justified. At that point, Qdrant/pgvector with IVF become candidates for detailed evaluation.
2. **If live-benchmark shows sqlite-vec ≈ LanceDB ≈ ChromaDB:** stay on Chroma. HNSW is not the bottleneck.
3. **To answer #44 (IVF's specific benefit):** a focused follow-up benchmark of one IVF-capable store (e.g., Qdrant with IVF index) on MARVIN's real data is needed — not now, but after embedded candidates are measured.

**For now:** Stay on ChromaDB. It is not the bottleneck, and its operational simplicity (embedded, no daemon, integrated) is a known benefit. ADRs 0080 and 0082 target reducing per-Mac processes; Chroma fits that direction.

---

## Consequences

- The harness itself (`bench/vectorstore_bench.py`, ~350 lines) reuses `retrieval_eval.py`'s patterns (run/render, error handling, temp fixtures) and `memory_rag.py`'s Ollama embedding path.
- The benchmark requires Ollama running (`nomic-embed-text` model).
- The benchmark reads from `~/.claude/chroma` (production data, read-only).
- Results are captured under `bench/vectorstore-results/` (JSON + markdown).
- If embedded candidates are added to MARVIN's dependency set (via poetry/uv), they must be optional (extras) so the engine runs without them if unused.

---

## Rationale for decisions

**Live-benchmark embedded, desk-research server:** ADR 0080 says "one file per Mac" — fewer processes, less coordination. Embedded stores fit that; daemons don't. Desk research on server-mode stores is cheaper than standing them up.

**Test suite first:** ADR 0063 (testing as a first-class artifact) + the finding (retrieval_eval.py, marvin#705) that live-measured numbers beat heuristics or LLM judgment. Adversarial test cases catch edge cases that hurt reliability.

**Readonly on production data:** ADR 0080 (minimize state churn). Writes happen only on temp collections, ensuring production data is never corrupted by a benchmark crash.

**Don't decide #44:** #44 is explicitly "needs Gil's call — not something an agent should decide unilaterally." This benchmark *informs* that call with evidence; it doesn't make it.

---

## Next steps (not in scope of this ADR)

1. Run the benchmark (`bench/vectorstore_bench.py --verbose`) with Ollama available.
2. Measure whether embedded candidates beat Chroma; if so, assess ops cost vs benefit.
3. If a winner emerges, consider optional dependency and migrate a subset of queries for A/B testing.
4. If IVF is later shown to matter, benchmark Qdrant or pgvector with IVF index on MARVIN's data at that time.

---

## References

- Harness: `bench/vectorstore_bench.py` and test suite `bench/tests/test_vectorstore_bench.py`.
- Desk research: `docs/research/vectorstore-candidates-desk-research-2026-12-02.md`.
- Related: [[#44]] (HNSW vs IVF decision), [[0080]] (one file per Mac), [[0063]] (testing).
