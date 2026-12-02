## North-star fit

**Reuses, not rebuilds:**
- `lib/machine_resources.py` (built for #130, ADR-free collector/parser) — already samples CPU/mem/swap/disk via `top`/`ioreg`/`memory_pressure`/`df`, writes/reads the per-device JSONL (`append_sample`/`read_samples`/`is_stale`). It's dead code today — `lib/purpose_metrics.py:149` notes its collector "isn't running on either Mac," and its Electron wiring (`window.api.resources.samples`) was never added. This ticket finishes deploying and extends it (thermal, ANE, per-process, Linux) rather than writing a new collector.
- `lib/health_checks.py`'s check registry (`default_checks()`, `run_all()`) and its existing `check_machine_state_everywhere()` / `classify_unreachable()` / `overall_severity()` functions — the "asleep is neutral, skip cross-machine checks on a sleeping Mac" pattern (lines ~1700-1759, ~1635-1667) already does exactly what AC1 needs for the "asleep" state; it's reused as-is, not re-derived.
- `lib/job_units.py` + `config/jobs/*.json` (the portable-job abstraction from #911/#919, "launchd on the Macs, systemd timers on mac-mini-2012") replaces the stale macOS-only `config/launchd/com.marvin.machine-resources.plist`, which is how the Linux-mini deployment gap gets closed without inventing a new mechanism.
- `lib/dispatch_concurrency.py::can_start_another()`'s existing `guards` dict (`min_disk_gb`, `min_github_budget_pct`, read via the `_safe(reader, machine)` pattern) is the natural place to add a `min_headroom_pct` guard — same shape, same "an unreadable guard never blocks" invariant.
- `lib/task_dispatch.py::pick_fallback_mac()` already ranks Macs by a load score with a documented tie-break ("a tie goes to the Mini"); AC2 extends that *ranking idea* to the primary `select_machine()` path, but with real multi-signal telemetry instead of `os.getloadavg()`.
- `docs/readme-audit-2026-10-05.md` (`lib/readme_audit.py`'s shape: dated file, tool named up front, scored table, "What it found" prose) is the de facto audit-doc convention, reused for the GPU-candidates doc.
- `dashboard/src/components/ResourcesPanel.jsx` already exists (built in #130, never mounted, never wired to an IPC handler — confirmed, no `resources` handler anywhere in `dashboard/electron`) — extended and finally mounted, following the exact `// Vitals > X` transitional pattern already used by `AccountsPanel.jsx`, `LoopsPanel.jsx`, `ReachRow.jsx` (built ahead of the real Vitals tab, marked for its future home, shown under today's Health tab meanwhile).
- `dashboard/test/polling_guard.test.js:28` already carves out `ResourcesPanel.jsx` as an allowed 30s-interval exception to the no-polling rule ("resource samples from the 30s collector files; no trigger exists") — confirms continuous telemetry sampling (unlike liveness/event checks) is a pre-approved exception, not a new violation.

**Simplest sufficient approach:** three already-half-built pieces (collector, health-check registry, dispatch guards) get extended; no new service, no new polling loop, no new UI framework.

**Resource cost:** the sampler is a handful of local subprocess calls every 30s (no network, no GitHub calls); cross-machine visibility reuses the already-synced JSONL (ADR 0076 union-merge), so the health check reads peers' numbers off local disk — cheaper than the SSH round-trips `check_machine_state_everywhere`/`machine_load()` already pay elsewhere.

**Phone-OS / capability:** this is literally north star 5 ("every machine works, none overloaded... work goes to the machine with the most headroom"). It's mechanical placement, not a judgment call Gil currently exercises himself, so automating it doesn't erode anything he'd rather do by hand — it replaces him checking TMOG's desktop window or noticing a hung Mac by feel.

**Which machine builds this:** code-only; the Linux-2012 branch is testable with mocked subprocess output (same pattern `tests/test_machine_resources.py` already uses), no need to touch the physical 2012 box to write or test it.

**Recorded-decision tension, flagged not worked around:** ADR 0013 explicitly rejected raw OS load for dispatch selection ("not raw OS-level CPU/memory load, which would need an arbitrary busy-threshold with no real data behind it"). `pick_fallback_mac()` already carved a narrow, owner-approved exception to that (ADR 0069 amendment, #930) for `test`/`bench` fallback reruns only. AC2 asks for headroom-aware *primary* placement — a second, Gil-decided extension of that same exception (this ticket, 2026-10-30), now backed by real multi-signal telemetry instead of a guessed threshold, which is exactly the gap ADR 0013 cited. I'll add a short addendum to ADR 0013 documenting this rather than silently overriding it, and will **not** touch the dispatch-state liveness/busy gate ADR 0013 actually protects — headroom only ranks among already-idle candidates and gates *extra parallel* slots, both additive.

## Tests to write first

From the ticket's "How we'll try to break it":
1. `powermetrics`/`ioreg`/`pmset` missing or needs root → fields read `None`/"not enough data yet," never crash, never silently read as 0% or green.
2. The 2012 Linux mini has no `AGXAccelerator`/`ioreg` → `gpu_pct` reads as not-applicable via the `host_os.os_name()=="linux"` branch, not an error, not red; Linux CPU/mem/thermal come from `/proc/stat`, `/sys/class/thermal/...`, `free` instead.
3. A Mac at 100% CPU must still report itself — the sampler's existing 10s timeout returns a (possibly degraded) sample, never nothing, never hangs the collector.

Additional misuse the section didn't name:
4. Malformed/truncated/huge sample-script output, now including thermal/ANE/per-process fields (extends `TestParseResources`) — no crash, bad fields `None`.
5. Asleep Mac → `check_machine_health_everywhere` returns the existing neutral `"asleep"` severity via `reach`, never reads a stale JSONL as live, never raises `overall_severity`.
6. Gone-quiet Mac (online on Tailscale but its sample is stale past `STALE_INTERVALS`) → distinct from asleep: greys out ("not hearing from it"), never red, never silently healthy.
7. Two writers appending to the same device's JSONL at once (collector tick + a manual run) → the existing atomic temp-file rename holds; add a concurrency test proving no interleaved/corrupted line.
8. The collector job is missing on one registered machine (deployment gap, exactly today's real bug) → the job-placement audit (`evaluate_job_placement`-style) flags it, doesn't silently show stale numbers as current.
9. Wrong permissions (Linux user can't read `/sys/class/thermal/...`, or `ioreg`/`pmset` refused) → graceful `None`, never a crash, never misread as 0%.
10. Multiple idle Macs with different headroom → `select_machine` picks the one with the most headroom, not registry order.
11. Tied headroom → tie goes to the Mini (reuses `pick_fallback_mac`'s `TIE_MARGIN`), explicit test.
12. Headroom data unreadable/stale for a candidate → never blocks dispatch; falls back to today's order (same invariant as the disk/github guards).
13. A Mac is idle (not "busy") but something non-MARVIN is pegging it → the new `can_start_another` guard refuses the *next parallel slot* there with a plain-language reason; the machine isn't marked globally busy.
14. Every known Mac is low on headroom → dispatch fails loud with a clear reason (ADR 0013's "fail loud, no silent retry" preserved), never queues forever or places anyway.
15. A person's mistake: invalid `min_headroom_pct` in `config/dispatch.json` (wrong type, out of range) → `validate()` replaces it with the default and reports the problem sentence, same shape as the existing `min_disk_gb`/`min_github_budget_pct` tests.
16. The new headroom reader must use the already-synced local JSONL for remote Macs — a test that fails if any SSH/network call is made for this path (keeps the "no new cost" promise).
17. GPU-audit doc: a candidate with no measured number yet is listed as "not enough data yet," never a guessed figure.
18. GPU-audit doc regeneration on the same day overwrites the same dated file rather than duplicating; matches the `readme-audit` table/"What it found" shape.
19. GPU-audit doc: a missing measurement source (e.g. no `bench/SCORECARD.md` entry) is reported per-row, not silently dropped or a crash.

## Decisions
<!-- marvin:decisions -->
### ane-root: ANE utilization needs `powermetrics`, which needs root. How should the collector get it?
- [ ] A: Don't collect ANE yet — show "not enough data yet" until a non-root reading exists (the ticket's own fallback: "record it as a blocked step")
- [ ] B: Add one root-owned, sudoers-allowed script that runs only `powermetrics --samplers ane -i1 -n1` (mirrors ADR 0081's `fdesetup authrestart` pattern — one narrow root script, nothing else gains root)
- [ ] C: Skip ANE for v1; revisit only if a future macOS exposes it without root

(Thermal doesn't need this decision — `pmset -g therm`'s `CPU_Speed_Limit`/`CPU_Scheduler_Limit` gives a usable non-root throttle proxy already.)

## Task List

1. Extend `lib/machine_resources.py`: add thermal (`pmset -g therm`, no root), ANE per the Decision above, per-process top-N CPU users (`ps aux`, name only, no full command line — avoids leaking private data into the synced JSONL), and a `host_os.os_name()=="linux"` branch for the 2012 mini (`/proc/stat`, `/sys/class/thermal/thermal_zone*/temp`, `free`); extend `parse_resources()` and `tests/test_machine_resources.py` to match.
2. Add `config/jobs/machine-resources.json` (portable-job definition via `lib/job_units.py`, `every_s: 30`); retire `config/launchd/com.marvin.machine-resources.plist`; register in `lib/job_catalog.py`'s `JOBS`/`JOB_PLACEMENT` ("both" machines + the 2012 box).
3. Add `check_machine_health_everywhere(reach)` to `lib/health_checks.py`, mirroring `check_machine_state_everywhere`'s reach-skip-asleep pattern, reading each device's locally-synced `machine-resources.<id>.jsonl` (no SSH); register it in `default_checks()`.
4. Add a `headroom_pct(device_id)` reader; extend `lib/dispatch_concurrency.py`'s `DEFAULTS["guards"]` with `min_headroom_pct`, its `validate()` entry, and a `can_start_another()` check using the existing `_safe(reader, machine)` pattern.
5. Extend `lib/task_dispatch.py::select_machine()`'s no-explicit-target branch to rank idle candidates by `headroom_pct` (tie → Mini); unreadable headroom falls back to today's order.
6. Add a short addendum to `docs/adr/0013-task-dispatch-general-primitive-v1-scope.md` documenting the headroom-ranking extension and why it no longer hits the ADR's original objection.
7. Extend and finally mount `dashboard/src/components/ResourcesPanel.jsx` (GPU/thermal/ANE/per-process/asleep badge) under today's Health tab, marked `// Vitals > Body`; add the missing `window.api.resources.samples` IPC handler/preload. Defer final visual polish to Gil's `#873` sign-off, per the ticket's own instruction.
8. Write `lib/gpu_audit.py` (mirrors `lib/readme_audit.py`'s shape) and generate `docs/gpu-audit-<date>.md`: candidates (embeddings/ChromaDB, Seal/Whisper transcription, Ollama local models, image-processing scripts) with measured CPU cost from the new telemetry / `bench/SCORECARD.md` / `purpose_metrics.py`; list only, no tickets auto-filed.
9. Write tests 1–19 above first, then the implementation; run the full Python + dashboard suites before any hand-merge.
10. `marvin-show` the extended Health-tab card and the generated GPU-audit doc to Gil once built; carry the Decision above in the PR body per `docs/agents/decisions-format.md`.