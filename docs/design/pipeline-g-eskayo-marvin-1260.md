## North-star fit

**Reuses before adding anything new:**
- `dashboard/electron/main/stamped.js` — `fromData`/`readStamped`/`producerOf`/`newerCopy` (already correct: age, stale, legacy, missing, hardware_uuid resolution). No changes needed to this file's core logic.
- `dashboard/electron/main/boot_data.js:99-101` (`deviceLines`) — the existing `display_name || display || name || deviceId` fallback chain is the pattern to reuse for resolving a human label from the registry, via `producerOf`. (Note: `stamped.js`'s own `describeCopy` reads `.label` instead, which doesn't match the real `marvin-network.json` schema confirmed by `boot_data.test.js`'s registry fixtures — I will not call `describeCopy` for this feature; I'll build the source-line text from `producerOf` + the `display_name` convention + `stamped.js`'s private `ago()` helper, exported for reuse instead of re-implemented.)
- `boot_data.js:173-175` — the existing `lines.push({chip, level, text, target})` pattern for the STALE chip is reused to add a companion `AGE` chip when fresh, not a new mechanism.
- `App.jsx`'s existing composite-state pattern (e.g. `support` → `{role, badge}`) is reused for a new `health` state `{overall, copy}`, replacing the current bare `healthOverall`.
- `HealthDashboard.jsx`'s existing pattern of exporting a subcomponent for testing (`MoonIcon`) is reused to export `OverallBadge`.
- `dashboard/scripts/accounts_health_evidence.mjs` is the template for the new evidence script (CDP launch, viewport loop, `page.screenshot`).
- `~/.agents/bin/pr-shots` is the standard tool to pin screenshots — no new screenshot-pinning mechanism.

**Why simplest sufficient:** parts 1–2 (#1223, #1248) already built the stamping/producer-read plumbing and it's correct on current `main`. This ticket is UI wiring only: thread `copy` (plus one new field, `hostLabel`) from `health.js` into `HealthDashboard.jsx` and `App.jsx`, and add one boot-data chip. No new files except the evidence script; no new background jobs or network calls (the peer-read network call already exists from part 2).

**An existing PR (#1605, branch `pipeline/g-eskayo/marvin#1260`) already implemented this once**, and its 3 code-review findings were already fixed in that branch's commit `0660514a`. But that branch is now ~3 months stale relative to `main` (diffing it against `origin/main` shows it would *delete* unrelated work main has since gained — `webhook-server/*`, `style_check.mjs`, `eslint.style.config.mjs`, dozens of tests — because it branched before all of that landed). Rebasing it is riskier than re-applying its already-validated design fresh against current `main`, which is what this plan does; I reuse its *design decisions* (which three findings to avoid repeating, the field names, the layout) but not its diff.

**Where it spends vs. saves:** spends a small, fixed amount of render logic (string formatting, one extra registry lookup already paid for elsewhere); saves nothing new, but avoids the larger cost of a stale, merge-conflicted rebase.

**User capability:** leaves Gil more able to trust the dashboard — a frozen, wrong-Mac, or no-data snapshot can no longer silently read as "All checks healthy." Directly serves north star 3 ("nothing breaks silently... honest about what it knows") and the ticket's own purpose line.

## Tests (written first)

**`dashboard/test/stamped.test.js`** (exports only; no logic change)
1. `ago()` is exported and importable (currently private) — so `health.js`/the component can reuse the exact "just now / N min ago / N h ago / N days ago" bucketing instead of re-implementing it.

**`dashboard/test/health_status.test.js`** (new file, for `health.js`)
2. Missing health file → `copy.host` null, `copy.legacy` false (missing ≠ legacy), `copy.hostLabel` null.
3. Valid stamped file → `copy.host`, `copy.ageS`, `copy.stale`, `copy.legacy: false` all correct (baseline, matches current behavior).
4. **Legacy file (no `host`) with a real, valid `overall: 'green'` and real checks** → `status.overall` stays `'grey'` and `copy.legacy: true` (a legacy snapshot is never trusted as current, even if its payload looks healthy) — this is #794's actual requirement, not yet true on `main` today.
5. **hostLabel resolves via `hardware_uuid` after a rename** — `host: 'old-name-before-the-rename'`, registry keyed by current id with matching `hardware_uuid` and a `display_name` — `copy.hostLabel` must be the registry's `display_name`, not the raw (renamed) host string. (This is PR #1605's finding #3, fixed from the start this time: the host in the fixture must *not* already equal the registry key, or the test can't catch a broken implementation.)
6. Registry read throws or returns non-object/garbage → `readHealthStatus` doesn't throw; `copy.hostLabel` is null, `copy.host` is still whatever was in the file.
7. A **future `generated_at`** → `copy.ageS` is `0`, never negative, and `copy.stale` is `false`.
8. **Exactly at `tolerance_s`** is not stale; **one second past** is stale (boundary, at the `health.js` integration layer, not just `stamped.js` unit level).
9. `readHealthStatusFresh`: producer unreachable → `copy.producerUnreachable: true`, `copy.host`/`copy.ageS` are still *this Mac's own* stale copy (never blanked out).
10. `readHealthStatusFresh`: peer reachable and newer → `copy.from: 'peer'`, `copy.hostLabel` resolves for the peer's host via the same hardware_uuid path as #5.
11. A health-status.json that exists but is corrupt/half-written (e.g. mid-save) → `status.overall: 'grey'`, no throw (threads existing `stamped.js` corrupt-JSON handling through `health.js`, not just testing `stamped.js` alone).
12. An unreadable file (EACCES/EISDIR, a real OS error distinct from "doesn't exist") → same `missing: true` outcome as a missing file, not a different/unhandled error.

**`dashboard/test/health_dashboard_verdict.test.jsx`** (new file, for `HealthDashboard.jsx`'s exported `OverallBadge`)
13. `overall: 'grey'`, `copy: { legacy: true, ageS: null }` → renders "No health data yet".
14. Fresh stamped copy (`host`, `hostLabel`, `ageS`, `stale: false`) → source line reads `From <hostLabel>, as of <ago>` using the real `ago()` wording.
15. **A stamped, non-legacy copy with `overall: 'red'`/`'yellow'` and `ageS: null`** → renders "Something is broken"/"Degraded", and explicitly must **not** contain "No health data yet" (PR #1605 finding #1, the severity-before-noData ordering bug).
16. **Stale-but-would-read-healthy** (`overall: 'green'`, `stale: true`) → the badge's **own** dot/border colour classes are amber, and it must **not** contain its normal green/emerald classes; a matching fresh (`stale: false`) copy keeps its normal colour. Assert on the specific class names, not on the substring `'amber'` anywhere in the output (PR #1605 finding #2 — the original test passed even with the override deleted).
17. Stale banner names the Mac and gives a reason, and the two reasons are distinguishable: `producerUnreachable: true` → "producer unreachable"; `producerUnreachable: false` → "sweep hasn't run".
18. `copy: null` / `copy: undefined` / `copy.ageS` is `NaN` or a string → component renders without throwing and degrades to an "age unknown"/no-source-line state.
19. The source-line element carries no `truncate`/`line-clamp`/`overflow-hidden` class — so a long Mac name wraps at <900px instead of being cut off (the ticket's explicit narrow-window break case; a class-presence assertion stands in for a real viewport test here, with the 900px screenshot as the visual proof).

**`dashboard/test/boot_data.test.js`** (extend existing file, for `boot_data.js`)
20. Fresh health snapshot → a new `AGE` chip (`level: 'green'`) appears with the formatted age; no `STALE` chip.
21. Stale health snapshot → the existing `STALE` chip's text includes the formatted age (reusing, not replacing, the current undated/stale-minutes logic already covered by the file's existing tests).
22. `ageLabel()` (new export) formats minutes correctly at the boundaries: `0`, `59`, `60`, and a value `>24h`, and returns `null` for `null`/`NaN`/negative input (never a negative or garbled label).

**`dashboard/test/App.test.jsx` or equivalent App-level test** (check what currently covers the header dot, if anything, before adding a new file)
23. Header health dot: `overall: 'grey'` → dot colour is the grey entry (currently missing from `HEALTH_DOT_COLOR`, reproducing #794's own evidence line "the header dot has no grey colour").
24. Header health dot: `overall: 'green'`, `copy.stale: true` → dot renders amber, not green, and its title/tooltip includes the age.

**Evidence script** (not a correctness test, but required by the AC): `dashboard/scripts/health_source_evidence.mjs`, modeled on `accounts_health_evidence.mjs`, captures the fresh / stale-but-green / no-data (grey) / legacy states at **both 900px and 1440px** (the old PR only captured 900px — an explicit AC it missed), pinned with `pr-shots`.

**Explicitly out of scope** (so it isn't silently dropped nor silently expanded): concurrent/out-of-order polling responses in `HealthDashboard`'s 60s `load()` interval and `App.jsx`'s 60s `refreshHealthDot` interval are a pre-existing pattern across the whole dashboard, not something #1260 introduces or is asked to fix — not added to this test list. Likewise, #899's "request a sweep" fix action (#837) and #899's own clock-change/frozen-sweep-job break-it cases belong to #899/#837, not to #1260's narrower "show age + go amber" AC slice.

## Decisions

None needed. The one design choice this ticket required (`health-look`, which layout) is already answered on the issue (B), carried over from #1248's decision thread. Everything else needed to implement B (the severity-before-noData ordering, the stale-badge colour override, the hostLabel resolution path) was already settled by code review on PR #1605 — this plan reuses those settled answers rather than reopening them.

## Task List

1. `dashboard/electron/main/stamped.js`: export `ago()` (no behavior change).
2. `dashboard/electron/main/health.js`: add a `hostLabel` field to `copyMeta` (via `producerOf` + registry `display_name` fallback chain, reusing `boot_data.js`'s pattern, with a `registry` param injectable for tests, defaulting to `readNetworkRegistry()`); fix `readHealthStatus`'s legacy handling so a legacy (unstamped) file is never trusted as current regardless of its own `overall` value.
3. `dashboard/test/health_status.test.js`: write tests 2–12, confirm they fail against the current code, then make them pass with step 2's changes.
4. `dashboard/electron/main/boot_data.js`: add `ageLabel()` export; add the `AGE` chip for a fresh health snapshot alongside the existing `STALE` chip logic.
5. `dashboard/test/boot_data.test.js`: write tests 20–22, confirm fail, then pass.
6. `dashboard/src/components/HealthDashboard.jsx`: export `OverallBadge`; fix the severity-vs-noData check order (finding #1); add the source line (`From {hostLabel}, as of {ago}`, no truncating class); add the stale amber banner with the producer-unreachable-vs-sweep-not-run reason text; add the badge's own amber colour override when `copy.stale` (finding #2's actual feature, tested correctly this time).
7. `dashboard/test/health_dashboard_verdict.test.jsx`: write tests 13–19, confirm fail, then pass.
8. `dashboard/src/App.jsx`: replace `healthOverall` with a `health: {overall, copy}` state; add `grey` to `HEALTH_DOT_COLOR`; override the dot to amber when `copy.stale`; add age to the tab's title/tooltip.
9. Add/extend the App-level test file for tests 23–24, confirm fail, then pass.
10. `dashboard/scripts/health_source_evidence.mjs`: new evidence script (modeled on `accounts_health_evidence.mjs`) covering fresh / stale-but-green / grey-no-data / legacy, at 900px and 1440px.
11. Run the full pytest + vitest suite (not just the touched files) and `node dashboard/scripts/style_check.mjs --fix --base origin/main` before raising the PR — the denial on the previous attempt was exactly a missed style-check pass (double-quoted string with an HTML-entity, not a real apostrophe, in a test file).
12. Capture the screenshots via the evidence script, pin with `pr-shots`, open the PR against current `main` with "Closes #1260".