Now I have everything needed to write the implementation plan.

## North-star fit

Reuses, before adding anything: `test_slot.workers()` (`lib/test_slot.py:186`, marvin#940 — already sizes pytest-xdist workers to free memory, capped at core count, consumed by `main_health.py`, `build_type_measure.parallel_args()` and the merge gate's `merge.js:pytestParallelArgs`) gets one more cap, not a parallel mechanism. `ticket_pipeline._local_slots_used()`'s `pgrep -f lib/run_ticket.py` (`lib/ticket_pipeline.py:786`, marvin#1474) is the existing, already-live way MARVIN counts "tickets running on this machine right now" — reused logic, not a new counter (duplicated in `test_slot.py`, not imported, only because that file's docstring makes stdlib-only a hard constraint: "A worktree or a gate copy has no venv of its own; test_slot.py needs only the standard library," and `ticket_pipeline.py` pulls in heavy non-stdlib deps). `main_health.py:101`'s `["nice", "-n", "10", ...]` prefix is the existing low-priority-subprocess pattern, extended (not replaced) to cover macOS's `taskpolicy -b` too, via a new `host_os.low_priority_prefix()` next to that module's existing `tailscale_bin()`/`lsof_bin()` absolute-path-with-fallback helpers. `box_build.py:515`'s `PYTEST_ADDOPTS="-n <workers> ..."` already does, for the box's own VM builds, exactly what this ticket asks for the Mac side's own agent-run tests — same precedent, same accepted limitation (an agent that types its own explicit `-n` on the command line still wins).

This is the simplest sufficient fix: no new serialization, no new config surface, no new daemon — three small, independent changes riding on infrastructure that's already there. It spends a few more lines in already-small, already-hot-path-cheap functions (`workers()`, `launch()`), and in return stops a laptop from becoming SSH-unreachable mid-build, which otherwise burns a whole dispatch cycle and a wrongly-"unreachable" machine. It leaves the user more capable: Gil's own SSH session and interactive work keep working while a ticket builds in the background, which is the entire point of the "every machine works, none overloaded" north star — a build that quietly throttles itself is more autonomous, not less.

No Decisions section: every open question here is an implementation-detail numeric choice (nice value, retry timeout, whether to touch `main_health.py` too), not a product fork for the owner to pick between. I resolved each by following the strongest existing precedent in the repo (documented below) rather than inventing a new convention.

## What I found, that changes the picture

- The ticket says the write failure happened with `ConnectTimeout=10`; the actual code (`task_dispatch.py:52`) uses `ConnectTimeout=5` for the SSH options and a separate Python-level `timeout=10` on the `subprocess.run` that writes the script (`task_dispatch.py:538`). The error text in the ticket ("failed to write script... Connection timed out during banner exchange") matches this exact call, `_run_remote`'s write step, line-for-line. I'm treating "ConnectTimeout=10" as shorthand for that 10 s subprocess timeout, not a separate option — there's no other place in the repo with ConnectTimeout=10.
- A ticket's own test run does **not** go through `test_slot.py`'s one-at-a-time lock today — `build_type_measure.py`'s `_pytest()`/`test_command_for()` (the pipeline's own scripted verify step) call `capture_test_results` directly, uncoordinated with the merge gate or with another ticket's own verify step. Serializing them (reusing `test_slot.slot()`) would contradict ADR 0052/#1474's "2 laptop slots run concurrently" design, so that's not the fix here — the fix is to throttle priority and shrink worker counts so concurrent runs no longer starve the machine, exactly as asked.
- No PR exists for the previous failed attempt (closed/deleted), so there's no prior-attempt diff to inspect; the comment only says code review found must-fix issues with no detail.

## Changes

