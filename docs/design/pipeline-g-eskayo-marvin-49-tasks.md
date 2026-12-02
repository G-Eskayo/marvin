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