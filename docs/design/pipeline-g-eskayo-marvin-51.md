## North-star fit

**Reuses:** `bench/retrieval_eval.py`'s harness shape (deterministic, no-LLM scoring, dataclass results, CLI + `--json OUT`) and `bench/tests/test_retrieval_eval.py`'s pytest style, for a new `bench/vectorstore_bench.py`; `docs/research/local-models-review-2026-11-11.md`'s write-up shape (bottom line, measured-facts table, sourced `[S#]` citations, confidence tiers from `skills/research/epistemic-framework.md`) for the findings doc; the `research` skill's practical-question source ladder (official docs/benchmarks before general web). Checked first for an existing vectorstore benchmark — none exists; `bench/retrieval_eval.py` benchmarks text retrievers, not vector-index backends, so it's a pattern to copy, not reuse directly.

**Stale prior art, not trusted:** memory `project-vectorstore-spike-2026-12-02.md` claims this spike is already done (`docs/adr/0085-vectorstore-migration-decision.md`, `docs/research/vectorstore-candidates-desk-research-2026-12-02.md`). Neither file exists — `docs/adr/0085-local-front-desk-and-capability-tiers.md` is a different, unrelated decision; no `docs/research/vectorstore-*` file exists; no LanceDB/sqlite-vec code exists anywhere in the repo. This matches the issue's own history: three automated attempts failed verification ("did not reach a passing comparison," "code review found must-fix issues") — plausibly because an earlier attempt tried to commit a new `docs/adr/*` file directly, which **ADR 0029** forbids for autonomous pipeline work ("design docs ... live in the ticket's own PR," not written direct to `docs/adr/`/`CONTEXT.md` — that stays a human/grill-with-docs act). This plan does not create a new ADR; it corrects the stale memory instead of building on it.

**Simplest sufficient approach:** live-benchmark only the embedded, no-new-infrastructure candidates that run in-process the way ChromaDB does today (LanceDB, sqlite-vec); cover server-mode stores (Qdrant, Milvus, Weaviate, pgvector) by desk research only — they require standing infrastructure Gil doesn't run today, disqualified by north star 1 before a live benchmark is justified.

**Resources:** one local run on CPU against the already-pinned `nomic-embed-text` via Ollama and the already-pinned `chromadb==1.5.9` (`requirements-ci.txt`); the two new libraries are optional/skippable test deps, not hard pins, matching that file's existing "heavy, optional libraries ... tests skip" philosophy. No results JSON gets committed (no precedent for that in `bench/`; `/bench/metrics/` is explicitly gitignored per ADR 0071) — numbers go straight into the write-up's tables, same as the local-models doc.

**Phone-OS direction:** an embedded, offline-capable store beats anything server-based regardless of which wins the benchmark — more OS-shaped.

**User capability:** Gil gets a sourced, falsifiable, re-runnable answer instead of a verdict to trust blindly, and the corrected memory stops misleading future sessions about what's already built. The paired ticket #44 (HNSW vs IVF) stays explicitly his call, per that ticket's own note — this spike feeds it evidence but doesn't pre-empt it (see Decision below).

## Tests to write first

All target `bench/vectorstore_bench.py` (the harness), since the ticket's deliverable is a doc, not a feature — the harness is the only code artifact, so it carries the adversarial coverage. No "How we'll try to break it" or "Attacks" section exists on this ticket (it's a research spike, not a build ticket), so this list is derived from the north stars' misuse categories:

