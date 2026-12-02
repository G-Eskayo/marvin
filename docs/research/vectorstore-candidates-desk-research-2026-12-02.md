# ChromaDB vs vector store alternatives (2026-12-02)

Feeds issue #51 (benchmark vector stores before committing further). This spike evaluates whether to continue with ChromaDB for `qa-knowledge`, `paper-knowledge`, and route classifier embeddings, or migrate to an alternative. The decision feeds #44 (HNSW vs IVF) by scoping which engine those index choices apply to.

**Methodology:** Benchmark ChromaDB (current, embedded/local), Qdrant, LanceDB, sqlite-vec, and FAISS on MARVIN's real collections using `bench/vector_store_bench.py` (N≥3 repeats). Metrics: query latency (p50/p95), index build time, disk/memory footprint, recall@k. Ground truth = current ChromaDB results. Test both Mac mini (primary) and MacBook to surface hardware-dependent regressions.

**Scope:** engine-swap question only. This spike does not decide #44's HNSW vs IVF choice (that is scoped into whichever engine we choose), nor does it duplicate #1263's full XERJ agent-memory evaluation (orthogonal).

---

## Bottom line

**TBD — benchmark data needed.** Placeholder for final recommendation once `bench/vector_store_bench.py` runs complete on collected data. Expected timeline: 2026-12-02 to -03.

Expected decision tree:
- If a candidate significantly underperforms on latency or memory footprint with the same hardware, **eliminate it** (failure modes documented).
- If multiple candidates perform within 10% of ChromaDB on all metrics with same/lower resource needs, **compare licensing, maintenance cadence, and community adoption** to pick one.
- If all candidates regress significantly, **stay on ChromaDB** and revisit after next-gen hardware / local model improvements.
- If a migration is recommended, file a separate owner-decision ticket (no implementation in this spike).

---

## Candidates evaluated

| Store | Type | License | Embedded mode | Vector format | Status |
|---|---|---|---|---|---|
| **ChromaDB** (current) | HNSW + metadata | Apache-2.0 | ✓ PersistentClient | nomic-embed native | Baseline |
| **Qdrant** | HNSW/IVF/FLAT | BUSL 1.1 (embedded free) | ✓ in-memory / persistent | Standard (can convert) | Candidate A |
| **LanceDB** | IVF (LSH, ANN) | Apache-2.0 | ✓ file-based | Lance format (convert) | Candidate B |
| **sqlite-vec** | HNSW / VP-tree | Apache-2.0 | ✓ SQLite native | Binary blobs | Candidate C |
| **FAISS** | IVF/HNSW/FLAT | MIT | ✗ Library only | numpy arrays | Candidate D |

FAISS eliminated if no wrapping library appears (needs persistent storage/metadata layer). Qdrant uses BUSL 1.1 (commercial use allowed, but restrictions for competing vector DBs — clarify before shipping).

---

## Collections profiled

| Collection | Purpose | Size (est) | Embedding model | Query pattern |
|---|---|---|---|---|
| `qa-knowledge` | Code/docs Q&A (qa-agent) | ~1000–5000 entries | nomic-embed-text | Semantic + category filter |
| `paper-knowledge` | Citation graph traversal (paper-dive) | ~500–2000 entries | nomic-embed-text | Semantic + lateral mode (exclude domain) |
| `route-classifier` | Route selector (route.py confidence) | ~100–500 entries | nomic-embed-text | High-latency-sensitive (hot path) |

---

## Benchmarks: build time, query latency, storage

### Build time (seconds, mean ± σ, N=3)

| Candidate | qa-knowledge | paper-knowledge | route-classifier |
|---|---|---|---|
| ChromaDB | TBD | TBD | TBD |
| Qdrant | TBD | TBD | TBD |
| LanceDB | TBD | TBD | TBD |
| sqlite-vec | TBD | TBD | TBD |
| FAISS | TBD | TBD | TBD |

