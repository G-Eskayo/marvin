## North-star fit

**Reuses:** `bench/retrieval_eval.py`'s harness shape (marvin#705) — score against known ground truth locally, no LLM judge, per-candidate error capture (`_failed()`), summary table + JSON output — and `bench/lib/memory_rag.py`'s `OllamaEmbeddingFunction`/`nomic-embed-text` wiring as the control arm. `skills/research-colony/scripts/correlate.py` already shows the "chromadb not installed → skip, don't crash" degradation pattern to copy for candidate stores that aren't installed.

**Why this is the simplest sufficient approach:** benchmark against MARVIN's *real* data (the existing `qa-knowledge`/`research-feed` collections in `~/.claude/chroma`, measured at 219 MB today — CONTEXT.md's storage plan puts all of MARVIN's text at ~1.7 GB/Mac) rather than synthetic at-scale data. Per the research-efficiency principle, start from what's known and measure the actual workload, not a hypothetical one.

**Resource cost:** spends live benchmark compute only on embedded, no-daemon candidates (sqlite-vec, LanceDB) that could realistically replace Chroma without adding a watched process; server-mode stores (Qdrant, Milvus, Weaviate) get a desk-research pass (cited docs/benchmarks) first, since standing up a server just to measure it contradicts "minimise resources" when its operational cost alone may rule it out.

**Phone-OS direction:** an embedded, file-based store with no separate process to supervise is more OS-shaped than one needing a daemon Vitals would have to watch — consistent with ADR 0080's "one file per Mac" ethos.

**More capable, not more automated:** this is a one-time, cited decision input for Gil, not a new automation — it replaces inertia ("we're already on Chroma") with evidence, and feeds #44 (held, explicitly "needs Gil's call — not something an agent should decide unilaterally") without pre-deciding it.

**Scope check against #44:** Chroma only supports HNSW, not IVF, so the HNSW-vs-IVF choice in #44 is really "stay on Chroma(HNSW) vs. move to a store offering IVF/IVF-PQ." This ticket produces that evidence (per-candidate index-type support, measured recall/latency) but does **not** make the HNSW-vs-IVF call itself — that stays in #44, as its ticket states.

## Tests (written first)

The ticket has no "How we'll try to break it" section (research-spike template, no Attacks list). The one concrete artifact this spike produces is a benchmark script (`bench/vectorstore_bench.py`), so I derive adversarial cases for it from ADR 0063 and the existing patterns above, and write these as the harness's own test suite before the comparison logic:

1. **Empty collection** — zero documents indexed → returns an empty/zero-row summary, no crash (mirrors `memory_rag`'s `count == 0` guard).
2. **Degenerate query** — empty string, whitespace-only, pure punctuation → no match, not an exception.
3. **Candidate dependency missing** — `lancedb`/`sqlite-vec` package not installed → that candidate's row is recorded as an error (`_failed()`-style), the rest of the run still completes.
4. **Embedding backend down** — Ollama unreachable → every candidate using it degrades to a logged error row within a timeout, never a hang (reuse `memory_rag`'s try/except + timeout).
5. **Malformed/huge input** — duplicate IDs in one `add()` batch, a multi-MB single document, binary bytes in text — must not corrupt the persistent store; verified with a post-add `count()`/integrity check.
6. **Concurrent access** — a second process opens the same persistent path while the benchmark writes → no corruption (WAL-equivalent expected per ADR 0080); a genuine lock conflict fails loudly, never silently.
7. **Stale state** — a leftover collection/index from a previously interrupted run → rerun rebuilds cleanly via a `force_rebuild` path, never silently merges/duplicates (mirrors `memory_rag._get_collection`).
8. **Wrong permissions** — benchmark pointed at a read-only or nonexistent parent directory → fails loudly with a clear message, never silently creates an empty store (ADR 0080 precedent: "fail to open, loudly").
9. **Repeats** — running the full benchmark twice on the same data yields the same ranking/metrics within tolerance (no nondeterministic drift).
10. **A person's mistake** — benchmark accidentally pointed at the live `~/.claude/chroma` path → the harness is read-only against production collections (query only); any write-path test (adds, deletes, rebuilds) runs only against an isolated temp directory, never the real store. This is also why the comparison uses the real `qa-knowledge`/`research-feed` collections for the *read/query* side — a mock collection would hide Chroma's actual persistence/concurrency behavior, which is exactly what's being tested.

## Decisions
<!-- marvin:decisions -->
### scope: Which alternative vector stores get a live benchmark vs. desk research only?
- [ ] A: Live-benchmark embedded, no-daemon stores only (sqlite-vec, LanceDB) against ChromaDB; cover server-mode stores (Qdrant, Milvus, Weaviate, pgvector) by desk research (cited docs/benchmarks) only
- [ ] B: Also stand up and live-benchmark one server-mode store (e.g. Qdrant) despite the extra process, since it's the most common IVF-capable option
- [ ] C: Skip comparison stores entirely — answer only via desk research (no code), close as "stay on Chroma, revisit at Nx scale"

### test-scale: What data scale to benchmark at?
- [ ] A: Today's real scale only (current `~/.claude/chroma` collections, ~219 MB)
- [ ] B: Today's scale plus a synthetic 10x/100x projection, to see where Chroma's HNSW would start to strain

### writeup: Where do the findings land?
- [ ] A: A new ADR (informs, but does not decide, #44)
- [ ] B: A memory entry only (reference-type, since no code changes either way)
- [ ] C: Both — ADR for the decision record, memory entry as a pointer to it

## Task List

1. Write `bench/vectorstore_bench.py` test suite first (cases 1–10 above), against a temp-directory fixture — no real data, no network, following `bench/compare_route_classifiers.py`'s held-out-fixture style.
2. Build the harness: load N real documents from the existing `qa-knowledge`/`research-feed` collections (read-only), embed once via the existing `nomic-embed-text`/Ollama path, index into ChromaDB (control) and each in-scope embedded candidate (per Decision `scope`), run identical queries, score latency/recall/footprint — output a summary table + JSON, matching `retrieval_eval.py`'s `render()`/`run()` shape.
3. Make the harness degrade gracefully per candidate (missing package, unreachable backend) so one candidate's failure doesn't block the others' results.
4. Run the benchmark against real local data at the scale(s) fixed by Decision `test-scale`; capture raw output under `bench/` (JSON + rendered table), not scratch files.
5. Desk-research pass (cited: official docs/benchmarks, dated, tiered H/M/L per the house convention in `docs/research/knowledge-graphs-2026-10-26.md`) for any stores placed out of live-benchmark scope by Decision `scope`, covering: resource footprint, persistence/concurrency model, HNSW/IVF/IVF-PQ support.
6. Write up findings per Decision `writeup`: the comparison table, cited evidence for desk-researched stores, and an explicit recommendation on whether to migrate off ChromaDB — feeding #44's HNSW-vs-IVF decision as evidence, without deciding it.
7. `marvin-show` the rendered benchmark table and writeup doc to Gil.