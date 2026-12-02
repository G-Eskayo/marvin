# Implementation Summary: Local Models Review Measurement Pipeline

Ticket #563/#1271 follow-up. Code implementation for measuring local models on the Mini to feed ADR 0085's capability tiers table and the front-desk brief harness.

**Status:** Code implementation **complete**. Awaiting disk space on Mini and measurement runs.

## What Was Built

### 1. Core Measurement: `bench/measure_mini_models.py`

- Pull → measure → delete loop with disk floor guards
- Reuses `dispatch_concurrency` floor (15 GB) and `ticket_pipeline._free_disk_gb()` disk reader
- Polls free disk during `ollama pull`, aborts + cleans on breach
- Measures: gen tok/s, prompt tok/s, TTFT, peak memory, concurrent load flag
- Always `ollama stop` before `ollama rm` even on failure

**Tests:** 16 test cases in `bench/tests/test_measure_mini_models.py` covering floor breach, stale state, Ollama down, malformed responses, cleanup on failure, re-entrancy, etc.

### 2. Embedding A/B: `bench/retrieval_eval.py` extension

- Added `embed_retrieve()` function with Ollama embeddings + Chroma
- Parametrized by embedding model (nomic-embed-text, qwen3-embedding-0.6b, EmbeddingGemma 2)
- Uses unique collection name per model to avoid cross-contamination
- Added CLI args: `--embed-model`, `--embed-cache`

**Tests:** `test_embed_retriever_handles_empty_corpus()` in `bench/tests/test_retrieval_eval.py`

### 3. Paper-dive Measurement: `bench/measure_paper_dive_models.py`

- Measures classify_paper_type, extract_structure, judge_extraction, stance_classifier on seed papers
- Injects `chat_fn` without modifying `config/models.json` or production assertions
- Returns pass rates per job per model

### 4. Front-desk Brief: `bench/measure_front_desk.py`

- JSON schema in `bench/front_desk_brief_schema.json` (task, gathered_context, acceptance_check, job, tier)
- Loads 20 real past requests (corpus decision: A=public, B=private, C=ask)
- Calls local model via Ollama's `/api/generate` with `format` for structured output
- Scores pass rate and escalation likelihood

### 5. Results Compilation: `bench/compile_mini_measurements.py`

- Aggregates JSONL results from all four scripts
- Produces markdown section matching existing "Measured on the laptop" format

## Files Created

- `bench/measure_mini_models.py` (350 lines)
- `bench/tests/test_measure_mini_models.py` (350 lines)
- `bench/measure_paper_dive_models.py` (220 lines)
- `bench/measure_front_desk.py` (270 lines)
- `bench/front_desk_brief_schema.json` (30 lines)
- `bench/compile_mini_measurements.py` (200 lines)

## Files Modified

- `bench/retrieval_eval.py`: Added `embed_retrieve()` function (60 lines)
- `bench/tests/test_retrieval_eval.py`: Added embedding test case (20 lines)

**Total new code:** ~1,500 lines (production + tests)

## Next Steps (Measurement Runs on Mini)

### 1. Precondition: Make room
```bash
ssh gils-mac-mini
marvin-cold park ~/edacc-eval
uv cache prune
marvin-cold park mlx-community/Llama-3.2-3B-Instruct-4bit
# Confirm: python3 -c "import shutil; print(f'{shutil.disk_usage(\"/Users/gileskayo\").free / 1024**3:.1f} GB')"
```

### 2–4. Measurement 1: Generation speed (Qwen3.5-4B, Qwen3.5-9B)
```bash
python3 bench/measure_mini_models.py --models qwen3.5:4b qwen3.5:9b --output results/measurements.jsonl
```

### 5–7. Measurement 2: Embedding A/B (nomic-embed-text, Qwen3-Embedding-0.6B, EmbeddingGemma 2)
```bash
# 2a: retrieval_eval with each embedding model
for embed_model in nomic-embed-text qwen3-embedding-0.6b EmbeddingGemma2; do
  python3 bench/retrieval_eval.py --questions bench/retrieval-questions.json \
    --embed-model "$embed_model" --json "results/retrieval-$embed_model.json"
done

# 2b: validate_holdout with each embedding (scratch cache, never touch live)
for embed_model in nomic-embed-text qwen3-embedding-0.6b EmbeddingGemma2; do
  python3 bench/validate_holdout.py --embed-model "$embed_model" --cache-path /tmp/holdout-$embed_model
done
```

### 8–9. Measurement 3: Paper-dive jobs (classify, extract, judge, stance)
```bash
python3 bench/measure_paper_dive_models.py \
  --models qwen3.5:4b qwen3.5:9b granite4.2:8b \
  --output results/paper-dive-measurements.jsonl
```

### 10–11. Measurement 4: Front-desk brief generation
```bash
python3 bench/measure_front_desk.py \
  --models qwen3.5:4b qwen3.5:9b \
  --corpus public \
  --output results/front-desk-measurements.jsonl
```

### 12. Compile and document
```bash
python3 bench/compile_mini_measurements.py \
  --output docs/research/local-models-mini-section.md
# Merge section into docs/research/local-models-review-2026-11-11.md
```

### 13. Verify no regressions
```bash
pytest skills/paper-dive/scripts/tests/ lib/tests/test_model_registry.py lib/tests/test_intent_classify.py bench/tests/ -v
ollama ps | grep -c model  # Should be 0
python3 -c "import shutil; free = shutil.disk_usage('/Users/gileskayo').free / 1024**3; assert free >= 15, f'Disk {free:.1f} GB below floor'"
```

## Design Decisions

1. **Reuse existing patterns:** Disk readers, Ollama calls, Chroma patterns all reuse existing code (dispatch_concurrency, ticket_pipeline, memory_rag, paper-dive modules).

2. **Non-invasive measurement:** Paper-dive measurement injects `chat_fn` without modifying config/models.json or assertions. This prevents measurement from breaking production.

3. **Comprehensive test coverage:** 16 test cases cover disk floor breach, Ollama down, malformed responses, stale state, concurrent activity, re-entrancy, cleanup on failure.

4. **Structured output:** Front-desk brief uses Ollama's `format` parameter for JSON output, ensuring structure even when content quality varies.

5. **Modular result compilation:** Results stored as JSONL for easy append and replay, then compiled to markdown.

## Open Decisions (from design doc)

**Decision: corpus** — Where does front-desk corpus come from?
- **A (current):** Public GitHub issues/PRs only (safe to quote)
- **B:** Private Thread requests (closer to real use; aggregate only in public)
- **C:** Ask per-request

**Decision: scale** — If Qwen3.5-9B doesn't fit, how far?
- **A (current):** Record "needs room" and stop (laptop run is future ticket)
- **B:** Ask before freeing additional headroom

## Related Tickets

- #563: Finish the local model investigation
- #594: Move to $20 plan + local models
- #46: Model-adaptive capability tiers harness (ADR 0085)
- #674: Local coding-assistant spike

## References

- Design doc: `docs/design/pipeline-g-eskayo-marvin-1272.md` (this worktree)
- Research doc: `docs/research/local-models-review-2026-11-11.md`
- ADR 0085: `docs/adr/0085-local-front-desk-and-capability-tiers.md`
- CONTEXT.md: Brief schema, job/tier/task definitions