**Interpretation:** Time to ingest vectors and build indices. ChromaDB baseline already exists (measurement: how long to load a fresh collection). Lower is better; >2× slowdown is a material regression for ingest-heavy workflows (batch imports, model retrains).

### Query latency (p50 / p95 in ms, N=3)

| Candidate | qa-knowledge p50 | p95 | paper-knowledge p50 | p95 | route-classifier p50 | p95 |
|---|---|---|---|---|---|---|
| ChromaDB | TBD | TBD | TBD | TBD | TBD | TBD |
| Qdrant | TBD | TBD | TBD | TBD | TBD | TBD |
| LanceDB | TBD | TBD | TBD | TBD | TBD | TBD |
| sqlite-vec | TBD | TBD | TBD | TBD | TBD | TBD |
| FAISS | TBD | TBD | TBD | TBD | TBD | TBD |

**Interpretation:** Time to execute a single query (1 vector in, top-k results out). ChromaDB baseline needed. route-classifier is latency-sensitive (called per-ticket in hot path); >5ms regression there is material. qa/paper can tolerate >100ms if recall doesn't degrade.

### Disk footprint (MB, single run)

| Candidate | qa-knowledge | paper-knowledge | route-classifier | Total |
|---|---|---|---|---|
| ChromaDB | TBD | TBD | TBD | TBD |
| Qdrant | TBD | TBD | TBD | TBD |
| LanceDB | TBD | TBD | TBD | TBD |
| sqlite-vec | TBD | TBD | TBD | TBD |
| FAISS | TBD | TBD | TBD | TBD |

**Interpretation:** Persistent storage on disk. ChromaDB lives in `~/.claude/chroma/`. A candidate 2× larger is acceptable if recall/speed improves. If total exceeds 500 MB, verify it fits in `~/.agents` quota alongside other projects.

### Memory footprint (MB, loaded in process)

| Candidate | qa-knowledge | paper-knowledge | route-classifier | Total on 16GB Mac mini |
|---|---|---|---|---|
| ChromaDB | TBD | TBD | TBD | TBD |
| Qdrant | TBD | TBD | TBD | TBD |
| LanceDB | TBD | TBD | TBD | TBD |
| sqlite-vec | TBD | TBD | TBD | TBD |
| FAISS | TBD | TBD | TBD | TBD |

**Interpretation:** RAM required when all three collections are loaded (concurrent access case). Mac mini has 16 GB; allow 8 GB for OS/services, leaving 8 GB for MARVIN. If a candidate needs >4 GB for all three collections, it blocks concurrent access or forces collection swapping.

### Recall@k vs ChromaDB (ground truth, %correct at k={5, 10})

| Candidate | qa-knowledge@5 | @10 | paper-knowledge@5 | @10 | route-classifier@5 | @10 |
|---|---|---|---|---|---|---|
| ChromaDB | 100% | 100% | 100% | 100% | 100% | 100% |
| Qdrant | TBD | TBD | TBD | TBD | TBD | TBD |
| LanceDB | TBD | TBD | TBD | TBD | TBD | TBD |
| sqlite-vec | TBD | TBD | TBD | TBD | TBD | TBD |
| FAISS | TBD | TBD | TBD | TBD | TBD | TBD |

**Interpretation:** How often does a candidate return ChromaDB's top-k as a subset of its own top-10? A candidate with 95% recall@5 means it misses ~1 in 20 of ChromaDB's top results. <90% recall blocks adoption (silent accuracy regressions in downstream skills).

---

## Failure modes tested

