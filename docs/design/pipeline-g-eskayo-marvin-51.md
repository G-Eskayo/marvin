Now I have everything needed. Writing the plan.

## North-star fit

**Reuses** (before adding anything new):
- `bench/retrieval_eval.py`'s `run()`/`render()`/`score()`/`_failed()` shape (marvin#705): score against known ground truth locally, no LLM judge, per-row error capture so one failure doesn't block the rest, summary table + JSON output.
- `bench/lib/memory_rag.py`'s `_get_collection()`/`OllamaEmbeddingFunction` wiring as the ChromaDB control arm (same `~/.claude/chroma` path, `nomic-embed-text` model, graceful `count()==0`/exception → empty-result degradation).
- `skills/research-colony/scripts/correlate.py:54-59`'s exact degradation pattern for an optional candidate package: `try: import chromadb; except ImportError: print(..., file=sys.stderr); return []` — the model for "sqlite-vec/lancedb not installed → that candidate's row is skipped, not a crash."

**Why this is the simplest sufficient approach — and the key correction from history:** this ticket has failed automated verification **twice today** (2026-12-02), both times after a full build of a comprehensive harness (`bench/vectorstore_bench.py`, ~572 lines) + test suite (~392 lines) + desk research + draft ADR 0086 — all of which I recovered from `backup/pipeline/g-eskayo/marvin#51-20261202` (the branch itself is clean/unstarted; the work was swept to backup by the cleanup job and never merged). The backup's own status note says the harness was "built and tested... ready to run" but **never actually completed a live run** — the first failure was "did not reach a passing comparison after 3 iterations," the second was "code review found must-fix issues." That points at two root causes, not one:
1. The automated loop was treating a **live run against real Ollama + real `~/.claude/chroma` data** as part of the pass/fail bar, inside a sandboxed pipeline worktree that may not have a reachable Ollama daemon or network access on every iteration — an un-passable gate, not a code bug.
2. ~1000 lines of new harness + test code for what the ticket itself labels *"a research spike — the deliverable is an answer/scoping doc, not an implementation"* is more surface than the acceptance criteria require, and more surface for review to flag.

Per north star 1 (minimise resources, shed low-priority work rather than retry the same failing thing a third time) and the Colton check (find the principle, not imitate the previous attempt's scale), the simplest sufficient approach is: decouple "tests that must pass automatically" (deterministic, offline, mocked embeddings — no live Ollama/network dependency, so the pipeline's own verification loop can actually reach green) from "the live comparison run" (a documented, human-triggerable step whose captured output gets committed afterward, not a CI precondition). I surface this split explicitly as a Decision below since it's the most likely fix for the repeated failure, and I'm not in a position to unilaterally confirm the pipeline sandbox's Ollama reachability.

**Resource cost:** no new daemon; reads `~/.claude/chroma` read-only; any new dependency (sqlite-vec/lancedb) is optional-import, mirroring `correlate.py`. Desk research covers server-mode stores (Qdrant, Milvus, Weaviate, pgvector) — already done once, in the backup branch, and reusable almost verbatim (dated 2026-12-02, same day) rather than re-researched. Per MARVIN's self-reliance decision ("nothing new goes under `~/.claude`" — `docs/adr/0080-one-store-per-mac-marvin-db.md:12-13`), any new state this work produces goes under `bench/` or a temp dir, never a new path under `~/.claude`.

**Phone-OS / capability fit:** this is a one-time, cited evidence input for Gil's own `#44` ("needs Gil's call — not something an agent should decide unilaterally"). It makes him more capable to decide, not less — it must not pre-decide `#44`, only feed it.

**Scope boundary vs #44:** unchanged from the recovered plan — ChromaDB only supports HNSW, so `#44`'s "HNSW vs IVF" question only has an "IVF" option if an alternative store is actually recommended here. This ticket supplies that evidence; it does not make the index-type call.

## Tests (written first)

The issue has no "How we'll try to break it"/Attacks list (research-spike template; a 2026-08-27 triage comment also flagged it as missing a "What to build" section, which is still absent — I'm inferring "what to build" from the acceptance criteria plus the two prior real attempts' already-demonstrated scope, stated here rather than guessed silently). The one artifact this spike produces that can be "broken" is the benchmark harness, so tests come from ADR 0063 ("tests try to break it") applied to that harness — same 10 cases as the recovered plan, since the record shows the test *design* wasn't what failed; the live-run gate was:

