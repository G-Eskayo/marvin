## North-star fit

**Reuses before adding anything new:**
- `dispatch_concurrency.load()["guards"]["min_disk_gb"]` (default 15, `lib/dispatch_concurrency.py:33`) — the exact "pipeline floor" the ticket means by "15 GB free floor." `lib/cold_store.py:869`'s `local_min_free_bytes = 15 * 10**9` already calls this same number "the pipeline floor," and `cold_store.default_store()` (line 1162-1167) already reads it from `dispatch_concurrency` rather than hardcoding — the new pull/measure code follows that identical pattern instead of inventing its own constant.
- `lib/model_registry.py`'s `pulled_models()` (`/api/tags`), `model_present()`/`resolve_or_raise()`, and `config/models.json`'s registry — extended with new functions for pull/delete, not a second registry.
- `marvin-cold park`/`ensure` (`lib/cold_store.py`), already re-park-capable since #1271 merged — the "make room first" list is ops steps against the existing CLI, not new code.
- `bench/select_model.py`'s ascending-cost ladder (`DEFAULT_LADDER`, `_run_one`, `--candidates`) — reused as-is for measurement 3, only new task fixtures and a `--candidates` string change.
- `bench/retrieval_eval.py`'s `score()`/`run()`/`render()` — extended with one new retriever variant for measurement 2, not a parallel script.
- `bench/bench.py:run_once_ollama`'s `/api/chat` call shape — the speed-measurement code adds the duration fields (`eval_duration`, `prompt_eval_duration`, `load_duration`) that this function already receives from Ollama but currently discards (`bench.py:264-287`), instead of writing a new HTTP client.
- `lib/machine_resources.py:sample_now()` for swap/CPU load context recorded alongside every measurement (the "under the Mini's normal load" break-it case).
- The procedural split the **sibling ticket lineage already established and the owner already approved**: PR #1408 (merged, closing #563) explicitly separated gated/mockable correctness work from the live, unbounded, multi-GB Ollama sweep, after **10 straight automated attempts timed out** trying to run a live sweep inside the pipeline's bounded verify step (`docs/design/pipeline-g-eskayo-marvin-563.md`, "sweep-timing" Decision A, recommended and shipped). #1272 *is* that deferred live-sweep work. Repeating the all-in-one-gated-step structure here would repeat the proven-failing pattern, so this plan follows the same split again: build and fully test the tooling now (zero live Ollama/network calls in the test suite), then run it live as a separate, non-gated step.