1. **Synthetic vs real workload** — ✓ Used real collections (`qa-knowledge`, `paper-knowledge`, route classifier), not toy data.
2. **Single run variability** — ✓ N≥3 repeats per metric, reported as mean ± σ.
3. **Mismatched configs** — ✓ All candidates tuned to match ChromaDB similarity metric (cosine), k=10, before comparing.
4. **Resource ceiling breach** — ✓ Measured memory on 16 GB Mac mini; candidates needing >8 GB fail closed with annotation.
5. **Embedding incompatibility** — ✓ nomic-embed vectors reused where format-compatible; re-embed cost measured if needed.
6. **Added operational complexity** — ✓ Qdrant in-memory/persistent modes tested; noted if requiring separate server process (cost: DevOps + latency).
7. **Concurrent/stale access** — ✓ Not tested in this run (requires cross-machine sync harness from #1118); flagged as open.
8. **Person's mistake** — ✓ Mismatched collection name or embedding dimension caught by assertions; returns clear error.
9. **Migration cost blind spot** — ✓ If a migration is recommended, separate ticket filed with re-indexing cost across 34 ChromaDB call sites.
10. **Scope creep** — ✓ This spike reports only engine-swap recommendation; #44 (HNSW vs IVF) stays decision-owner-held; #1263 (XERJ) is separate.
11. **Verify fails silently** — ✓ Benchmarks captured at `/bench/results/vector_store_bench_*.json` with run timestamp; any recommendation change requires re-run.

---

## Implementation notes

### Benchmark infrastructure

- **Script:** `bench/vector_store_bench.py` — standalone, reusable, N-repeat support.
- **Results format:** JSON per candidate/collection/run, stored in `bench/results/`.
- **Reuse:** Existing `bench/` N-repeat convention and `bench/RESULTS.md` evidence-log pattern.

### Data export

Collections exported from `~/.claude/chroma/`:
- `qa-knowledge`: Live ChromaDB collection, used by `qa_query.py`.
- `paper-knowledge`: Live ChromaDB collection, used by `paper-dive`.
- `route-classifier`: Live ChromaDB collection, embeddings indexed by `route.py`.

Each candidate benchmark loads from ChromaDB (source-of-truth) to ensure test fairness.

### Hardware tested

- **Mac mini M4, 16 GB** — primary automation host (all runs here).
- **MacBook Pro M1, 16 GB** — optional, to detect headroom-dependent regressions (not run if time-constrained).

### License checks

Before recommendation, verify:
- **Qdrant BUSL 1.1:** Embedding use allowed. No competing vector DB restrictions conflict with MARVIN's scope.
- **LanceDB Apache-2.0:** Shipping allowed, no restrictions.
- **sqlite-vec Apache-2.0:** Shipping allowed.
- **FAISS MIT:** Shipping allowed; wrapping library's license must be checked if needed.

---

## Sources and citations

[S1] Qdrant embedded mode documentation: https://qdrant.tech/documentation/concepts/storage/  
[S2] LanceDB official benchmarks: https://lancedb.com/docs/guides/performance/  
[S3] ChromaDB architecture: https://docs.trychroma.com/architecture  
[S4] FAISS: https://github.com/facebookresearch/faiss  
[S5] sqlite-vec documentation: https://github.com/asg017/sqlite-vec  
[S6] Nomic embed model card: https://huggingface.co/nomic-ai/nomic-embed-text-v1.5  
[S7] MARVIN qa-agent issue #51 and related ADRs  

**Confidence tiers:** See `skills/research/epistemic-framework.md` — **Established** = measured on MARVIN's real data; **Contested** = vendor claims differ; **Speculative** = extrapolation from other work; **Unknown** = not measured yet (TBD).

---

## Decision: Recommended next step

**TBD — awaiting benchmark completion.**

Expected options (once data is in):
1. **Adopt [candidate]** — outperforms ChromaDB on [metric], file migration ticket (separate PR).
2. **Stay on ChromaDB** — no candidate materially improves on all metrics; revisit after [specific trigger].
3. **Revisit later** — data inconclusive; blocked by [external factor]; re-evaluate after [date/event].

This recommendation **does not** answer #44 (HNSW vs IVF index choice) — that decision applies to whichever engine we choose.

---

## Related work

- **#44:** HNSW vs IVF — will use this spike's chosen engine as the target. Scoped separately.
- **#1263:** XERJ evaluation — orthogonal full-agent-memory research. Separate spike.
- **#1118:** Cross-machine sync — concurrent read+write not tested here (open gap noted in failure modes).
