## North-star fit

**Reused patterns (no new mechanism invented):**
- `skills/safety-monitor/scripts/verify.py::verify()` — called directly (not through `pass_or_quarantine()`) as the **non-recording** quality probe Gil's must-fix note asked for; `quarantine()`/`pass_or_quarantine()` keep their existing single-write role, now called at most once per run on whichever text actually ships.
- `skills/safety-monitor/scripts/calibrate.py::get_tau("research_colony")` — reused as the escalation threshold. No second, invented threshold for "is local good enough" — same calibrated tau that already gates shipping.
- `skills/research-colony/scripts/research_digest.py::_run_synthesis()` (PR #1415's own function, commit 469c38b2) — extended with an optional `backend` kwarg so the escalation call is just a second invocation of the existing dispatcher, not a new code path.
- `skills/research-colony/com.marvin.research-colony{,-fallback}.plist::EnvironmentVariables` — the existing `HOME`/`PATH` dict is reused to carry `COLONY_SYNTH_BACKEND=ollama`, instead of a new config file or CLI flag. This is also the literal action the owner's checked "Always local" box asked for ("scheduled job always uses Ollama").

**Simplest sufficient approach:** one extra `verify()` call (cheap, haiku, non-recording) only on the Ollama path, only when Ollama succeeded; one extra Claude call only when that probe says local quality is insufficient. No new backend enum, no new quarantine bookkeeping, no new state file.

**Resource cost:** bounded. Common case (local output already good) now ships free — same as today's unmerged behavior, zero regression. Worst case (local low-quality **and** Claude escalation also fails) costs one extra haiku judge call versus today's single `pass_or_quarantine` call — negligible. This is strictly cheaper than the pre-#1415 all-Claude default, while still spending budget "if we have to," per the owner's note.

**Phone-OS direction:** a local-first, calibration-gated synthesis loop that survives usage limits/session interruptions is a concrete step toward north star 2 (proactive, reliable, works offline) and the parallel "layers of MARVIN for security/localization" thread Gil raised in his note.

**Capable vs. passive:** this is a background/autonomous loop — Gil isn't removed from the quality loop, he still calibrates tau via the existing quarantine approve/deny mechanism; the change only decides *when* to spend his budget automatically, something he explicitly asked for.

## Decision check against the code

The PR's checked box is "Always local" (no fallback). Gil's own **Note** on that same decision, and his later requeue comment on this issue, both ask for something different: *local first, Claude fallback only if we have to*. Per the ticket's own "notes contradict a chosen option → say so" rule, I will **not** silently build pure "Always local." Gil's requeue comment already resolves this in MARVIN's favor (it describes exactly the escalate-on-low-quality design and asks only for the known bug to be fixed first) — so I'm building the hybrid, and the PR reply will say plainly that the implementation follows the note/requeue comment, not the bare checkbox, and why.

## Tests to write first

In `skills/research-colony/scripts/tests/test_synthesis_backend.py` (extends the existing `TestBackendSelector`/`TestOllamaSynthesis` classes, new `TestOllamaEscalation` class), driving `research_digest.generate()` end-to-end like `test_run_colony.py` already does:

1. **Outright Ollama failure escalates without scoring** — Ollama poster raises `ConnectionRefusedError`; Claude succeeds. Assert `safety_verify` is **never called** (no quality probe needed when it already failed outright) and the shipped digest is Claude's text.
2. **Ollama succeeds, quality fine (score < tau) → ships local, no escalation** — assert Claude backend (`marvin_launcher.launch`) is never invoked, and `quarantine.md` is not created.
3. **Ollama succeeds, score ≥ tau, Claude escalation succeeds** — final digest is Claude's text; `quarantine.md` is not created (zero entries) — this is the no-orphan-entry regression test for the original must-fix bug.
4. **Ollama succeeds, score ≥ tau, Claude escalation *also* fails/empty** — final digest is the flagged/quarantine placeholder built from the original Ollama text; assert `quarantine.md` gains **exactly one** new block for `research_colony`, and `safety_verify` is called **exactly once** (not re-scored for the write).
5. **`_SAFETY_MONITOR_AVAILABLE is False`** — Ollama succeeds; assert Claude is never called (no way to probe quality) and the local text ships un-gated, matching today's existing fallback-open behavior.
6. **Claude-default path untouched** — `COLONY_SYNTH_BACKEND` unset; rerun the existing `test_claude_bad_exit_code_notifies_and_returns_none` / `test_claude_empty_text_notifies_and_returns_none` scenarios unmodified and add one assertion that `safety_verify` is never called when the backend never was `ollama` — protects "current behaviour is unchanged."
7. **Stale state — pre-existing quarantine entries for another loop untouched** — seed `quarantine.md` with a `daily_digest` entry first, then run scenario 4; assert that entry survives and exactly one *new* `research_colony` entry is appended.
8. **Repeats — identical double-failure text twice in a row dedupes** — run scenario 4 twice with identical text both times; assert only one entry total exists afterward (confirms `verify.py`'s existing `_last_quarantined_artifact_text` dedupe still applies on this new call path).
9. **A person's mistake** — `COLONY_SYNTH_BACKEND=" Ollama "` (whitespace/case) already covered by the existing selector test; add one escalation-path test using that same loosely-formatted value to confirm escalation logic triggers off the *normalized* backend, not the raw env string.

Concurrency on `quarantine.md` writes is guarded by `verify.py`'s existing file lock (`locked()`/`atomic_write`), which this ticket does not touch — not re-tested here to avoid duplicate coverage.

## Decisions
<!-- marvin:decisions -->
### layered-model-followup: File a follow-up ticket for the "layers of MARVIN / localize for security" thread raised in the model note? (optional)
- [ ] Yes — file it now as a proposal (big-idea style, like #358)
- [ ] No — not yet, revisit later

## Task List

1. Edit `skills/research-colony/scripts/research_digest.py`:
   - Add `backend: str | None = None` param to `_run_synthesis()`, defaulting to `_select_backend()`.
   - Import `verify as safety_verify` and `calibrate.get_tau` alongside the existing `pass_or_quarantine` import, under the same `_SAFETY_MONITOR_AVAILABLE` try/except.
   - In `generate()`, right after the existing `_run_synthesis(prompt)` call: when the selected backend is `"ollama"` and the result failed outright, escalate immediately with `_run_synthesis(prompt, backend="claude")`; when it succeeded, probe quality once with `safety_verify`/`get_tau` and escalate the same way only if the score ≥ tau. Leave everything below (the existing failure check, `pass_or_quarantine` call, placeholder body) untouched.
2. Write the tests above in `test_synthesis_backend.py` first (red), then make them pass (green) with step 1's changes, then refactor for clarity if needed.
3. Run the full `skills/research-colony/scripts/tests/` suite plus `skills/safety-monitor` suite to confirm no regressions.
4. Edit `skills/research-colony/com.marvin.research-colony.plist` and `com.marvin.research-colony-fallback.plist`: add `COLONY_SYNTH_BACKEND` = `ollama` to each `EnvironmentVariables` dict.
5. Commit to branch `ticket/1414-colony-local-synthesis` (not main), referencing #1414/#1422.
6. Draft and post a reply on PR #1415 carrying `<!-- marvin:decisions-addressed -->`:
   - States the hybrid (local-first, Claude-fallback-on-quarantine) was built instead of the literal "Always local" checkbox, and why (the note/requeue comment).
   - Confirms the model decision ("stay on 3b") required no code change.
   - Answers the quality-difference question concretely: what's known about 3b-vs-Claude quality gaps for this synthesis task, and that the shipped mitigation *is* the tools/hooks/harness answer — an automatic, calibration-gated escalation rather than a manual retry.
   - States no screenshots apply (backend/ops change, no UI).
   - Carries the Decisions section above for the layered-model follow-up.
7. Confirm issue #1422 closes once the PR reply lands (per `lib/owner_decisions.py`'s auto-close).