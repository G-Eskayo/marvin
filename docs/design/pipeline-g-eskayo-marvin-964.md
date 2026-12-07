## North-star fit

**Reuses, before adding anything new:**
- `lib/network_reachability.check_domain()` (`lib/network_reachability.py:63`) — already does exactly "DNS resolves, then a real connection completes" (it goes one layer further, a TLS handshake, which is *not* HTTP and is what already catches the captive-portal/SNI-reset case this ticket lists as a break test). `ready()` becomes a bounded-wait loop around this existing, already-tested function — not a new reachability primitive.
- `lib/run_ticket.py`'s own existing "machine problem, not a ticket failure" shape: `pp.EnvMissing`/`ModelRunFailed` → a `kind` flag on `outcome` → a dedicated `settle()` branch that comments with a non-`FAILURE_MARKER` marker, releases the claim, retries with backoff, and is skipped (not counted, not reset) by `_trailing_streaks` (`lib/run_ticket.py:116`). `network_down` is wired in as a fourth instance of this exact shape, mirroring `model_unavailable` (`MODEL_MARKER`, `_trailing_model_failures`, lines 357-360, 397-409) almost line for line.
- `lib/helper_tab.py`'s `disk_ok`/`memory_ok` → refusal-return-code pattern in `launch()` (`lib/helper_tab.py:149-216`). `network_ok` is a third guard of the same shape, not a new mechanism.
- `lib/error_log.py`'s `CAUSES` network regex (`error connecting to api.github.com|Could not resolve host|...`, `lib/error_log.py:38-39`) — already the one place that names "what DNS/connect failure text looks like." `failure_breaker.signature()` imports and reuses this pattern instead of inventing a second vocabulary for the same failure (the ticket itself points at this exact regex via the merge gate's `GATE_INFRA` sibling in `dashboard/webhook-server/failure.js:108`).
- The per-machine breaker log (`failure_breaker.LOG_PATH`, one file per machine) already gives "recorded against the machine" for free — no new per-machine state needed, same as `model-unavailable`/`verify-timeout` today.

**Simplest sufficient form, and what I deliberately did *not* build:**
- **No new "on wake" detection.** `run_ticket.build()` preflights every single ticket build, wake or not — so "the first dispatch after wake waits for `ready()`" falls out for free as a corollary, with zero wake-detection code. This is the Colton check: the underlying principle ("don't start work this machine can't do") is already satisfied by a universal per-build preflight; a special wake-triggered path would just be the same check gated on an extra condition that adds nothing.
- **No event-driven network-change watcher.** The design doc asks for "event-driven where possible... else a short bounded wait." `memory_guard.py` builds a real libdispatch event source for memory pressure (`lib/memory_guard.py:322-390`) because pressure-drop is a kernel event with no cheap poll substitute. Network reachability has no equivalent single cheap signal (`SCNetworkReachability` needs a run-loop and its own callback plumbing for a benefit this ticket doesn't need: `ready()`'s own bounded poll already notices a recovered network within one poll interval, which is as fast as a person or a retry loop needs). `helper-tab`'s own pane-wait (`lib/helper_tab.py:203-210`, "a bounded wait... not a standing watcher") is the existing precedent for exactly this tradeoff. Building the full dispatch-source machinery here would be new complexity for no measurable win, which is very plausibly what burned this ticket's last automated attempt's iteration budget.
- Where it spends resources: a bounded poll (default ~60 s, ~2 s interval) adds at most ~30 cheap TLS handshakes per stalled build/helper-start — negligible next to a ticket build's own cost, and nothing runs when the network is fine (one check, done).
- Where it saves: today a DNS outage burns a ticket's strike, a worktree, and (per the triggering incident) kills a helper outright; after this, it costs nothing but the wait.
- Leaves the user more capable, not more passive: this is pure infrastructure containment, no behavior the user would otherwise do by hand is being taken over.
- Machine: none specifically — the code runs identically on whichever Mac dispatches or starts the helper; that's the point (`network_reachability.ready()` checks *this* machine's own path out).

No Decisions section: every open question here (poll cadence, default timeout, where to reuse vs. duplicate a regex) is an engineering tradeoff with no product-facing consequence, not a choice between outcomes Gil would want to pick between.

## Tests first (one per break-test case, plus misuse)

