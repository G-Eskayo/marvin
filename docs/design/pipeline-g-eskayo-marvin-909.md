## Implementation Status (Updated 2026-11-30)

### Completed ✅
- **Step 1 (partial):** `lib/machine_resources.py` extension in progress
  - macOS script: thermal_level, top_processes ✓
  - Linux script: new `/proc/`-based sampler, corrected CPU calculation using /proc/stat ✓
  - ane_pct: sampler currently outputs empty (no sudo -n powermetrics gating yet)
  - **BUG FIXED:** Linux cpu_pct now uses /proc/stat deltas instead of load average (was exceeding 100%)

- **Step 2 (partial):** Tests in `tests/test_machine_resources.py`
  - Parser tests (8) + file I/O tests (5) + staleness tests (3) + new fields tests (10) ✓
  - **MISSING:** tests 1, 5, 6, 7, 9 (sudo refusal, per-command failure, concurrent append, unwritable dir, per-Mac independence)
  - **NEW:** test for Linux CPU % bounded 0-100% (documents the load-average bug fix)

- **Step 3:** `_machine_health_check()` partially implemented in `lib/health_checks.py`
  - Registered in `default_checks()` ✓
  - Core logic present but Decision A (NOPASSWD sudoers for powermetrics) not yet implemented

- **Step 8:** `select_machine()` extended with load-based ranking in `lib/task_dispatch.py`
  - Ranks idle candidates by `load_score()` ✓
  - Tie handling (Mini wins) implemented ✓

- **Step 10:** GPU audit doc re-scoped (`docs/research/gpu-audit-909.md`)
  - **BUG FIXED:** Removed unverified measurements (were contradicting known behavior)
  - Doc now marks as UNVERIFIED and defers measurements until corrected sampler confirmed

### Pending ❌
- **Steps 4–7:** Electron/React wiring (dashboard side)
  - Step 4: `dashboard/electron/main/resources.js` and IPC handle
  - Step 5: Trigger-based refresh in preload + React panel
  - Step 6: `ResourcesPanel.jsx` mounting in `HealthDashboard.jsx`
  - Step 7: Component render tests (3 tests: 15–17)

- **Steps 11–12:** Full test suite + visual verification
  - Full test run (Python lib/ + tests/) still in progress
  - `marvin-show` verification (blocked on dashboard wiring)

## North-star fit

**Reuses before adding anything new:**
- `lib/machine_resources.py` (ticket #130, already merged) already samples CPU/GPU%/mem-pressure/swap/disk locally every 30s via `sample_now()`/`_resource_sample_script()`, writes a 24h-rolling JSONL per device (`append_sample`), and has staleness detection (`is_stale`) — this is the "flight-recorder style history" and local-sampling half of "What to build" already built. I extend it (new fields) rather than writing a second sampler.
- `dashboard/src/components/ResourcesPanel.jsx` and `DiskCategoriesPanel.jsx` (same ticket) are complete, polished components that are **never imported anywhere** — `window.api.resources.samples()` doesn't exist in `dashboard/electron/preload/index.js` or `dashboard/electron/main/`. `job_catalog.py:86-87` even lists a `"machine-resources"` job whose `"consumer"` is "the Resources panel" — a consumer that was never wired. This is the actual gap, not a missing feature: wire the existing component, don't write a new one.
- `lib/health_checks.py`'s Check registry (ADR 0033) — specifically `_cold_drive_check()`/`lib/cold_drive.py` (6b1610a2, the most recent card added) — is the exact template for a new per-Mac check: a small `check_*()` returning `_result(...)`, registered in `default_checks()`. I follow this for a new "Machine health" row, and reuse `check_machine_state_everywhere` / `MACHINE_STATE_LABELS` / `_run_machine_state`'s one-SSH-call-per-Mac pattern rather than inventing a second remote-execution mechanism.
- `machine_profile.py`'s existing Linux branch (`_build_linux_profile`, `host_os.os_name()`) is the precedent for "the 2012 Linux mini has no Apple GPU counters" — `machine_resources.py` currently has **no Linux branch at all** (its script is 100% macOS: `ioreg`, `memory_pressure`, `top`), which is the real gap behind that break-it case, not a hypothetical.
- `dashboard/electron/main/triggers.js`'s `createTriggerHub` (fs.watch, debounced, topic-based) + `window.api.triggers.on(...)` (used today in `ProjectBoard.jsx:588`, `AgentsPanel`'s 60s-backstop-plus-trigger pattern) is the existing "trigger-based, not polling" mechanism (CONTEXT.md, `feedback-trigger-based-not-polling`). I reuse it for "each Mac reports itself, on change," rather than `ResourcesPanel.jsx`'s current unused `setInterval(loadSamples, 30000)`, which is a plain poll with no trigger subscription — a real defect against the recorded north star, found in code that's never shipped, so no behavior regresses by fixing it.
- `lib/task_dispatch.py`'s `machine_load()` / `load_score()` / `pick_fallback_mac()` (marvin#930, ADR 0069's amendment) already rank live Macs by headroom (1-min load/core + in-flight runs) for the test/bench fallback path. I extend `select_machine()`'s general path to use the same two functions as a tie-break among already-idle candidates, rather than adding a second load-reading mechanism.