1. **Empty collection** — zero documents indexed → empty/zero-row summary, no crash.
2. **Degenerate query** — empty string, whitespace-only, punctuation-only → no match, not an exception.
3. **Candidate dependency missing** — `lancedb`/`sqlite-vec` not installed → that row records an error (`correlate.py`-style), the rest of the run completes.
4. **Embedding backend down** — Ollama unreachable (mocked: connection refused / timeout) → every candidate using it degrades to a logged error row within a bounded timeout, never a hang.
5. **Malformed/huge input** — duplicate IDs in one `add()` batch, a multi-MB document, binary bytes in text → no corruption of the (temp) store, verified by a post-add `count()`/integrity check.
6. **Concurrent access** — a second process opens the same persistent temp path while the harness writes → no corruption; a genuine lock conflict fails loudly.
7. **Stale state** — a leftover collection from an interrupted prior run → rerun rebuilds cleanly via a `force_rebuild` path, never silently duplicates (mirrors `memory_rag._get_collection`).
8. **Wrong permissions** — harness pointed at a read-only or nonexistent parent directory → fails loudly, never silently creates an empty store.
9. **Repeats/determinism** — running the harness twice on the same fixture data yields the same ranking within tolerance.
10. **A person's mistake** — harness accidentally pointed at the live `~/.claude/chroma` path → read-only against it (query only); every write-path test (add/delete/rebuild) runs only against an isolated temp directory. This is also why cases 1–9 above run against a **temp-directory fixture with a mocked/stub embedding function**, not live Ollama — so this entire suite is deterministic and runs with no network and no live service, addressing the probable root cause of both prior failures.

All 10 are written against `bench/compare_route_classifiers.py`'s held-out-fixture style, before any harness/comparison logic.

## Decisions
<!-- marvin:decisions -->
### scope: Which alternative vector stores get a live benchmark vs. desk research only?
- [ ] A: Live-benchmark embedded, no-daemon stores only (sqlite-vec, LanceDB) against ChromaDB; cover server-mode stores (Qdrant, Milvus, Weaviate, pgvector) by desk research only
- [ ] B: Also stand up and live-benchmark one server-mode store (e.g. Qdrant) despite the extra process
- [ ] C: Skip live comparison code entirely — answer via desk research only (reuse the recovered 2026-12-02 research almost as-is), given two prior attempts already burned their iteration budgets trying to build live-benchmark code without reaching a passing run

### verification-bar: What must pass automatically before this PR can merge?
- [ ] A: Only the harness's own offline test suite (the 10 cases above, mocked embeddings, no live Ollama/network) — the live run against real `~/.claude/chroma` data is a separate, manually-triggered step whose captured output (JSON + table) is committed afterward, not a merge gate
- [ ] B: The automated build loop must also execute and pass a live run against real data and a reachable Ollama, same bar the two prior attempts were held to

### test-scale: What data scale to benchmark/research at (if scope includes any live run)?
- [ ] A: Today's real scale only (current `~/.claude/chroma` collections, ~219 MB)
- [ ] B: Today's scale plus a synthetic 10x/100x projection

### writeup: Where do the findings land?
- [ ] A: A new ADR (decision record, informs but doesn't decide #44)
- [ ] B: A memory entry only (reference-type)
- [ ] C: Both — ADR for the record, memory entry as a pointer to it

## Task List

1. Recover the reusable desk research from `backup/pipeline/g-eskayo/marvin#51-20261202` (`docs/research/vectorstore-candidates-desk-research-2026-12-02.md`) — re-verify its citations are still live/accurate, then bring it into this branch rather than re-researching Qdrant/Milvus/Weaviate/pgvector from scratch.
2. Write the harness's offline test suite first (the 10 cases above) against a temp-directory fixture with a mocked embedding function — no real data, no network — following `bench/compare_route_classifiers.py`'s fixture style.
3. Build the harness per Decision `scope`: ChromaDB (control, via `memory_rag._get_collection`'s wiring) vs. in-scope embedded candidates, each wrapped in `correlate.py`'s import-guard pattern; score latency/recall/footprint; output a summary table + JSON matching `retrieval_eval.py`'s `run()`/`render()` shape. (Skipped entirely if Decision `scope` = C.)
4. Per Decision `verification-bar`: if A, explicitly mark the live-data run as a separate documented step (not part of this PR's automated test gate) and capture its output under `bench/vectorstore-results/` once run; if B, the live run must complete inside the automated loop before the PR is proposed — flag to the triage/build agent that this requires a reachable Ollama in the pipeline worktree, since that reachability is unverified from here.
5. Run the benchmark at the scale(s) fixed by Decision `test-scale` (or skip, if Decision `scope` = C), capturing raw output under `bench/vectorstore-results/`.
6. Write up findings per Decision `writeup`: comparison table (if any live run), cited desk research for out-of-scope stores, and an explicit recommendation on whether to migrate off ChromaDB — feeding `#44`'s HNSW-vs-IVF decision as evidence, without deciding it.
7. `marvin-show` the rendered table (if any) and the writeup doc to Gil.