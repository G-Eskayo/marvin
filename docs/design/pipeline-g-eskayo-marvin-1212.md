## North-star fit

**Reuses before adding anything new:**
- `bench/bench.py:run_once_ollama` — already hits a local engine's chat endpoint and pulls `prompt_eval_count`/`eval_count` out of the response; its try/except → `spawn_error` pattern is the model for the new `/v1` client's failure handling.
- `bench/bench.py:judge_run` / `score_correctness`, and `bench/select_model.py`'s ascending-ladder + preflight-quota pattern — the judge/label-agreement half of the accuracy gate rides on these, not a new grader.
- `lib/memory_guard.py:guard/check` (macOS arms) and `lib/test_slot.py:free_memory/parse_vm_stat` (cross-platform — the only existing headroom read that already works on the Linux box) — satisfies the acceptance criterion "runs go through test_slot/memory_guard" with zero new machinery. `parse_vm_stat`'s regex style extends naturally to also read compressor pages for the "compressed memory" metric Method asks for.
- `lib/health_checks.py`'s `SSH_OPTS` + `_query_ollama_models_remote` pattern, and `lib/machine_profile.py:registry_id/remote_devices` — the existing way MARVIN already reaches the other Mac/the box and names machines; reused for driving arms A–D across machines.
- `lib/model_registry.py:pulled_models/model_present` — the existing "is this model actually here" check (from #1211), reused to report "needs pull" per machine instead of guessing.
- `bench/validate_holdout.py` + `HOLDOUT_FIXTURE` (ADR 0023) — the existing, already-proven-independent fixture for the route-holdout part of the accuracy gate.
- `bench.py`'s `results/` + `bench/RESULTS.md` table convention — reused as the output format instead of inventing a new report shape.
- ADR 0085 and `docs/research/local-models-review-2026-11-11.md` — this ticket is the measurement ADR 0085 explicitly says nothing moves without; the plan doesn't re-derive that research, only fills its named gap.

**No existing `/v1` (OpenAI-compatible) client or metrics wrapper exists anywhere in the repo** (checked: `v1/chat/completions`, `v1/embeddings`, `vllm`, `llama-server` all come up empty except unrelated string hits) — matching the ticket's own scoping of "new code: only the `/v1` client and the metrics wrapper."

**Simplest sufficient approach:** one thin `/v1` client + one metrics wrapper that every arm's runner calls through, rather than four bespoke per-engine scripts — all three non-Ollama arms (B, C) and, for apples-to-apples TTFT/streaming metrics, arm A too, speak the same OpenAI-compatible surface Ollama, vllm-metal and llama-server all already expose.

**Where it spends/saves:** spends real wall-clock, disk, and one provisioning pass on the 2012 box (Ollama + an AVX `llama-server` build, neither installed there as of the 2026-11-11 review) up front. The payoff is replacing today's guesswork at every future local-model decision (north star 1) and never pushing a machine into the kind of freeze #1198 investigated, by gating every run through primitives that already exist rather than new ones (north star 5).

**Phone-OS direction:** a proven, faster/leaner local runtime is a precondition for the front desk (ADR 0085) living on-device — moves toward north star 2.

**Capable vs. passive:** pure infra measurement; it doesn't change what Gil does, only what MARVIN defaults to internally. It leaves him more capable by replacing a guess with an evidence-based verdict, and it surfaces Decisions only where this ticket's own text leaves a genuine gap rather than silently picking for him.

**Flagging a mismatch against the ticket's own text:** 1212 says "Blocked by: #1210 (model-call logging), for real prompt sizes," but #1210 is **not done** — it was parked `needs-info` after three failed automated attempts, handed to a person. Since D's prefill sizes (1k–32k) are already given as fixed synthetic values, the sweep doesn't need #1210 to *run*. But the plan must say plainly in `RESULTS.md` that MARVIN still has no real production prompt-size distribution, rather than quietly treating the synthetic sizes as if they were representative.

## Tests to write first

Mapped to the ticket's "How we'll try to break it," plus misuse the section didn't name.

**From the ticket's own list:**
1. `test_interleave_order_cycles_arms_and_repeats_each_three_times` — the scheduler visits every arm once per round for 3 rounds (not arm-then-3-repeats-then-next-arm), so thermal drift lands on all arms equally.
2. `test_cache_state_is_recorded_warm_and_cold_separately` — every call is tagged cold (first call since model load) or warm, and the aggregator reports both rows, never collapsing them into one mean.
3. `test_qwen3_5_requests_pin_thinking_mode_off_and_record_it` — the client always sends the non-thinking flag for Qwen3.5 arms, and the row records that setting.
4. `test_thinking_mode_flag_is_verified_against_the_response_not_just_the_request` — if the server still emits visible thinking tokens despite the flag (the default is "disputed"), the row is flagged, not trusted on the request's say-so.

**Dependency failures:**
5. `test_v1_client_malformed_json_response_is_reported_not_raised` — truncated/garbled body → an error row, never an unhandled exception that kills the sweep.
6. `test_v1_client_connection_refused_reports_engine_down` — pointing at a closed port gives a clear "unreachable" row, not a hang.
7. `test_response_without_token_counts_is_unknown_not_zero` — an engine that omits usage fields produces `"unknown"`, never `0` (0 tok/s would silently fail every pass threshold).

**Bad/empty/huge/malformed input:**
8. `test_empty_and_oversized_inputs_get_their_own_status_without_dropping_the_batch` — an empty classify string and an oversized embedding input each get their own row; the remaining 99/499 still run.

**Repeats and concurrency:**
9. `test_concurrent_requests_at_4_attribute_metrics_to_the_right_request` — per-request TTFT/tokens keyed by request id, not a shared mutable accumulator.
10. `test_repeat_sweep_appends_not_overwrites` — a retried arm+task writes a new timestamped result, never clobbers prior raw data (mirrors `bench.py`'s filename convention).

**Wrong permissions / stale state / a person's mistakes:**
11. `test_missing_model_on_one_machine_reports_needs_pull_per_machine` — reuses `model_registry.model_present`; doesn't skip or crash the whole matrix.
12. `test_stale_leftover_server_on_the_expected_port_is_refused_not_measured_against` — a leftover vllm-metal/llama-server process from a crashed prior sweep is detected and refused, not silently measured.
13. `test_gate_refuses_under_memory_pressure_or_below_free_memory_reserve` — macOS arms go through `memory_guard.check()`; the Linux box goes through `test_slot.free_memory()`'s reserve check; both refuse-and-queue, never kill anything running.

**Verification can't be gamed by an aggregate:**
14. `test_accuracy_gate_short_circuits_before_any_speed_threshold_is_checked` — a failed accuracy gate skips the arm outright; its speed/memory numbers are never reached (one way the verdict gets picked wrong by a person reading only the second table).
15. `test_one_fail_to_pass_flip_is_caught_even_when_aggregate_still_clears_95_percent` — case-level check, not just the aggregate rate.
16. `test_result_writer_keeps_raw_runs_not_just_aggregates` — acceptance criterion "with the raw runs kept"; mirrors `bench.py`'s `_raw`.

All HTTP-boundary tests run against a real local stdlib HTTP server built for the test (genuine socket, genuine JSON parse/stream), not a mock of `urllib` internals — so the client's real parsing and timeout behavior is what's being checked, per "test against the real collaborator wherever a mock could hide its rules."

## Decisions
<!-- marvin:decisions -->
### fixtures-source: Where do the 100 classify inputs, the judge fixtures, and the 500 embeddings come from?
- [ ] A: Build them now in `bench/tasks/task-0XX-*`, reusing real data already in the repo — paper-dive's seed abstracts and `test_logic_auditor.py`'s already-validated judge ground truth (the 14b-vs-7b benchmark case), `compare_route_classifiers.py`'s FIXTURE entries for classify (recommended — self-contained in the public repo, nothing invented)
- [ ] B: The frozen sets already exist in the private `instance/` tree (this worktree can't read it) — point me at the path and reuse them as-is
- [ ] C: Use a smaller placeholder set now and open a fast-follow ticket to curate the full frozen 100/500, so the runtime comparison isn't blocked on fixture-building

### baseline-today: What is "today" for the accuracy gate's 95% comparison?
- [ ] A: qwen2.5:3b — the only classify-capable model actually installed on either Mac right now (recommended: matches real current behaviour, not the registry's stated intent)
- [ ] B: Whatever a caller's local path falls back to today when its named model is missing (Haiku, if that fallback is confirmed per-caller)
- [ ] C: Pull qwen2.5:14b/7b first so "today" matches `config/models.json`'s stated intent, then benchmark against that

### box-provisioning: mac-mini-2012 has neither Ollama nor an AVX `llama-server` installed yet (per the 2026-11-11 review) — how should arm C's setup be handled?
- [ ] A: This PR's task list includes the provisioning steps (install Ollama CPU-only, build AVX `llama-server`) and documents them in the PR (recommended)
- [ ] B: Split provisioning into its own small ticket first; this PR assumes it's already done

## Task List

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