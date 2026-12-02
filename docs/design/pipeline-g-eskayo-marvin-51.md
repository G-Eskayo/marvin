## North-star fit

**Reuses:** the evidence-log convention in `bench/RESULTS.md` and the confidence-tiered write-up format already used in `docs/research/local-models-review-2026-11-11.md` (bottom-line-first, numbered sources `[S1]…`, Established/Contested/Speculative/Unknown tiers from `skills/research/epistemic-framework.md`) — same pattern sibling ticket #1263 ("Evaluate XERJ") commits to reusing. The current ChromaDB usage itself (`chromadb.PersistentClient`, embedded/local, no server — `skills/qa-agent/scripts/qa_query.py:17,30`) is the baseline to benchmark *against*, not something to reimplement.

**Simplest sufficient approach:** a throwaway benchmark script under `bench/`, run against MARVIN's *real* existing collections (`qa-knowledge`, `paper-knowledge`, route classifier embeddings), not synthetic data or a new abstraction layer — matches "research efficiency: start from what's known, research only the gaps" and "composability: search for something to reuse before writing anything new."

**Where it spends/saves:** small one-time compute cost to run the benchmark on a single machine; the payoff is avoiding a bigger future cost — either a blind migration off ChromaDB, or indefinitely carrying an unexamined choice across qa-agent, paper-dive, self-improve, research-colony and route.py (34 files reference ChromaDB today).

**Phone-OS direction:** indirect — a faster/lighter local vector store would help every retrieval-backed skill, but this ticket produces no shipped capability.

**User capability:** this is Gil's own infrastructure decision, not user-facing; the deliverable (evidence + recommendation) makes *his* next decision (#44, HNSW vs IVF) better-informed rather than taking it from him — #44 stays explicitly owner-held.

**Critical correction to the ticket's self-description:** the issue currently has no "What to build" section at all (confirmed by `gh issue view 51`) — an earlier triage comment on this same issue already flagged exactly this gap ("This ticket is missing: a 'What to build' section. Add those and it can be picked up"). It was released from hold anyway and dispatched into an automated implementation+verification loop that failed after 3 iterations ("mixed" verdict). Root cause: this is a `research-spike` ticket whose own template says "the deliverable is an answer/scoping doc, not an implementation" — there is no code diff to compare pass/fail. Running it through a code-tuning verification loop was a category mismatch, not a quality failure in the research itself. This plan's completion criteria are the ticket's own three acceptance-criteria checkboxes (cited evidence, written-up findings, explicit recommendation), not a code comparison.

## Tests first — what would break this benchmark's validity

(The ticket has no "How we'll try to break it" section; synthesized from the sibling ticket's template — #1263 — and the north-star adversarial-testing principle, applied to a research methodology rather than code.)

1. **Synthetic/toy workload instead of real data** — must benchmark against MARVIN's actual `qa-knowledge`/`paper-knowledge`/route-classifier collections, not a made-up corpus.
2. **Single run per store** — N≥3 repeats per metric per candidate (mirrors `bench.py --repeat`), results shown mean ± σ.
3. **Mismatched configs** — comparing stores at different default similarity metrics, k, or index params is not apples-to-apples; every candidate must be configured to match current Chroma behavior before comparing.
4. **Resource ceiling breach** — a candidate that needs more memory/disk than the host has must fail the comparison cleanly and get recorded as "doesn't fit," not crash the host or silently swap.
5. **Embedding incompatibility** — a candidate that can't ingest existing nomic-embed vectors as-is must have its required re-embedding cost (time, compute) measured and counted, not ignored.
6. **Added standing load** — a candidate requiring a running server process (vs. current embedded/local `PersistentClient`) must be flagged as an operational-complexity cost even if it wins on raw latency.
7. **Concurrent/stale access** — a candidate under concurrent read+write (mirrors cross-machine data sync, `cross_machine_merge.py`) must not corrupt data or silently drop writes.
8. **Person's mistake** — wrong collection name or mismatched embedding dimension fed to a candidate must fail closed with a clear error, not return silently-wrong nearest neighbors.
9. **Migration cost blind spot** — a recommendation to switch must count the cost of re-indexing the real existing collections across all 34 ChromaDB call sites, not just report raw benchmark numbers.
10. **Scope creep into owner-held decisions** — the write-up must not quietly decide #44 (HNSW vs IVF, held) or duplicate #1263's XERJ evaluation; both stay explicitly out of this spike's conclusion, cited as related but separate.
11. **Verify fails silently** — if the recommendation in the doc changes later without a re-run backing it, that's itself a defect (mirrors "verify fails when code changes without a test changing").

## Decisions
<!-- marvin:decisions -->
### candidates: Which alternative vector stores to benchmark against ChromaDB? (pick any)
- [ ] A: Qdrant (embedded/local mode)
- [ ] B: LanceDB
- [ ] C: sqlite-vec (or pgvector-lite equivalent)
- [ ] D: FAISS (library only — no built-in persistence/metadata, would need wrapping)
- [ ] E: All of A–D

### workload: Which existing collection(s) should the benchmark run against? (pick any)
- [ ] A: `qa-knowledge` (code/docs recall — qa-agent's primary use)
- [ ] B: `paper-knowledge` (citation-graph traversal — paper-dive)
- [ ] C: route.py classifier embeddings (small, latency-sensitive, hot path)
- [ ] D: All three, reported separately (most representative, more runtime)

### hardware: Which machine should run the benchmark?
- [ ] A: Mac mini only (primary automation host)
- [ ] B: MacBook only
- [ ] C: Both, to see if the recommendation changes under different headroom

### scope: Does this spike's conclusion stay strictly "swap the vector-store engine, keep current index/embedding choices," excluding #44's HNSW-vs-IVF question and #1263's full XERJ agent-memory evaluation?
- [ ] Yes — pure engine-swap question only, feeds #44 as input but doesn't answer it
- [ ] No — fold in a HNSW/IVF-per-candidate comparison too (expands scope and runtime)

## Task List

1. Export the real workload: pull the current query set + corpus snapshot from `qa-knowledge` / `paper-knowledge` / route-classifier collections per the `workload` decision — no synthetic data.
2. Stand up each candidate from the `candidates` decision locally, embedded/local-first (matching current architecture), loaded with the same corpus and reusing existing nomic-embed vectors where format-compatible; document re-embed cost where not.
3. Write a throwaway benchmark script under `bench/` (e.g. `bench/vector_store_bench.py`), reusing the `bench/` N≥3-repeat / JSON-results convention, covering the metrics (query latency p50/p95, index/build time, disk footprint, memory footprint, recall@k vs. current Chroma as ground truth) and the adversarial cases in "Tests first" above.
4. Run the benchmark on the machine(s) from the `hardware` decision; save raw results as JSON under `bench/results/`.
5. Write `docs/research/chromadb-vs-alternatives-2026-12-02.md` in the established format (bottom-line first, numbered sources, confidence tiers), citing the benchmark JSON plus any public benchmark/licensing/maintenance-status research needed to fill gaps the local run can't measure (e.g. community adoption, release cadence).
6. Add the evidence-log entry + recommendation to `bench/RESULTS.md` per the research-behind-decisions convention.
7. State the explicit recommendation (adopt / stay on ChromaDB / revisit later) and how it feeds #44, respecting the `scope` decision — without deciding #44 itself.
8. Tick off issue #51's three acceptance-criteria checkboxes against the finished doc; comment on #51 linking the research doc and bench results (not a code diff).
9. If the recommendation implies a migration, file a separate owner-facing ticket with its own Decisions section — no migration work happens inside this spike.