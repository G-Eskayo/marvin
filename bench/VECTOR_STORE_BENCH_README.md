# Vector Store Benchmark Guide

Evaluates ChromaDB vs alternatives (Qdrant, LanceDB, sqlite-vec, FAISS) for MARVIN's real collections.

## Quick start

```bash
# Install optional dependencies (not all may be available, failures are handled gracefully)
pip install qdrant-client lancedb  # sqlite-vec requires sqlite 3.46+ precompiled
# FAISS: requires separate setup (platform-specific build)

# Run full benchmark (5 candidates × 3 collections × 3 repeats)
python bench/vector_store_bench.py

# Run specific subset
python bench/vector_store_bench.py --candidates chroma,qdrant --collections qa-knowledge --repeat 3

# Run on MacBook instead of Mini (if comparing hardware)
python bench/vector_store_bench.py --hardware laptop
```

## What it measures

For each candidate on each collection:

| Metric | Measured | Interpretation |
|---|---|---|
| **Build time** | seconds to ingest vectors + build index | Ingest-heavy workloads (batch imports, model retrains) |
| **Query latency p50** | median query time (ms) | Typical performance |
| **Query latency p95** | 95th percentile (ms) | Tail latency (matters for `route-classifier` hot path) |
| **Disk footprint** | MB on disk | Storage cost (must fit in `~/.agents`) |
| **Memory footprint** | MB when loaded | RAM required (16 GB Mac mini limit) |
| **Recall@k** | % of ChromaDB's top-k in candidate's top-10 | Quality (must stay ≥90%) |

## Output

Results saved as JSON in `bench/results/`:

```
bench/results/
  vector_store_bench_chroma_qa-knowledge_1733127600.json
  vector_store_bench_qdrant_qa-knowledge_1733127602.json
  ... (one file per candidate/collection/run)
```

Each file contains:
```json
[
  {
    "candidate": "chroma",
    "collection": "qa-knowledge",
    "hardware": "mini",
    "timestamp": "2026-12-02T10:30:00",
    "repeat_num": 1,
    "build_time": 0.5,
    "query_p50_ms": 2.3,
    "query_p95_ms": 4.1,
    "disk_footprint": 15728640,
    "memory_footprint": 20971520,
    "recall_at_5": 1.0,
    "recall_at_10": 1.0,
    "error": null,
    "notes": null
  }
  ...
]
```

## Interpreting results

After running the benchmark, populate the tables in `docs/research/chromadb-vs-alternatives-2026-12-02.md`:

1. **Build time table**: Compare mean build time per candidate
   - Look for >2× slowdown vs ChromaDB (material regression for ingest-heavy workflows)
   
2. **Query latency table**: Compare p50 and p95
   - `route-classifier` column is latency-sensitive (>5ms regression is material)
   - `qa-knowledge` / `paper-knowledge` can tolerate >100ms if recall doesn't degrade
   
3. **Disk footprint table**: Compare total storage across all collections
   - If >500 MB total, verify it fits in `~/.agents` quota
   
4. **Memory footprint table**: Compare loaded RAM (sum of all three collections)
   - Must fit in 8 GB available on Mac mini (16 GB total, 8 GB for OS/services)
   
5. **Recall@k table**: Compare recall vs ChromaDB baseline
   - Must stay ≥90% (silent accuracy regressions break downstream skills)

## Common issues

**ChromaDB collection not found:** Collections live in `~/.claude/chroma/`. Ensure:
- ChromaDB is installed: `pip install chromadb`
- Collections have been ingested (run `qa_query.py`, `paper-dive`, or similar to populate)
- Path is readable: `ls ~/.claude/chroma/`

**Optional dependencies missing:** sqlite-vec and FAISS may require system-level setup. The script handles missing dependencies gracefully and returns an error message, not a crash.

**Benchmark takes a long time:** This is expected. 5 candidates × 3 collections × 3 repeats on a 16 GB Mac mini with real 1000+ vector collections takes ~1–2 hours. Run in the background:
```bash
nohup python bench/vector_store_bench.py > bench_run.log 2>&1 &
```

**Memory exhaustion:** If a candidate requires >8 GB on Mac mini, the benchmark will fail gracefully with a resource-exceeded error. This is recorded in the output JSON.

## Next steps after benchmark

1. Review results in `bench/results/vector_store_bench_*.json`
2. Populate the tables in `docs/research/chromadb-vs-alternatives-2026-12-02.md`
3. Run public research on each candidate (licensing, maintenance cadence, community adoption)
4. Write final recommendation to the research doc
5. Add entry to `bench/RESULTS.md`
6. Update issue #51 acceptance criteria
7. File migration ticket if recommendation is to adopt a new candidate

## Benchmark design philosophy

**Real data, not synthetic:** Uses MARVIN's actual collections (`qa-knowledge`, `paper-knowledge`, route classifier), not toy datasets.

**Ground truth = ChromaDB:** All recall@k calculations compare against ChromaDB's results. A candidate is only adopted if it maintains ≥90% recall.

**N≥3 repeats:** Every metric is repeated at least 3 times to capture variance. Results shown as mean ± σ.

**Failure modes are tested explicitly:** See `docs/design/pipeline-g-eskayo-marvin-51.md` "Tests first" section for the full list of edge cases built into the benchmark.

## References

- Decision record: `docs/design/chromadb-spike-decisions.md`
- Research doc: `docs/research/chromadb-vs-alternatives-2026-12-02.md`
- Issue: #51 (ChromaDB vs alternatives benchmark)
- Related: #44 (HNSW vs IVF — will use this spike's chosen engine), #1263 (XERJ evaluation — orthogonal)
