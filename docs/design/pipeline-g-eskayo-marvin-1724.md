## North-star fit

Reuses `scanner_role.is_primary()` (`lib/scanner_role.py:33`) + `machine_profile.registry_id()` (`lib/machine_profile.py:175`) — the exact primitive `morning_brief._is_mini()` (`lib/morning_brief.py:130`) already wraps to decide "is this Mac the Mini." I'll add the same 4-line wrapper inside `auto_merge_shadow.py` rather than import `morning_brief` (which already imports `auto_merge_shadow`, so importing back would be circular) or move it to a shared module (two call sites don't earn an extraction, per the composability principle — no premature abstraction for only two uses).

Note: `scanner_role.is_primary()` is a pure machine-identity check, deliberately distinct from `scanner_role.should_scan()`'s primary/standby *failover* logic (`lib/scanner_role.py:46` `decide()`). That distinction matters here — `ticket_pipeline.main()` already gates the whole hourly scan on `should_scan()`, which lets the laptop take over scanning when the Mini goes quiet for 150+ minutes (`STALE_AFTER`). That's exactly how the laptop got its own stale shadow file: during a past failover window it ran the full scan, including `_auto_merge_shadow`, and wrote `~/.claude/logs/auto-merge-shadow.json` locally. Gating `_auto_merge_shadow` on `is_primary()` (pure "are you literally gils-mac-mini") rather than on the already-true `should_scan()` result keeps dispatch failover working while making shadow bookkeeping always Mini-only, including during failover — which is what the ticket's "Only the Mini records shadow verdicts" asks for.

Simplest sufficient approach: no new files, no new state format, no polling. Three small, localized edits (`auto_merge_shadow.py`, `ticket_pipeline.py`) replace an existence check with an identity check, and add a skip-with-reason in the pipeline step. Saves tokens/compute by doing less off the Mini (no wasted PR scan + shadow writes on the laptop), and removes one more place state can silently fork across machines — the thing the issue is actually about (one source of truth, north star 1 and the "verified, not assumed" principle). Leaves the user (Gil) more capable: the session-start report becomes trustworthy again instead of something he has to hand-verify and hand-patch, which is exactly what happened today.

One gap this exposes but the ticket doesn't ask to fix: `switch_on()` still writes to whatever machine runs it. I'm leaving that alone (out of the stated acceptance criteria) but flagging it as a Decision below rather than silently leaving a second fork vector unaddressed.

## Files read