**`lib/tests/test_network_reachability.py` — `ready()`**
1. All of `READY_HOSTS` reachable (mock `check_domain` → `True`) → `ready()` returns `True` on the first check, no sleep.
2. One host down, one up (DNS down but IP up is just "this host's `check_domain` is `False`") → `ready()` returns `False`; assert it's the `all()` of every host, not any one.
3. `check_domain` always `False` (IP down entirely / no route) → `ready(timeout_s=small)` returns `False` and returns at (not past) the deadline — bounded, never hangs.
4. `check_domain` raises inside the loop (defensive: `ready()` must not propagate) → treated as not-ready, loop continues until timeout.
5. `check_domain` flips `False` → `True` after N polls (recovers mid-wait) → `ready()` returns `True` as soon as it does, not only at `timeout_s`.
6. `timeout_s=0` → exactly one check, no sleep, returns immediately either way.
7. `ready()` never calls `known_status()`/reads `STORE_PATH` — always a live check, never the stale per-network cache (stale-state misuse case).
8. `ready()` makes no Tailscale call of any kind (covers "Tailscale up but internet down" and "internet up but Tailscale down": both are fully determined by `check_domain` on the two public hosts, so a monkeypatched Tailscale-down stub that's never invoked proves it).
9. Malformed/edge input: `hosts=()` doesn't crash (vacuous `all([]) is True`, documented, not accidental).

**`lib/tests/test_failure_breaker.py` — signature**
10. `signature()` on each of a handful of realistic DNS/connect error strings (`"Could not resolve host github.com"`, `"getaddrinfo ENOTFOUND api.anthropic.com"`, `"Network is unreachable"`) → `"network-down"`.
11. A merely-similar but unrelated string (e.g. `"connection refused"` from a local port, if that phrase is in the shared regex) is accepted as a known, documented false-positive risk only if `error_log.py` already accepts the same risk — not new behavior; no test needed beyond confirming the reused pattern, not a hand-rolled one.
12. `signature()` of the two different wordings produced by the preflight path and the mid-build path both fold to the same `"network-down"` key (the "repeats: one machine-state episode" case).

**`lib/tests/test_run_ticket.py` — preflight + mid-build + no-strike**
13. Preflight: `network_reachability.ready` mocked `False` → `build()` never calls `execute_ticket`; `outcome["network_down"] is True`; `failure_breaker.signature(outcome["reason"]) == "network-down"`.
14. Preflight: `ready` mocked `True` → `build()` proceeds to `execute_ticket` as today (no regression).
15. Mid-build: `execute_ticket` raises a plain `RuntimeError("... Could not resolve host ...")` (network drops mid-build, the generic `except Exception` path) → same `network_down` outcome, same no-strike settle branch.
16. `settle()` on a `network_down` outcome: posts `NETWORK_MARKER` (not `FAILURE_MARKER`), releases the claim, feeds the breaker, calls `_trigger_redispatch`, never calls `_park_stuck_ticket`.
17. `_trailing_streaks()` skips `NETWORK_MARKER` comments exactly like `MODEL_MARKER` (no strike, no reset) — mirrors `test_model_releases_neither_count_nor_reset_the_failure_streak`.
18. Repeated network-down releases on the same ticket wait longer each time (`_trailing_network_failures`, mirrors `test_repeated_usage_limit_releases_wait_longer_each_time`).
19. Add `"network_down"` to the exhaustive `_outcome_kinds()` parametrized test (`test_every_non_success_outcome_feeds_the_breaker_unless_it_is_a_named_exception`) — it is **not** in `BREAKER_EXEMPT`, so it must still feed the breaker exactly once (mirrors `model_unavailable`/`timed_out`).
20. Three different tickets on one machine all hit network-down → breaker trips as `"network-down"` across exactly those three (mirrors `test_three_tickets_timing_out_trip_the_real_breaker...`); none of the three has its own per-ticket streak incremented (repeats → one machine-state episode, not three ticket failures).
21. A breaker log that can't be written never blocks the claim release (mirrors `test_a_breaker_log_that_cannot_be_written_never_stops_the_run_from_releasing_its_claim`), same assertion for the `network_down` path.

**`lib/tests/test_helper_tab.py` — preflight**
22. `network_reachability.ready` mocked `False` → `launch()` returns `NETWORK_REFUSED_RC`, no tab opens (`_list_panes` must not be called), stderr names the reason, a notification fires (unless `HELPER_TAB_QUIET`).
23. `ready` mocked `True` → `launch()` proceeds as today (no regression on the happy path).
24. `HELPER_TAB_SKIP_NETWORK_CHECK=1` skips the check entirely (mirrors `test_the_disk_check_can_be_skipped_on_purpose`).
25. Ordering/misuse: disk refusal happens before network is even checked, and memory refusal happens before network is checked (mirrors `test_a_full_disk_is_refused_before_memory_is_read`) — network is the last, and so far the slowest, guard; cheaper checks must not pay its wait.

Concurrency/wrong-permissions/huge-input notes: `ready()` is a pure function with no shared state or file writes, so concurrent callers (two helpers starting at once, two tickets dispatching at once) can't corrupt anything — no lock is needed and none is added (unlike `memory_guard`'s queue, which has to coordinate). A fully offline machine also can't post the `NETWORK_MARKER` comment or run the label-release `gh` call (both need network) — this is an existing, already-accepted limitation shared by every other "no strike" release path today (`model_unavailable`, `timed_out`, `env_missing` all call `gh` with `check=False` the same way); the existing stale-claim sweep (`ticket_agents`, per the design doc) is what eventually frees such a claim, and building a second mechanism for that here would be out of this ticket's scope.

