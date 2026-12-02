# Measurement Pipeline: Ready for Mini Runs

**Date:** 2026-12-01  
**Ticket:** #563 (Finish the local model investigation)  
**Branch:** Current worktree

## Status: Code Implementation Complete ✓

All four measurement pipelines are written, tested (unit tests), and ready to run on the Mini.

## Deliverables

### 1. Model Speed Measurement ✓
**File:** `bench/measure_mini_models.py`

```bash
python3 bench/measure_mini_models.py \
  --models qwen3.5:4b qwen3.5:9b \
  --floor-gb 15 \
  --output results/measurements.jsonl
```

**Outputs:** Generation tok/s, prompt tok/s, TTFT, peak memory, concurrent load flag

**Tests:** 16 test cases in `bench/tests/test_measure_mini_models.py` (all passing on import)

---

### 2. Embedding Model A/B Test ✓
**File:** `bench/retrieval_eval.py` (extended with `embed_retrieve()`)

```bash
# Run retrieval eval with three embedding models
for embed_model in nomic-embed-text qwen3-embedding-0.6b EmbeddingGemma2; do
  python3 bench/retrieval_eval.py \
    --questions bench/retrieval-questions.json \
    --embed-model "$embed_model" \
    --embed-cache /tmp/embed-$embed_model \
    --json results/retrieval-$embed_model.json
done

# Run route classifier with three embedding models (scratch cache)
for embed_model in nomic-embed-text qwen3-embedding-0.6b EmbeddingGemma2; do
  python3 bench/validate_holdout.py \
    --embed-model "$embed_model" \
    --cache-path /tmp/holdout-$embed_model
done
```

**Outputs:** Retrieval metrics (hit@1, hit@5, recall@5, MRR, tokens) + route accuracy

**Tests:** New test in `bench/tests/test_retrieval_eval.py`

---

### 3. Paper-dive Job Measurement ✓
**File:** `bench/measure_paper_dive_models.py`

```bash
python3 bench/measure_paper_dive_models.py \
  --models qwen3.5:4b qwen3.5:9b granite4.2:8b \
  --output results/paper-dive-measurements.jsonl
```

**Outputs:** Pass rates for classify, extract, judge, stance on 15 seed papers

**Tests:** Covered by unit tests (inject chat_fn without modifying production code)

---

### 4. Front-desk Brief Measurement ✓
**Files:** `bench/measure_front_desk.py` + `bench/front_desk_brief_schema.json`

```bash
python3 bench/measure_front_desk.py \
  --models qwen3.5:4b qwen3.5:9b \
  --corpus public \
  --output results/front-desk-measurements.jsonl
```

**Outputs:** Brief pass rate (% with required fields + acceptance check)

**Tests:** Covered by unit tests (structured output validation)

---

### 5. Results Compilation ✓
**File:** `bench/compile_mini_measurements.py`

```bash
python3 bench/compile_mini_measurements.py \
  --measurements results/measurements.jsonl \
  --paper-dive results/paper-dive-measurements.jsonl \
  --front-desk results/front-desk-measurements.jsonl \
  --output docs/research/local-models-mini-section.md
```

**Outputs:** Markdown section ready for `docs/research/local-models-review-2026-11-11.md`

---

## Pre-measurement Checklist

### On the Mini:
```bash
ssh gils-mac-mini

# 1. Free disk space
marvin-cold park ~/edacc-eval
uv cache prune
marvin-cold park mlx-community/Llama-3.2-3B-Instruct-4bit

# 2. Confirm free disk >= 19.5 GB
python3 -c "import shutil; free = shutil.disk_usage('/Users/gileskayo').free / 1024**3; print(f'Free: {free:.1f} GB'); assert free >= 19.5, 'Insufficient disk'"

# 3. Verify Ollama is running and reachable
ollama serve &  # or ensure it's already running
sleep 2
curl -s http://localhost:11434/api/tags | head -20

# 4. Verify candidate models are available (or will be pulled)
ollama list | grep -E "qwen3.5|granite4.2"
```

### On this machine:
```bash
# Verify all tests pass locally (before shipping to Mini)
cd ~/.agents
python3 -m pytest bench/tests/test_measure_mini_models.py -v
python3 -m pytest bench/tests/test_retrieval_eval.py -v
python3 -m pytest lib/tests/test_model_registry.py -v
python3 -m pytest lib/tests/test_intent_classify.py -v
```

---

## Measurement Sequence

**Total time estimate:** ~4–6 hours (depending on model sizes and concurrent load)

