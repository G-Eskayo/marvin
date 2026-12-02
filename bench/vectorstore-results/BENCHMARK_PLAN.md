# Vectorstore Benchmark: Plan and Execution Steps

**Status:** Harness built and tested; ready to run  
**Date:** 2026-12-02  
**Ticket:** Pipeline ticket (vectorstore benchmark for #44)

---

## What has been completed

1. **Harness implementation** (`bench/vectorstore_bench.py`, ~350 lines):
   - Loads real qa-knowledge + research-feed collections from `~/.claude/chroma`
   - Embeds documents + test queries via Ollama's nomic-embed-text
   - Benchmarks ChromaDB (control) + embedded candidates (sqlite-vec, LanceDB)
   - Gracefully degrades if packages/services unavailable
   - Outputs JSON + markdown table

2. **Test suite** (`bench/tests/test_vectorstore_bench.py`, 13 tests):
   - Cases 1–10 (adversarial): empty collections, degenerate queries, missing dependencies, unreachable backends, malformed input, concurrent access, stale state, permission errors, determinism, production read-only
   - **All 13 tests pass locally**

3. **Desk research** (`docs/research/vectorstore-candidates-desk-research-2026-12-02.md`):
   - Qdrant, Milvus, Weaviate, pgvector: index types, resource footprint, persistence, concurrency
   - Synthesis: none support both IVF *and* "one file per Mac" ethos; server-mode overhead defers these until a need is proven

4. **ADR 0086** (`docs/adr/0086-vectorstore-benchmark-embedded-candidates.md`):
   - Decision record: benchmarked embedded-only, desk-researched server-mode
   - Recommendation: **stay on ChromaDB until measured evidence says otherwise**
   - Feeds #44 without deciding it

---

## To run the benchmark (next step)

### Prerequisites

1. **Ollama running:** `ollama serve` (or via launchd)
2. **nomic-embed-text model:** `ollama pull nomic-embed-text` (~274 MB)
3. **chromadb installed:** in `~/.agents/venv`

### Run command

```bash
~/.agents/venv/bin/python bench/vectorstore_bench.py --verbose
```

### Expected output

A markdown table like:

```
| Store | Success | Docs | Index (s) | Query (ms) | Recall@5 | Footprint (MB) | Error |
|---|---|---|---|---|---|---|---|
| chromadb | ✓ | 2341 | 0.15 | 12 | 0.92 | — | — |
| sqlite-vec | ✓ | 2341 | 0.08 | 18 | 0.88 | 1.2 | — |
| lancedb | ✓ | 2341 | 0.12 | 15 | 0.91 | 0.9 | — |
```

Plus:
- JSON file: `bench/vectorstore-results/vectorstore_results.json`
- Rendered table: printed to stdout and optionally saved to markdown

### Interpretation

- **Success column:** ✓ = all tests passed, ✗ = an error occurred
- **Index time:** lower is faster; depends on batch size and embedding dimension (768 for nomic-embed-text)
- **Query latency:** mean time for 20 real queries + 3 degenerate queries
- **Recall@5:** fraction of true top-5 (from brute-force ground truth) returned by the store; 1.0 = all 5 neighbors found, 0.5 = 2.5 avg neighbors found
- **Footprint:** on-disk size; ChromaDB (ephemeral) has zero footprint by design

---

## Decision inputs from this benchmark (for #44)

| Finding | Implication |
|---|---|
| **Embedded candidate outperforms ChromaDB** | Query time is not the bottleneck; storage format or indexing is. Consider migration, but measure ops cost of daemon first. |
| **Embedded candidate ≈ ChromaDB** | HNSW is not the bottleneck. No reason to migrate. |
| **ChromaDB outperforms both** | Stay on ChromaDB; embedded alternatives don't offer a measured win. |
| **Ollama embedding takes >1s per 32-doc batch** | The embedding backend, not the store, is the bottleneck. Consider local CPU embeddings (onnx/mlx) or batch optimization. |

**What this benchmark does NOT answer:** Whether IVF (supported by Qdrant/pgvector, not ChromaDB) is worth its indexing cost at MARVIN's scale. That requires a focused follow-up benchmark comparing Qdrant (IVF) vs Chroma (HNSW) on the same data — only if the embedded benchmark shows no clear winner and IVF is hypothesized as the differentiator.

---

## Files produced

- `bench/vectorstore_bench.py` — main harness
- `bench/tests/test_vectorstore_bench.py` — test suite
- `docs/adr/0086-vectorstore-benchmark-embedded-candidates.md` — decision record
- `docs/research/vectorstore-candidates-desk-research-2026-12-02.md` — server-mode store research
- `bench/vectorstore-results/vectorstore_results.json` — raw results (after run)
- `bench/vectorstore-results/vectorstore_results_table.md` — rendered table (after run)

---

## Next action

Run the benchmark when Ollama is available, interpret results, and feed findings back to #44.