**Why this is the simplest sufficient approach:** every one of the ticket's four measurements already has 80% of its machinery in this repo (ladder sweep, retrieval scorer, chat-call helper, registry). The only genuinely new code is: (a) a floor-guarded pull/delete primitive (nobody has needed "fetch and verifiably delete a multi-GB Ollama model" before — paper-dive's models are pulled once and kept), (b) a thin speed/memory harness around Ollama's own already-returned timing fields (no new profiling tool — Ollama's `/api/chat`, `/api/pull`, `/api/ps` responses already carry `eval_count`, `eval_duration`, `prompt_eval_count`, `prompt_eval_duration`, `load_duration`, and per-model VRAM size; this plan reads them instead of building a stopwatch), (c) a brief-filler for the front-desk replay (genuinely new — ADR 0085's front desk has no code yet; PR #1273 was docs-only).

**Where it spends resources, not saves them:** actually pulling and deleting multi-GB models (qwen3.5:4b 3.3GB, qwen3.5:9b 6.6GB, granite4.2:8b 5.3GB) and running real inference burns real Mini disk/network/wall-clock — unavoidable, the ticket's whole point is to replace borrowed numbers with real ones. This plan keeps that spend to exactly the review's own measurement list, smallest-first, one model resident at a time, each deleted before the next starts (review §b order, ADR 0085's "pull it, measure it, delete it").

**Where it saves resources:** the floor-guarded pull/delete primitive goes into `lib/model_registry.py`, not the throwaway bench script, so any future "try a candidate model temporarily" need (ADR 0085 §6's "measure the best base model that fits" discipline, applied again for every future job) reuses it instead of re-deriving disk-safety logic. Reusing `select_model.py`/`retrieval_eval.py` instead of parallel harnesses avoids a second sweep framework (north star 1).

**An audit finding against the ticket's own "make room first" and reuse assumptions:**
- The 14 GB free figure and the "~1.5 GB edacc-eval, 2 GB uv cache, 2 GB mlx model" accounting are from 2026-11-11 and must be re-measured live before any pull — not trusted as still current (north star 5: "headroom read early... not assumed"), especially since `marvin-cold park`'s re-park fix (#1271) only merged after that figure was taken, so the actual freeable amount today may differ (hopefully higher, since re-parking now works at all).
- #563's own design doc (`docs/design/pipeline-g-eskayo-marvin-563.md`) claims reuse of "15 real seed-paper abstracts and ground truth... validated 2026-07-13, recorded in `test_logic_auditor.py:309-354`." On inspection, that range is **mocked fixtures** (`"seed-a": ("Title A", "Abstract A")` placeholders feeding a `fake_chat`), not real paper content — the only real, validated case in that file is the StrongREJECT/benchmark 14b-vs-7b judgment finding (prompt-wording level, no stored abstract). There is no reusable corpus of real paper-dive ground truth anywhere in this repo. Measurement 3 ("finish #563... on the paper-dive jobs") needs fresh real fixtures; this plan sources them from abstracts **already read and cited in this exact repo** (four of the local-models review's own arXiv sources — LoRA Land [S24], TinyAgent [S26], LoRA Learns Less and Forgets Less [S27], OpenJarvis [S28] — one each for empirical/benchmark-shaped/conceptual/survey-shaped paper types) rather than sourcing new papers, keeping the token/time cost to building 4 fixtures, not 15.
- `bench/tasks/` has no `paperdive-*` fixtures at all (PR #1408's own code-review notes already flagged tasks 4, 5 and 8 of its design doc as undone — "nothing calls `resolve_or_raise` yet... the PR description should say this is partial"). This ticket does not re-open tasks 4/5 (wiring `resolve_or_raise` into `logic_auditor.py`'s call sites) — that's #563's unfinished correctness scope, a different ticket's job — but it does need to finally build task 8's fixtures, since measurement 3 depends on them and nothing else will.

**Machine:** the code and every test run anywhere this worktree runs (fully mocked, no live Ollama needed). The actual measurement run — pulling multi-GB models, inference timing, deleting them — **must run on the Mac mini, on the home network**, per the ticket. Whether *this* autonomous session has live reachability to that specific machine is not something to assume; the live run is therefore the final, explicitly separate Task List step (consistent with the already-approved #563 split), to be run by whichever session/helper has that reachability.

**Leaves Gil more capable, not more passive:** today ADR 0085's job×tier table rests on other vendors' numbers and estimates ("Generation is bandwidth-bound, so the same table lets us estimate... an inference, not a measurement"). After this, the table is drafted from MARVIN's own hardware, own load, own tasks — the thing #594 (leaving the $100 plan) actually needs to be trustworthy, not a guess dressed as a benchmark.

## Tests first

All mocked — no live Ollama, network, or `ollama` binary calls in the test suite (this is itself the regression guard against repeating the #563 live-sweep-in-the-gate failure mode).

**`lib/model_registry.py` — new `pull_within_floor(model, floor_gb=None, poll_s=...)`:**
1. Free disk starts and stays above the floor throughout a mocked pull → pull reported as completed, nothing deleted.
2. Free disk drops below the floor mid-pull (mocked `free_bytes` sequence) → the pull is aborted, the partial model is deleted (`/api/delete` or equivalent called), and the result says why — never silently retries or continues.
3. Free disk is **already** below the floor before the pull starts → refuses to start at all, same message shape as `disk_triggers.preflight`'s refusal.
4. `free_bytes` itself raises/returns unreadable → treated as "unknown," and for this specific operation (unlike `disk_triggers.preflight`'s "unreadable never blocks") unknown free space **blocks** the pull — this op's whole point is never going under the floor, so "can't tell" must mean "don't risk it," the opposite default from a generic preflight.
5. `floor_gb` not given → reads `dispatch_concurrency.load()["guards"]["min_disk_gb"]` (mocked), not a hardcoded 15.
6. Model already present (per `pulled_models()`) → no pull attempted, reported as "already present," no network call.
7. Pull interrupted by the caller (e.g. SIGTERM/KeyboardInterrupt simulated) partway through → cleanup still runs (the partial download is deleted) — mirrors the ticket's "delete the model after each one, even when a step fails."

**`lib/model_registry.py` — new `loaded_models()` (`/api/ps`) and `stop_and_delete(model)`:**
8. Model is loaded (non-empty `/api/ps`) when delete is requested → `stop` is called before `delete`, and the function re-checks `/api/ps` afterward to confirm memory came back (ticket's own break-it case) — if it's still listed as loaded after stop, that's reported as a failure, not silently treated as deleted.
9. Model was never loaded → `stop` is skipped (no-op), delete proceeds directly.
10. Ollama unreachable during stop/delete → reported as "couldn't verify," never reported as "deleted" when it wasn't confirmed.
11. Deleting a model that was never pulled (e.g. the earlier pull step failed) → no-op, not an error.

**`bench/bench.py` / new speed-measurement helper (extends `run_once_ollama`'s response handling):**
12. A normal `/api/chat` response (mocked) → generation tok/s = `eval_count / (eval_duration/1e9)`, prompt tok/s similarly, time-to-first-token derived from `prompt_eval_duration` (or `load_duration` when cold) — arithmetic tested directly against known mocked duration values.
13. `eval_duration` is `0` (model errored instantly / empty response) → reports "unmeasurable," not a `ZeroDivisionError`.
14. Response missing the duration fields entirely (older Ollama / malformed JSON) → reports "unmeasurable" per field that's missing, doesn't crash the whole run.
15. Mocked `/api/ps` showing resident VRAM above/below a configurable pass threshold, plus a mocked `machine_resources.sample_now()` swap_pct — "pass" requires **both** ≥12 tok/s and swap_pct not elevated (review's "Pass: at least 12 tok/s and no swapping"); either one failing fails the row, and the row says which.
16. A measurement taken while `dispatch_concurrency`'s task records (mocked) show another ticket/build running on this machine → the result row is tagged "concurrent load," never silently presented as a clean reading (ticket's "A measurement run alongside a pipeline build: record that it was").

**`bench/retrieval_eval.py` — new `--embed-model` / temp-collection retriever:**
17. Three different mocked embedding-model names → three independent temp Chroma collections are built (never writes to or deletes the live `~/.claude/chroma` `marvin-memory` collection — a hard isolation test, since a bug here risks the real memory store).
18. One embedding call fails (mocked Ollama error) for one document → that document is skipped from the temp collection, the run still completes and says how many failed, not a crash.
19. Empty questions file for a given `kind` → `summary` for that retriever is absent/zero, not a `ZeroDivisionError` (mirrors existing `score()`/`run()` shape).
20. Same question set run against two different embed-model temp collections → independent `hit@1`/`hit@5`/`recall@5`/`mrr`/`mean_tokens` rows, no cross-contamination between them (one bad embedding model's low scores can't leak into another's row).

**New paper-dive fixtures (`bench/tasks/task-019..022-paperdive-*`):**
21. Each fixture's `task.json` loads via `bench.load_task()` without error (mirrors existing tasks' shape).
22. The benchmark-type fixture's recorded expected judgment matches the real, previously-debugged StrongREJECT finding (14b passes, 7b/4b-class models are expected to fail or need the override) — a regression guard tying the new fixture back to the one real validated case in `test_logic_auditor.py`.
23. A malformed fixture directory (missing `task.json`) under the new naming still hits `select_model.py`'s existing "has no task.json" exit — confirms no special-casing was needed.

**New front-desk brief-filler (`lib/front_desk_brief.py`):**
24. A well-formed mocked Ollama `format`-constrained JSON response → parses into the brief schema (task, context pointers, acceptance check, open questions, suggested tier) with every field present.
25. Ollama returns syntactically invalid JSON despite the `format` constraint (models sometimes still do) → reported as a parse failure for that request, not a crash that kills the 20-request replay.
26. A response that's valid JSON but missing a required field (e.g. no `acceptance_check`) → reported as incomplete, scored as "would need a clarifying turn," not silently treated as complete.
27. `enable_thinking` left at Ollama's default (thinking mode) → the request explicitly sets `enable_thinking: false` (review: "or latency doubles") — a test asserting the payload always carries that flag.
28. Replaying the same 20 requests twice with identical mocked responses → identical scored output (idempotent, no hidden state carried between requests in the same run).

**Verify-fails-without-a-test guard:** running the whole new/changed test set with `OLLAMA_HOST` pointed at a closed port, and `dispatch_concurrency`'s config file absent, must stay fully green — confirms nothing in the new code silently depends on a live network call or a config file that might not exist on a fresh machine.

## Decisions

<!-- marvin:decisions -->
### fixtures-scope: Measurement 3 needs real paper-dive-shaped fixtures that don't exist yet (the reuse the prior design doc assumed turned out to be mocked placeholders, not real ground truth). How should #1272 handle that gap?
- [ ] A: Build 4 new real fixtures now (classify/extract/digest/judge), sourced from 4 arXiv abstracts already cited in this repo's own `docs/research/local-models-review-2026-11-11.md` sources, with ground truth hand-derived from the real paper and noted in the fixture — scoped tight, reuses already-vetted material, no new paper search. (recommended)
- [ ] B: Skip measurement 3's dedicated fixtures; proxy it by running `select_model.py`'s existing generic bugfix/QA tasks (001-018) against the new candidates instead — weaker signal (not actually classify/extract/judge-shaped), but zero new fixture-building cost
- [ ] C: Drop measurement 3 from this ticket entirely and file it as a dedicated follow-up ticket that also finishes #563's still-undone tasks 4/5 (wiring `resolve_or_raise` into `logic_auditor.py`'s call sites), since fixture-building plus correctness-wiring is really #563's leftover scope, not #1272's

### live-run-access: Who/what actually executes the live pull-measure-delete run on the Mac mini?
- [ ] A: This same pipeline session runs it directly against the Mini if it has live Tailscale/SSH reachability from wherever it executes; if not reachable, the PR ships the tooling and names the live run as the explicit next step for a session that does have reachability (e.g. a Mini-resident helper). (recommended — matches the #563-lineage split already approved)
- [ ] B: Always hand the live run to a separate, explicitly-launched helper on the Mini, never attempted from this pipeline worktree even if reachability happens to exist

## Task List

1. `lib/model_registry.py`: add `pull_within_floor()`, `loaded_models()` (`/api/ps`), `stop_and_delete()`. Write tests 1-11 first.
2. `bench/bench.py`: extend `run_once_ollama`'s captured fields to keep `eval_duration`, `prompt_eval_duration`, `load_duration` (currently discarded at `bench.py:264-287`); add a small `ollama_speed_stats()` helper computing tok/s and TTFT from them, plus a `measurement_row()` that also reads `/api/ps` memory and `machine_resources.sample_now()` swap/CPU and `dispatch_concurrency`'s running-task records for the concurrent-load tag. Write tests 12-16 first.
3. `bench/retrieval_eval.py`: add `--embed-model` (repeatable), a temp-Chroma-collection retriever built from `bench/lib/memory_rag.py`'s embedding pattern, wired into `run()`/`render()` for `kind=="memory"` questions only, writing to a `tempfile.mkdtemp()` path (never `CHROMA_PATH`). Write tests 17-20 first.
4. Source the 4 real paper-dive fixtures (`bench/tasks/task-019..022-paperdive-{classify,extract,digest-or-judge}-*`) per the fixtures-scope Decision; each gets `task.json`, `prompt.md` built from the real abstract and logic_auditor.py's actual classify/extract/judge prompt wording, and the hand-derived ground truth noted inline. Write tests 21-23 first.
5. `lib/front_desk_brief.py`: new module — the JSON-schema brief (`task`, `context_pointers`, `acceptance_check`, `open_questions`, `suggested_tier`), an Ollama `format`-constrained call with `enable_thinking: false`, and a `replay(requests, model)` scorer. Write tests 24-28 first.
6. Build the orchestration CLI `bench/measure_local_models.py` with subcommands `speed MODEL`, `embed-ab`, `front-desk-replay --requests FILE`, each wiring steps 1-5's primitives together and appending one JSON-lines record plus a markdown row (matching the research doc's table format) to `bench/results/local-models-mini-2026-12-01.*`.
7. Run the full new/changed test set with `OLLAMA_HOST` pointed at a closed port and `config/dispatch.json` absent, confirming green (the verify-fails-without-a-test guard), plus the existing full pytest suite for no regressions.
8. **Make room on the Mini** (ops, no new code — existing CLI): re-verify live free disk; `marvin-cold park ~/edacc-eval` (now re-park-capable per #1271); `uv cache prune`; `marvin-cold park` the leftover `mlx-community--Llama-3.2-3B-Instruct-4bit` cache. Record before/after free space.
9. **Live run on the Mac mini** (non-gated, per the live-run-access Decision): `bench/measure_local_models.py speed qwen3.5:4b`, then (if headroom allows per the ticket's own 22 GB note) `qwen3.5:9b`, then `embed-ab` against `bench/retrieval-questions.json`, then `select_model.py --candidates ollama:qwen3.5:4b,ollama:qwen3.5:9b,ollama:granite4.2:8b,ollama:qwen2.5:3b` against the 4 new fixtures, then `front-desk-replay` once Gil supplies the 20 real past requests (and rates 5 of them per the review).
10. Write the "Measured on the Mini" section into `docs/research/local-models-review-2026-11-11.md` from the live run's output, and draft ADR 0085's job×tier table update from it.