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