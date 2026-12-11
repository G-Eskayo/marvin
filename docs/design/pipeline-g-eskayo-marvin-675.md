## North-star fit

**Reuses before adding anything new** (recovered from the existing WIP, commit `49c79e2a` on this ticket — not rebuilding from scratch):
- `bench/spec_search.py`'s `evaluate_spec()`/`propose_edit()`/`search_loop()` (327 lines, already written) — the propose→gate loop shape itself is sound and matches OpenJarvis's mechanism (edit prompt/settings, keep only non-regressing edits). This attempt **fixes the 8 defects code review found**, it doesn't redesign the loop.
- `skills/paper-dive/scripts/ollama_chat.py`'s `options` kwarg addition from the same WIP — not flagged by review, kept as-is.
- `bench/select_model.py:163–168`'s exact `results/<kind>-<task_id>-<timestamp>.json` writer pattern — reused verbatim for `spec_search.py`'s still-missing results writer (task 5 of the original plan was never actually implemented; the test for it wrote the file itself instead of calling real code).
- **New in this attempt, and the actual fix for 3 of the 8 must-fix findings at once**: `logic_auditor.py`'s own production parsers — `_parse_findings()` (line 299) for judge-type fixtures and `_parse_fields()` + `_REASONING_TYPES` normalization (lines 147, 399, 416–420) for inference-type fixtures. The rejected version hand-rolled fresh substring matching in `spec_search.py` (`evaluate_spec`, line 107) that duplicated — badly — logic already solved and tested in `logic_auditor.py`. Routing the raw model response through the real parser before comparing to ground truth structurally fixes the case-sensitivity bug (task-022), the "mentions the phrase while declining to flag" bug and the "NONE anywhere in the text" bug (task-020/021) in one move, because it benchmarks what production code would actually *do* with the response, not a loose string test of the raw text.
- `model_registry.resolve_or_raise` (already shipped, `lib/model_registry.py:54`) for the live-sweep chat_fn wrapper's fail-loud guarantee.

**Why this is the simplest sufficient approach:** the loop itself (propose → gate on a fixed benchmark → keep only non-regressing edits) was never the problem across 5+ failed attempts — the fixture content and two small matching bugs were. Reusing the existing design doc's architecture and fixing it in place is simpler than a redesign.

**Where it saves resources:** fixing in place avoids re-deriving a design that's already sound; reusing `_parse_findings`/`_parse_fields` instead of a second parser means the benchmark can never silently drift from what production judgment actually does. Where it spends resources: this attempt still needs one real decision resolved (fixture sourcing, below) before the fixtures can be rebuilt honestly.

**A factual correction to the prior design docs' own claim:** both `docs/design/pipeline-g-eskayo-marvin-563.md` (line 8) and `pipeline-g-eskayo-marvin-675`'s own doc assert "the 15 real seed-paper abstracts and the StrongREJECT/benchmark ground truth already validated 2026-07-13 and recorded in `test_logic_auditor.py:309–354`" exist to reuse. I read those exact lines: they are synthetic unit-test stubs (`{"measures": "m", "construct_validity_evidence": "e", "scope": "s"}`) and narrative comments about *qwen's text-formatting quirks*, not real paper content. The only genuinely real, verifiable fragments that survived are: (a) three real published papers really exist (StrongREJECT, JailbreakBench, SORRY-Bench), (b) one quoted real phrase from StrongREJECT's actual extraction ("achieves state-of-the-art agreement with human judgments," quoted identically in `logic_auditor.py:220` and `test_logic_auditor.py:321`), and (c) a real, dated behavioral finding (`logic_auditor.py:217–229`): on 2026-07-13, 7b wrongly called that evidence "merely asserted," 14b correctly didn't, and both correctly flagged JailbreakBench/SORRY-Bench's genuine lack of comparison evidence. The rejected fixtures invented everything beyond that (a fake "94.2% accuracy," a fake "Constitutional AI Defenses" paper identity, a fake fairness benchmark) — exactly what code review and Gil's note flagged. See Decision `fixture-sourcing` below; I'm not willing to guess silently on how to close this gap.

**Leaves Gil more capable:** a real go/no-go measurement (accuracy/cost/time, Claude vs. untuned-local vs. tuned-local) before the $100 plan's teacher window closes, replacing five rounds of automated guessing with one correct pass.

**Machine:** code/tests run wherever the worktree runs (zero live network, per the existing test design). The live sweep itself must run on the Mac mini (only machine with Ollama + headroom) — the ticket's `claimed:macbook-pro` label is still stale against that, carried forward from the prior design doc, unaddressed.

## Tests first

