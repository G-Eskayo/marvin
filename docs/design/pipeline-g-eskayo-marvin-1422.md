## North-star fit

**Reuses:**
- `lib/brief_fallback.py`'s existing primary/fallback `launchd` pair (Mini = primary plist, other Macs = fallback plist, gated by `should_run`/`produced()`) — the plan changes *which backend* the primary plist's env sets, not the scheduling mechanism itself.
- The already-committed `COLONY_SYNTH_BACKEND` selector, `_synthesize_ollama`, and the unmodified Claude branch of `_run_synthesis` in PR #1415 (`skills/research-colony/scripts/research_digest.py`) — the escalation below calls the *existing* Claude branch verbatim, no new launcher code.
- CONTEXT.md's already-agreed (marvin#46, 2026-11-11) tier-escalation principle — "a failed run's retry moves up one tier... triggered by a recorded failure, never by guessing" — applied at the narrowest possible scope (inside `generate()`) instead of building a new generic fallback framework.
- `docs/research/local-models-review-2026-11-11.md`, which already answers the owner's quality question for this exact job class ("Summarize and digest: local overnight batch. Escalate... when the result is user-facing") and already covers the "layered approach / localize for security" theme his second note raises.

**Why simplest sufficient:** touches one file's logic (`research_digest.py`) plus one plist's `EnvironmentVariables`. It deliberately does **not** touch `lib/brief_fallback.py::produced()` (shared by daily-digest and morning-brief too — `_Quarantined by safety-monitor` is intentionally treated as "produced, not an outage" there, for reasons outside this ticket's scope). Reopening that shared semantic to make quarantine trigger the MacBook's 10:05 job would be a much bigger, riskier change than the owner asked for here.

**Resources:** moves the scheduled run from 100%-Claude to $0 by default, spending Claude tokens only when Ollama fails or its output is quarantined — net cost drops versus today, serving north star 1 directly.

**Phone-OS / capability:** infra-only; doesn't change what Gil does or sees day to day (same or better digest reliability). Not a task that makes him more passive — it's MARVIN's own plumbing.

**Machine:** Mini only gets `COLONY_SYNTH_BACKEND=ollama` (it has Ollama + qwen2.5:3b installed, per the research doc's machine table). The MacBook fallback plist is left untouched on default `claude`, because the same doc shows the laptop has no resident Ollama model — flipping its backend too would make the "Mini went quiet" fallback fail exactly when it's needed.

---

## Decisions re-check (what the owner actually chose vs. what the note says)

The checked box ("Always local — ... max budget savings") and the attached note ("always local **and then fallback on using budget if we have to**") aren't the same behavior: the checkbox describes no fallback, the note describes one. Per the ticket's own warning ("the notes contradict a chosen option: say so... instead of guessing"), I'm not silently picking one — the plan below implements the **note's** reading (it's more specific and is what the owner typed in his own words), and the PR reply will say so explicitly rather than staying quiet about the gap between the two.

---

## Tests to write first

All new tests live in `skills/research-colony/scripts/tests/test_run_colony.py` / `test_synthesis_backend.py` (the PR's own files), extended once that branch is checked out.

1. **Ollama call fails → escalates to Claude, Claude succeeds** → the digest written is Claude's text; no quarantine placeholder; no failure `notify()`.
2. **Ollama succeeds but `pass_or_quarantine` rejects it → escalates to Claude**, Claude's output passes → Claude's text ships.
3. **Both backends fail (Ollama fails or is quarantined, and the Claude escalation also fails/returns empty)** → exactly the existing quarantine/"call failed" placeholder is written, and `notify()` fires **exactly once** (not once per backend) — guards against double-notify spam.
4. **No infinite retry**: a failing Claude escalation must not trigger a second attempt at anything (asserts the escalation path calls Ollama once and Claude at most once per `generate()` call) — the "repeats" break-it case.
5. **Default backend (`claude`, unset env, or the MacBook fallback plist's env) is unaffected**: no escalation logic runs at all when the primary attempt is already Claude — pins that escalation is one-directional (local → paid), never paid → paid.
6. **Ollama connection refused (dependency failing)** end-to-end through `generate()`: confirms the whole pipeline still produces a usable Claude-backed digest rather than erroring the run, extending the PR's existing unit-level `_synthesize_ollama` connection-refused test up to `generate()`.
7. **Malformed/missing Ollama response** (non-JSON body, missing `response` key) end-to-end through `generate()` — same escalation path triggers, not a crash.
8. **TOCTOU re-check still runs after escalation**: the existing "another process built it while we were working" re-check at the end of `generate()` must still fire after an escalation round-trip, not be skipped — concurrency case.
9. **Plist pins the decision**: a small test reading `com.marvin.research-colony.plist` asserts `EnvironmentVariables.COLONY_SYNTH_BACKEND == "ollama"`, and the same read on `com.marvin.research-colony-fallback.plist` asserts the key is **absent** (stays on Claude) — so a future accidental edit reverting the owner's choice fails CI instead of silently reverting it live.
10. **Notify wording distinguishes the two failure shapes** — "local failed, escalated, escalation also failed" vs. a bare Claude failure — so Gil's log/notification can actually tell which happened (observability, since the mutation-score note on the original PR flagged weak coverage of exact message content, not just truthiness).

Each new/changed assertion should pin an exact value (text, call count, env key), not just truthiness — the PR's own mutation-score card (50%, 4/8 caught) flagged return-value and conditional-swap mutants slipping through; this attempt's tests should close that gap on the touched lines.

---

## Task List

1. Fetch and check out `ticket/1414-colony-local-synthesis` (PR #1415's branch) in this worktree — not `main` — since this worktree currently lacks the PR's code entirely (confirmed: `research_digest.py` here has none of `_select_backend`/`_synthesize_ollama`/`_run_synthesis` yet). All following commits land on top of that branch.
2. In `skills/research-colony/scripts/research_digest.py`, extend `generate()` (or `_run_synthesis`) so that when the selected backend is `ollama` and either the Ollama call fails (`exit_code != 0`/empty text) or `pass_or_quarantine` rejects its output, it retries synthesis once via the existing, unmodified Claude branch before falling through to today's quarantine/"call failed" placeholder. Keep the final TOCTOU re-check (`brief_fallback.produced(out_path)`) exactly where it is, after the (possibly escalated) result is in hand.
3. Differentiate the two `notify()` failure messages (plain Claude failure vs. "local failed/quarantined, escalation also failed") per test 10 above.
4. Write the tests listed above in `test_run_colony.py` / `test_synthesis_backend.py`.
5. Edit `skills/research-colony/com.marvin.research-colony.plist`: add `COLONY_SYNTH_BACKEND` = `ollama` to its `EnvironmentVariables` dict. Leave `com.marvin.research-colony-fallback.plist` untouched (stays on default `claude`).
6. Run the full `skills/research-colony/scripts/tests/` suite plus `lib/tests/test_marvin_launcher.py` (unaffected but shares `LaunchResult`) to confirm no regressions; re-run the PR's existing manual live-smoke check (`COLONY_SYNTH_BACKEND=ollama`, Ollama actually stopped) once by hand to confirm the escalation path really reaches Claude, mirroring how the original PR validated the Ollama path.
7. Push the commit(s) to `ticket/1414-colony-local-synthesis` (updates PR #1415 in place — same PR, no new one needed, since this is additive to the still-open, not-yet-merged feature).
8. Post the PR reply on #1415 carrying `<!-- marvin:decisions-addressed -->`:
   - States what changed (the commit), that it's backend/plist-only with no UI, so no screenshots were retaken (and says why: nothing visual changed).
   - Answers both of the owner's explicit questions, using the PR's own observed comparison (coherent but weaker roadmap-specificity) plus `docs/research/local-models-review-2026-11-11.md`'s existing findings for the summarize/digest job class, and explains that the new Ollama-failure/quarantine → Claude escalation *is* the "harness" fix: a bad local digest now gets silently upgraded rather than shipped as-is.
   - Acknowledges the second note (layered approach / localizing for security) by pointing at the existing research doc rather than opening new research now.
   - Flags, as an **optional** Decision, whether the Claude escalation should later be pinned to a cheaper model once marvin#46's tier→model mapping exists in code (it doesn't yet — `CONTEXT.md`'s tier section is explicitly "in design"), rather than guessing a model string now.
9. Show Gil the diff via `marvin-show` once pushed (no screenshots needed — backend/config change only).