1. **`lib/host_os.py`** — add `low_priority_prefix() -> list[str]`: `["taskpolicy", "-b", "nice", "-n", "10"]` on macOS (falling back to `nice` alone if `taskpolicy` isn't found), `["nice", "-n", "10"]` on Linux, using the same absolute-path-with-`shutil.which`-fallback style as `tailscale_bin()`/`lsof_bin()`. Never raises; a missing binary just means no throttling, never a blocked build.
2. **`lib/test_slot.py`** — add `local_ticket_builds() -> int` (new, stdlib-only `pgrep -f lib/run_ticket.py` count, floor 1, same shape as `ticket_pipeline._local_slots_used`'s pgrep half, unreadable → 1). Extend `workers()` with a `tickets: int | None = None` param: the returned count is now `max(1, min(cores // max(1, tickets or local_ticket_builds()), <existing memory-based count>))`. With 1 ticket (today's common case) this is unchanged (`cores // 1 == cores`). This one function already feeds `main_health.py`, `build_type_measure.parallel_args()`, and the merge gate (`merge.js:pytestParallelArgs` → `test_slot.py workers`), so every consumer gets the cores/N cap for free.
3. **`lib/build_type_measure.py`** — prefix the pytest command in `_pytest()` and both branches of `test_command_for()` (including the `vitest` branch) with `host_os.low_priority_prefix()`.
4. **`lib/marvin_launcher.py`** — in `launch()`, prefix `cmd` with `host_os.low_priority_prefix()` when `kind in ("ticket-planner", "ticket-executor")` only (never `interactive`, `judge`, `background-analyst`, `utility-call`). This throttles the whole headless `claude -p` process tree, including whatever ad hoc `pytest`/`npm test` the executor agent runs itself via its Bash tool.
5. **`lib/sandbox_orchestration.py`** — in `_default_executor`, before the exec `_launch` call, merge `PYTEST_ADDOPTS` (sized via `test_slot.workers()`) into the exec env, appended after any existing value so an explicit sizing a project profile already set still applies first. Best-effort default for the agent's own bare `pytest`/`python -m pytest` calls, same accepted limitation as `box_build.py`'s identical pattern (an explicit `-n` the agent types itself still wins).
6. **`lib/task_dispatch.py`** — new `ssh_probe(host, remote_cmd, *, input=None, timeout=10)`: runs the existing `SSH_OPTS`/`timeout`; on `returncode == 255` only (a clean "didn't connect," nothing remote ran), retries once with a longer `ConnectTimeout=20`/`timeout=25`. A `TimeoutExpired` on the retry returns the original failed result rather than raising. `_run_remote`'s write-script step uses it. The main command-execution SSH call is untouched (ADR 0013: no blind retry on arbitrary, maybe-already-partly-run commands).
7. **`lib/running_tickets.py`** — `_remote_ps` uses `task_dispatch.ssh_probe` instead of a bare `subprocess.run`, same retry-once behaviour, still raises `OSError` (reported unreadable, never guessed) if both attempts fail.
8. **`CONTEXT.md`** — one line added to the "Merges under memory pressure" glossary entry: workers are sized to free memory and cores, and now also split across tickets building concurrently on the same machine.

Out of scope, deliberately: `main_health.py`'s own `nice -n 10` prefix (already niced; swapping it for the new helper only to add `taskpolicy -b` isn't what this ticket asks and risks an existing passing test for no required gain), `box_build.py` (the box's VM builds have dedicated vcpus, no host contention), and adding `test_slot.slot()` serialization to ticket builds (would undo #1474's concurrent-ticket design).

## Tests first

- `test_slot.py` / `workers()`:
  - `tickets=2, cores=8` → ≤4, `tickets=1` (default-equivalent) unchanged from today's cases (update the existing `test_workers_follow_free_memory` parametrization to pass `tickets=1` explicitly, since it must not depend on whatever happens to be running on the real test machine).
  - `tickets=0` and `tickets=-3` both treated as 1 (never divide by zero, never go negative).
  - the memory cap and the ticket cap combine as `min(...)`: a low-memory case still wins over a low ticket-count.
- `local_ticket_builds()`:
  - a fake `pgrep` output of 2 matching lines → 2; 0 lines → 1 (never 0); `pgrep` raising `OSError`/`FileNotFoundError` (binary missing) → 1, never raises.
