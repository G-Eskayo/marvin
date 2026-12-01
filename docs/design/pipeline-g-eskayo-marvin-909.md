Good, enough grounding. Here's the implementation plan for ticket #909.

---

## North-star fit

**Reuses before adding anything new:**
- `lib/machine_resources.py` (#130, already built): the 30s CPU/GPU/mem/swap/disk collector with no-root `ioreg -c AGXAccelerator` GPU reading, 24h JSONL history, staleness detection. AC1's data layer is an *extension* of this file, not a new one.
- `lib/task_dispatch.py::machine_load` / `load_score` / `pick_fallback_mac` (built for #930/ADR 0069's amendment): headroom-style scoring (1-min load/core + runs-in-flight) already exists and is already used to pick the least-busy Mac — just not yet for *primary* dispatch. AC2 reuses this scoring, doesn't reinvent it.
- `lib/plan_usage.py::record` (#872): the "write a row only when it differs from the last one" pattern — the exact shape for "each Mac reports itself, on change" (CONTEXT.md).
- `lib/test_slot.py::parse_vm_stat` / `parse_meminfo` / `free_memory`: the existing macOS/Linux cross-platform memory-reading split — reused for `machine_resources.py`'s missing Linux branch (mac-mini-2012 currently has no non-macOS path at all).
- `lib/peer_care.py::classify` / `lib/device_status.py` / `lib/health_checks.py::classify_unreachable`: "asleep" vs "unreachable" vs "unknown" is already a solved, tested classification — AC1's "asleep for a sleeping Mac" is not a new state machine, it's wiring the existing one through.
- `dashboard/src/components/ResourcesPanel.jsx`: already built (sparklines per metric, per-device cards, asleep/stale styling) but **orphaned** — never mounted in `App.jsx`, and `window.api.resources.samples` has no IPC implementation. AC1's UI gap is finishing this, not building a new Vitals panel.

**Simplest sufficient approach:** the full "Vitals tab" (verdict line + "what needs you" column) is explicitly gated on #873's mock-up sign-off, which is still open. Building that shape now would be unapproved UI (`feedback-no-unapproved-ui-changes`). So this ticket builds the *data layer* AC1–AC3 actually need (richer per-Mac samples, headroom-ranked dispatch, the audit doc) and finishes wiring the one UI piece that already exists and is layout-agnostic (`ResourcesPanel`, plain per-device cards — not the verdict/column shape #873 is deciding between). When #873 lands, Vitals' machine-health section consumes this data layer directly.

**Where it spends/saves:** no new sampling cadence (reuses the existing 30s launchd collector); the on-change gate on writes *reduces* disk/log growth and sync churn, consistent with north star 1. GPU audit is pure analysis + a doc, no new running process.

**Supersedes, not contradicts, a recorded decision:** ADR 0013 (2026-07-08) deliberately chose dispatch-state (busy/idle) over raw OS load for machine selection, specifically because there was "no real data behind it." That gap is now closed — `machine_resources.py` and `load_score` give real, already-collected per-machine data. Gil's 2026-10-30 decision in this ticket ("work goes to the Mac with room") is the owner overriding that earlier call now that the blocking condition is gone. This should be recorded as a short ADR 0013 amendment (the same pattern ADR 0069 used for the #930 fallback exception), not silently patched around.

**More capable, not more passive:** this is infrastructure Gil never has to look at — it fixes a machine picking a busier Mac when a freer one was online, and gives him real per-Mac visibility instead of TMOG. It replaces nothing he currently does himself.

---

## Tests to write first

Reusing `feedback-tests-try-to-break-it` against each of the ticket's break-cases, plus the misuse categories the ticket's section didn't name explicitly:

**From "How we'll try to break it":**
1. `powermetrics` needs root → test that the thermal/ANE readers never invoke `powermetrics`, degrade to `pmset -g therm` (macOS, no root) / `/sys/class/thermal/thermal_zone*/temp` (Linux, no root), and that ANE (no non-root source exists) comes back `None` with a recorded "needs root" reason, never a guess.
2. The 2012 Linux mini has no Apple GPU counters → `gpu_pct` is `None` on Linux (no ioreg/AGXAccelerator call attempted), ANE likewise, and the sample is still otherwise complete (cpu/mem/disk/thermal).
3. A Mac at 100% CPU must still report itself → `sample_now` with a `run=` stub that simulates the slow-but-not-hung case (returns within the 10s timeout but near it) still returns a populated dict; a stub that *does* hang past timeout returns the existing all-`None` dict, never raises, never blocks the caller.

**Misuse the section missed:**
4. Bad/malformed input: `pmset -g therm` output with unexpected units, truncated output, non-UTF8 bytes, a thermal_zone file containing garbage → parser returns `None` for that field, never raises (mirrors existing `parse_resources` robustness tests).
5. Empty/huge input: zero running processes for "top users" capture; a process list with thousands of entries (don't let an unbounded `ps` dump balloon the sample file — cap top-N).
6. Each dependency failing: `ioreg`, `pmset`, `ps`/`top`, `/proc/stat`, `/proc/meminfo` each individually missing or erroring — every other field still populates.
7. Repeats/concurrency: two collector runs firing at once (launchd overlap) don't corrupt the on-change JSONL (atomic write already exists; add a test that a write mid-read doesn't produce a torn line).
8. Wrong permissions: the Linux DMI-style root-only path pattern (already proven in `test_machine_profile_linux.py`) applied to `/sys/class/thermal` — root-only symlink falls back to `None`, not a crash.
9. Stale state: `is_stale` with a sample whose clock is *ahead* (clock skew) — must not report "fresh" from a negative age.
10. A person's mistake: `config/dispatch.json` missing/malformed `machine_slots` when scoring for headroom — falls back to existing documented default, not a crash.

**AC2 (dispatch headroom), against the real collaborator (no mocked load):**
11. `select_machine` with two online, idle, general-accepting Macs and *different* real `load_score` readings picks the lower-scored (more headroom) one, not registry order.
12. Tied scores (within `TIE_MARGIN`) still prefer the Mini, matching `pick_fallback_mac`'s existing tie rule — one rule, not two.
13. A candidate whose load can't be read (`machine_load` returns `None`) is still eligible (not excluded, not preferred over a scored idle machine) — unscored is not the same as busy.
14. A busy machine (dispatch-state `busy: true`) is excluded regardless of how much "headroom" its load score would imply — busy stays a hard gate; headroom only ranks among idle candidates.
15. `select_machine` with an explicit `--target` is unaffected by headroom ranking (explicit override still skips liveness/load checks on *other* machines, per existing docstring).

**AC3 (GPU audit doc):** no new runtime code, so no new tests; the doc itself is checked by re-running the measurement script and confirming the numbers it records are reproducible (documented, not asserted in pytest).

---

## Decisions

## Decisions
<!-- marvin:decisions -->
### resources-home: Where does `ResourcesPanel` live until the real Vitals tab (#873) ships?
- [ ] A: Mount it now as a click-through drill-down from `DeviceColumns` (Workshop tab), the same pattern `HealthDrilldown` uses today — removed/replaced wholesale once #873's layout is approved
- [ ] B: Finish and test the component + its IPC wiring, but leave it unmounted (no visible entry point) until #873 lands, so nothing user-visible changes before sign-off

### ane-blocked: Apple Neural Engine utilization has no public non-root source (ioreg exposes no ANE counters; only `powermetrics --samplers ane_power`, root-only)
- [ ] A: Ship Vitals/the audit without ANE numbers — show "not available without root" rather than guessing
- [ ] B: Add a one-line root-only helper (`sudo -n`) the owner can opt into installing, mirroring `machine_profile.py`'s existing DMI root-only fallback pattern, for machines where he's willing to grant it

---

## Task List

1. **`lib/machine_resources.py`: Linux branch.** Split `_resource_sample_script()` into macOS/Linux variants (`host_os.os_name()`), reusing `test_slot.py::parse_meminfo`'s regex for `/proc/meminfo` and adding a `/proc/stat` CPU-delta reader; `gpu_pct`/`ane_pct` always `None` on Linux (no Apple GPU/ANE there — ticket's named break case).
2. **Thermal field, no root.** Add `thermal_pct` (or a named level) via `pmset -g therm`'s `CPU_Speed_Limit` on macOS (100 = no throttle) and `/sys/class/thermal/thermal_zone*/temp` on Linux; both return `None` on any parse/permission failure, never raise.
3. **ANE field, blocked.** Add `ane_pct` that is always `None` today, with a `blocked_reason: "needs root (powermetrics ane_power)"` sidecar field — satisfies the ticket's own anticipated edge case rather than guessing or silently omitting it.
4. **Top-process capture.** A bounded (top-N, e.g. 5) per-process CPU/mem snapshot (macOS: `top -l 1 -n <N> -o cpu`; Linux: `ps` sorted by `%cpu`), stored alongside each sample, capped so an unbounded process list can't balloon the JSONL file.
5. **On-change gating.** Extend `append_sample` (or wrap it) to skip the write when every field is unchanged from the last entry beyond a small tolerance (reuse `plan_usage.py::record`'s "only when it differs" shape) — cuts log growth, matches "each Mac reports itself, on change."
6. **"Asleep" wiring for AC1.** No new state machine: have the per-device reachability already computed by `health_checks.classify_unreachable` / `device_status.py` (used by `DeviceColumns`) flow into `ResourcesPanel`'s existing `reachability` prop instead of a hand-rolled value.
7. **Finish `ResourcesPanel`'s wiring.** Add the missing `window.api.resources.samples(device)` IPC handler (main process: read `lib/machine_resources.py`'s JSONL, same pattern as other `window.api.*` readers), add the new metrics (thermal, top processes) to its `METRICS`/card rendering, and mount it per the Decision above.
8. **`lib/task_dispatch.py`: headroom-ranked `select_machine`.** For the no-explicit-target path, collect all idle+online+accepting candidates (as today), but instead of returning the first in `[self, registry order]`, score each with the existing `machine_load`/`load_score` and return the lowest score; unscored candidates (load unreadable) stay eligible but rank after scored ones; ties within `TIE_MARGIN` prefer the Mini — share this tie rule with `pick_fallback_mac` via one small helper instead of duplicating it.
9. **ADR amendment.** A short note amending ADR 0013 (same shape as ADR 0069's #930 amendment comment in `task_dispatch.py`), recording that general dispatch now also uses `load_score` now that real per-machine data exists, and why that resolves ADR 0013's original "no real data" objection.
10. **GPU audit doc.** A script that times (wall-clock + CPU%, via `resource.getrusage` or `/usr/bin/time -l`) representative runs of each named candidate — an embedding call (chromadb/Ollama `nomic-embed-text`), a local-model inference (Ollama `qwen2.5:3b`), a transcription pass, a FLUX image generation — and a `docs/gpu-audit-909.md` listing each with its measured CPU cost and whether it already uses GPU/ANE (Core ML conversions already do, per memory) or is a real follow-on-ticket candidate.
11. Run the full Python test suite (not just the new files) before any hand-merge, per `feedback-full-suites-before-hand-merge`.