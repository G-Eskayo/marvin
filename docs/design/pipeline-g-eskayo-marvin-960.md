## North-star fit

**Reuses, before adding anything new:**
- `disk_triggers.preflight()` (`lib/disk_triggers.py:137`) — the exact function helper-tab and the merge gate already use (reclaim-once-then-refuse, `FLOOR_BYTES` = 5 GB, "unreadable never blocks"). `run_ticket.build()` calls it directly; no new preflight logic.
- `task_dispatch.machine_load()`'s one-ssh-does-two-things pattern (`lib/task_dispatch.py:206`, `sysctl ...; ls ...`) is mirrored to extend `_read_remote_dispatch_state()` (`:113`) with one extra `df` in the *same* ssh call — literally "the dispatch-state read it already does," per the ticket text.
- `ticket_pipeline._remote_slots_used()` / `settings["remote_used"]` caching (`lib/ticket_pipeline.py:821`, `:1097`) is the existing "compute once per scan, pass through `settings`" pattern; the new `_remote_disk_free_gb()` follows it exactly, so N tickets dispatched in one scan cost one ssh per remote Mac, not N.
- `dispatch_concurrency.can_start_another()`'s disk guard (`lib/dispatch_concurrency.py:198-210`, `guards.min_disk_gb: 15` in `config/dispatch.json`) already exists and is already wired for `is_self`. The bug is narrowly that the lambda at `ticket_pipeline.py:944` hard-codes `None` for every remote machine. Fixing that lambda is most of acceptance criterion 1.
- `run_ticket.py`'s `env_missing`/`model_unavailable`/`timed_out` outcome-flag branches in `settle()` (`:347-428`) are the existing "machine's fault, not the ticket's, no strike" shape; `disk_full` is a new branch of the same shape, not a new mechanism.
- `failure_breaker.signature()` (`:52`) already collapses many spellings into one key (`measure:*`, `verdict:*`, `slot-busy`, …); adding a `disk-full` case is one more branch in a function built for exactly this.

**Why this is the simplest sufficient approach:** "stop dispatching to that machine until free space is back over the floor" needs **no new state** (no pause flag, no TTL, no file to clean up). Once the remote-disk lambda bug (criterion 1) is fixed, the *existing* `min_disk_gb` guard reads real numbers for every machine, self or remote, every scan — a machine that just hit the 5 GB floor is necessarily also under the 15 GB guard, so dispatch to it stops on its own, and resumes on its own once `reclaim()` or cleanup lifts it back over 15 GB. This is the same "live reading, nothing stored" philosophy `failure_breaker.code_trip()` already documents for stale code (`lib/failure_breaker.py:150-167`) — reused, not reinvented. The Colton check: the obvious-looking "new per-machine pause registry" design would just be thought thinking about thought; the guard that's already there does the job once its only bug is fixed.

**Where it spends/saves:** one extra `df` tacked onto an ssh round-trip MARVIN already makes every scan (no new network cost); one `statvfs` call per ticket build (cheap, local). No new background processes, no new log files beyond the ones `disk_triggers.preflight` and `failure_breaker.record_failure` already maintain.

**Phone-OS direction:** neutral — pure pipeline-reliability plumbing, no user-facing surface.

**More capable or more passive:** more capable — Gil stops getting woken up by (or silently losing) tickets that failed only because a Mac filled up; the system now tells the difference between "this ticket is bad" and "this machine is full" and acts accordingly, which is exactly what north star 2 asks for.