- `lib/auto_merge_shadow.py` (full file, above) — `mode()`, `report()`, `report_line_anywhere()`, `switch_on()`, `run()`.
- `lib/ticket_pipeline.py:704-762` — `_run_ticket_agents`, `_auto_merge_shadow`, `main()`/`_scan()`'s primary/standby gating (`lib/ticket_pipeline.py:1124-1147`).
- `lib/morning_brief.py:120-172` — `_is_mini()`, and its existing use to gate local-vs-remote reads (`_digest_texts`).
- `lib/scanner_role.py` (full) — `is_primary`, `should_scan`/`decide` (confirmed these are different checks).
- `lib/machine_profile.py:150-210` — `registry_id()`, `pull_only()` (confirmed `mac-mini-2012` is pull-only/Linux, so `is_primary()`'s `"mac-mini"` prefix match is safe to reuse here without a name collision in practice).
- `lib/tests/test_auto_merge_shadow.py`, `lib/tests/conftest.py:241-245` (the autouse fixture that stubs `ticket_pipeline._auto_merge_shadow` for every other test).
- `docs/agents/decisions-format.md`.

## Tests to write first

In `lib/tests/test_auto_merge_shadow.py` (reusing its existing `state` tmp-path fixture and `monkeypatch`):

1. **Today's case** — laptop has a local shadow-mode file, Mini (ssh) reports `mode: "on"`: `report_line_anywhere()` returns `None` (no nag), using `monkeypatch.setattr(sh, "_is_mini", lambda: False)` + a stubbed `subprocess.run` returning the Mini's `report-json`.
2. Laptop, no local file at all, Mini unreachable (ssh raises/times out): `report_line_anywhere()` returns `None`, no exception, no hang (mock `subprocess.run` to raise `subprocess.TimeoutExpired`).
3. Laptop, Mini reachable but its ssh output is malformed (not JSON, empty, truncated): `report_line_anywhere()` returns `None` rather than raising — bad/malformed input the "how we'll break it" list doesn't name but the north-star checklist does.
4. Laptop, Mini reachable and genuinely ready with disagreements (`mode: "shadow"`): `report_line_anywhere()` returns the real line (regression — ssh path must still work, not just fail closed).
5. **On the Mini itself**, fresh start (no local file yet): `report_line_anywhere()`/`mode()` read local state as "shadow" and do **not** shell out to ssh itself — a real behavior change vs. today's `STATE_PATH.exists()` branch, which would wastefully (and wrongly, if ssh to self ever misbehaves) ssh to itself when the file hasn't been created yet. Assert `subprocess.run` is never called in this case.
6. `mode()` called with an explicit non-default `path=` (as every existing test in this file already does, e.g. `sh.mode(path=state)`) is unaffected — always reads that literal file, never ssh, regardless of `_is_mini()`. Regression test guarding the existing suite (`test_switch_on_only_when_ready_without_disagreements_and_only_once`, `test_a_corrupt_state_file_means_shadow_never_on_and_is_not_overwritten`) keeps passing unmodified.
7. `mode()` called with the default path on a non-Mini machine reads the Mini's mode over ssh (new direct unit test, not just through `report_line_anywhere()`).

In `lib/tests/test_ticket_pipeline.py` (bypassing the autouse `_no_real_auto_merge_shadow` stub for these specific tests by calling the real function directly, as `test_in_flight_means_a_live_run_not_a_claim_label_that_outlives_it` already does with `monkeypatch.undo()` for a different fixture):

8. **Both Macs run the pipeline "at once"** — on a non-Mini (`auto_merge_shadow._is_mini` monkeypatched `False`), `ticket_pipeline._auto_merge_shadow(step)` does **not** call `auto_merge_shadow.run()` (monkeypatch it to raise if called) and does not touch `auto_merge_regression.run()` either; it still logs a `step(...)` line so the step-log stays informative rather than silently vanishing.
9. On the Mini (`_is_mini` → `True`), `_auto_merge_shadow(step)` still calls `run()` and `report()` exactly as today (regression — stub `run`/`report` and assert they were called).
10. `_auto_merge_shadow` never raises and never breaks the rest of `_scan()` when `_is_mini()` itself raises (reuses the existing `except Exception` wrapper already in the function — regression that the new check doesn't remove that safety net).

Misuse items from the north-star checklist not explicitly in the issue's list, covered above: malformed/empty ssh output (#3), each dependency failing — ssh unreachable (#2) and `_is_mini()` itself throwing (#10), concurrency (#8), stale state (#1, #4), a person's mistake (flagged as a Decision below rather than silently guessed at).

## Decisions
<!-- marvin:decisions -->
### switch_on_scope: Should `switch_on()` (the `switch-on` CLI command) also become Mini-aware in this ticket, or stay out of scope?
- [ ] A: Leave `switch_on()` unchanged in this ticket — it already only runs from the Mini's own hourly cron/chat path in practice; revisit separately if it's ever found to write from the laptop.
- [ ] B: In this ticket, make `switch_on()` refuse (raise `SwitchOnRefused`) when called on a non-Mini machine, so a stray manual run never flips a laptop-local file to "on" by mistake.

## Task List

1. Add `_is_mini()` to `lib/auto_merge_shadow.py`, reusing `scanner_role.is_primary(machine_profile.registry_id())` (same pattern as `lib/morning_brief.py:130`).
2. Rewrite `mode()` in `lib/auto_merge_shadow.py`: keep literal local reads when `path` is explicitly overridden or `_is_mini()` is true; otherwise ssh (`ConnectTimeout=3`, 5 s total) to the Mini's `report-json` and return its `mode`, defaulting to `"shadow"` on any failure (unreachable, timeout, malformed JSON).
3. Rewrite `report_line_anywhere()` to branch on `_is_mini()` instead of `STATE_PATH.exists()`, keeping the existing ssh call and exception handling for the remote branch.
4. In `lib/ticket_pipeline.py`'s `_auto_merge_shadow(step)`, check `auto_merge_shadow._is_mini()` first; when false, call `step("Auto-merge shadow", "skipped: not the Mini, which holds the state")` and return without calling `run()`/`report()`/`auto_merge_regression.run()`.
5. Write and land tests 1-10 above (red first against the current code, confirming each fails for the reason described, then green after steps 1-4).
6. Run the full `lib/tests/test_auto_merge_shadow.py` and `lib/tests/test_ticket_pipeline.py` suites (and anything importing either module) to confirm no regressions, per the full-suite-before-merge rule.
7. Note in the PR body (not code) that the laptop's existing stale `~/.claude/logs/auto-merge-shadow.json` is left in place but now ignored (ticket's "remove or ignore" — ignore chosen, no automatic file deletion), and point to the Decision above for owner sign-off before merge.