**Correction to the ticket's own stated fit:** none — the ticket doesn't state its own north-star fit explicitly (no "Why" framed as reuse), so there's nothing to correct; the fit above is derived from the code, not restated from the ticket.

**ADR 0013 check (I looked, because this could be a contradiction):** ADR 0013 says machine selection must use the dispatch-state `busy` file, "not raw OS-level CPU/memory load, which would need an arbitrary busy-threshold... and would flag normal unrelated use as busy." AC2 ("prefers the Mac with headroom") could look like it overrides that. It doesn't: the busy/idle **admission gate** stays exactly the dispatch-state file (untouched); `load_score` is only used to **rank among already-idle candidates**, the same role it already plays in `pick_fallback_mac` (built after ADR 0013, under Gil's own #930 amendment). No threshold is added, no decision is overridden — just stating this plainly since the instructions ask me to flag anything that looks like it contradicts a recorded decision.

**Simplest sufficient approach:** no new sampler, no new IPC pattern, no new tab. Extend the existing sampler script (add thermal + a Linux branch + top-process list), wire the existing orphaned panel through the existing trigger hub and the existing `ipcMain.handle`/preload pattern, add one new Check following the Cold-drive template, and extend one existing ranking function (`load_score`) into `select_machine`'s tie-break. The "Vitals" tab itself stays out of scope — #873 (the Vitals mock-up) is still open and explicitly says "no tab is removed yet," so this lands inside the current **Health** tab as a new "Resources" view, which is where `job_catalog.py` already said the consumer would be.

