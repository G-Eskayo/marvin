## North-star fit

**Reuses before adding anything new:**
- `MrReview.jsx`: `PrQueueLine` (`MrReview.jsx:503`), `EvidenceTable` (`MrReview.jsx:54`), `ApproveDenyActions`/`statusFromOp` (merge-event wiring, `MrReview.jsx:213-262`) — all pure exports, no backend change needed.
- `MrGroups.jsx`: `GroupingToggle`, `HelperChip`, `ProjectGroup` (`MrGroups.jsx:6-59`) and `lib/mr_groups.js`: `groupPrs`, `isCollapsed`/`toggleCollapsed`, `helperFor`/`helperNames` — PR-only today; this ticket needs to generalize the *bucketing* (not the PR-specific tiering) to cover tickets too, additively, without touching `groupPrs`'s existing tested behavior.
- `MergeMotion.jsx` + `lib/merge_motion.js`: `useMergeMotion`, `MotionSlot`, `MotionChip`, `AwayNote` — same hook `OpenPrs` (`MrReview.jsx:774-783`) already drives.
- `electron/main/mr_seen.js` (`markSeen`, `computeReviewStatus`) + `App.jsx`'s existing `reviewStatus`/`reviewDotStatus` (`App.jsx:62-112`, `lib/pr_fetch_status.js:55`) — already machine- and dot-complete for PRs; Workshop just needs to call into the same IPC and share the same dot logic, not reinvent it.
- **Already done, no work needed:** the evidence *table* and PR description already reach the item page — `WorkshopItem.jsx:260` (`PrDetails`) folds `PrEvidenceSections`/`EvidenceTable` (`MrDetail.jsx:153-182`) under "PR #N details". Only the standalone verdict/subsystem line and the helper chip are actually missing.

**Why this is the simplest sufficient approach:** every piece asked for already exists as a pure function or a small component; the work is wiring, not invention. The one real design fork — the comment on #1503 (Gil, 2026-12-02) explicitly says these carried-over bits go "on the item page or as a single glyph on the row, not a second line" — is left open by the owner's own wording, so it's a Decision below rather than a guess.

**Where it spends/saves:** no new IPC, no new backend reads — this is dashboard/src only, reusing every existing network call (`mr.list`, `mr.projects`, `mr.helperTabs`, `mr.markSeen`, `mr.onMergeEvent`, `mr.mergeState`). The only new runtime cost is the merge-motion hook ticking for Now's PR items, same cost MR Review already pays.

**Leaves the user more capable:** yes — it's the stated purpose (Gil, 2026-12-02): "everything I do in review I should be able to do in workshop as well," closing the two-tabs-same-work gap (north stars 2 and 3).

**One structural correction the ticket doesn't spell out but the code does:** `MrReview`'s `OpenPrs` keeps `useMergeMotion` alive across opening/closing a PR (it toggles an internal `selected` state, never unmounting `OpenPrs`), which is what lets the "away note" work ("what happened while you weren't looking"). `WorkshopTab.jsx:336-341` instead swaps `WorkshopNow` out for `WorkshopItem` entirely when an item opens — so if `useMergeMotion` is called inside `WorkshopNow`, it would be destroyed and recreated on every item visit, silently losing the away-note feature. To actually reuse the merge-event wiring (not just resemble it), the motion hook must be lifted to where it survives navigation into an item and back — the same place `useWorkshopNow` itself already lives (`App.jsx:66`, "App owns it... while another tab is open"). This isn't a Decision; building it any other way wouldn't satisfy "merge motion... away note" at all.

## Tests first (ADR 0063 — try to break it)

