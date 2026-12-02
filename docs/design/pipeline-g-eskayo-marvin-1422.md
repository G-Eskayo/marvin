I have what I need. Here's the plan.

## North-star fit

**Reuses before adding anything:** `verify()` and `get_tau()` from `~/.agents/skills/safety-monitor/scripts/verify.py` / `calibrate.py` — `verify()` already returns a risk score without writing anything (`pass_or_quarantine()` is the only function that calls `quarantine()`, verify.py:174-179). The fix is to call the non-recording `verify()` for the Ollama pre-escalation check, and reserve the recording `pass_or_quarantine()` for whichever text actually ships — reusing the exact split the module already has, instead of adding a new "annotate as superseded" write path. Escalation itself reuses the tier-escalation concept already named in `CONTEXT.md:2156` ("a failed run's retry moves up one tier... triggered by a recorded failure, never by guessing") and the `_select_backend()`/`_run_synthesis()`/`_synthesize_ollama()` functions already on the PR branch (`research_digest.py`, `ticket/1414-colony-local-synthesis`) — no new module.

**Simplest sufficient approach:** one extra branch in `generate()` plus one small pure helper (`_should_escalate`). No new files, no new abstractions, no change to the Claude path when `COLONY_SYNTH_BACKEND` isn't `ollama` (default untouched, per the PR's own stated contract).

**Resource cost:** spends one extra `verify()` call (a Haiku judge call, ~50-120s per the module's own comment) only on the days the scheduled job runs local-first and needs the pre-check — this *is* the mechanism that saves the Claude budget on every day local quality is good enough, which is the whole point of "always local, fallback on budget if we have to." Net: cheaper than today's always-Claude scheduled run on every day escalation doesn't trigger.

**User capability:** ships Gil's own stated intent (always local, fall back to budget) instead of the literally-checked "Always local, no fallback" box — more capable (keeps getting a digest even when the small model's output is weak) without costing him anything extra to configure.

**Which machine:** no change — same Mini/MacBook scheduled jobs, same Ollama endpoint already in use (`localhost:11434`).

---

## Decision-note/checkbox mismatch (to flag in the reply, not guess past)

The PR's checked option is literally **"Always local... max budget savings, lower quality"** (no fallback), but Gil's note on that same question says **"always local and then fallback on using budget if we have to."** That's closer to the *unchecked* "Fallback on budget exhaustion" option, just reversed in order (local first, Claude second, instead of Claude first, local second). Per the ticket's own break-it case ("notes contradict a chosen option: say so"), I will build what the note says — try Ollama first, escalate to Claude only when local output fails or scores below the quarantine threshold — and say so explicitly in the PR reply rather than silently picking one.

No new Decisions section is needed in the reply: the aggressiveness point is resolved by building the note's stated intent (not a fresh choice), the model-size point is already answered ("No — stay 3b"), and the quality-difference question is answerable directly from the PR's own "Proof it works" data plus the mechanism being built (see below). The broader "layered models / localize for security" thread is already tracked as `marvin#46` ("Model tiers," in design) — the reply will point there rather than invent a new tracking issue.

---

## Tests to write FIRST

All in `skills/research-colony/scripts/tests/test_synthesis_backend.py` (existing file, extends `TestOllamaSynthesis`/adds new classes), using real `research_digest.generate()` calls with `marvin_launcher.launch` and the Ollama poster monkeypatched (never real network calls), and the **real** `verify.quarantine()`/`pass_or_quarantine()` machinery with `verify.QUARANTINE_FILE` redirected to `tmp_path` — only `verify.verify`'s score is stubbed, since an LLM judge call isn't deterministic; the write/lock/dedup path is the real collaborator, per "test against the real collaborator wherever a mock could hide its rules."