**Tokens/resources:** spends effort now finishing a half-built feature (sampler + components exist, wiring doesn't) instead of re-deriving it; the ongoing cost is one more 30s-interval local sampler (already running/installed per the launchd plist) plus one more Check in a sweep that already runs every 15 min — no new recurring job.

**Capability:** this is infrastructure Gil doesn't operate directly — it makes dispatch smarter and gives him visibility, without adding a surface he has to manage (aside from the one Decision below, which is optional). Net more capable, not more passive.

## Decisions

<!-- marvin:decisions -->
### root-metrics: ANE utilization and precise thermal pressure need `powermetrics`, which needs root. `machine_profile.py` already has a non-interactive-sudo pattern (`_dmi()`: tries a plain read, falls back to `sudo -n`, returns empty rather than prompting) for exactly this situation on the Linux box. Set up `sudo -n` NOPASSWD for `powermetrics` on the Macs to unlock it, or ship without it?
- [ ] A: Set up a one-time NOPASSWD sudoers rule for `powermetrics` on both Macs (one tap, each machine, outside this PR) — unlocks ANE%, precise thermal, and per-process GPU/ANE breakdown
- [ ] B: Ship without it — CPU/GPU% (ioreg, no root), thermal *pressure level* only (`pmset -g therm`, no root — a throttle-state signal, not a temperature), and per-process top-CPU only (`ps`, no root); ANE is marked "not measured" rather than guessed at 0%, per CONTEXT.md's "Not enough data yet" rule
- [ ] C: Ship B now, revisit A as a follow-on ticket once Gil has used it

## Tests to write first

All in `lib/tests/` unless noted, following the existing fixture/mocking style in each target file (`test_machine_resources.py`'s fixture-constants pattern, `test_work_tags.py`'s `network` fixture, `test_dispatch_fallback.py`'s `world` fixture).

**Ticket's own "How we'll try to break it," plus the misuse categories the section didn't spell out:**

1. **`powermetrics` needs root** — `lib/tests/test_machine_resources.py`: a sampler call for ANE/precise-thermal with `sudo -n` refused (mocked subprocess returning the sudo "a password is required" exit) returns `None`/"not measured" for those fields, never 0% and never hangs waiting for a password prompt (mirrors `test_linux_identity_is_empty_not_wrong_when_dmi_is_unreadable_and_sudo_is_refused` in `test_machine_profile_linux.py`).
2. **The 2012 Linux mini has no Apple GPU counters** — new `lib/tests/test_machine_resources.py` cases on a Linux sample path: `gpu_pct` is `None` (not 0, not an error), CPU/mem come from `/proc/stat`/`/proc/meminfo` and parse correctly, and the health card says "no GPU counters on this machine" rather than reporting a failure.
3. **A Mac at 100% CPU must still report itself** — `sample_now()` under a slow/loaded subprocess still returns within its existing 10s timeout and never raises (extends the existing `TestSampleNow` timeout/exception tests to the extended script, confirming the new thermal/process-list additions don't remove that guarantee).
4. **Bad/empty/huge/malformed input** — extend `TestParseResources` for the new fields (thermal level empty vs. 0 vs. absent, same "absent ≠ zero" distinction `test_gpu_zero_vs_absent` already locks in for GPU; a huge top-process list bounded in time, mirroring `test_pathologically_huge_input`).
5. **Each dependency failing** — `ioreg`/`pmset`/`ps` each failing independently (not just "the whole script fails"): one failing command must not blank out the fields the others still produced. New test in `TestParseResources`/`TestSampleNow` with a script stub where one sub-command's line is missing.
6. **Repeats and concurrency** — two processes calling `append_sample` for the same device concurrently don't corrupt the JSONL (the existing temp-file+rename is already atomic per write; add a test that two sequential writes interleaved by a `tmp_path` race still leave valid JSON, extending `TestAppendAndRead`).
7. **Wrong permissions** — the log dir or JSONL file not writable (chmod in a `tmp_path` test): `append_sample` must swallow the `OSError` (already coded) — add the missing test asserting it doesn't raise and doesn't corrupt the existing file.
8. **Stale state** — `is_stale()` already tested; add a Vitals-card-level test that a stale-but-present sample renders at reduced opacity with its age shown, never as "asleep" (asleep is a reachability fact, staleness is a data-age fact — they must not be conflated, which is the exact bug class `ResourcesPanel.jsx`'s `isStale` vs `reachability` props already separate; lock that in with a render test).
9. **A person's mistake** — Gil picks Decision option A (NOPASSWD) but only runs it on one Mac: the other Mac's ANE/thermal fields must independently fall back to "not measured," not crash the whole sweep (per-Mac independence, extending `check_machine_state_everywhere`'s existing per-Mac try/except shape).

**AC2 (dispatch headroom) tests**, in `lib/tests/test_work_tags.py` (reusing its `network` fixture) or a new `test_task_dispatch.py` class:

10. Two idle Macs with different `load_score` (mock `machine_load`): `select_machine()` with no explicit target returns the lower-scored one, not the first in registry order (the actual gap — today's `ordered_ids` loop ignores load entirely).
11. A tie within `TIE_MARGIN` goes to the Mini, same rule as `pick_fallback_mac`'s `test_unknown_load_or_a_tie_goes_to_the_mini` — reuse, don't re-derive a second tie rule.
12. `machine_load()` unreadable for one candidate (SSH timeout): that candidate is treated as unranked, not excluded and not crashing `select_machine` — mirrors `test_a_box_offline_at_dispatch_sends_test_work_straight_to_a_mac_and_says_so`'s "can't tell ≠ assume worst" shape.
13. An explicit `--target` still bypasses ranking entirely (existing behavior, lock it in so this change can't silently start ranking explicit targets too).
14. The dispatch-state `busy` gate still excludes a Mac entirely regardless of its headroom score (proves the ADR 0013 admission gate is untouched, only the tie-break changed).

**AC1 (Vitals display) render/wiring tests**, in `dashboard/test/`:

15. `MachineCard` (extend `ResourcesPanel.jsx`'s existing component) renders "Asleep" with no CPU/GPU/thermal numbers (not greyed-out zeros) for a Mac whose reachability is `asleep` — the literal AC1 wording.
16. A trigger on topic `resources` (new `triggerHub.watchFiles('resources', ...)`) causes the panel to reload without waiting for the backstop interval — a mocked `window.api.triggers.on` firing synchronously in the render test, same shape as the existing `mr_history_render.test.jsx`-style component tests.
17. No sample yet for a newly-registered device: "Not yet monitored," never 0%/healthy (already coded in `ResourcesPanel.jsx`; lock it in with a test since none exists today).

No misuse case from the ticket's list is left untested; items 6, 7, 9 above are the adversarial/concurrency/permissions/mistake cases the ticket's "How we'll try to break it" section didn't spell out but the repo's own testing rule requires.

## Task List

1. **Extend `lib/machine_resources.py`'s sampler**: add a Linux branch to `_resource_sample_script()` (mirroring `machine_profile._build_linux_profile`'s `host_os.os_name()` dispatch) using `/proc/stat`, `/proc/meminfo`, `/proc/loadavg`; `gpu_pct`/`ane_pct` stay `None` on Linux (no fabricated zero). Add `thermal_level` (macOS: `pmset -g therm`'s `CPU_Speed_Limit`, no root) and `top_processes` (macOS/Linux: `ps`, no root) to both the macOS and Linux scripts. Gate `ane_pct` and a precise `thermal_c` behind a `sudo -n powermetrics` attempt per the Decision above, falling back to `None` on refusal — never blocking on a password prompt. Extend `parse_resources()` for the new fields.
2. **Tests 1–9** in `lib/tests/test_machine_resources.py` (and a new Linux-path fixture block), written and failing before step 1's code lands, per TDD.
3. **New Check**: `lib/health_checks.py` — add `_machine_health_check()` (per-Mac, following `_cold_drive_check`'s shape) that reads each Mac's latest `machine_resources` sample (local file for self, the peer's synced copy for a remote Mac — no new SSH call, reusing the "existing `~/.claude` sync brings the peer's file" design already documented in `machine_resources.py`'s own docstring) and reports severity: asleep (from existing reachability), green/yellow by thermal_level and cpu/gpu%, "not measured" (never 0%) for anything root blocked. Register it in `default_checks()`.
4. **Wire the Electron side**: `dashboard/electron/main/resources.js` (new, small, mirrors `health.js`'s shape) + `ipcMain.handle('resources:samples', ...)` in `index.js` reading `machine_resources.read_samples()`/`is_stale()` via the venv python, same `execFileAsync(VENV_PYTHON, ...)` pattern as `runHealthCheckNow`. Add `resources: { samples: (device) => ipcRenderer.invoke('resources:samples', device) }` to `preload/index.js`, next to the existing `triggers`/`health` blocks.
5. **Trigger instead of poll**: in `index.js`, `triggerHub.watchFiles('resources', [{ dir: HOME/.claude/logs, match: n => n.startsWith('machine-resources.') }])`, forwarded through the existing `triggerHub.onTrigger((t) => mainWindow?.webContents.send('trigger', t))` (already catches all topics). In `ResourcesPanel.jsx`, replace the bare `setInterval(loadSamples, 30000)` with `window.api.triggers.on(t => t.topic === 'resources' && loadSamples())`, keeping a much longer interval (e.g. 60s, matching `AgentsPanel`'s backstop) only as a gap-detector, not the primary refresh path.
6. **Mount the panel**: `HealthDashboard.jsx` — add `['resources', 'Machine health']` to the tab list (line ~276) and a `view === 'resources'` branch rendering `<ResourcesPanel machines={...} reachability={...} />`, deriving `machines`/`reachability` from `status.checks` (`machine:<id>` rows), no new data fetch needed for that part.
7. **Tests 15–17** in `dashboard/test/`, extending the existing component-render-test style (`mr_history_render.test.jsx`'s `renderToStaticMarkup` pattern).
8. **Dispatch headroom**: in `lib/task_dispatch.py`, extend `select_machine()`'s no-explicit-target branch: among candidates whose dispatch-state is not busy, rank by `load_score(machine_load(device_id, info))` (reusing the existing functions verbatim), falling back to current registry-order behavior when a score is unreadable, with the Mini-wins tie rule reused from `pick_fallback_mac`.
9. **Tests 10–14** in `lib/tests/` for the dispatch change.
10. **GPU audit doc** (AC3): new `docs/research/gpu-audit-909.md`. Using `machine_resources` samples captured immediately before/during/after running each candidate once (embedding generation via `route.py`'s ChromaDB classifier/`intent_classify.py`; a Seal Speak Core ML conversion step, citing the existing `seal-coreml-conversion-without-external-code` finding rather than re-deriving it; an Ollama local-model call, citing `docs/research/local-models-review-2026-11-11.md` rather than re-measuring; one image/diagram-generation pipeline, e.g. `brain-map`'s snapshot export or a `dataviz` chart render), record each candidate's measured CPU-cost delta and whether it already runs on GPU/ANE (Ollama's Metal backend does by default; the others likely don't). List any genuine candidate as a follow-on ticket recommendation — no migration code in this PR.
11. Run the full `lib/` and `dashboard` test suites; confirm green.
12. `marvin-show` the new "Machine health" view (at a few widths, per CONTEXT.md's "Gil views mockups narrow on the Mini" note — check under 900px) for his look-over, since the ticket says the visual needs his sign-off via #873's mock-up track — this PR's UI reuses `ResourcesPanel.jsx`'s existing look rather than introducing new visual design, so sign-off here is confirmatory, not a fresh design review.