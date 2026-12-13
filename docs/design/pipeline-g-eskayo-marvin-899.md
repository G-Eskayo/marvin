## North-star fit

**Reuses before adding anything new:** this ticket has already been fully built once. Commits `61574003` ("Vitals: the verdict line shows its age and goes amber when stale (#899)") and `eb6dd387` ("fix its review finding: a missing status file (grey + stale) shows amber") sit on draft PR [#1583](https://github.com/G-Eskayo/marvin/pull/1583), tests passing (8957/8959, the 2 pre-existing failures are unrelated), code review clean after the fix commit. The only reason it isn't merged is that PR #1583 now conflicts with `main` in `dashboard/src/App.jsx` and `dashboard/src/components/HealthDashboard.jsx` — twice, per the issue's comment history. I diffed both files: the drift is two unrelated, non-overlapping features (`#836`'s `DeviceColumns`/`onOpenMr` wiring landed on the same lines #1583 touches) — purely mechanical import-line and prop-list conflicts, not semantic ones. Re-implementing from scratch would throw away reviewed, tested work for a textual merge problem — north star 1 says minimise tokens/compute for equal quality, so the right move is **cherry-pick the two existing commits onto current `main` and resolve the two small conflicts**, not redesign.

Within those commits, the design itself already reuses, rather than reinvents:
- `dashboard/electron/main/stamped.js` (`readStamped`, marvin#1223) — age (`ageS`) and staleness (`stale`, past `tolerance_s`) are already computed for every per-Mac file read. `health_checks.py`'s 20-minute tolerance is already the "allowed gap" the ticket wants.
- `dashboard/electron/main/health.js:readHealthStatus`/`readHealthStatusFresh`/`copyMeta` — already attach that age/stale info as `copy` on every `health:status` response; `HealthDashboard.jsx` and `App.jsx` currently just ignore `copy`.
- `dashboard/src/lib/check_progress.js:formatAgo` — the existing "20 s ago / 4 min ago / 3 h ago" formatter, reused instead of a new one.
- `dashboard/src/lib/boot_view.js`'s pattern (pure, DOM-free decision logic feeding a renderer) — mirrored by one new tiny module, `dashboard/src/lib/vitals_verdict.js`, instead of duplicating stale/age logic in both `HealthDashboard.jsx` and `App.jsx`.
- `dashboard/electron/main/boot_data.js:verdictOf`/`STALE_MINUTES` — the boot already detects staleness and goes amber; this only adds *how* stale.
- `dashboard/test/check_progress_view.test.jsx`'s `renderToStaticMarkup` pattern — reused for the new verdict-badge test instead of adding a testing-library dependency.

**Simplest sufficient approach:** no new IPC, no new Python, no new polling, no new magic numbers — the tolerance, age computation and amber color token all already exist and are wired through for the first time. **Where it spends/saves:** zero new runtime cost (pure read-time formatting of data already on disk/in memory); cherry-picking instead of rebuilding also saves the build/verify/review cycle the pipeline already paid for once. **More capable or more passive:** more capable — a stale "healthy" is false confidence; showing age and amber lets Gil trust a green dot again instead of mentally tracking "was there a sweep recently."

**Decisions:** none needed. The two judgment calls (does staleness override a known-red/yellow reading? how much of the approved boot banner text to touch?) are already resolved by material on record and already implemented correctly: a stale snapshot keeps red/yellow severity with age appended (a known problem outranks "unconfirmed"); only a stale reading that would otherwise show healthy (green or the missing-file "grey") is forced to amber — the only case the ticket's own break-it line calls out ("'healthy' must not survive"). The approved "ALL SYSTEMS NOMINAL" golden-path text is left untouched; age is only added to the already-amber/unconfirmed states and a new always-present `AGE`/`STALE` chip.

## Tests (written first — already exist on the branch being cherry-picked; verified against the ticket's break-it list)

1. **Freeze the sweep job: "healthy" must not survive**
   - `OverallBadge` (`dashboard/test/health_dashboard_verdict.test.jsx`): `overall:'green'`, `copy.stale:true` → renders amber, "old" + "sweep hasn't run", never "All checks healthy".
   - Tab dot (`dashboard/test/vitals_verdict.test.js`): same inputs → `shownOverall` returns amber regardless of `overall`.
   - Boot (`dashboard/test/boot_data.test.js`): all-green past `STALE_MINUTES` → verdict stays non-nominal with age text; the always-present line is `STALE`/amber, not `AGE`/green.
   - `health.js` (`dashboard/test/health_status.test.js`): file missing entirely → `copy.stale === true` (the fixed gap — previously silently dropped).
   - A reading that was red *before* freezing stays red with age appended, not downgraded to amber (locks the stale+red precedence decision).
2. **Change the system clock forward and back**
   - `boot_data.test.js`: `now` far ahead of `generated_at` → correctly stale. `now` set *behind* `generated_at` (clock rolled back) → age never renders negative, no crash, no `-` in the text.
   - `vitals_verdict.test.js`: `ageS: 0` → "0 s ago"/"0 s old", no crash. Exact-tolerance boundary passed through unchanged (not re-decided here, `stamped.js` owns that convention).
3. **The sweep runs but writes a partial snapshot**
   - `boot_data.test.js`: fresh `generated_at`, mixed valid/garbage `checks`, lying `overall` → verdict still trusts the worst real check.
   - `boot_data.test.js`: valid checks but unparsable `generated_at` (`"not a date"`) → `ageMin` is `null` → "UNDATED", never `"null OLD"`.
   - `health_status.test.js`: corrupt JSON → no throw, `copy.stale === true`, falls back to `EMPTY_STATUS` behavior with `copy` now attached.
4. **Misuse not explicitly listed**
   - `vitals_verdict.test.js`: `copy` entirely `undefined`/`null` (e.g. before the IPC round-trip resolves) → `{stale:false, ago:null, old:null}`, no crash, no false amber.
   - `health_status.test.js`: `readHealthStatusFresh` with a fake unreachable-producer peer while local is stale → `copy.stale` still `true`, `producerUnreachable` intact.
   - `boot_data.test.js`: all fixtures use `tmpdir()`, never touch real `~/.claude`.
   - **New, not in the branch being cherry-picked** — added for this attempt because `main` has since drifted here: a regression test that `OverallBadge` still renders correctly together with `DeviceColumns` (#836) and that `App.jsx`'s health tab dot/title logic composes correctly with `onOpenMr`/`prKeyTarget` (the Workshop item-link wiring) — i.e. the merge didn't silently drop either feature.

No further Decisions beyond the above; nothing here needs Gil's input.

## Task List

1. Cherry-pick `61574003` then `eb6dd387` onto current `main` (or rebase PR #1583's branch onto `main`) into this worktree.
2. Resolve the conflict in `dashboard/src/App.jsx`: keep both new imports (`prKeyTarget` from `#836` and `verdictAge`/`shownOverall` from this ticket), keep `openPrKey`/`onOpenMr` wiring intact, and layer in the `healthStatus`/`verdictAge`/`shownOverall`-based tab-dot and tooltip logic from `eb6dd387`'s version of the file.
3. Resolve the conflict in `dashboard/src/components/HealthDashboard.jsx`: keep the `DeviceColumns` import/render call, keep `export function OverallBadge({ overall, generatedAt, refreshing, onRefresh, copy })` with its stale/amber logic, and pass `copy={status.copy}` at the call site alongside the existing `<DeviceColumns />` render.
4. Add the new regression test described in Tests item 4's last bullet (`OverallBadge` + `DeviceColumns` render together; `App.jsx` health dot + `onOpenMr` wiring both intact) to the two existing new test files (`health_dashboard_verdict.test.jsx`, and a small addition to `boot_data.test.js`/an App-level test if one already renders the header, otherwise a focused unit check of the merged tab-dot logic).
5. Run the full suite before touching anything else: `npm test` in `dashboard/` (vitest) and the Python suite, per "Full suites before a hand-merge" — confirm no new failures beyond the 2 pre-existing unrelated ones.
6. Update PR #1583's branch (force-push the rebased/cherry-picked history) rather than opening a new PR, since it already carries the ticket's `Closes #899` and review history; update its description if the metrics/test counts changed.
7. `marvin-show` the updated diff for `App.jsx` and `HealthDashboard.jsx` (the two resolved-conflict files) so Gil can see exactly how the two features were merged, before relying on CI alone.