## Task List

1. `lib/network_reachability.py`: add `READY_HOSTS = ("github.com", "api.anthropic.com")`, `READY_TIMEOUT_S = 60.0`, `READY_POLL_S = 2.0`; add `ready(timeout_s=READY_TIMEOUT_S, hosts=READY_HOSTS, poll_s=READY_POLL_S) -> bool` (bounded poll loop around existing `check_domain`, `all()` over hosts, catches exceptions from `check_domain` defensively); add `unreachable_message(timeout_s, hosts=READY_HOSTS) -> str` returning wording that includes the shared network-error vocabulary (reused by both `run_ticket.py` and `helper_tab.py`, point 2/4 below).
2. `lib/error_log.py`: extract the existing network regex (`lib/error_log.py:38-39`) into a named module constant `NETWORK_ERROR_PATTERN`; keep `CAUSES`'s existing tuple referencing it (no behavior change there).
3. `lib/failure_breaker.py`: in `signature()`, add a `network-down` branch (lazy `import error_log`, `re.search(error_log.NETWORK_ERROR_PATTERN, low, re.I)`) placed before the final `other:` fallback.
4. `lib/run_ticket.py`:
   - Add `NETWORK_MARKER = "This machine has no network or DNS"`.
   - In `build()`: add a preflight `elif` alongside the existing `other and profile is None` early-outcome branch — if `not network_reachability.ready()`, set `outcome = {"raised": False, "pr_url": None, "reason": network_reachability.unreachable_message(...), "network_down": True}` and skip `execute_ticket` entirely.
   - In `build()`'s final `except Exception as exc:` branch: if `failure_breaker.signature(reason) == "network-down"`, also set `outcome["network_down"] = True`.
   - Add `_trailing_network_failures()` (mirrors `_trailing_model_failures()`).
   - In `_trailing_streaks()`: skip `NETWORK_MARKER` comments the same way as `MODEL_MARKER`.
   - In `settle()`: add a `network_down` branch (mirrors the `model_unavailable` branch) — comment with `NETWORK_MARKER`, release claim, feed breaker, `_trigger_redispatch`, no park.
5. `lib/helper_tab.py`: add `NETWORK_REFUSED_RC = 4`; add `network_ok(group, title)` (mirrors `disk_ok`, honors `HELPER_TAB_SKIP_NETWORK_CHECK=1`, uses `network_reachability.ready()`/`unreachable_message()`); wire into `launch()` **after** `disk_ok`/`memory_ok` (cheapest/fastest guards first, since `ready()`'s wait is the most expensive check).
6. Write/extend the tests listed above in `lib/tests/test_network_reachability.py`, `lib/tests/test_failure_breaker.py`, `lib/tests/test_run_ticket.py`, `lib/tests/test_helper_tab.py`.
7. `CONTEXT.md`: add a short entry documenting the `network-down` machine-state (ready(), the preflight hooks, the signature), following the existing convention for prior failure-containment entries (e.g. the `TestTimedOut`/`EnvMissing` entry at `CONTEXT.md:1716`).
8. Run the full Python test suite (not just the touched files) before considering this done, per the repo's full-suite-before-merge rule.