## North-star fit

**Reuses before adding anything new:**
- `dashboard/electron/main/stamped.js:fromData`/`readStamped` — age (`ageS`) and staleness (`stale`, past `tolerance_s`) are already computed on every read of a per-Mac file (marvin#1223). `lib/health_checks.py:write_status` already stamps `health-status.json` with `tolerance_s = STATUS_TOLERANCE_S` (20 min) — the "allowed gap" the ticket wants already exists as a single source of truth; nothing new to invent.
- `dashboard/electron/main/health.js:readHealthStatus`/`readHealthStatusFresh`/`copyMeta` — already attach that age/stale info as `copy` on every `health:status` response. The Health tab's verdict badge (`OverallBadge` in `HealthDashboard.jsx`) and the tab dot (`App.jsx`) currently **ignore `copy` entirely** — this ticket is mostly wiring already-computed data into two displays that silently drop it today.
- `dashboard/src/lib/check_progress.js:formatAgo` — the exact "20 s ago / 4 min ago / 3 h ago" formatter already exists (used by `CheckProgress.jsx`, approved 2026-10-21). Reused instead of writing a 5th ad-hoc `ago()` (there are already three: `stamped.js`, `HealthDashboard.jsx`, `AgentsPanel.jsx`).
- `dashboard/src/lib/boot_view.js` pattern (pure, DOM-free decision logic feeding a renderer) — mirrored by one new tiny module, `dashboard/src/lib/vitals_verdict.js`, instead of duplicating stale/age logic inside both `HealthDashboard.jsx` and `App.jsx`.
- `dashboard/electron/main/boot_data.js:verdictOf`/`STALE_MINUTES` — the boot sequence already detects staleness and goes amber (`tone:'unknown'` → CSS `--amber`) for a stale snapshot; it just doesn't say *how* stale. Extending, not rebuilding.
- `dashboard/test/check_progress_view.test.jsx` (`renderToStaticMarkup`, no jsdom) — the established way this repo tests a presentational component; reused for the verdict badge instead of adding a new testing-library dependency.

**Simplest sufficient approach:** no new IPC, no new Python, no new polling, no new magic numbers. The 20-minute tolerance, the age computation, and the amber color token (`SEVERITY_COLOR.yellow`) all already exist; this ticket surfaces them in three places that currently discard them.

**One correctness gap found and folded in:** `health.js`'s `EMPTY_STATUS` short-circuit for a *missing* `health-status.json` throws away `copy` entirely, so a sweep that never ran (or whose output file is gone — the most extreme "stopped sweep") would show as "All checks healthy" with no amber at all. Fixing this (attach `copy` on the missing branch too, since `stamped.js` already marks a missing file `stale: true`) is required for AC2 ("a stopped sweep turns the verdict amber"), not scope creep.

**Where it spends/saves:** zero new runtime cost — no new timers, no new reads, no new processes. Pure read-time formatting of data already on disk and already in memory.

**Phone-OS fit:** verdict trust is exactly the kind of thing MARVIN must get right everywhere (and the Mobile backend's `/health` endpoint inherits the fix for free, since it calls the same `readHealthStatus`).

**More capable or more passive:** more capable — a stale "healthy" is a trap (false confidence); showing age and amber lets Gil trust a green dot again instead of needing to mentally track "was there a sweep recently."

**Decisions:** none needed. The two forks I found (how severely-wrong data should be labeled; how much of the boot's *already-approved* v7 banner text to touch) are both resolved by material already on record, not guesses:
- *Does staleness override a known-red reading?* No — a stale snapshot that still holds a red/yellow check keeps showing that severity (with its age appended), since a known problem outranks "unconfirmed." Only a stale snapshot that would otherwise read as healthy gets overridden to amber — that's the one case where silently-stale data is dangerous (false confidence), and it's the only case the ticket's own break-it list names ("'healthy' must not survive").
- *Boot banner wording:* per "No unapproved UI changes," the already-approved "ALL SYSTEMS NOMINAL"/issues banner text is left byte-for-byte unchanged. Age is added to (a) the one banner state that's already amber/unconfirmed (enriching, not replacing, existing copy) and (b) a new always-present `AGE`/`STALE` summary chip — additive, not a change to approved golden-path copy. The verdict-line and tab-dot wording follow CONTEXT.md's own dictated examples ("healthy · 4 min ago", "verdict is 3 h old · sweep hasn't run"), which is Gil's own prior approval of that exact phrasing.

## Tests (written first)

Ticket's "How we'll try to break it" + the missed-but-implied misuse cases:

1. **Freeze the sweep job: "healthy" must not survive**
   - `OverallBadge` (new `dashboard/test/health_dashboard_verdict.test.jsx`): `overall:'green'`, `copy.stale:true` → renders amber, text contains "old" and "sweep hasn't run", never "All checks healthy".
   - Tab dot logic (`dashboard/test/vitals_verdict.test.js`): same inputs → `verdictAge(copy).stale === true` regardless of `overall`.
   - Boot (`dashboard/test/boot_data.test.js`): all-green checks, `generated_at` past `STALE_MINUTES` → verdict stays non-nominal (existing test extended to also assert the age text), and the new always-present line is `STALE`/amber, not `AGE`/green.
   - `health.js` (new `dashboard/test/health_status.test.js`): file missing entirely → `copy.stale === true` (today it's silently dropped — this is the fix).
   - A frozen sweep that *was* red before freezing: red reading + old timestamp → stays red with age appended, not downgraded to amber (locks the documented decision above).

2. **Change the system clock forward and back**
   - `boot_data.test.js`: `now` moved far ahead of a real `generated_at` → correctly stale (expected — the Mac's own clock is the only clock it has). `now` moved *behind* `generated_at` (clock set back) → age never renders as negative, no crash, line text contains no `-`.
   - `vitals_verdict.test.js`: `ageS: 0` (just synced) → "0 s ago"/"0 s old", no crash. Exact-tolerance boundary (`ageS === toleranceS`, i.e. `stale:false` per `stamped.js`'s own "exactly at tolerance is not stale" convention) is passed through unchanged, not re-decided here.

3. **The sweep runs but writes a partial snapshot**
   - `boot_data.test.js`: valid JSON, fresh `generated_at`, but `checks` mixed valid/garbage entries and `overall` lying — verdict still trusts the worst real check (extends the existing "trust the worst check" test with a stale+malformed combo).
   - `boot_data.test.js`: valid checks, but `generated_at` itself unparsable (`"not-a-date"`) → `ageMin` is `null` → text says "AGE UNKNOWN" / "HEALTH SNAPSHOT UNDATED", never `"null OLD"`.
   - `health_status.test.js`: corrupt JSON file → no throw, `copy.stale === true`, `overall` falls back sensibly (existing `EMPTY_STATUS` behavior, now carrying `copy`).

4. **Misuse not explicitly listed**
   - `vitals_verdict.test.js`: `copy` entirely `undefined`/`null` (e.g., first `health:status` call before the IPC round-trip resolves) → `{stale:false, ago:null, old:null}`, no crash, no false amber.
   - `health_status.test.js`: `readHealthStatusFresh` with a fake `peers.read` reporting the producer unreachable while local is stale → `copy.stale` still correctly `true`, `producerUnreachable` flag intact (mirrors `dashboard/test/peer_copy.test.js`'s existing fixture style — not re-testing `peer_copy.js` itself, only that `health.js` doesn't drop its fields).
   - `boot_data.test.js`: repeats across the existing fixtures tree (`tmpdir()`-based, no real `~/.claude` ever touched, per the file's existing "2026-10-09 logs wipe" convention).

## Task List

1. `dashboard/electron/main/health.js` — fix `readHealthStatus` and `readHealthStatusFresh` so the `c.missing` branch also returns `copy: copyMeta(c)` (with `from`/`producerUnreachable` for the fresh variant) instead of a bare `EMPTY_STATUS`.
2. New `dashboard/test/health_status.test.js` covering case 1 above (missing file, fresh file, stale file, corrupt file, peer-unreachable path).
3. New `dashboard/src/lib/vitals_verdict.js` exporting `verdictAge(copy)` → `{ stale, ago, old }`, built on `formatAgo` from `dashboard/src/lib/check_progress.js`.
4. New `dashboard/test/vitals_verdict.test.js` for the above.
5. `dashboard/src/components/HealthDashboard.jsx` — export `OverallBadge`, give it a `copy` prop, use `verdictAge` to: (a) switch to amber + "verdict is `<old>` · sweep hasn't run" when stale, (b) append "· `<ago>`" to the existing healthy/degraded/broken text when fresh. Pass `copy={status.copy}` at the call site.
6. New `dashboard/test/health_dashboard_verdict.test.jsx` (pattern: `check_progress_view.test.jsx`) covering the amber-override, stale+red precedence, and missing-copy cases.
7. `dashboard/src/App.jsx` — replace the `healthOverall` state with the small shape needed (`overall`, `copy`), derive the health tab's dot color and `title` tooltip via `verdictAge`, so the dot turns amber and the tooltip carries the age/"sweep hasn't run" text independent of `overall`.
8. `dashboard/electron/main/boot_data.js` — add exported `ageLabel(ageMin)` (minutes under 60, hours above, `null`-safe); enrich the existing `!fresh` branch of `verdictOf`'s text with the age tag; replace the conditional `STALE` line with an always-present line (`AGE`/green when fresh, `STALE`/amber when not), both built on `ageLabel`.
9. Extend `dashboard/test/boot_data.test.js` with the new/updated assertions from the tests-first list (age in the stale verdict text, hours-scale formatting, undated/garbage-timestamp handling, clock-backward safety, always-present `AGE` line when fresh, stale+red precedence).
10. Run the full dashboard suite (`npm test` in `dashboard/`) plus the Python suite untouched-but-verified green, before opening the PR — per "Full suites before a hand-merge."