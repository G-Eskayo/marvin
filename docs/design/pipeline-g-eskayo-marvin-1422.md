## North-star fit

**Reuses:** `marvin_launcher.classify_exit` (`lib/marvin_launcher.py:121`) for failure-category detection, `marvin_launcher.launch("background-analyst", ...)` (the existing Claude path already in `research_digest.py:_run_synthesis`) as the fallback call, and the **tier-escalation** concept already decided in `docs/adr/0085-local-front-desk-and-capability-tiers.md` ("a recorded failure moves the retry up one tier, never below the floor... triggered by a recorded failure, never by guessing"). No new general job×tier table is built — ADR 0085 says that table doesn't exist yet and is its own separate effort (marvin#46); this ticket applies the *concept* narrowly to one job, not the general machinery.

**Simplest sufficient approach:** the owner's note ("always local, fall back on budget if we have to") is exactly ADR 0085's tier escalation applied to one job: local-tier default, escalate to the existing Claude path only on a recorded failure. No new abstraction, no new config schema — one conditional branch in `_run_synthesis`, reusing the `LaunchResult` shape both paths already share.

**Spends/saves tokens:** saves on the common case (free local synthesis, unchanged from the merged PR); spends a Claude call only when Ollama provably failed — i.e., exactly the owner's stated tolerance, not more. One cost the PR's "max budget savings" framing missed: the safety-monitor quarantine gate (`skills/safety-monitor/scripts/verify.py:77`) always calls Haiku regardless of backend, so "always local" isn't fully free — worth saying plainly in the reply rather than letting that assumption stand uncorrected.

**Phone-OS fit:** none directly; this is a scheduled background job, not a Mobile/front-desk surface.

**More capable or more passive:** more capable — it turns a one-off guess ("local is probably good enough") into a durable, cheap instrument. Tagging each digest with which backend actually produced it (see below) means the quality-difference question the owner asked becomes something future-Gil can check empirically over weeks instead of something I estimate once from today's sample size of one.

---

I found the real evidence for the owner's quality question rather than guessing: today's (2026-11-30) **Claude**-synthesized digest was itself quarantined (score 0.55 vs tau 0.30, `~/.claude/quarantine.md:2817`) for overconfident relevance claims (e.g. mapping a generic ICU-monitoring paper straight onto "Vitals/health-monitor"), and the PR's own "Proof it works" section says the Ollama (3B) pilot was "coherent and usable" but with "weaker roadmap-specificity than Claude." Put together: **both backends are prone to the same failure mode** (confident-sounding but unearned links to MARVIN's own components) — that's what the quarantine gate exists to catch, and it catches it on either backend. The *specific* gap is narrower: a 3B local model is weakest at precisely naming which MARVIN subsystem something maps to, because that needs this repo's own vocabulary (ADR numbers, ticket names, component names from CONTEXT.md), not general reasoning — which is exactly ADR 0085's "tier layer set" idea (lower tiers need more structure/context, not raw horsepower). Concrete, cheap closers to recommend in the reply (not built in this PR — follow-ups): grep MARVIN's own concept vocabulary into the Ollama prompt, anchor with one approved past digest as a few-shot example, and a stdlib regex self-check that any claimed MARVIN-component name actually appears in CONTEXT.md before trusting the LLM-judge alone. QLoRA tuning is already ADR 0085 §6's answer to "can we make it up" — point at it rather than re-deciding it here.

## Decisions

Two points are genuinely ambiguous rather than guessable, both because the checked box and the note pull in different directions:

<!-- marvin:decisions -->
### escalation-scope: When Ollama's output is quarantined (not failed outright — it ran, but safety-monitor flagged it as low-quality), should that also trigger the Claude fallback?
- [ ] Yes — quarantine counts as "have to": retry with Claude so a flagged digest doesn't ship as degraded
- [ ] No — fallback only on hard failure (dead Ollama, empty/malformed response); a quarantined-but-real digest still goes through the existing approve/modify/deny review, same as a quarantined Claude digest today

