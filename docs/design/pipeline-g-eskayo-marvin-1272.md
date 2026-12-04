## North-star fit

**Reuses before adding anything new:**
- `bench/select_model.py`'s existing ascending-cost ladder (`DEFAULT_LADDER`, `_run_one`, `_check_quota`) for measurement 3 — no new sweep framework; it already accepts an arbitrary `--candidates runner:model,...` list, so `ollama:qwen3.5:4b,ollama:qwen3.5:9b,ollama:granite4.2:8b` runs through it unmodified.
- `lib/model_registry.py:model_present()`/`normalize_model_name()`/`resolve_or_raise()` (shipped by #563/#1211, already merged, PR #1408) for exact tag-matching — so a new tool never fuzzy-matches `qwen3.5:9b` against `qwen3.5:9b-q8` by accident.
- `dispatch_concurrency.load()["guards"]["min_disk_gb"]` (= 15) and the `shutil.disk_usage(HOME).free` pattern (`lib/ticket_pipeline.py:822`, `lib/cold_store.py:246`) — the exact floor and the exact way it's read elsewhere, not a new constant.
- `bin/marvin-cold` (`lib/cold_store.py`) for "make room first" — already closed and fixed by #1271 (re-park now works); this ticket doesn't touch cold-store code, just uses it live.
- `lib/intent_classify.py`'s `EMBED_MODEL` constant + `embed_text()`'s query/document prefix convention, and its `reference_key()` staleness-cache pattern — reused as the shape for a new, swappable embedding retriever.
- `bench/tests/test_retrieval_eval.py`'s existing convention (fake the subprocess/HTTP boundary via an env-var-injectable binary/URL, real logic otherwise) for the new retriever's tests.
- The already-validated StrongREJECT/benchmark ground truth in `skills/paper-dive/scripts/tests/test_logic_auditor.py:309-354` as the new paper-dive bench fixtures' answers, instead of inventing fresh test data.
- `docs/research/local-models-review-2026-11-11.md`'s own "Measured on the laptop: Apple's on-device model" section as the literal template for the "Measured on the Mini" section this ticket's live run will add.

**Why this is the simplest sufficient approach — and the real defect behind both of this ticket's failed attempts:** both prior comments say the identical thing: *"Did not reach a passing comparison after 3 iterations... code review found must-fix issues."* That is the exact symptom `docs/design/pipeline-g-eskayo-marvin-563.md` already diagnosed for its own ticket, word for word: *"every prior automated attempt... died... trying to run a live, multi-model, multi-repeat Ollama sweep inside the same bounded step that also has to pass pytest/code-review."* CONTEXT.md confirms the structural cause: every verification tier has a **1200s default timeout** (`lib/evidence_capture.py`, "Every test command... now has an individual timeout"). Pulling a 3.3-6.6 GB model, running cold/warm generation, an embedding A/B over 30 questions, and a `select_model.py --repeat 3` sweep across 3 candidates × 4 tasks is open-ended, live, hands-on-hardware work — it cannot be made to fit a bounded gate, and a code-review pass has nothing to check against (there's no way to mock "Ollama's real tok/s on the Mini" and have that mean anything). Re-attempting the same shape an automated-attempt #3 would be the proven-failing pattern, not the simplest sufficient one. The fix, mirroring #563's own resolution, is procedural: **split** the gated, fast, fully-mockable tooling (real, overdue, and this PR's actual deliverable) from the slow, live, hands-on-the-Mini measurement run (owner-triggered, no bounded gate). That split is itself the minimal sufficient design — no new harness, no new fixture format.

**Where it saves resources:** avoids a third timeout/must-fix loop on this exact ticket (the single biggest waste pattern in its own history). Reuses four existing, tested primitives instead of writing new ones.

**Where it spends resources:** the live run (Phase B, below) pulls real multi-GB weights onto the Mini and burns real wall-clock Ollama inference time — unavoidable if ADR 0085's table is to rest on measurement rather than vendor numbers, but deliberately not scheduled inside this gated step.

