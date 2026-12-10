I have everything needed. Here's the plan for marvin#964.

## North-star fit

**Reuses before adding anything new:**
- `lib/network_reachability.check_domain()` (`lib/network_reachability.py:63`) — already does "DNS resolve → TCP connect → TLS handshake" in one call. `ready()` becomes a bounded poll loop around this, not a new primitive. Crucially, the TLS handshake (not a bare TCP connect) is *required* to correctly fail the ticket's own "captive portal: HTTP works, TLS fails" break-test — a plain TCP connect would succeed through most captive portals, which intercept 443 without a valid cert for the real host. "Cheap, no HTTP" in the ticket means no HTTP GET, which `check_domain` never does.
- `lib/run_ticket.py`'s existing machine-problem shape: `pp.EnvMissing`/`ModelRunFailed` → a `kind` flag on `outcome` → a dedicated `settle()` branch (comment with a non-`FAILURE_MARKER` marker, release claim, backoff retry, skipped by `_trailing_streaks`). `network_down` is a fourth instance of this shape, mirroring `model_unavailable` (`MODEL_MARKER`, `_trailing_model_failures`, `run_ticket.py:39,86-94,448-451,503-515`) almost line for line.
- `lib/helper_tab.py`'s `disk_ok`/`memory_ok` → refusal-return-code guard shape in `launch()` (`lib/helper_tab.py:149-216`). `network_ok` is a third guard of the same shape.
- `lib/error_log.py`'s existing network regex (`CAUSES`, `lib/error_log.py:38-39`) — already the one place naming "what a DNS/connect failure looks like." `failure_breaker.signature()` reuses it instead of inventing a second vocabulary (the JS-side `GATE_INFRA` regex in `dashboard/webhook-server/failure.js:108` already knows "could not resolve host" for the merge gate; this ticket is about the Python pipeline catching up to that, not about touching the JS gate, which needs no change).
- The per-machine breaker log (`failure_breaker.LOG_PATH`) already gives "recorded against the machine" for free.

**Simplest sufficient form:**
- No new "on wake" detection. `build()` preflights *every* ticket build already — "first dispatch after wake waits for `ready()`" is a free corollary of a universal per-build preflight, not a separate wake-triggered code path.
- No event-driven network-change watcher. `ready()`'s bounded poll notices recovery within one poll interval, which is as fast as a retry loop needs; `helper_tab.py`'s own pane-wait is the existing precedent for "bounded wait, not a standing watcher."
- Spends: at most one bounded poll (~60s default) per stalled build/helper-start; nothing when the network is fine.
- Saves: today a DNS outage burns a ticket's strike and can kill a helper outright; after this it costs nothing but the wait.
- Leaves the user more capable, not more passive: pure infrastructure containment, no behavior Gil would otherwise do by hand is taken over.

