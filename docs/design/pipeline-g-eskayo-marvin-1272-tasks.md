**Phase A — gated, testable tooling this PR ships (all mocked, no live Ollama/network required):**

1. `bench/measure_local_models.py`: disk-floor guard (`dispatch_concurrency` floor + `shutil.disk_usage`), `ollama pull` with a live re-check during the pull (not just at start), abort-and-clean-partial-download on a floor breach. Write tests 1, 7, 8, 11, 12 first.
2. Same file: speed/memory measurement via Ollama's `/api/generate` (non-stream) response fields (`prompt_eval_count`, `eval_count`, `prompt_eval_duration`, `eval_duration`, `load_duration`) for cold+warm tok/s and time-to-first-token, plus `ollama ps` before/after for peak memory. Record `concurrent_load` from a `dispatch_concurrency` read. Write test 3 first.
3. Same file: teardown — `ollama stop` then re-check `ollama ps` before `ollama rm`, wrapped in `finally` so it runs even when measurement raises; never deletes a model that was present before this run started; only ever touches the exact requested tag. Write tests 2, 4, 5, 9, 10, 13, 14 first.
4. CLI entry point (`measure MODEL [--keep]`) writing a result JSON to `bench/results/`, with the no-model-arg and host-mismatch guards. Write tests 6, 12 first.
5. Add an `embed` retriever to `bench/retrieval_eval.py`, parameterized by model name via an env var (reusing `intent_classify.embed_text`'s query/document prefix convention and a model-keyed cache). Write tests 15-20 first.
6. Build the new `bench/tasks/task-0XX-paperdive-{classify,extract,digest,judge}-*/` fixtures from the already-validated StrongREJECT/benchmark data. Write tests 21-22 first.
7. Confirm `select_model.py --candidates ollama:qwen3.5:4b,ollama:qwen3.5:9b,ollama:granite4.2:8b` runs cleanly against the new fixtures with no code changes needed to `select_model.py` itself; add test 23 as a regression guard on the tag matcher.
8. Run the full changed/new test set with `OLLAMA_HOST` pointed at a closed port, plus the existing full pytest suite, confirming green with no network dependency introduced.
9. Write the PR description naming both Decisions above and, once answered, either stop at the tooling (sweep-timing A, chosen) or note the follow-up ticket for the live run.

**Phase B — follow-up, only after the owner answers `sweep-timing` (not part of this PR if A is chosen):**

10. On the Mac mini, free room per the ticket's "Make room first" list (now unblocked by #1271), run `measure_local_models.py` for `qwen3.5:4b` and `qwen3.5:9b` (if room), run the embedding A/B (`retrieval_eval.py --embed-model ...` × 3 models) and the route fixture, run the `select_model.py` sweep from task 7, and — once `frontdesk-replay-input` is answered — the front-desk replay.
11. Write the results into `docs/research/local-models-review-2026-11-11.md` as a new "Measured on the Mini" section (same shape as the existing "Measured on the laptop" section), and draft the ADR 0085 job × tier table from them.