**Design call worth flagging (not a Decisions-block question — resolved from the ticket's own acceptance text, noted so it can be corrected):** `disk_full` outcomes **do** feed `failure_breaker` (like `model_unavailable`/`timed_out`, not like `env_missing`/`too_vague`). Reasoning: the per-machine `min_disk_gb` guard is the actual containment (stops *new* dispatch to a full machine); the breaker is a second-line systemic alarm. The ticket's own 4th break-it scenario — "Both Macs low: dispatch pauses... and a 'stopped' alert goes out" — is exactly the breaker's existing Health-red/"dispatch PAUSED by circuit breaker" alert (`ticket_pipeline.py:1044-1054`). Making `disk_full` exempt would silently drop that required alert; making it non-exempt gets it for free from code that already exists. `BREAKER_EXEMPT` (`run_ticket.py:274`) and its test (`test_the_exemptions_are_named_with_a_reason_and_only_env_missing`, `test_run_ticket.py:1276`) are therefore left untouched (`{"env_missing", "too_vague"}` stays correct).

## Decisions

None. Every open point above resolves from the ticket's own text and the existing code; nothing needs the owner's button.

## Tests first

**From "How we'll try to break it":**

1. *A remote Mac at 4 GB: nothing is dispatched to it, and the local Mac keeps building.*
   - `test_task_dispatch.py`: `_read_remote_dispatch_state(host)` runs one ssh call that returns both `busy` (from the existing `cat dispatch-state.json`) and `disk_free_gb` (from the new `df -k "$HOME"` appended to the same command); the result parses the `df` output into decimal GB.
   - `test_ticket_pipeline.py` (new or extended): `_remote_disk_free_gb()` returns `{machine: gb}` for every remote Mac in the registry, calling `task_dispatch._read_remote_dispatch_state` once per remote Mac.
   - `test_ticket_pipeline.py`: with `settings["remote_disk_gb"] = {"macbook-pro-1": 4.0}` and `settings["parallel"] = True`, `_select_for_profile` refuses `macbook-pro-1` with a disk reason and selects/keeps considering `mac-mini-1` (whose real local read is unaffected).
   - `test_dispatch_concurrency.py`: confirm (already true, guard it with a regression test) `can_start_another` refuses a remote machine once `disk_free_gb` returns a real low number instead of `None`.

2. *The disk fills mid-build: the crash becomes `disk-full`, the ticket gets no strike, the machine pauses, and it resumes by itself when space is freed.*
   - `test_disk_triggers.py`-style (new, on `failure_breaker`): `signature("...No space left on device...")` and `signature("...ENOSPC...")` both return `"disk-full"` (parametrize into the existing `test_signature_collapses_known_failures` table in `test_failure_breaker.py:38`).
   - `test_run_ticket.py`: `disk_triggers.preflight` mocked to refuse (`ok: False`) → `build()` returns `outcome["disk_full"] is True`, never enters `execute_ticket` (no worktree created, nothing to drop/retire).
   - `test_run_ticket.py`: a generic exception whose text contains "No space left on device" (mid-build ENOSPC, not caught by preflight because it happened after the preflight passed) → `build()`'s catch-all sets `outcome["disk_full"] is True` via `failure_breaker.is_disk_full`.
   - `test_run_ticket.py`: `settle()` on a `disk_full` outcome releases the claim (no park, no streak check), posts a comment naming it a machine fault (not a ticket fault), calls `_feed_breaker`, and triggers redispatch.
   - `test_run_ticket.py`: add `"disk_full_mid_build"` to `_outcome_kinds()` (`:1234`) so the existing parametrized `test_every_non_success_outcome_feeds_the_breaker_unless_it_is_a_named_exception` (`:1264`) proves it is *not* exempt, automatically.
   - `test_run_ticket.py`: extend `test_three_tickets_timing_out_trip_the_real_breaker...` (`:1281`) pattern — three distinct tickets with `disk-full` signature trip the real breaker; one ticket hitting it three times does not.
   - `test_run_ticket.py`: once the guard's live read reflects a recovered disk (`_free_disk_gb()`/`remote_disk_gb` back over 15 GB on a later scan), `_select_for_profile` selects that machine again — no stored "paused" state to clear.

3. *`df` hangs or ssh fails: unreadable, not "fine."*
   - `test_task_dispatch.py`: ssh raising `TimeoutExpired`, ssh exiting non-zero, and `df` producing empty/garbage stdout for the appended command all yield `disk_free_gb: None` (never `0`, never a stale/zero value misread as "full").
   - `test_dispatch_concurrency.py`: `disk_free_gb(machine) is None` never refuses (existing `_safe()` behavior, add a regression test pinning it).
   - `test_run_ticket.py`: `disk_triggers.preflight`'s own `free()` returning `None` (unreadable locally) → `build()` proceeds normally (preflight already fails open; prove the integration doesn't change that).

4. *Both Macs low: dispatch pauses, tickets stay `ready-for-agent` (queued, not dropped), and a "stopped" alert goes out.*
   - `test_ticket_pipeline.py`: with self and every remote machine reporting disk under `min_disk_gb`, `_select_for_profile` returns `None` for every candidate; the ready ticket stays in `pools[repo]` (never claimed, never popped).
   - Covered by test 2's breaker-trip test: three distinct `disk-full` tickets (now realistic once both Macs are low and dispatch can't route around it) trip `failure_breaker`, and `_scan`'s existing `"dispatch PAUSED by circuit breaker"` path (`ticket_pipeline.py:1044-1054`) fires — no new alert channel needed, so no new test for the alert itself beyond confirming the trip.