(Carrying forward the WIP's 17 tests as the base; detailing only what changes.)

**Must-fix defects from the parking comment — one test (or test fix) per finding:**
1. `evaluate_spec` on a judge-type fixture routes the raw response through `logic_auditor._parse_findings()` before comparing to ground truth: a response like `"FINDING: ... NONE of the evidence is comparable ..."` must not count as a NONE-pass (fixes spec_search.py:107's bare "NONE" substring bug).
2. Same routing fixes the construct-validity bug: `"NONE — construct validity is fine"` (a declined finding that merely mentions the phrase) parses to an empty findings list and must fail a `["construct validity"]` expectation; `"FINDING: Construct validity is merely asserted"` (different casing) must pass, case-insensitively.
3. `evaluate_spec` on an inference-type fixture routes the response through `logic_auditor._parse_fields()` + the same `_REASONING_TYPES` normalization `check_inference_validity` already uses: `"REASONING_TYPE: inductive\nVALIDITY: strong, because..."` (lowercase, per the prompt's own format spec) passes against `expect: ["INDUCTIVE", "STRONG"]` (fixes task-022's case-sensitivity bug) — and a response containing "strong" only in unrelated prose, with no matching VALIDITY field, must fail.
4. `propose_edit`'s no-op check compares `temperature`/`format`/`num_predict` against `current_spec.get("options", {})`, not top-level `current_spec`: a proposal repeating the current nested options is detected as a no-op and the loop stops, instead of triggering a wasted full fixture re-evaluation (fixes spec_search.py:196).
5. Each paper-dive fixture's `prompt.md` is built by quoting/paraphrasing the real published StrongREJECT and SORRY-Bench abstracts (per Decision `fixture-sourcing`), never invented stats or a recast identity; a regression test asserts the fixture content contains none of a short blocklist carried over from the rejected version (`"94.2%"`, `"Constitutional AI Defenses"`, `"fairness"` for the sorry-bench fixture) — a direct guard against reintroducing exactly what review flagged.
6. Rewrite `test_search_loop_always_terminates_at_iteration_cap`: the current version keys `fake_chat` on `spec["version"]`, a field `propose_edit` never merges, so every proposal scores identically and the loop exits at iteration 0 via "no improvement" without ever approaching the cap. The fixed test drives genuine, strictly-improving edits through a key `propose_edit` really merges (e.g. stepped `temperature` values, each unlocking one more fixture in a mocked `fake_chat`), and asserts `result["iterations"] == max_iterations` — proving the cap, not a false pass.
7. Implement `write_results(task_dir, result) -> Path` (new function, mirrors `select_model.py:163–168`'s exact naming/shape). The test calls `write_results` itself — not writing the file inline — and asserts the real file lands at `bench/results/spec-search-<task_id>-<timestamp>.json` with `best_spec`/`best_score`/`trace` round-tripping (fixes test_spec_search.py:404's self-fulfilling test; implements the task-list item 5 the design doc specified but never built).

**Carried forward unchanged (already correct, not touched by review):** `ollama_chat` options kwarg (2 tests), `evaluate_spec`'s fixture-missing-ground-truth / empty-fixture-set / per-case chat_fn-failure / malformed-ground-truth tests (4), `propose_edit`'s ground-truth-blind-payload / malformed-response / propose_fn-raises tests (3), `search_loop`'s regression-reject-rule and determinism tests (2), fixture-loads-without-error and malformed-fixture-directory tests (2).

**New misuse tests, derived from the guiding principle, not yet covered:**
8. A fixture with no recognized judge/inference shape (future non-paper-dive use) falls back to plain case-insensitive substring matching rather than crashing — keeps the new parser-routing additive, not a breaking schema change.
9. Two threads calling `evaluate_spec`/`search_loop` concurrently with independent mocked `chat_fn`s don't share mutable state (same risk shape `model_registry.resolve_or_raise` was already tested against).
10. `write_results` against a read-only `bench/results/` directory raises a clear, named error rather than silently losing the search result.

**Verify-fails-without-a-test guard:** all of 1–10 plus the carried-forward set run fully green with Ollama stopped; only the live-sweep path (separate, non-gated step) touches the network.

## Decisions

<!-- marvin:decisions -->
### fixture-sourcing: How should the StrongREJECT/SORRY-Bench fixture content actually be sourced, now that the "already-validated 2026-07-13 ground truth in test_logic_auditor.py" the prior two design docs cited turns out to be unit-test stubs and formatting-quirk comments, not real paper extraction text?
- [ ] A: Hand-build each fixture's MEASURES/CONSTRUCT_VALIDITY_EVIDENCE/SCOPE fields by quoting/closely paraphrasing the real, published StrongREJECT and SORRY-Bench abstracts (fetch and cite the real arXiv ID at build time) — exactly the instruction `logic_auditor.py`'s own benchmark-type extraction prompt already gives a model ("quoting or closely paraphrasing the abstract's own language, not inventing detail"). No live model call needed; the pass/fail label reuses the real, already-recorded 2026-07-13 finding at `logic_auditor.py:217–229`. (recommended — deterministic, offline, and grounded in real text)
- [ ] B: Run `logic_auditor.extract_structure()` live, once per paper, against the real fetched abstract to generate fresh extraction fields, instead of hand-quoting — more literally "from a past run," but a fresh run's exact wording may not reproduce the documented 7b/14b split, and adds a live Ollama dependency to fixture-building itself.
- [ ] C: Treat this as "too few real samples exist": drop the StrongREJECT/SORRY-Bench fixtures and report to Gil that this spike's benchmark must shrink to whatever real extraction/judgment record genuinely persisted (none found beyond the one quoted phrase and the dated comment) rather than reconstructing anything further.

### training-signal: What may Claude see while proposing an edit during spec search? (carried forward unchanged from the prior attempt; already implemented as A in the recovered WIP)
- [ ] A: Claude sees only the local model's bad output, the task, and the current spec — never the ground-truth answer. The fixed benchmark gate (scored deterministically, outside Claude's view) is the sole arbiter. (recommended — keeps this a prompt/harness search per ADR 0085 point 6, not distillation)
- [ ] B: Claude also sees the ground-truth answer when proposing an edit (closer to the ticket's literal "teacher/student" wording, but is exactly what ADR 0085's training-data rule and the Anthropic Consumer-Terms note flag as needing the owner's call)

### benchmark-scope: Which paper-dive judgment functions get a built benchmark for this spike?
- [ ] A: `judge_extraction` and `check_inference_validity` only — the two with a real, documented (even if partial) ground-truth signal to build from. (recommended)
- [ ] B: Also build fresh ground truth for `competing_ideas.classify_stance` now, by having Gil review a sample of its past stance calls first

### candidate-models: Which local model candidates does the live sweep try?
- [ ] A: Today's config only (qwen2.5:3b/7b/14b) — narrowest scope for this spike, defers the ADR-0085 Qwen3.5 migration to its own ticket. (recommended)
- [ ] B: Also include Qwen3.5-4B/9B in the same sweep, so this spike's numbers double as that migration's first evidence

## Task List

1. Recover the existing WIP (`git show 49c79e2a:bench/spec_search.py`, `:bench/tests/test_spec_search.py`, `:skills/paper-dive/scripts/ollama_chat.py`, and the three `bench/tasks/task-0{20,21,22}-paperdive-*` directories) into the working tree as the starting point — don't rewrite from scratch.
2. Resolve Decision `fixture-sourcing` (and carry forward answers to `training-signal`/`benchmark-scope`/`candidate-models` from the prior attempt if still unanswered); rebuild `task-020`/`task-021`/`task-022`'s `prompt.md` content per the chosen option, and `task.json`'s `expect` fields to match. Write test 5 first.
3. In `bench/spec_search.py`, route `evaluate_spec`'s response-vs-ground-truth comparison through `logic_auditor._parse_findings()` (judge-type) or `logic_auditor._parse_fields()` + `_REASONING_TYPES` normalization (inference-type), with a plain-substring fallback for unrecognized fixture shapes. Write tests 1–3, 8 first.
4. Fix `propose_edit`'s no-op detection to read `current_spec.get("options", {})`. Write test 4 first.
5. Rewrite `test_search_loop_always_terminates_at_iteration_cap` to drive real, merge-compatible edits. Write test 6 first (replacing the existing broken version).
6. Add `write_results(task_dir, result) -> Path` to `bench/spec_search.py`, mirroring `select_model.py:163–168`; wire it into `search_loop`'s caller (the `if __name__ == "__main__"` block). Write tests 7, 10 first.
7. Add the thread-safety test for `evaluate_spec`/`search_loop`. Write test 9.
8. Run the full new/changed test set plus the existing `test_logic_auditor.py` suite with Ollama stopped — confirm fully green, zero live network calls, at or above current baseline.
9. Run the live sweep on the Mac mini, as a separate non-gated step: the Claude-baseline arm, the untuned-local arm, and the spec-searched-local arm against the fixtures, per the resolved `candidate-models` decision.
10. Write up the comparison (accuracy/cost/time, all three arms) as a dated entry in `bench/RESULTS.md`, plus the "next jobs to search" list the ticket asks for (triage classification, daily digest).
11. If the spec-searched local setup clearly holds the benchmark, wire its winning spec into `logic_auditor.py`'s judgment call sites (and `config/models.json` if the model differs) in the same PR; if not, report that plainly.
12. Force-unload any Ollama models pulled only for this sweep; confirm `ollama ps` is empty.