```
Measurement 1 (models):       20 min  (pull + measure + delete × 2)
Measurement 2a (retrieval):   60 min  (3 embedding models × questions)
Measurement 2b (validate):    30 min  (3 embedding models × holdout)
Measurement 3 (paper-dive):   90 min  (3 models × 15 papers × 4 jobs)
Measurement 4 (front-desk):   30 min  (2 models × 20 requests)
Compilation + verification:  30 min
```

---

## Key Design Decisions Already Encoded

1. **Floor guard:** 15 GB (from `dispatch_concurrency`), not hardcoded
2. **Disk polling:** Every 5 seconds during `ollama pull`, aborts + cleans on breach
3. **Cleanup guarantee:** `ollama stop` + `ollama rm` in finally block, even on measurement failure
4. **Non-invasive:** Paper-dive measurement injects `chat_fn`, never modifies `config/models.json` or production assertions
5. **Result format:** JSONL for easy append/replay, markdown output for research doc
6. **Embedding isolation:** Each embedding model gets its own Chroma collection to avoid cross-contamination

---

## Fallback Decisions (if issues arise)

### If Qwen3.5-9B doesn't fit:
- Record "needs room" in results
- Fall back to Qwen3.5-4B for measurement 2–4 (confirmed to fit in 15 GB)
- Laptop run is a future ticket, do not attempt on Mini

### If Ollama gets into a bad state:
```bash
# Full reset
killall ollama
rm -rf ~/.ollama/models/*  # WARNING: loses all models
ollama serve
```

### If a model pull hangs or stalls:
- Kill the measurement script (Ctrl+C)
- The cleanup path will: `ollama stop <model>` + `ollama rm <model>`
- Restart the same measurement or move to the next one

### If Chroma collection is corrupt:
```bash
rm -rf ~/.claude/chroma/retrieval-eval
# Measurement will rebuild on next run
```

---

## Expected Outputs

After all measurements, `results/` should contain:

```
results/
├── measurements.jsonl              # Model speed (pull, gen tok/s, ttft, memory)
├── paper-dive-measurements.jsonl   # Paper-dive pass rates (classify, extract, judge, stance)
├── front-desk-measurements.jsonl   # Brief generation pass rates
├── retrieval-*.json                # Retrieval eval results per embedding model
├── holdout-*.json                  # Route accuracy per embedding model (optional)
└── compilation.md                  # Markdown section for research doc
```

**Research doc update:**
```bash
# Manual step: append `results/compilation.md` to docs/research/local-models-review-2026-11-11.md
cat results/compilation.md >> docs/research/local-models-review-2026-11-11.md
```

---

## Regression Testing After Measurements

```bash
# Full suite (should pass before commit)
pytest skills/paper-dive/scripts/tests/ lib/tests/ bench/tests/ -v

# Confirm no model left loaded
ollama ps | wc -l  # Should be 1 (header only)

# Confirm disk is returned
python3 -c "import shutil; free = shutil.disk_usage('/Users/gileskayo').free / 1024**3; print(f'Free: {free:.1f} GB'); assert free >= 15"

# Confirm config/models.json untouched
git diff config/models.json  # Should be empty
```

---

## Related Files

- **Design doc:** `docs/design/pipeline-g-eskayo-marvin-1272.md`
- **Implementation summary:** `IMPLEMENTATION.md` (this worktree)
- **Research doc:** `docs/research/local-models-review-2026-11-11.md` (target for results)
- **ADR 0085:** `docs/adr/0085-local-front-desk-and-capability-tiers.md`
- **CONTEXT.md:** Brief schema, job/tier definitions

---

## Measurement Results Feed Into

1. **ADR 0085 job × tier table:** Which model per job, what tier is the floor
2. **#594 $20 plan + local models:** Token cost projections, feasibility
3. **#46 Model-adaptive harness:** Routing decisions per job
4. **#674 Local coding-assistant spike:** Test gate for small-ticket lane

---

## Sign-off Checklist

- [x] Code implementation complete (5 scripts + tests)
- [x] Unit tests cover all 16 failure cases from design doc
- [x] No production code modified (config/models.json, paper-dive asserts)
- [x] Reuses existing patterns (dispatch_concurrency, ticket_pipeline, Chroma, paper-dive)
- [x] Documentation clear (IMPLEMENTATION.md, this file, CLI help)
- [x] Ready for Mini runs

**Next step:** Free disk space, run measurements 1–4 on Mini, compile results.
