## North-star fit

**Reuses:**
- The score-then-conditionally-record split already used in `skills/self-improve/scripts/background_review.py:197-208` — it calls `verify()` + `get_tau()` directly and only calls `quarantine()` when the score actually needs recording, instead of the combined `pass_or_quarantine()`. `research_digest.py:147` currently uses the combined call, which is exactly why a second backend (Claude, after Ollama is quarantined) produces a second write for text that's then discarded. Switching `research_digest.py` to the same split-call pattern fixes the must-fix at the root instead of patching around it.
- The "tier escalation" principle already in-design at `CONTEXT.md` §Model tiers (marvin#46): *"a failed run's retry moves up one tier (fast → workhorse → frontier), never below the job's floor. Escalation is triggered by a recorded failure, never by guessing."* Ollama→Claude-on-failure is the first concrete instance of that principle outside the design doc — not a new mechanism, an application of one already agreed.
- `marvin_launcher.LaunchResult` / `_synthesize_ollama`'s never-raises contract, and the existing `EnvironmentVariables` dict in both plists (just adding one key, not a new config mechanism).
- `verify.py`'s own `_last_quarantined_artifact_text` dedupe — not rebuilt, just not bypassed.

**Why simplest sufficient:** no new files, no new abstraction — one restructure inside `generate()`/`_run_synthesis()` in `research_digest.py`, one key added to two existing plists. No scheduler, no new state file, no new service.

**Resources:** spends a small, bounded number of extra Claude calls (escalation only fires when Ollama is quarantine-worthy or down — not on every run), in exchange for the thing Gil actually asked for: free by default, paid only "if we have to." Net token/cost direction is down (Ollama is the common case now), which is what "Always local" was for.

**Capability, not passivity:** this directly answers Gil's question with a built mechanism (tiered fallback) rather than a one-off text answer, and the reply explains the real local-vs-paid quality gap and what already mitigates it (grounding via `source_context`, ADR 0015) instead of leaving him to re-derive it.

---

## Current state checked

- PR #1415 branch `ticket/1414-colony-local-synthesis` is unchanged since the Decisions comment (still just commit `469c38b2`) — the 3 failed automated attempts never pushed anything. Fixing this is a fresh build, not a patch.
- The must-fix's described behavior ("Ollama quarantined → escalates to Claude → Claude ships → stale quarantine entry left behind") **does not exist in the pushed code at all** — `_run_synthesis` only ever calls one backend, selected once. The escalation logic itself has to be built now, correctly, not just the dedup fix.
- **Contradiction confirmed, as the ticket predicted:** the Decisions comment has `aggressiveness` checked as **"Always local"** (no fallback described), but the attached note says *"i think I want to do always local and then fallback on using budget if we have to"* — that's a third, hybrid policy (local-first-with-fallback) that matches neither listed checkbox. Gil's own later requeue comment (2026-12-01) already resolves this ambiguity by describing exactly the escalate-on-quarantine design as the fix target, so I'm treating that as his clarification rather than guessing — but the reply must say this plainly per the ticket's own "say so instead of guessing" instruction.
- The `model` decision ("No — stay on 3b") is not contradicted by its note (tiering/security-layering commentary); no code action needed there.

## Tests to write first

All against the real collaborator where possible: `_synthesize_ollama`/`_synthesize_claude` exercised through `generate()` with fake `poster`/`launch` stand-ins (not mocking `verify`'s internals — that already has its own tests), and the actual `quarantine.md` file under a temp `HOME` for the write-count assertions (not a mock of the file I/O, since the bug is specifically about file-write counts).

1. **Quality quarantine → escalation → Claude passes:** Ollama scores ≥ tau, Claude scores < tau → final body is Claude's text, zero new `quarantine.md` entries, `notify(...quarantined...)` not called.
2. **Quality quarantine → escalation → Claude also fails verification:** both score ≥ tau → **exactly one** `quarantine()` call, and it records the *Claude* text (the one that would actually ship as placeholder), not Ollama's discarded one.
3. **Direct quarantine-write-count regression test** (the one the requeue comment explicitly asked for): run the quarantine-and-escalate-and-fail path against a real temp `quarantine.md`, assert the file gains exactly one new entry block.
4. **Hard Ollama failure (connection refused / empty response) → escalates to Claude → Claude succeeds:** final body is Claude's text; `background-analyst` launched exactly once; no "research-colony failed" notify fires.
5. **Hard Ollama failure → Claude also fails:** `generate()` returns `None`; `notify("...failed...")` fires exactly once (not once per backend).
6. **`claude` backend (default/manual), quarantine-worthy:** unchanged — exactly one `quarantine()` call, no escalation attempted (no further tier to escalate to).
7. **Ollama output is fine (score < tau):** `_synthesize_claude` / `background-analyst` is never invoked — guards against burning paid budget when local was good enough.
8. **`_SAFETY_MONITOR_AVAILABLE = False`:** no scoring, no escalation, Ollama text ships as-is — regression on the existing degrade-gracefully path.
9. **`verify()` fails open** (raises internally, per its own documented `fail_value=0.0` contract): body ships normally, no quarantine call, no escalation triggered — confirms we didn't change `verify()`'s fail-open contract.
10. **Concurrency/repeats:** two near-identical runs (Mini primary + MacBook fallback, both now configured for Ollama) producing the *same* final quarantined text → existing `_last_quarantined_artifact_text` dedupe still prevents a double entry through the new call sites (don't bypass it).
11. **Plist sanity:** both `com.marvin.research-colony.plist` and `com.marvin.research-colony-fallback.plist` parse with `plistlib` and carry `COLONY_SYNTH_BACKEND=ollama` in `EnvironmentVariables`, `HOME`/`PATH` untouched.
12. Not applicable and noted as such rather than invented: wrong-permissions (no new permission boundary introduced) and stale-state (already covered by existing `_last_quarantined_artifact_text`/TOCTOU `brief_fallback.produced` checks, unchanged).

## Decisions

None needed. The one real ambiguity (checked box vs. note) is addressed as a plain statement in the PR reply, not a fresh question — Gil's 2026-12-01 requeue comment already named the escalate-on-quarantine design as the fix target, which resolves it. The 7b-pull note isn't contradicted and needs no new choice.

## Task List

1. In a separate worktree, check out PR #1415's branch `ticket/1414-colony-local-synthesis` (not this ticket's own branch) — per repo rule, ticket work happens in its own worktree, and this fix lands on the existing PR, not a new one.
2. Write the tests above (1–11) against `skills/research-colony/scripts/research_digest.py`, `test_run_colony.py`'s fixtures, and new assertions in `test_synthesis_backend.py` / a new `test_research_digest_quarantine.py`; confirm they fail against the current code (no escalation logic exists yet).
3. Refactor `research_digest.py`: extract the Claude call out of `_run_synthesis` into `_synthesize_claude(prompt)` so both the primary-backend path and the escalation path share one call site.
4. Rewrite `generate()`'s post-synthesis block: on a hard failure *or* a quarantine-worthy score from the Ollama backend, call `_synthesize_claude` once as the fallback; score its result too. Replace the current single `pass_or_quarantine()` call with the `verify()` + `get_tau()` scoring pattern (reused from `background_review.py`), and route every path that needs to record through **one** terminal `quarantine()` call site so at most one entry is ever written per run.
5. Add `COLONY_SYNTH_BACKEND: ollama` to `EnvironmentVariables` in both `com.marvin.research-colony.plist` and `com.marvin.research-colony-fallback.plist`, carrying out the "Always local" chosen option for the scheduled job while leaving the script's own default (`claude`) unchanged for manual/other callers.
6. Run the full `skills/research-colony` test suite plus the existing 56 colony tests to confirm no regression, then the new tests from step 2 to confirm they now pass.
7. Draft the PR #1415 reply (comment carrying `<!-- marvin:decisions-addressed -->`): state the commit, explain the checked-box/note contradiction and how it was resolved (escalate-on-quarantine-or-failure, tying it to the already in-design marvin#46 tier-escalation principle), answer the quality-difference question (weaker roadmap-specificity per the PR's own smoke test; mitigations already in place via ADR 0015's `source_context` grounding; further structured-prompt/more-context mitigation available but not built here — scoped out to avoid re-litigating a 4th failed build), note the "layers of marvin" comment is tracked under marvin#46 rather than this ticket, and state plainly: no screenshots retaken — no UI/visual change in this PR.
8. Push the commit(s) to `ticket/1414-colony-local-synthesis` and post the reply comment on PR #1415.