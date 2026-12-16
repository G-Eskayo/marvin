1. Resolve `fixtures-source`, `baseline-today`, `box-provisioning` decisions (or proceed on the recommended options and flag that choice in the PR).
2. Provisioning/preflight: verify Ollama ≥0.40.15 with the MLX runner on both Macs; confirm vllm-metal is reachable on the Mini; install Ollama (CPU) + build an AVX `llama-server` on mac-mini-2012.
3. Build the frozen fixtures (`bench/tasks/task-0XX-*` for classify/judge; a 500-row embedding set) per the `fixtures-source` decision.
4. Write tests 1–16 above against a real local test HTTP server, before any implementation.
5. Implement the `/v1` client: chat/completions + embeddings, streaming for TTFT, usage-field parsing with "unknown" (never 0) fallback, non-thinking flag + response-side verification for Qwen3.5.
6. Implement the metrics wrapper: tokens/s, TTFT p50/p95, batch wall-clock, peak RSS (sampled), compressed memory (extend `test_slot.parse_vm_stat`'s pattern), warm/cold tagging, concurrency-safe per-request attribution.
7. Implement the arm scheduler: interleaves A–D, repeats each 3×, runs at 1 and 4 concurrency, gates every run through `memory_guard.check()` (macOS) / `test_slot.free_memory()` (the box).
8. Implement the accuracy gate (95%/no flips/cosine ≥0.999/holdout ≥87.5%, reusing `validate_holdout.py` and `judge_run`/`score_correctness`) that short-circuits before any arm's own thresholds.
9. Implement result writing: per-arm table + adopt/skip verdict into `bench/RESULTS.md` and the PR, raw runs kept alongside.
10. Run the real sweep on both Macs and the box; show results via `marvin-show`.
11. File the `config/models.json` follow-up the verdict implies (closing the loop #1211 left open), and a follow-up ticket for anything the verdict defers.