1. **The must-fix regression test** — Ollama output scores above tau (quarantine-worthy) → run escalates to Claude → Claude's output scores below tau (ships). Assert the final `quarantine.md` has **exactly 0** `[SAFETY, ...]` entries (no orphaned entry for the replaced local text) and the digest file contains Claude's text, not Ollama's.
2. Ollama output scores above tau → escalates to Claude → Claude's output **also** scores above tau. Assert `quarantine.md` has **exactly 1** entry (Claude's, the thing that actually shipped as the placeholder) — never 2.
3. Ollama output scores below tau (good enough) → ships directly; assert `marvin_launcher.launch` (the Claude path) is **never called**, and `quarantine.md` has 0 entries.
4. Ollama call fails outright (`exit_code != 0`, e.g. connection refused) → escalates to Claude without ever calling `verify()` for the failed local attempt (assert the score-check mock wasn't invoked) → Claude path proceeds as case 1/2.
5. Ollama returns empty/whitespace text → treated as a failure, escalates (same as case 4), not scored.
6. `COLONY_SYNTH_BACKEND` unset or `claude` (default) → no escalation branch entered at all; behavior is byte-identical to the pre-existing Claude-only path (regression guard that the fix doesn't touch the default).
7. Safety-monitor unavailable (`_SAFETY_MONITOR_AVAILABLE` patched `False`) with backend `ollama` and a *successful* local result → ships local text unscored, no `verify()` call, no quarantine entries — matches the existing final-gate skip behavior for the Claude path today.
8. Repeated runs on the same day (misuse case): second call to `generate()` after a digest already exists short-circuits via `brief_fallback.produced()` before touching backend/quarantine logic at all — pin that the escalation code path isn't reachable once a digest exists (existing guard, regression-only).
9. Concurrency/TOCTOU (existing case, re-pin with the new branch): another process writes the digest while this run is mid-escalation — the existing `brief_fallback.produced(out_path)` re-check right before `write_text` still wins; assert no double-write and no stray quarantine entry from the losing run's text.
10. Malformed `COLONY_SYNTH_BACKEND` value during an actual run (not just the selector unit test already in `TestBackendSelector`) — e.g. `"Ollama\x00"` / very long garbage string — confirm `_select_backend()` still falls back to `"claude"` and the run completes exactly like case 6.

## Task List

1. In `skills/research-colony/scripts/research_digest.py`: import `verify` (in addition to `pass_or_quarantine`) and `get_tau` (from `calibrate`, already on `sys.path` via the existing `SAFETY_MONITOR_SCRIPTS` insert).
2. Add a small helper (e.g. `_should_escalate(local_result, prompt) -> tuple[bool, str]`) that returns `(True, reason)` when the local result failed outright, or (if safety-monitor is available) scored `>= tau` via the **non-recording** `verify()` call — never calling `quarantine()` for this pre-check.
3. Restructure `generate()`: when backend is `"ollama"`, run `_synthesize_ollama()` first; if `_should_escalate` says no, ship that text directly (skip the final `pass_or_quarantine()` gate — it was already scored); otherwise log the escalation reason and fall through to the existing Claude `marvin_launcher.launch()` path unchanged, including its existing final `pass_or_quarantine()` gate and quarantine-placeholder body. When backend is `"claude"` (default/unset), behavior is untouched.
4. Add a short comment at the helper explaining *why* it uses `verify()` not `pass_or_quarantine()` (orphaned-entry bug, non-obvious) — matching the file's existing comment style (e.g. the TOCTOU comment at line ~160).
5. Write the 10 tests above in `test_synthesis_backend.py`; confirm the full research-colony suite is still green.
6. Update `skills/research-colony/com.marvin.research-colony.plist` and `com.marvin.research-colony-fallback.plist`: add `COLONY_SYNTH_BACKEND=ollama` to `EnvironmentVariables`, operationalizing "always local" for the actual scheduled jobs (otherwise the decision never takes effect outside manual runs).
7. Run the full Python test suite (not just this file) before posting, per the hand-merge rule.
8. Post a reply on PR #1415 carrying `<!-- marvin:decisions-addressed -->` that: (a) states the checkbox/note mismatch and what was actually built; (b) answers the quality-difference question using the PR's own "Proof it works" data (weaker roadmap-specificity, same structure/linking) and names the two concrete mitigations now in place — the quarantine-gate score check and the new escalate-to-Claude fallback — as the "tools and hooks" answer to "can we make it up"; (c) points the broader layered-model/localize-for-security thread at `marvin#46` rather than opening a new issue; (d) names the commit; (e) states plainly that there are no screenshots to retake (no UI surface in this change).
9. Close out #1422 once the PR reply and commit are in place (it self-closes per its filing note once PR #1415 is addressed).