### plist-scope: The owner's "Always local" is being wired into the scheduled job(s). CONTEXT.md records that the Mini (09:00) and MacBook (10:05) runs are deliberately independent for diverse findings ("two different agents... more valuable information"). Flip both to Ollama, or keep the diversity?
- [ ] Both — Mini and MacBook scheduled runs use Ollama by default; max budget savings
- [ ] Mini only — MacBook fallback run keeps the Claude default, preserving one independent higher-quality pass per day

---

## Task List

1. `skills/research-colony/scripts/research_digest.py`: extract the existing Claude call out of `_run_synthesis` into a small `_claude_synthesis(prompt)` helper (no behavior change — pure extraction so both the primary-Claude path and the escalation path call the same code).
2. Change `_run_synthesis` to return `(backend_label, LaunchResult)`: `"ollama"` on local success, `"claude"` when `_select_backend()` is `"claude"`, `"claude (fallback)"` when Ollama failed and escalation ran. On Ollama failure, classify the failure with `marvin_launcher.classify_exit` and log it (`[colony] ollama synthesis failed (<reason>) — escalating to claude`) before calling `_claude_synthesis`.
3. Update `generate()`'s one call site for the new tuple return, and add the backend label to the written digest header (`*N items fetched · N correlated · synthesized via {backend}*`) — the ongoing instrument that answers the quality question empirically over time.
4. Implement whichever `escalation-scope` option the owner picks: if "Yes," route the quarantined-Ollama branch through `_claude_synthesis` once before falling through to today's quarantine-and-ship-placeholder behavior; if "No," leave quarantine handling untouched.
5. Wire `COLONY_SYNTH_BACKEND: ollama` into `skills/research-colony/com.marvin.research-colony.plist`'s `EnvironmentVariables`, and into `com.marvin.research-colony-fallback.plist` too only if `plist-scope` picks "Both."
6. Add tests to `skills/research-colony/scripts/tests/test_synthesis_backend.py`:
   - Ollama succeeds → `_run_synthesis` returns `("ollama", ...)`, Claude never invoked (spy/mock on `marvin_launcher.launch`).
   - Ollama fails (dead connection) → returns `("claude (fallback)", ...)`, escalation log line printed with the `classify_exit` reason (e.g. feed stderr text matching the `_USAGE_LIMIT` regex, assert `"usage-limit"` in the log).
   - Both Ollama and the Claude fallback fail → `generate()` behaves exactly as it does today (one `notify()` call, no file written, no crash) — no silent double-failure, no infinite retry.
   - `COLONY_SYNTH_BACKEND=claude` (explicit, not a fallback) → label is `"claude"`, not `"claude (fallback)"` — the two must stay distinguishable for budget accounting.
   - Digest file header carries the correct `synthesized via {backend}` string for each of the three labels.
   - Env override (`COLONY_SYNTH_BACKEND=claude`) still wins over whatever the plist sets, confirming a person's manual override isn't silently clobbered by the scheduled default.
   - Regression: `generate()` still short-circuits via `brief_fallback.produced(out_path)` before calling any backend when today's digest already exists — escalation logic must not bypass that existing TOCTOU/idempotency gate.
   - If `escalation-scope` is "Yes": a quarantined Ollama output triggers exactly one Claude retry, not a loop, and if the Claude retry *also* quarantines, today's placeholder-quarantine behavior still applies.
7. `CONTEXT.md`: add a short note near the existing "Fan-out + merge... research-colony" section (~line 240) documenting the escalation behavior and whichever `plist-scope` answer was chosen, so the diversity tradeoff is recorded rather than silently changed.
8. Run the full `skills/research-colony` test suite plus `lib/tests/test_marvin_launcher.py` (touches `classify_exit`'s caller surface) before any merge.
9. Post the PR reply on #1415 carrying `<!-- marvin:decisions-addressed -->`: state what was built (fallback + provenance header + plist wiring per the decisions), answer both owner questions with the quality analysis above, note no screenshots apply (backend-only change), and include the new `## Decisions` block for `escalation-scope` / `plist-scope`.