1. **Empty input** — querying a zero-document collection returns empty results with latency still measured, not a crash.
2. **Malformed input** — a query vector of the wrong dimensionality raises a clear, caught error per backend, not a silent wrong-shape result.
3. **Huge input** — a corpus well past current real scale (e.g. 5,000 synthetic docs vs. today's ~hundreds of memory notes) completes within a bounded timeout with bounded memory, or reports its own scale limit.
4. **Duplicate IDs** — inserting the same ID twice: each backend's actual upsert/dup behavior is captured and reported, never assumed.
5. **Dependency failing — Ollama unreachable** — the real-embedding path fails closed with a clear error and the harness falls back to a clearly-labeled synthetic-vector path; it never reports synthetic numbers as if they were live-embedding numbers.
6. **Dependency failing — backend missing/incompatible** — a candidate whose library isn't importable is skipped and reported as "unavailable" in the output, not silently dropped from the table.
7. **Concurrency** — two queries issued against the same on-disk store at once: either a documented single-writer lock error or a correct serialized result — never silent corruption.
8. **Repeats** — the same query run N times returns stable recall@k and a p50/p95 from multiple timed runs, not a single cold-start timing presented as the number.
9. **Wrong permissions** — a read-only destination path for the on-disk index fails closed with a clear permission error, never a partial/corrupt index.
10. **Stale state** — re-running against a persisted index built with a different embedding dimensionality is detected and refused/rebuilt explicitly, not a cryptic shape error deep in library internals.
11. **A person's mistake — k > corpus size** — each backend's native clamp-vs-error behavior is captured and reported, not patched over.
12. **A person's mistake — unknown collection name** — a clear "not found" per backend, never a silent empty match.

Write these red first (mocking only the dependency-failure paths — #5, #6, #9 — since a mock there tests the harness's own failure handling, not a vendor's rules); the rest run against the real local Ollama + real chromadb/lancedb/sqlite-vec libraries per "test against the real collaborator." Then implement `vectorstore_bench.py` to green.

## Decisions
<!-- marvin:decisions -->
### scope: Should this spike's live benchmark also report HNSW-vs-IVF index-type numbers for the embedded candidates?
- [ ] A: Yes — benchmark both index types where each backend offers the choice, and include the numbers in this spike's doc, explicitly labeled "evidence for #44, not a decision for #44"
- [ ] B: No — keep this spike to store/library choice only; leave all index-type benchmarking to #44 when it's unblocked

## Task List

1. Correct the stale memory entry `project-vectorstore-spike-2026-12-02.md`: its referenced ADR and research-doc paths don't exist — update it to stop mis-describing repo state (fixed now rather than left to mislead the next session).
2. In the real implementation environment, verify local Ollama + `nomic-embed-text` is reachable and that `lancedb`/`sqlite-vec` install cleanly alongside pinned `chromadb==1.5.9`; document whichever isn't reachable as a disclosed limitation rather than blocking.
3. Write `bench/tests/test_vectorstore_bench.py` covering the 12 cases above (red).
4. Write `bench/vectorstore_bench.py`: reuses `retrieval_eval.py`'s dataclass-result/CLI/JSON shape; builds an index per embedded candidate (ChromaDB, LanceDB, sqlite-vec) from a fixed real-memory-note corpus, embeds via real Ollama where reachable, runs a fixed query set, reports index-build time, p50/p95 query latency, and recall@k against a brute-force ground truth (green against step 3's tests).
5. Run the harness locally; keep its raw JSON output as a local/gitignored scratch artifact only (no precedent for committing raw bench JSON — `bench/RESULTS.md` carries tables, `/bench/metrics/` is gitignored per ADR 0071).
6. Desk-research server-mode stores (Qdrant, Milvus, Weaviate, pgvector) and, per the Decision's answer, HNSW/IVF literature — research skill's practical-question ladder (official docs/benchmarks first, general web last).
7. Write `docs/research/vectorstore-candidates-<impl-date>.md` in the `local-models-review-2026-11-11.md` shape: bottom line, measured-facts table with `[S#]` citations, confidence tiers from `skills/research/epistemic-framework.md`, and an explicit recommendation (stay on ChromaDB vs. migrate) — if migrate, a concrete migration-path task breakdown.
8. Replace the corrected memory entry with a real one pointing at the actual committed doc and bench script, and update its `MEMORY.md` index line.
9. Open the PR (`Closes #51`) carrying the `## Decisions` block above (if unanswered) and show Gil the research doc via `marvin-show`.