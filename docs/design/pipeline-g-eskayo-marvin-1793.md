## North-star fit

- **Reuses:** `lib/model_registry.py:54` `resolve_or_raise()` — the one chokepoint every 7B+ local-model caller already goes through (`skills/paper-dive/scripts/{logic_auditor,competing_ideas,argument_mapper}.py`, `bench/{bench,spec_search}.py`, `skills/route/scripts/route.py`, `brain-map/scripts/embedding_similarity_pass.py`). Also reuses `lib/machine_profile.py`'s `registry_id()` (already distinguishes `mac-mini-1` the Mini, `macbook-pro-1` the laptop, `mac-mini-2012` the Linux box per ADR 0069) and the existing `ModelUnavailableError`/fail-open conventions (`lib/model_scope.py:is_allowed`, `memory_guard.py`'s "a level that can't be read never blocks"). No new guard module needed — this is a one-rule addition to an existing resolver, not a new subsystem.
- **Simplest sufficient approach:** add one pure helper (`model_param_b()`, parsing the existing Ollama "Nb" tag already present in every model name) and one extra skip-condition inside `resolve_or_raise`'s existing candidate loop, raising a new typed exception only when no unrestricted candidate survives. No new files, no new daemon, no polling.
- **Spends tokens where it matters:** this closes a real incident path (swap-growth from an Ollama 7B client on the Mini, #1788) instead of just detecting it after the fact (PR #1790's Health card). Minimal new surface (~1 function + ~15 lines in an existing one + a JSON edit + an ADR amendment).
- **Phone-OS direction:** keeps the Mini reliable as the pipeline host (ADR 0032) — a frozen/swapping Mini is exactly the "none overloaded" failure north star 5 names.
- **More capable, not more passive:** callers that hit the refusal get a clear, actionable message ("runs on the laptop or box, not the Mini") instead of a silent slowdown or a mystery swap-drain days later — Gil (or an agent) can act on it immediately rather than debugging symptoms.

**Correcting the ticket's stated fit:** the issue body doesn't state a north-star fit itself (it's an auto-filed owner-decisions follow-up), so nothing to correct there. But a check against recorded decisions turned up a real conflict worth flagging: **ADR 0085** ("Starting point from the review: Qwen3.5-9B on the Mini for the local tier", 2026-11-11) directly contradicts this 2026-12-17 decision that 7B+ models must not run on the Mini. This needs an "Amendment (2026-12-18)" note on ADR 0085 point 6 in the implementing PR, in addition to the memory-file checkbox the issue already lists — the automated scan only found the memory file (by relation to #1788); it didn't catch ADR 0085 because that ADR cites a different ticket. I'm flagging it here rather than silently working around it.

## Tests to write first

No "How we'll try to break it" items apply to guard *semantics* (the issue's two bullets are about process — re-reading the PR, not contradicting notes — not testable code paths). So I derived a misuse-category test list for the actual mechanism:

1. `model_param_b("qwen2.5:7b")` → 7.0; `("qwen2.5:14b")` → 14.0; `("qwen2.5:3b")` → 3.0; `("Qwen2.5-7B-Instruct-Q4_K_M")` → 7.0 (hyphenated form).
2. `model_param_b` → `None` for `"nomic-embed-text"`, `"MiniLM"`, `"specter2"`, `"FLUX.1-schnell-4bit"` (no parseable param tag — fails open, never guesses).
3. Malformed/edge names: `""`, `"b7"`, `"7bb"`, `"4bit"` substring inside a longer name (must not false-match) — bad/malformed input.
4. Boundary: 7.0 exactly is restricted; a sub-7 value (e.g. `"qwen2.5:6.9b"`) is not.
5. `resolve_or_raise` on the Mini (`machine_fn` stubbed to `"mac-mini-1"`) for `"local-judge-medium"` (qwen2.5:7b, present) → raises the new placement error, names the model and "laptop or box."
6. Same, `"local-classify-medium"` (qwen2.5:14b) → raises.
7. Same capability/model on the laptop (`"macbook-pro-1"`) → resolves normally.
8. Same on the box (`"mac-mini-2012"`) → resolves normally.
9. On the Mini, `"local-extract-small"` (qwen2.5:3b, under threshold) → resolves normally, unaffected.
10. On the Mini, a capability listing a restricted model first and an available, unrestricted model second → returns the second (skip-and-continue, not a blanket capability ban).
11. On the Mini, a capability whose only present model is restricted → raises the new placement error, distinguishable from `ModelUnavailableError` (message says "refused here," not "not installed").
12. `machine_profile` call fails/raises (corrupt or missing `machine-profile.json`) → fails open, same as today's unrestricted behavior — each dependency failing.
13. Ollama unreachable (`pulled_fn` → `None`) on the Mini for a 7B+ capability → still raises the existing `ModelUnavailableError(checked=False)` ("couldn't reach Ollama to verify"), never misreported as a placement refusal — preserves the green/yellow/unknown distinction `docs/design/pipeline-g-eskayo-marvin-563.md` already requires.
14. Calling twice in a row on the Mini → refuses identically both times (no stale/cached state).
15. Two threads calling concurrently on the Mini for the same restricted capability → both raise independently, no shared mutable-state corruption (mirrors the existing concurrency expectation noted for `resolve_or_raise` in `docs/design/pipeline-g-eskayo-marvin-675.md`).
16. Unknown capability name → still raises `KeyError` before any placement check runs (no behavior change to that existing path).
17. `health_checks.check_model_availability()` is unaffected by the new guard (it checks installed-state across machines, not placement) — regression test after the registry text edit.
18. After hand-editing `config/models.json`'s `qwen2.5:7b` entry, the file still parses and `check_consistency()` reports no new hard errors — a person's mistake while editing JSON by hand.

No Decisions section is needed — the owner already chose "laptop or box only, a guard refuses them on the Mini" on PR #1790; the remaining calls (threshold-parsing method, raise-vs-silent-fallback, which existing registry entry to correct) are ordinary implementation judgment already implied by that answer, not open design options.

## Task List

1. In `lib/model_registry.py`: add `model_param_b(model_name: str) -> float | None`, parsing the Ollama "Nb"/"N.Mb" tag from both `name:7b`-style and `Name-7B-...`-style names; returns `None` when no tag parses (fail open).
2. In `lib/model_registry.py`: add `MiniPlacementRefusedError(ModelUnavailableError)` (or a sibling exception with the same `capability`/`required_models`/`available_models` shape) carrying the refused model names and a message naming the machine and "runs on the laptop or box, not the Mini."
3. In `resolve_or_raise`, add an injectable `machine_fn: Callable[[], str] | None = None` defaulting to `machine_profile.registry_id`; inside the existing candidate loop, when a model is present *and* `machine_fn() == "mac-mini-1"` *and* `model_registry_entry.get("runtime") == "ollama"` *and* `model_param_b(model_name) >= 7.0`, skip it (record as refused) instead of returning it; after the loop, if any candidates were refused-for-placement and none were accepted, raise `MiniPlacementRefusedError`; otherwise keep today's `ModelUnavailableError` path unchanged.
4. Write tests 1–18 above in `lib/tests/test_model_registry.py` (and a `test_health_checks.py` regression case for #17), red first.
5. Update `config/models.json`'s `qwen2.5:7b` entry: drop the "fast local research reader on the Mini (Metal)... ~25x faster" `reason`/`location` (now disallowed), repoint `box-research runner` to the box's existing `Qwen2.5-7B-Instruct-Q4_K_M` entry, and note in the `reason` that Mini placement is refused by the new guard (marvin#1793).
6. Add an "Amendment (2026-12-18)" note to `docs/adr/0085-local-front-desk-and-capability-tiers.md` point 6: the Mini is excluded from the local tier for 7B+ models (PR #1790/#1788's swap-growth incident); the Qwen3.5-9B starting point moves to the laptop or box.
7. Check `~/.claude/projects/-Users-gileskayo/memory/mini-disk-drain-is-swap.md` for a restated/conflicting earlier answer and amend or explicitly keep it — **note:** this path is on the owner's own Mac and is not reachable from this Linux pipeline worktree; the implementing session must attempt this from wherever it actually runs, and if still unreachable, say so plainly in the PR/reply rather than silently skipping the checkbox.
8. Open a new PR (new branch, e.g. `mini-model-guard-1793`) rather than extending `swap-growth-1788` — the guard touches unrelated files (`lib/model_registry.py`, `config/models.json`, an ADR) and is a separable unit from the Health card; link it from PR #1790 as the issue instructs.
9. Reply on PR #1790 in a comment carrying `<!-- marvin:decisions-addressed -->`: state what changed (this new PR + link), that the registry and ADR 0085 were amended, and that there were no screenshots in #1790 to retake (it's a CLI/backend Health card with no UI).
10. Run the full Python suite plus the new/changed tests; confirm `check_model_availability`/`check_consistency` still pass unchanged for the edited registry entry.