From the ticket's own list:
1. 300 items in Now: By-project grouping and collapse stay fast, correct, and keep their saved state (survives a huge list, matches `workshop_now.test.jsx`'s existing 200-item coverage test pattern).
2. A merge event arrives for a PR that is off-screen (inside a collapsed project group) or not rendered at all (e.g. folded under "Show all N" or "Up next"'s truncated view) — the motion doesn't throw on a missing DOM slot and still produces an away-note/chip instead of silently losing the event.
3. A PR with no ticket (`ticketNumber: null`) still gets its helper chip, verdict, queue line and merge motion.
4. A ticket in a repo with no catalog board groups under "Other" with a reason shown (reusing `OTHER_WHY`), never dropped.

Added misuse the section didn't name:
5. `window.api.mr.helperTabs()` throws, or returns non-array / malformed tab objects — helper chip renders nothing, Now still renders (dependency failing).
6. `window.api.mr.markSeen()` rejects, or is missing entirely (older preload / test harness) — Now still renders; call sites use `?.()` and `.catch(() => {})` like `OpenPrs.reload()` already does.
7. `window.api.mr.projects()` fails or returns `null`/non-array at the same time GitHub itself is unreachable — grouping falls back to flat "All" (same guard as `MrReview.jsx:814`: `byProject = grouping === 'project' && Array.isArray(projects)`), never a crash.
8. Rapid/double-click toggling of grouping or a group's collapse — saved state write isn't corrupted; throwing/full `localStorage` doesn't throw out of the component (same contract already proven in `mr_groups.test.js`/`workshop_now.test.jsx`'s "junk in storage" cases).
9. Two PRs merge concurrently while the owner is inside an unrelated item page; returning to Now shows both in the away note/chip, in order — exercises the lifted motion-state design above, not just a single-merge happy path.
10. A PR with `hasSchema: false` (no structured evidence) shows "needs a manual look" wherever the verdict glyph/line would otherwise sit, never a crash reading `pr.evidence`.
11. Empty/missing project catalog (`projects: []` or absent) — grouping puts everything under "Other" rather than throwing (mirrors `groupPrs`'s existing empty-catalog behavior).
12. A saved per-project collapse choice is remembered across a reload/restart (same `readSaved`/`writeSaved` round-trip contract `MrReview.jsx:680/820` already relies on).
13. Two tabs open at once (MR Review and Workshop) both calling `markSeen` for overlapping PR keys — the shared seen-file union in `mr_seen.js` stays correct (idempotent), no regression of an already-seen PR back to unseen.
14. A 300-character title / huge evidence metrics array inside a Now row's single meta line doesn't push the layout wide or truncate (same invariant `workshop_now.test.jsx`'s 300-char-title test already locks in — must still hold after this change).

## Decisions

The owner's own comment on #1503 states the row must stay one line and leaves open *where* the carried-over detail goes; the grouping scope was never stated for a feed that (unlike MR Review's) mixes PRs, tickets and proposals. Both are genuine forks, not guesses.

<!-- marvin:decisions -->
### row-detail: Where the helper chip and evidence verdict show for a Now row
> Default taken for the build below: **A** — low-risk, reversible, keeps today's one-meta-line invariant that `workshop_now.test.jsx` already locks in.
- [x] A: A single inline glyph/badge appended to the row's existing meta line (visible without opening the item) — helper chip as today's small `HelperChip` span, verdict as a compact colored dot/short tag next to the PR number
- [ ] B: Item page only — nothing added to the row; the row stays exactly as it renders today

### group-scope: Which Now sections get "By project / All" grouping and saved collapse
> Default taken for the build below: **A** — matches MR Review's own scope (PRs needing you) most closely and is the smallest correct slice; easy to extend to B later since the grouping helper is written generically.
- [x] A: "Your move" only (where grouping matters most for a daily decision pass)
- [ ] B: Every section (Stuck, Your move, MARVIN is on it, Up next, Waiting), each independently groupable and collapsible
- [ ] C: One global toggle that regroups the whole Now view by project, with each project's own mixed items still split by section inside it

## Task List

1. **Lib: generalize project grouping for mixed items.** Add a new exported function to `lib/mr_groups.js` (e.g. `groupItems(items, projects, opts)`) that buckets Now items (type `pr`/`ticket`/`proposal`) by project using `projectOfPr`/the raw `item.pr` or `item.ticket` object, falling back to `OTHER` for proposals (no repo) — purely additive, `groupPrs` and its tests untouched. Write its tests first (empty catalog, no-repo item, two-labels PR, ticket with a `project:` label, 300-item perf).
2. **Lib: verdict glyph helper.** Add a small pure function next to `VerdictBadge`/`metaFor` that turns `pr.evidence.{subsystem,verdict}` (or "no structured evidence") into the short row-glyph text/tone decided by `row-detail` above. Test: `hasSchema` true/false, missing `pr.evidence`.
3. **WorkshopTab.jsx — Row:** add the helper chip and verdict glyph to the existing meta line (via `metaFor`/`Chip`) for `item.type === 'pr'`, reusing `helperFor`/`helperNames` (needs `helperTabs` fetched — see step 5) and `PrQueueLine` for the queue-line part already partially covered by `queueReason`. Test against the existing one-line/no-second-line invariant.
4. **WorkshopTab.jsx — By-project grouping:** wire `GroupingToggle` + `groupItems` + `isCollapsed`/`toggleCollapsed` + `readSaved`/`writeSaved` (new key, e.g. `workshop-now-groups-collapsed`) into the "Your move" section's rendering, reusing `ProjectGroup`'s header pattern (simplified: no PR-specific tier breakdown). Tests: grouping toggle, collapse persists, "Other" bucket, 300 items.
5. **useWorkshopNow (WorkshopTab.jsx) — projects/helper-tabs feed + seen-marking:** fetch `window.api.mr.projects()` and `window.api.mr.helperTabs()` alongside the existing feed read (mirroring `OpenPrs.reload()`), and call `window.api.mr.markSeen()` with every PR item's key whenever the feed loads — same call `OpenPrs.reload()` already makes. Guard every call with `?.()`/`.catch(() => {})`. Tests: markSeen called with the right keys, survives a throwing/missing API.
6. **App.jsx — tab dot:** extend the existing `reviewDotStatus`/`DOT_COLOR` logic (currently gated to `tab.id === 'mr-review'`) to also apply to `tab.id === 'workshop'`, sharing the same `reviewStatus` state and title text; keep the existing amber "your move" count badge alongside it. Test: dot renders red/blue/green on the workshop tab from the same `reviewStatus` fixture already used for MR Review's dot.
7. **Merge motion — lift the hook.** Move `useMergeMotion` up to where it survives navigating into and out of a Now item (per the North-star-fit note above — likely into `WorkshopTab.jsx` or alongside `useWorkshopNow` in `App.jsx`), keyed on the PR items from `sections.yours`/`sections.marvin`. Pass `motion.shown`/`slotRef`/`isBlue`/`chip`/`nextChip`/`note` down into `WorkshopNow`. Tests: away note/chip survive an item visit, a merge for an off-screen/collapsed PR doesn't throw, concurrent merges while away are both reported.
8. **WorkshopTab.jsx — wrap PR rows in `MotionSlot`.** In the Row-rendering for `yours`/`marvin` sections, wrap `item.type === 'pr'` rows in `<MotionSlot>` using the lifted motion's `slotRef`/`entering`, and render `<AwayNote>`/`<MotionChip>` at the top of `WorkshopNow` (reusing `MrReview.jsx:851/853`'s placement). Non-PR rows (tickets, proposals) render unwrapped, unchanged.
9. **Verify no regression** to the existing `workshop_now.test.jsx` invariants (section order, row count math, 300-char title, 860px stacking, saved section-collapse state) — these must still pass unchanged alongside the new tests from steps 1–8.