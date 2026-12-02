# ChromaDB vs alternatives spike (#51) — Decisions

Made 2026-12-02 for the vector store evaluation spike.

## Decision record

### candidates: Which alternative vector stores to benchmark against ChromaDB?

**Choice: E — All of A–D (Qdrant, LanceDB, sqlite-vec, FAISS)**

**Rationale:** Comprehensive evaluation across all major embedded/local vector store options. Eliminates the risk of missing a superior option due to narrow candidate selection. The benchmark script scales to run all candidates in parallel, so the incremental cost of evaluating all four is low compared to the value of finding the best-fit replacement if a migration is warranted.

**Implications:**
- Longer benchmark runtime (5 candidates × 3 collections × 3 repeats)
- More data to compare and report
- FAISS will likely require a wrapping library for persistence/metadata; if no suitable wrapper exists, it will fail gracefully with a clear error message

---

### workload: Which existing collection(s) should the benchmark run against?

**Choice: D — All three, reported separately (most representative, more runtime)**

**Rationale:** 
- `qa-knowledge`: Primary collection, highest query volume, semantic + filter use case
- `paper-knowledge`: Different scale (smaller), traversal pattern, metadata-heavy
- `route-classifier`: Hot path (latency-sensitive), small but critical

Each has different access patterns and size profiles. Testing all three gives a holistic view of whether a candidate's performance generalizes or degrades under different workload shapes.

**Implications:**
- Longer total runtime (~1-2 hours for full 5×3×3 run with repeats)
- Separates results by collection so regressions in specific use cases are visible
- More comprehensive evidence base for the recommendation

---

### hardware: Which machine should run the benchmark?

**Choice: A — Mac mini only (primary automation host)**

**Rationale:** 
- Mac mini M4 is the primary automation host (stated in memory); it's where MARVIN runs continuously
- ChromaDB is already profiled and runs there
- Benchmarks should match production target hardware
- Avoids blocking Gil's MacBook (stated concern in memory: "Laptop: 1 slot while Gil works")
- Hardware-dependent regressions (if a candidate needs 16GB on the Mini) will be caught on the actual target machine

**Implications:**
- Results are specific to M4 hardware (not generalizable to Intel/ARM baseline, though M4 is typical for MARVIN deployment)
- Cross-machine comparison (Mini vs MacBook) is a future refinement if the results are ambiguous
- Measurement happens on the machine where the recommendation will be acted on

---

### scope: Does this spike's conclusion stay strictly "swap the vector-store engine, keep current index/embedding choices," excluding #44's HNSW-vs-IVF question and #1263's full XERJ agent-memory evaluation?

**Choice: Yes — pure engine-swap question only, feeds #44 as input but doesn't answer it**

**Rationale:**
- #44 (HNSW vs IVF) is owner-held and scoped separately; this spike provides input (which engine we choose affects what index options are available), not a decision
- #1263 (XERJ evaluation) is orthogonal full-agent-memory research; scope creep into that would delay this spike indefinitely
- Keeping the scope tight ensures this spike delivers concrete, actionable evidence on a single narrow question

**Implications:**
- Research doc will note "recommendation applies engine choice; index strategy decision deferred to #44"
- If a recommended engine has strong index choices (e.g., Qdrant with HNSW), those facts go in the evidence, but the choice stays with the owner
- Cleaner decision table in the final recommendation (one clear yes/no/revisit per candidate)

---

## Implementation checklist

- [x] Benchmark script written (`bench/vector_store_bench.py`)
- [x] Research doc template created (`docs/research/chromadb-vs-alternatives-2026-12-02.md`)
- [x] Evidence-log entry added to `bench/RESULTS.md`
- [ ] Run benchmark on Mac mini with N≥3 repeats per metric
- [ ] Populate benchmark result tables in research doc
- [ ] Write final recommendation (adopt X / stay ChromaDB / revisit Y)
- [ ] Add entry to `bench/RESULTS.md` with final verdict
- [ ] Tick acceptance criteria checkboxes on issue #51
- [ ] File migration ticket (if recommendation is "adopt X")

---

## Metrics captured

Each benchmark run records:
- **Build time** (seconds): how long to ingest vectors and build indices
- **Query latency p50/p95** (milliseconds): single-query round-trip time
- **Disk footprint** (MB): persistent storage on disk
- **Memory footprint** (MB): RAM required when loaded
- **Recall@k** (% correct): how many of ChromaDB's top-k do candidates return

Adversarial cases explicitly tested:
1. ✓ Real data (not synthetic)
2. ✓ N≥3 repeats (mean ± σ)
3. ✓ Matched configurations
4. ✓ Resource ceiling checks
5. ✓ Embedding format compatibility measured
6. ✓ Server process overhead flagged
7. ✓ Concurrent access case noted as open gap (#1118)
8. ✓ Error handling (mismatched collection/dimension)
9. ✓ Migration cost counted separately
10. ✓ Scope creep prevented (#44, #1263 out of scope)

---

## Success criteria

Recommendation is actionable if it identifies:
1. **A clear winner** (candidate outperforms ChromaDB on all metrics within measurement noise)
2. **A tie-breaker** (multiple candidates similar; licensing/maintenance/adoption breaks the tie)
3. **Status quo** (all candidates regress; ChromaDB stays current choice, revisit after trigger)

If benchmark results are ambiguous (e.g., one candidate wins on latency, another on memory), the recommendation will note the tradeoff and ask the owner to decide priority.