**Leaves Gil more capable, not more passive:** today there is no tool that safely pulls, measures and deletes a candidate model on the Mini without risking the pipeline's 15 GB floor or leaving a model resident after a failure. After this plan, there's a tested CLI he (or a future non-gated routine) can point at any candidate and trust to clean up after itself — real leverage for every future round of this same question (ADR 0085 point 6's "measure base and tuned, keep whichever measures best" will need this same tool again).

**Machine:** the code/test work in this PR runs wherever this worktree runs (zero live Ollama needed — every test mocks the subprocess/HTTP boundary, same discipline as #563's plan). The live measurement run (Phase B) must run on the Mac mini specifically — it's the only machine in the review with Ollama installed, `qwen2.5:3b`/`nomic-embed-text` already resident, and the measured ~15 GB free baseline. The ticket's `claimed:macbook-pro` label is consistent with this split: that label claims the laptop for *this* planning/coding worktree, not for the measurement itself.

## Tests first

**New `bench/measure_local_models.py` (pull → measure → delete one Ollama model, respecting the 15 GB floor)** — one test per ticket bullet, then misuse cases:

1. Free space would drop under the 15 GB floor mid-pull → the pull is aborted, the partial download is removed, and the function reports why; `dispatch_concurrency`'s own floor check never sees a lower number because of this tool (simulate the free-space reading dropping between a pre-check and a mid-pull re-check — a single point-in-time check at start is not enough).
2. The target model is still loaded (per a mocked `ollama ps`) when deletion runs → `ollama stop` is called before `ollama rm`, and a post-stop `ollama ps` re-check confirms its memory entry is gone before deletion proceeds.
3. A mocked "another pipeline build is running" signal (dispatch_concurrency's slots-in-use) is present during a measurement → the recorded result carries `concurrent_load: true`, so the number is never later compared as if it were an idle-machine reading.
4. The measurement step itself raises (e.g. the generation call times out) → the model is still deleted in a `finally`, and the failure is reported, not swallowed.
5. Unknown/malformed model name → `ollama pull` fails cleanly; nothing is deleted that wasn't pulled by this run.
6. No model argument → argparse error, no subprocess calls at all.
7. Requested model's size wouldn't leave 15 GB free even before pulling a single byte → refused up front ("needs room", per the ticket's own escape hatch) — never starts a pull it can't finish.
8. Ollama server unreachable → clean, named error; no partial state to clean up.
9. `ollama rm` itself fails (model busy/in use elsewhere) → reported as a real failure, never silently reported as "deleted."
10. Measuring the same model twice back-to-back (second run starts after the first already deleted it) → idempotent; the "was this already present before I started" check isn't fooled by the first run's leftover state.
11. A model with the same name left half-downloaded by an earlier crashed run → the next run detects/cleans it rather than assuming a fresh pull.
12. The tool is pointed at the wrong Ollama host (`OLLAMA_HOST` overridden, or run from a machine that isn't the Mini) → refuses rather than silently pulling multiple GB to/deleting models on the wrong box.
13. **Never touches a model it didn't request:** if `nomic-embed-text` (routing's live dependency) happens to be loaded, measuring `qwen3.5:9b` must never stop or delete anything but the exact requested tag (reuses `model_registry.model_present`'s exact tag matching rather than a new substring check) — regression test with two resident models, only one named.
14. A model that was *already* present before this run started (e.g. `qwen2.5:3b`) is never deleted by this tool even if it's named as the target — only models this run itself pulled get removed.

**New embedding retriever in `bench/retrieval_eval.py`** (swap nomic-embed-text / Qwen3-Embedding-0.6B / EmbeddingGemma 2 for measurement 2, parameterized the same way `graphify_retrieve`/`memory_retrieve` are already parameterized via an env var, following `intent_classify.embed_text`'s query/document prefix convention):

15. Embedding endpoint unreachable → returns `Retrieved([], error=...)`, same contract as the other retrievers; the run as a whole doesn't crash.
16. Requested embedding model not pulled → a clear, named error in `Retrieved.error`, not a generic traceback.
17. Empty question → empty ranked list, no division-by-zero.
18. Swapping models mid-comparison never reuses a stale cached vector built under a different model (adapt `intent_classify.reference_key()`'s staleness-by-model-name guard) — regression test: cache built under model A, queried under model B, must not silently reuse A's vectors.
19. A corpus document that's unreadable/binary is skipped, not a hang or crash.
20. Repeating the same question across all three models in one run produces three independent, correctly-labeled rows (no state leak between model switches).

**New paper-dive bench fixtures** (`bench/tasks/task-0XX-paperdive-{classify,extract,digest,judge}-*/`, for measurement 3 — these don't exist yet; #563's own task 8 to build them never shipped):

21. Each new fixture's `task.json` loads via `bench.load_task()` without error and has every field `select_model.py`/`run_once_ollama` requires (mirrors #563's test 20).
22. The judge fixture's recorded expected answer matches the already-validated 2026-07-13 finding in `test_logic_auditor.py` (so the sweep is checked against a real prior answer, not a fresh unvalidated guess — mirrors #563's test 21).
23. `select_model.py --candidates ollama:qwen3.5:4b,ollama:qwen3.5:9b,ollama:granite4.2:8b` against the new fixtures exercises the existing ladder mechanic with these exact model names — a static test that `model_registry.model_present`'s tag matcher accepts `qwen3.5:9b` and `granite4.2:8b` as distinct, correctly-matched tags (not substrings of each other or of `qwen3.5:4b`).

**Verify-fails-without-a-test guard:** the full new/changed test set, run with `OLLAMA_HOST` pointed at a closed port and no network, must still be fully green — the same regression check #563 used to prove the live dependency was moved out of the gate, not just hidden.

## Decisions

<!-- marvin:decisions -->
### sweep-timing: How should the actual live measurement run (pulling multi-GB models onto the Mini, timing them, the embedding A/B, and the select_model.py sweep) proceed, given this exact ticket has already failed twice with the identical "did not reach a passing comparison... code review found must-fix issues" symptom that #563's design doc diagnosed as a structural gate-timeout problem?
- [ ] A: Ship this plan's tooling/tests/fixtures now in one PR (fully mockable, no live Ollama); run the live measurement itself as a separate, explicitly non-gated follow-up on the Mac mini afterward, with its own open-ended time budget — same split #563 used to break its own 10-attempt failure loop. (recommended)
- [ ] B: Attempt the full live run inside this same ticket/PR anyway, accepting the real risk of a third timeout/must-fix cycle
- [ ] C: Close this ticket's live-measurement scope as superseded by a different, already-planned broader bench (name it if one exists) and keep only the tooling here

### frontdesk-replay-input: Measurement 4 ("front-desk replay") calls for "20 real past requests from Gil, with outcomes known." No such captured dataset exists yet — MARVIN Mobile's Thread (the actual front-desk surface, ADR 0044/0039-46) hasn't shipped, so there's no real "a person talked to the front desk" log to replay.
- [ ] A: Use 20 recent merged tickets/PRs from G-Eskayo/marvin (title + body as the "request", the merged PR's actual scope as the known outcome) as the proxy input set
- [ ] B: Defer measurement 4 entirely until Mobile's Thread exists and can supply a real transcript, and ship only measurements 1-3 from this ticket now
- [ ] C: Some other source of 20 real past requests (text)

## Task List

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