**Why the last two attempts failed — and the actual defect to fix:** I found the abandoned WIP from this ticket's prior runs (`git show 7cf7e036`, orphaned by the cleanup sweep). Its design was sound and its code changes to `network_reachability.py`/`failure_breaker.py`/`helper_tab.py` were correct. But it wired `network_reachability.ready()` as an **unconditional real call inside `run_ticket.build()`**, and only mocked it in a handful of places. `lib/tests/test_run_ticket.py` has **48** call sites that call `rt.build()`/`rt.run()` directly (not through the one helper, `_quiet_run`, that got the mock), and `lib/tests/test_review_findings_fixes.py` has **7 more** — 55 total, every one now hitting the real `ready()` with its default 60s timeout and real TLS attempts with no network in the sandbox. At ~60s each that is ~3300s, comfortably explaining both "ran out of time after 3 iterations" and "timed out after 1800s". `helper_tab.py`'s test file *did* get mocked correctly (per call site), which is why it wasn't the source — only `run_ticket`'s tests were missed. The fix is not "mock every call site" (that's exactly the fragile approach that caused this) — it's a file-level **autouse fixture**, the same pattern `test_helper_tab.py:22-24`'s `_normal_memory_pressure` already uses to solve this *exact* class of bug (a real-environment-reading preflight silently breaking every test in the file, marvin#968).

No Decisions section: every open question here (poll cadence, default timeout, no per-ticket park for network_down — it behaves like `model_unavailable`, uncapped backoff, relying on the breaker as the safety valve) is an engineering tradeoff with no product-facing consequence.

## Tests first

**`lib/tests/test_network_reachability.py` — `ready()` / `unreachable_message()`**
1. All `READY_HOSTS` reachable (mocked `check_domain` → `True`) → `ready()` returns `True` immediately, no sleep.
2. One host down, one up → `ready()` is `False` (it's `all()`, not `any()`).
3. `check_domain` always `False` (no route) → `ready(timeout_s=small)` returns `False` at/near the deadline, never past it — bounded.
4. `check_domain` raises inside the loop → treated as not-ready, loop continues (defensive).
5. `check_domain` flips `False`→`True` mid-wait → `ready()` returns `True` as soon as it does, not only at `timeout_s`.
6. `timeout_s=0` → exactly one check, no sleep.
7. `ready()` never touches `STORE_PATH`/`known_status()` — always live, never the stale per-network cache.
8. `hosts=()` → vacuous `all([])` is `True`, documented not accidental.
9. `unreachable_message()` includes the hosts and the timeout, in wording `error_log`'s `NETWORK_ERROR_PATTERN` matches.

**`lib/tests/test_failure_breaker.py` — `signature()`**
10. Realistic DNS/connect strings ("Could not resolve host github.com", "getaddrinfo ENOTFOUND api.anthropic.com", "Network is unreachable") → `"network-down"`.
11. The preflight's own `unreachable_message()` text → also `"network-down"` (same vocabulary, one signature — "repeats: one machine-state episode").
12. `"network-down"` is not accidentally in `NEVER_TRIPS` (it must still trip the breaker, unlike `verdict:code`).

**`lib/tests/test_run_ticket.py`**
13. **Root-cause fix, not a test but a precondition:** add an autouse fixture (beside `_isolate_ticket_stages`) that mocks `network_reachability.ready` → `True` for every test in the file by default, and extend `_quiet_run` the same way. Without this the whole suite regresses to the prior timeout.
14. Preflight: `ready` mocked `False` → `build()` returns before reaching `_ticket_now`/`execute_ticket`; `outcome["network_down"] is True`.
15. Preflight: `ready` mocked `True` → unchanged happy path (no regression — covered implicitly by every existing test once fix #13 is in place).
16. Mid-build: add `"network_down"` to the existing exhaustive `_outcome_kinds()` (`RuntimeError("Could not resolve host github.com")` thrown inside `execute_ticket`) so it's automatically exercised by `test_every_non_success_outcome_feeds_the_breaker_unless_it_is_a_named_exception` — proves it feeds the breaker, is not in `BREAKER_EXEMPT`, and reuses the existing parametrized harness instead of a bespoke one.
17. `settle()` on `network_down`: posts `NETWORK_MARKER` (not `FAILURE_MARKER`), releases the claim, feeds the breaker, calls `_trigger_redispatch`, never `_park_stuck_ticket`.
18. `_trailing_streaks()` skips `NETWORK_MARKER` comments exactly like `MODEL_MARKER` (no strike, no reset).
19. `_trailing_network_failures()` counts correctly (mirrors `_trailing_model_failures`); repeated releases back off longer each time.
20. Three different tickets all hit network-down → breaker trips `"network-down"` across exactly those three; none gets its own per-ticket streak incremented.
21. A breaker log that can't be written never blocks the claim release (mirrors the existing disk-full test for this).
22. `build_only_line()` carries `network_down` through (box build path, marvin#951).

**`lib/tests/test_review_findings_fixes.py`**
23. Extend the existing autouse `_hermetic` fixture with the same `ready → True` mock — its 7 unmocked `rt.build(77)` calls are exactly the second half of the root cause.

**`lib/tests/test_helper_tab.py`**
24. Add an autouse fixture (beside `_normal_memory_pressure`) mocking `ready → True`, so future tests can't reintroduce the same class of bug even though today's call sites are small enough to patch individually.
25. `ready` mocked `False` → `launch()` returns `NETWORK_REFUSED_RC`, no tab opens (`_list_panes` never called), stderr names the reason, a notification fires (unless `HELPER_TAB_QUIET`).
26. `ready` mocked `True` → unchanged happy path.
27. `HELPER_TAB_SKIP_NETWORK_CHECK=1` skips the check entirely (`ready` must not even be called).
28. Ordering: disk and memory are checked before network (network is checked last — it's the slowest guard, so cheaper checks must not pay its wait).

**Misuse notes:** `ready()` is a pure function, no shared state — concurrent callers (two helpers, two dispatches) can't corrupt anything, no lock needed. A fully offline machine also can't post the `NETWORK_MARKER` comment or run the label-release `gh` call — an existing, already-accepted limitation shared by every other no-strike release path (`model_unavailable`, `timed_out`, `env_missing` all call `gh` with `check=False`); out of scope here.

## Decisions

None — see "No Decisions section" above.

## Task List

1. `lib/network_reachability.py`: add `READY_HOSTS = ("github.com", "api.anthropic.com")`, `READY_TIMEOUT_S = 60.0`, `READY_POLL_S = 2.0`, `ready(timeout_s=READY_TIMEOUT_S, hosts=READY_HOSTS, poll_s=READY_POLL_S) -> bool` (bounded poll around `check_domain`, defensive against exceptions), and `unreachable_message(timeout_s, hosts=READY_HOSTS) -> str`.
2. `lib/error_log.py`: extract the existing network regex into `NETWORK_ERROR_PATTERN`, keep `CAUSES` referencing it (no behavior change).
3. `lib/failure_breaker.py`: in `signature()`, add a `"network-down"` branch (reusing `error_log.NETWORK_ERROR_PATTERN`) before the final `other:` fallback.
4. `lib/run_ticket.py`: add `NETWORK_MARKER`; in `build()` add the preflight **as the very first check**, before `_ticket_now`/`_review_work` (so an offline machine doesn't waste two `gh` round-trips first); classify matching mid-build exceptions via `failure_breaker.signature()`; add `_trailing_network_failures()`; skip `NETWORK_MARKER` in `_trailing_streaks()`; add the `settle()` branch (mirrors `model_unavailable`); add `network_down` to `build_only_line()`'s keep-list.
5. `lib/helper_tab.py`: add `NETWORK_REFUSED_RC = 4` and `network_ok(group, title)` (mirrors `disk_ok`, honors `HELPER_TAB_SKIP_NETWORK_CHECK=1`); wire into `launch()` after `memory_ok` (cheapest/fastest guards first).
6. `lib/tests/test_run_ticket.py`: add the autouse network-ready fixture + extend `_quiet_run`; add tests 14, 16–22.
7. `lib/tests/test_review_findings_fixes.py`: extend `_hermetic` with the same mock.
8. `lib/tests/test_helper_tab.py`: add the autouse fixture; add tests 25–28.
9. `lib/tests/test_network_reachability.py` and `lib/tests/test_failure_breaker.py`: add tests 1–12.
10. `CONTEXT.md`: add a short "Network-down detection" entry near the existing `TestTimedOut`/`EnvMissing` entry (`CONTEXT.md:1716-1718`), following that convention.
11. Run the full Python test suite (not just touched files) before considering this done — confirm no test takes anywhere near its old multi-minute blow-up, which is the actual proof the fix landed.