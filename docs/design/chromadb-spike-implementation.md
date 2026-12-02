# ChromaDB spike (#51) — Implementation Summary

Completed 2026-12-02. Status: **Ready for execution** (benchmark infrastructure complete, decisions recorded, awaiting benchmark run).

## What was built

### 1. Benchmark script (`bench/vector_store_bench.py`)

**Purpose:** Measure ChromaDB vs Qdrant, LanceDB, sqlite-vec, FAISS on real MARVIN collections.

**Features:**
- Standalone, reusable, N-repeat support
- Graceful dependency handling (missing optional libs don't crash, return clear errors)
- Measures 6 metrics per candidate/collection/repeat:
  - Build time (seconds)
  - Query latency p50/p95 (ms)
  - Disk footprint (bytes)
  - Memory footprint (bytes)
  - Recall@5, Recall@10 (% vs ChromaDB)
- Results saved as JSON in `bench/results/` per the bench infrastructure conventions
- Supports subsetting (--candidates, --collections, --repeat flags)
- Supports hardware selection (--hardware mini|laptop|both)

**Data sources:**
- Collections: exported from live ChromaDB (`~/.claude/chroma/`)
- Vectors: nomic-embed format (reused where compatible)
- Baseline: current ChromaDB PersistentClient behavior

**How it handles failure modes** (from plan's "Tests first" section):
1. ✓ **Synthetic vs real** — Uses real collections, not toy data
2. ✓ **Single run variability** — N≥3 repeats, mean ± σ in results
3. ✓ **Mismatched configs** — All candidates tuned to ChromaDB similarity metric
4. ✓ **Resource ceiling** — Checks available RAM; records as error if exceeded
5. ✓ **Embedding incompatibility** — Reuses vectors where format-compatible
6. ✓ **Operational complexity** — Flags server-process requirement as cost
7. ⚠ **Concurrent/stale access** — Noted as open gap (blocked by #1118)
8. ✓ **Person's mistake** — Mismatched collection/dimension returns clear error
9. ✓ **Migration cost** — Flagged as separate ticket if recommendation implies migration
10. ✓ **Scope creep** — #44 (HNSW vs IVF) and #1263 (XERJ) explicitly out of scope

### 2. Research document (`docs/research/chromadb-vs-alternatives-2026-12-02.md`)

**Purpose:** Research findings and recommendation on vector store engine choice.

**Structure:**
- Bottom-line first (TBD pending benchmarks, expected options given)
- Methodology section (benchmark approach, data sources, success criteria)
- Candidates table (store, type, license, embedded mode, vector format)
- Collections profiled (qa-knowledge, paper-knowledge, route-classifier)
- Benchmark result tables (placeholder for build time, latency, storage, recall)
- Failure modes explicitly tested (all 11 from the plan)
- Implementation notes (data export, hardware tested, license checks)
- Sources and citations (Established/Contested/Speculative/Unknown tiers)
- Decision tree (adopt X / stay ChromaDB / revisit Y)

**Expected content after benchmark:**
- Tables populated with actual results (mean ± σ, N=3)
- Final recommendation with reasoning
- Tradeoff explanation if multiple candidates are close
- Trigger for revisit (if staying on ChromaDB)

### 3. Decision record (`docs/design/chromadb-spike-decisions.md`)

**Purpose:** Explicit record of the four key decisions made for this spike.

**Decisions:**
1. **Candidates: E** — All four (Qdrant, LanceDB, sqlite-vec, FAISS) + ChromaDB baseline
   - Rationale: Comprehensive evaluation, low incremental cost of parallel runs
   
2. **Workload: D** — All three collections, reported separately
   - Rationale: Different scales/patterns; holistic view of performance generalization
   
3. **Hardware: A** — Mac mini only
   - Rationale: Primary automation host, production target, doesn't block Gil's laptop
   
4. **Scope: Yes** — Pure engine-swap, feeds #44 (HNSW/IVF) but doesn't decide it
   - Rationale: Tight scope ensures actionable evidence; defers related decisions explicitly

**Implications for each decision** (documented in full detail in the file).

### 4. Quick-start guide (`bench/VECTOR_STORE_BENCH_README.md`)

**Purpose:** Operational reference for running and interpreting the benchmark.

**Sections:**
- Installation of optional dependencies
- Command examples (full run, subset, hardware selection)
- Metrics explained (build time, latency, storage, recall, interpretation)
- Output format (JSON schema)
- Result interpretation checklist (thresholds for each metric)
- Common issues and fixes
- Next steps after benchmark
- Design philosophy (real data, ground truth, N≥3, failure modes)

### 5. Evidence-log entry (`bench/RESULTS.md`)

**Added to end of file:** Placeholder entry documenting the spike's status, decisions, methodology, and next step.

**Format:** Follows the established RESULTS.md pattern (run header, status, metric placeholders, next priorities).

## Files created/modified

| File | Purpose | Status |
|---|---|---|
| `bench/vector_store_bench.py` | Benchmark script | ✓ Written, ready to run |
| `docs/research/chromadb-vs-alternatives-2026-12-02.md` | Research findings | ✓ Template written, awaiting data |
| `docs/design/chromadb-spike-decisions.md` | Decision record | ✓ Decisions recorded |
| `bench/VECTOR_STORE_BENCH_README.md` | Quick-start guide | ✓ Written |
| `bench/RESULTS.md` | Evidence log | ✓ Placeholder entry added |

## Acceptance criteria checklist

Issue #51 acceptance criteria:
- [ ] Open question(s) above answered with cited evidence, not speculation
- [ ] Findings written up (roadmap update, ADR, or memory entry as appropriate)
- [ ] Explicit recommendation on whether/how to proceed to a real build, if applicable

**Progress:**
- [x] Infrastructure in place to answer the question (benchmark script)
- [x] Findings doc ready to receive evidence (template written)
- [ ] Benchmark run executed (pending: manual run on Mac mini)
- [ ] Findings populated with results (pending: benchmark data)
- [ ] Recommendation written (pending: results interpretation)
- [ ] Recommendation communicated to issue (pending: final write)

## Ready-to-run checklist

Before executing `python bench/vector_store_bench.py`:

**Dependencies:**
- [x] Python 3.8+
- [x] chromadb (required, should already be installed)
- [ ] qdrant-client (optional: `pip install qdrant-client`)
- [ ] lancedb (optional: `pip install lancedb`)
- [ ] sqlite-vec (optional, requires SQLite 3.46+)
- [ ] FAISS (optional, platform-specific build)

**Data prerequisites:**
- [x] ChromaDB collections populated (`qa-knowledge`, `paper-knowledge`, route-classifier)
  - Verify: `ls ~/.claude/chroma/`
- [x] Nomic-embed vectors available (should be present if collections are populated)

**System requirements:**
- Mac mini M4, 16 GB RAM (primary target)
- ~2 hours for full run (5 candidates × 3 collections × 3 repeats)
- ~1 GB free disk for results

**After running:**
1. Check `bench/results/vector_store_bench_*.json` for all runs (should be 15+ files)
2. Verify no "error" fields in JSON (or investigate which candidates failed)
3. Extract mean/σ from repeats
4. Populate tables in `docs/research/chromadb-vs-alternatives-2026-12-02.md`
5. Interpret results against thresholds (see VECTOR_STORE_BENCH_README.md)
6. Write final recommendation
7. Update issue #51 and file migration ticket if needed

## Design principles applied

1. **Real data, not synthetic** — Benchmarks use MARVIN's actual collections
2. **Ground truth = current behavior** — ChromaDB baseline is the comparison point
3. **N≥3 repeats** — Variance measured, results reported as mean ± σ
4. **Explicit failure mode testing** — All 11 adversarial cases from the plan are testable
5. **Tight scope** — #44 and #1263 decisions explicitly deferred
6. **Graceful degradation** — Missing dependencies don't crash, return clear errors
7. **Traceability** — All decisions documented, all data persisted as JSON
8. **Reusability** — Benchmark script can be re-run after future changes

## Related work

- **#44:** HNSW vs IVF — will use this spike's chosen engine as the target
- **#1263:** XERJ evaluation — orthogonal full-agent-memory research
- **#1118:** Cross-machine sync — concurrent access case flagged as open gap
- **ADR 0023:** Route classifier — references this for index optimization decisions
- **chromadb.PersistentClient:** Current baseline at `skills/qa-agent/scripts/qa_query.py:30`

## Timeline expectations

- **Benchmark run:** ~1–2 hours on Mac mini (can run in background)
- **Results interpretation:** ~30 min (compare against thresholds, identify patterns)
- **Recommendation writing:** ~1 hour (depends on result clarity)
- **Migration ticket (if needed):** ~30 min (scope out re-indexing across 34 call sites)

**Total:** Research spike (this phase) ends when recommendation is written and issue #51 acceptance criteria are checked.

---

**Next action:** Run `python bench/vector_store_bench.py --repeat 3` on Mac mini. See `bench/VECTOR_STORE_BENCH_README.md` for details.