**Misuse the section didn't name:**
- Malformed `df` output (non-numeric, multi-line, truncated) and malformed/corrupt `dispatch-state.json` on the remote → both parse to `None`, never crash `_read_remote_dispatch_state`, never raise out of `ticket_pipeline`.
- `PermissionError` (an `OSError` subtype) from local `statvfs`/`shutil.disk_usage` on a locked-down home dir → `_free_disk_gb()` / `disk_triggers.free_bytes()` already catch `OSError` → `None`, preflight fails open; add a test pinning it for the run_ticket integration specifically.
- Repeats: `preflight()` is called fresh on every `build()` invocation (no memoization across a release-then-redispatch cycle) — a ticket released for disk-full and redispatched later re-checks live disk, not a cached verdict.
- A person's mistake: `config/dispatch.json`'s `guards.min_disk_gb` set to a bad value is already validated by `dispatch_concurrency`'s loader (`:118-128`) — add a one-line regression test only if not already covered; otherwise note reuse, no new code.
- Boundary: disk free exactly at `FLOOR_BYTES` (5 GB) and exactly at `min_disk_gb` (15 GB) — inclusive/exclusive edges match existing `preflight`/`can_start_another` comparisons (`>=`, `<`).
- Existing-test isolation: `_quiet_run()` (`test_run_ticket.py:1248`), used by ~20 parametrized tests, must stub `disk_triggers.preflight` to return `{"ok": True, ...}` by default — otherwise every one of those tests now makes a real `statvfs` call and becomes implicitly coupled to the test machine's actual free disk. This is itself a test to add (prove `_quiet_run` no longer hits the real filesystem).

## Task List

1. `lib/failure_breaker.py`: add `is_disk_full(reason)` (regex on "no space left on device" / "enospc", case-insensitive); call it first in `signature()`, returning `"disk-full"`.
2. `lib/tests/test_failure_breaker.py`: extend `test_signature_collapses_known_failures`'s parametrize table with the two `disk-full` cases.
3. `lib/task_dispatch.py`: extend `_read_remote_dispatch_state(host)` to append one `df -k "$HOME"` to the existing `cat dispatch-state.json` ssh command (delimited by a marker), parse both parts, and return `disk_free_gb` (decimal GB, `None` on any parse/ssh failure) alongside the existing `busy` field.
4. `lib/tests/test_task_dispatch.py`: add cases for the new `disk_free_gb` field — good output, empty/garbage `df` output, ssh timeout/non-zero exit, corrupt `dispatch-state.json`.
5. `lib/ticket_pipeline.py`: add `_remote_disk_free_gb()` (mirrors `_remote_slots_used()`, using `_remote_macs()` + `_machine_registry()` + `task_dispatch._read_remote_dispatch_state`); cache it into `settings["remote_disk_gb"]` alongside `settings["remote_used"]` (`:1097`); fix the `disk_free_gb` lambda at `:944` to read `settings["remote_disk_gb"].get(m)` for non-self machines instead of `None`.
6. `lib/tests/test_ticket_pipeline.py`: add tests for `_remote_disk_free_gb()` and for `_select_for_profile` refusing a low remote machine while self is unaffected, and for both-machines-low leaving the ticket unclaimed in the pool.
7. `lib/run_ticket.py`: import `disk_triggers`; add `DISK_MARKER` constant; at the top of `build()`, call `disk_triggers.preflight(f"ticket {ticket_ref}")` and return early with `{"raised": False, "pr_url": None, "reason": ..., "disk_full": True}, []` when refused; in the generic `except Exception as exc:` branch, set `"disk_full": failure_breaker.is_disk_full(reason)`.
8. `lib/run_ticket.py` `settle()`: add a `disk_full` branch (mirrors `timed_out`'s shape minus the retry/park logic) — release claim, post a `DISK_MARKER` comment naming it a machine fault, call `_feed_breaker`, record stage, trigger redispatch. Leave `BREAKER_EXEMPT` unchanged.
9. `lib/tests/test_run_ticket.py`: update `_quiet_run()` to stub `disk_triggers.preflight` as passing by default; add the preflight-refusal test, the mid-build-ENOSPC test, the `settle()` disk_full test, add `"disk_full_mid_build"` to `_outcome_kinds()`, and extend the three-tickets-trip-the-breaker test for the `disk-full` signature.
10. Run the full test suite (per `feedback-full-suites-before-hand-merge`) before raising the PR; name it `Closes #960`.