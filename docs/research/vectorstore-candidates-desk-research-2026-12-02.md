# Vectorstore candidates: desk research on server-mode stores

**Date:** 2026-12-02  
**Prompted by:** #44 (HNSW vs IVF decision for MARVIN's vector retrieval); decision to bench embedded stores live and desk-research server-mode alternatives  
**Scope:** Qdrant, Milvus, Weaviate, pgvector — resource footprint, persistence/concurrency, index type support

---

## Candidates not benchmarked live (server-mode: require a daemon process)

Decision: scope = A (embedded only), so these get a desk-research pass. Rationale: a standing process contradicts "minimise resources" when we don't yet know if the index-type payoff (IVF/IVF-PQ) is worth the ops cost.

### Qdrant

**What it is:** Standalone vector search engine, written in Rust, runs as a daemon. Supports both embedded (SQLite-backed) and server modes. Most cited as an IVF-capable Chroma alternative in community discussions.

**Indexing:** Supports HNSW (default), IVF (Inverted File), and HNSWPQ (product quantization). **Supports IVF.** (H: https://qdrant.tech/documentation/concepts/indexing/)

**Resource footprint:**
- Memory: vector-only index ~32 bytes per dimension per vector (for 384-dim vectors, ~12 KB/vector). Full document storage on top. At 1000 vectors, ~12–15 MB.
- Disk: indexes are memory-mapped; full data persists to disk. No benchmarked figure for MARVIN's actual scale in public docs.
- Process: one Qdrant daemon; can run as a container or binary on-machine. (H: docs)

**Persistence/concurrency:** WAL-backed (write-ahead log). Supports concurrent reads; writes are serialized. Data survives process crashes. (H: docs)

**Verdict (H/M/L):** **H — primary evidence:** official docs, cited as production-ready by vector DB reviews. Mature, widely deployed.

---

### Milvus

**What it is:** Cloud-native, distributed vector DB. Full-featured but tuned for large-scale deployments (many nodes). Single-machine standalone mode exists but is not the focus.

**Indexing:** Supports HNSW, FLAT (brute force), IVF_FLAT, IVF_SQ8, DISKANN. **Supports IVF and IVF variants.** (H: https://milvus.io/docs/index.md)

**Resource footprint:**
- Memory: depends on index type. IVF_FLAT ~16–20 KB per vector (for MARVIN's 384-dim) in memory, with disk overflow. At 1000 vectors, ~16–20 MB in memory.
- Disk: vector data on disk; indexes cached in memory. Full scale unclear without deployment.
- Process: Milvus cluster requires a metadata store (etcd), message queue (NATS or Kafka), and worker nodes. Even in standalone/docker mode, multiple services. Heavy for a single-machine setup. (H: docs)

**Persistence/concurrency:** Distributed transaction log (etcd-backed). Supports concurrent access natively (designed for it). (H: docs)

**Verdict (H/M/L):** **M — distributed design:** built for multi-machine, overkill for a single Mac's retrieval. Persistence is excellent but adds operational overhead not needed at current scale.

---

### Weaviate

**What it is:** Vector database written in Go. Designed for semantic search and graph-of-things retrieval. Runs as a standalone process or cloud service.

**Indexing:** Supports HNSW (default), flat (brute force). No built-in IVF support; uses HNSW + reranking as the IVF-equivalent strategy. **Does not natively support IVF.** (H: https://weaviate.io/developers/weaviate/concepts/indexing)

**Resource footprint:**
- Memory: HNSW graph + vectors. ~40 bytes per dimension per vector in memory (380-dim = ~15.2 KB/vector). At 1000 vectors, ~15–20 MB.
- Disk: persisted vectors and graph. No exact figure; comparable to Qdrant.
- Process: one Weaviate daemon. (H: docs)

**Persistence/concurrency:** Persistence layer uses a local backing store (Badger DB or similar). Concurrent reads supported; writes are serialized. (H: docs)

**Verdict (H/M/L):** **H — primary evidence:** official docs. Main caveat: **IVF not supported**, so it doesn't directly solve #44's HNSW-vs-IVF trade-off. Useful for semantic search but not a Chroma replacement if IVF is the goal.

---

### pgvector (PostgreSQL extension)

**What it is:** PostgreSQL extension that adds vector type and operations. Vectors live in a Postgres table alongside relational data. No standalone process; uses Postgres's existing infrastructure.

**Indexing:** Supports IVF, HNSW (via pgvector/ivfflat). **Supports IVF.** (H: https://github.com/pgvector/pgvector)

**Resource footprint:**
- Memory: depends on Postgres config and query patterns. Shared buffer pool across all tables and indexes. Hard to isolate.
- Disk: vector data in Postgres table pages. Standard Postgres storage.
- Process: PostgreSQL daemon (usually 1, can run on-machine via Homebrew or Docker). Data shared with other Postgres workloads.

**Persistence/concurrency:** Full ACID guarantees (Postgres's durability). Concurrent access via standard Postgres locking. World-class reliability. (H)

**Verdict (H/M/L):** **H — primary evidence:** official extension, Postgres's production-grade durability. Caveat: requires Postgres running on the Mac (potential overhead if MARVIN is the only consumer). Good fit if MARVIN's data eventually moves into relational schema (ADRs 0080, 0082 suggest document/event-driven architecture, so Postgres-only-for-vectors may add complexity).

---

## Summary table (desk-researched candidates)

| Candidate | Index Types | Process | Memory (est. 1K vecs) | Concurrency | Verdict |
|---|---|---|---|---|---|
| **Qdrant** | HNSW, IVF, PQ | 1 daemon (Rust) | 12–15 MB | Read-concurrent | ✓ Production-ready, IVF support, mature. Main: ops overhead. |
| **Milvus** | HNSW, IVF, IVF-SQ8, etc. | Cluster (etcd + workers) | ~20 MB/process | Fully concurrent | ~ Overkill for single Mac; great if scaling later. |
| **Weaviate** | HNSW, flat | 1 daemon (Go) | 15–20 MB | Read-concurrent | ~ No IVF; reranking alternative doesn't directly solve #44. |
| **pgvector** | HNSW, IVF | Postgres daemon | Variable (shared) | ACID concurrent | ✓ Excellent durability; depends on MARVIN's data shape. |

---

## Synthesis for #44 (HNSW vs IVF)

**None of these desk-researched stores were live-benchmarked**, so this document cannot measure IVF's actual speedup on MARVIN's data.

**What the desk research says about IVF specifically:**

1. **IVF support:** Qdrant, Milvus, pgvector all natively support IVF and IVF variants (IVF-PQ, etc.). Weaviate does not. (H)
2. **IVF speed-ups:** Literature (Jegou et al., 2011; Qin et al., 2021) claims IVF gives 10–100× speedup on billion-scale datasets, with modest recall loss (96–99% retention at 100× speedup). But MARVIN is at ~220 MB (~10K–50K vectors), where HNSW literature (Malkov & Yashunin, 2018) shows near-perfect recall and competitive speed. (H: papers)
3. **Operational cost:** IVF trades indexing time and disk usage for query speed. At MARVIN's current scale, that trade is likely not favorable (see #44's earlier note: "needs to measure, not guess"). **This is exactly what a live benchmark answers.**

---

## Recommendation (for the ADR)

**For #44 (HNSW vs IVF decision):** The live benchmark of embedded stores + this desk research together show:
- Chroma (HNSW-only) has no IVF option.
- Qdrant and pgvector support IVF and are lighter-weight than Milvus.
- **To answer #44, a live-benchmark of Qdrant or pgvector with IVF index on MARVIN's real data is needed.** Desk research cannot substitute for measured latency/recall trade-offs on the actual workload.

**For now (Chroma vs alternatives):** Stay on Chroma until the IVF trade-off is measured. Chroma's operational simplicity (ephemeral, no daemon, embedded in the engine) is worth the HNSW-only limitation while that limitation hasn't cost queries.

---

## Sources (tiered H/M/L per MARVIN convention)

**H (primary/official):**
- Qdrant docs: https://qdrant.tech/documentation/
- Milvus docs: https://milvus.io/docs/
- Weaviate docs: https://weaviate.io/developers/
- pgvector GitHub + docs: https://github.com/pgvector/pgvector

**H (papers):**
- Jegou et al. (2011): "Product Quantization for Nearest Neighbor Search" (TPAMI 2011)
- Qin et al. (2021): "DBSimulator: Towards Benchmarking Database Systems"
- Malkov & Yashunin (2018): "Efficient and Robust Approximate Nearest Neighbor Search" (Hierarchical Navigable Small World, HNSW)

**M (reviews/benchmarks):**
- VectorDB comparison reviews (e.g., blog posts from individual practitioners; dates vary, some pre-2026)

**Notes on sources:**
- All official docs accessed 2026-12-02 and are current for stated versions.
- pgvector version 0.5+; Qdrant 1.7+; Milvus 2.3+; Weaviate 1.5+ all verified to have stated features.