- `host_os.low_priority_prefix()`:
  - macOS with `taskpolicy` found → `["taskpolicy", "-b", "nice", "-n", "10"]`; macOS without `taskpolicy` → falls back to `nice` alone; Linux → `nice` alone; `nice` also missing → an empty list (never crashes the caller).
- `build_type_measure.py`: `_pytest()`'s command and both `test_command_for()` branches (scoped-pytest, whole-suite, and the vitest branch) start with the low-priority prefix.
- `marvin_launcher.py`:
  - `launch("ticket-executor", ...)` and `launch("ticket-planner", ...)` commands start with the low-priority prefix; `launch("interactive"/"judge"/"background-analyst"/"utility-call", ...)` do not.
  - update `test_launch_runs_claude_with_the_kind_marker_context_and_leash` (currently asserts `cmd[1:3] == ["-p", cmd[2]]`) and `test_default_executor_prompt_tells_it_to_stay_in_its_worktree_and_import_relatively` (currently indexes `[1][2]`) to locate `-p` by `.index()` instead of a fixed position, since a prefix shifts it.
- `sandbox_orchestration.py`: the exec call's env carries `PYTEST_ADDOPTS` with the sized `-n`; an existing `PYTEST_ADDOPTS` from a project profile's env is preserved (new value appended, not dropped).
- `task_dispatch.py` / `ssh_probe`:
  - first attempt exit 255 ("banner exchange" style stderr), second attempt exit 0 → the probe returns the second (successful) result, exactly two `subprocess.run` calls (**the two-tickets-at-once scenario**: the first attempt failing under load, the retry riding it out).
  - first and second attempts both exit 255 → returns the second (still-failed) result, still exactly two calls, never a third (bounded retry).
  - first attempt exits non-255 (e.g. 1, a real but non-connection failure) → no retry, one call only (a retry can't fix it, and ADR 0013 says don't blind-retry).
  - second attempt raises `subprocess.TimeoutExpired` → the probe returns the *first* attempt's result rather than raising (**the merge-gate-at-the-same-time scenario**: never leaves the caller holding an unexpected exception type when the generous retry window itself runs out).
  - `_run_remote`'s write step and `running_tickets._remote_ps` both go through `ssh_probe` and both still classify a persistent failure as unreachable/unreadable, never guessed as "nothing running."
- Each dependency failing (explicit coverage beyond the ticket's own list): `pgrep` missing, `nice`/`taskpolicy` missing, `ssh` itself missing (exit 127, not retried). Repeats: `workers()` called twice with different injected `tickets` gives different answers (no caching). Wrong permissions / stale state / a person's mistakes: no new persisted state in this change, so N/A — noted rather than invented.

## Task List

1. `lib/host_os.py`: add `low_priority_prefix()` + tests.
2. `lib/test_slot.py`: add `local_ticket_builds()`, extend `workers()` with the `tickets` cap; update `test_workers_follow_free_memory`'s parametrization to pin `tickets=1`; add the new tests above.
3. `lib/build_type_measure.py`: prefix `_pytest()`'s and `test_command_for()`'s commands (all three branches) with `low_priority_prefix()`; update/add tests asserting the prefix.
4. `lib/marvin_launcher.py`: prefix `cmd` for `ticket-planner`/`ticket-executor` only; fix the two positional-index test breakages (`test_launch_runs_claude_with_the_kind_marker_context_and_leash`, `test_default_executor_prompt_tells_it_to_stay_in_its_worktree_and_import_relatively`) and add the per-kind prefix test.
5. `lib/sandbox_orchestration.py`: merge sized `PYTEST_ADDOPTS` into the exec call's env in `_default_executor`; add the env test.
6. `lib/task_dispatch.py`: add `ssh_probe()`; switch `_run_remote`'s write step to it; add the retry/no-retry/timeout-fallback tests.
7. `lib/running_tickets.py`: switch `_remote_ps` to `task_dispatch.ssh_probe`; add its retry test.
8. `CONTEXT.md`: update the "Merges under memory pressure" glossary line.
9. Run the full local suite (`pytest lib/tests -q`) plus the dashboard/vitest check untouched by this change, to confirm no other positional-`cmd`-index test broke; fix any found the same way as step 4.