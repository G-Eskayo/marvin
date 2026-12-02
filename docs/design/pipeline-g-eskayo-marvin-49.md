Now I have enough grounding. Let me write the plan.

## North-star fit

- **Reuses an existing pattern** (composability, no new mechanism): `~/.claude/marvin-roadmap.md` §A, line 47 is this ticket's own source item: `[research] TensorRT-LLM & vLLM — strip Python, switch to optimized C++ where systems solidify & feature-churn drops. Default: start in Python, migrate hot/stable paths later. (self-hosted track)`. Line 46 (the Qwen2.5-3B/MLX quantization research) shows the established format for closing a §A research line in place: tag change (`[research]` → `[done]`/`[decision]`) plus an inline prose write-up with cited, methodology-stated evidence, no separate file invented. I'll close line 47 the same way rather than create a new doc location.
- **Simplest sufficient form**: this is a research spike (label `research-spike`, body states "the deliverable is an answer/scoping doc, not an implementation"). No code changes, no tests-as-code apply. The acceptance criteria *are* the deliverable: a cited answer, a write-up, and an explicit recommendation. Anything heavier (a new ADR file, a new tracking doc) would be inventing structure the ticket doesn't ask for.
- **Token/resource cost**: cheap — reuses the `research` skill's existing tiered source hierarchy (`reference-research-sources`) rather than ad hoc web search, and writes findings once, in place, rather than spawning a new artifact to maintain.
- **A load-bearing fact this research must surface, not assume**: MARVIN's self-hosted hardware today is Apple Silicon only (M4 Mac Mini, MacBook Pro) with **no NVIDIA GPU** ([[reference-nvidia-gpu-for-marvin-build]]). TensorRT-LLM is NVIDIA/CUDA-only — it cannot run on this hardware at all today. vLLM's non-CUDA/Apple support is limited. So the question "where does it make sense to switch" may currently have the answer "nowhere yet, on the hardware MARVIN actually has" — that's a legitimate, evidence-based answer, not a cop-out, and the research must check this *first* rather than assume both tools are live options.
- **User capability**: this produces a documented engineering answer (with its own caveats and revisit trigger) MARVIN can act on later without re-deriving it — it leaves Gil more informed, not more passive, since the explicit output is a recommendation he can accept or override via a Decision, not a silent default.

## Files to touch

- `~/.claude/marvin-roadmap.md` (§A, line 47 and its surrounding context) — update in place, same pattern as line 46.
- No other files need a decision until the Decisions question below is answered (see below) — if the owner wants a dedicated ADR as well, that would be a new `docs/adr/00NN-*.md` file, format matching `docs/adr/0006-mlx-for-on-device-quantized-inference.md`.

## Verification checklist (research adversarial checks — stands in for "tests," since there is no code)

Each must be satisfied before the write-up is trusted, mirroring the "tests try to break it" discipline applied to a research claim rather than code:

1. **Hardware-applicability check first, not assumed**: confirm current MARVIN compute (Mac Mini M4, MacBook Pro, 2012 Intel-mini) has no CUDA GPU, and confirm from TensorRT-LLM's own docs that it is NVIDIA-only (no Apple-Silicon path) — don't let a generic "C++ is faster" claim stand in without checking the tool actually runs on the hardware in question.
2. **vLLM Apple-Silicon reality check**: verify vLLM's actual (not aspirational) macOS/MPS support level from its own repo/docs/issues, not marketing copy — same "measured, not vendor-reported" discipline ADR 0006 already used for MLX vs llama.cpp.
3. **Stale-premise check**: re-confirm the self-hosted track is still active (roadmap §A's "BOTH tracks active" bifurcation) as of today, not just as of the 2026-06-26 capture date — a memory/roadmap claim is a point-in-time snapshot, not live state.
4. **No vendor-only throughput numbers**: any cited "C++ is N% faster than Python" claim needs an independent/reproducible benchmark or methodology statement, not a single vendor blog — same bar ADR 0006 applied (flagged its own Mac-to-iPhone transfer as "a reasoned bet... not a measured fact").
5. **Cross-check against MARVIN's own recent Python-toolchain pain** (`exo` distributed-inference log in the roadmap itself: stale pins, `nohup` env-var loss, `pyexpat`/libexpat OS-version skew, Gatekeeper import-scan delay) — these are real-but-orthogonal Python fragilities already hit in practice; the write-up should state plainly whether they're relevant evidence for "strip Python" here or a different failure class, instead of either ignoring them or over-weighting them.
6. **Scope discipline**: the answer must stay inside "self-hosted-model track only," explicitly not touch the Claude-API track (the ticket says so directly) — flag it as a miss if a found source conflates the two.
7. **No silent escalation to "build it"**: AC3 asks for a recommendation "if applicable" — if the honest answer is "not applicable without a CUDA-capable machine," the write-up must say that plainly rather than speculate about a build that can't run today.
8. **Format precedent check**: confirm the final write-up matches line 46's existing tag/evidence/caveat structure before calling it done, so §A stays internally consistent.

## Decisions

<!-- marvin:decisions -->
### writeup-format: Where should the findings land, beyond the roadmap-line update?
- [ ] A: Roadmap-line update only (line 47, same pattern as line 46) — no other file
- [ ] B: Roadmap-line update plus a short ADR (`docs/adr/00NN-self-hosted-inference-python-cpp-boundary.md`), only if the finding amounts to an actual forward-looking architecture decision future work should follow
- [ ] C: Roadmap-line update plus a memory entry (new `reference-self-hosted-inference-cpp-migration.md`), for quick recall outside the roadmap file

## Task List

1. Read `~/.claude/marvin-roadmap.md` §A in full (already done above) and `docs/adr/0006-mlx-for-on-device-quantized-inference.md` for the existing self-hosted-inference decision this must stay consistent with.
2. Research step 1 — hardware applicability: check TensorRT-LLM's own docs/repo for supported platforms; confirm against `reference-nvidia-gpu-for-marvin-build` that no current MARVIN machine qualifies.
3. Research step 2 — vLLM Apple-Silicon support level: check vLLM's own docs/issues for the real state (not marketing), and whether a CPU/MPS backend exists and how it compares to the already-chosen MLX path.
4. Research step 3 — Python-vs-C++ migration triggers in general (feature-churn drop, system solidification signals) from credible sources (vendor engineering blogs with methodology, independent benchmarks, or docs), per the research skill's source hierarchy.
5. Research step 4 — cross-check against MARVIN's own Python-toolchain incidents already logged in §A (the `exo` postmortem) to decide if they're relevant evidence here.
6. Draft the answer against all three acceptance criteria: cited answer, explicit recommendation (including "not yet, revisit when X" if that's the honest answer), and a stated revisit trigger.
7. Run the verification checklist above against the draft before finalizing.
8. Update `~/.claude/marvin-roadmap.md` line 47 in place: change `[research]` to `[done]` (or `[decision]` if it sets a forward rule), append the prose write-up in line 46's format.
9. Apply whichever Decision option the owner picks (ADR and/or memory entry) once answered.
10. Open the PR against `~/.claude` (not this repo — `marvin-roadmap.md` lives there) with `Closes G-Eskayo/marvin#49` and `marvin-show` the diff for review.