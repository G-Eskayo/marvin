## North-star fit

Reuses, before adding anything new:
- **Mock-up-first workflow** of `docs/design/merge-animation-757/` and `docs/design/864-projects-shipped/` (CONTEXT.md §864 comment, 2026-10-30: *"Before building, post a mock-up of this view's visuals with a Decisions section and get the look approved; don't invent it"*). Same shape: a classic-script choreography module with no DOM (`merge_motion.js`), a `index.html` that plays/scrubs scenes, a `record.mjs` that ships GIF/MP4 evidence, a `README.md`, all under `docs/design/<slug>/`. `detectMockups()` (`dashboard/src/lib/mockups.js`, covered by `dashboard/test/mockups.test.js`) already turns any changed `docs/design/**/index.html` into a "Try the mock-up" button (`MockupLauncher.jsx`) — nothing to add there.
- **Phase/frame choreography primitives** from `dashboard/src/lib/merge_motion.js` and the frozen `docs/design/merge-animation-757/merge_motion.js`: `at`/`shift`/`tag`/`totalOf` for building phase lists, `frame(phases, t)` for pure-function-of-time drawing, `scrollPlan` for holding place when the destination is off-screen, `reducedMotion()` + a short-move/fade fallback. This ticket's acceptance criteria (several items moving together, respects `prefers-reduced-motion`, destination off-screen/collapsed) are exactly what those primitives already solve for the *leave/enter* case; this ticket extends them to a third kind, *move between sections*, rather than inventing new timing/scroll math.
- **Decisions format** (`docs/agents/decisions-format.md`) for the owner's pick, and **"Truthful motion"** (CONTEXT.md:536, invoked explicitly for merge motion on #864: *"nothing moves unless something real happened"*) as the governing rule for the stale-data test — a failed refresh that re-serves the last good `value` object must not look like three real moves.
- **Why this is the simplest sufficient approach:** a pure, DOM-free diff function (old section/position → new) plus 2-3 small phase-list variants is the least that lets Gil compare real rendered motion side by side, without writing any of the real Workshop wiring (`WorkshopTab.jsx`, `workshop_feed.js`) before he's chosen — which the ticket explicitly forbids ("Nothing is built until Gil has chosen").
- **Tokens/compute:** spends a small, bounded amount now (one prototype module + a static page + a recorder script, all offline, no LLM calls at runtime) to avoid the much larger cost of building the wrong motion into the real dashboard and having to redo it — compounding leverage, same trade #757 made.
- **User capability:** this is UI Gil watches, not a tool he operates — it makes a real state change (a ticket's whose-move-it-is) visible instead of hidden, which is the point of north star 3. It doesn't reduce anything he'd otherwise do himself.

## What this PR builds vs. what comes after

Per "What to build," **this PR is mock-ups only**: a prototype choreography module, a static `index.html` picker/player for 2-3 motion options, recorded evidence, and a Decisions section. It does not touch `WorkshopTab.jsx`, `WorkshopItem.jsx`, or `workshop_feed.js` — those changes depend on which option Gil picks, exactly as `merge-animation-757` (mock-up, PR #761) preceded `marvin#838` (the real build) rather than guessing ahead. The remaining acceptance criteria (rows actually animating in the live Workshop, merge-motion non-conflict, screenshots *of the real dashboard*) are out of scope for this PR and belong to a follow-on ticket filed once Gil answers the Decisions, same split as #757→#838.

The diff/choreography **logic** this PR writes, however, is written once, adversarially tested, and reused unchanged by the follow-on build (same pattern as `merge_motion.js` surviving from prototype into `dashboard/src/lib/`), so none of this is throwaway.

## Tests to write first

All against the new pure module `docs/design/<slug>/section_motion.js` (no DOM — exercised directly, mirroring `merge_motion_proto`-style tests, here as `docs/design/<slug>/section_motion.test.js` run under vitest):

From "How we'll try to break it":
1. **A refresh that moves 10 items at once** — diffing last frame's `{key→section}` against this frame's for 10 changed keys returns 10 move-entries, each a standalone phase list; none share timing offsets that would make them visually overlap/collide (assert against `planQueue`-style sequencing or explicit non-overlap of concurrent per-item phase windows, since these are independent lanes, not one queue).
2. **An item that moves and back again between two refreshes** (A→B, then B→A before any motion finished) — the second diff either replaces the in-flight motion for that key with a correct B→A plan or settles it at once; the end state is at A, and no stale motion keeps playing B→A on top of a new A-bound one. Mirrors `interrupt`/`flushMotions` in `merge_motion.js`.
3. **Stale data reused (marvin#1466)** — same `value` object (or deep-equal one) re-served after a failed refresh produces **zero** move-entries even though it's a new render pass; assert this directly against "Truthful motion" (CONTEXT.md:536): identity/equality-based no-op, not a timestamp or render-count heuristic.

Misuse the section missed:
4. **Bad/empty/malformed input** — no previous frame (first mount): no moves, just initial placement. Unknown/missing section for a key: treated as "arrived" (enter), not a move, and never throws. A key present before and absent now: departure, not a move (and must not collide with `merge_motion`'s own leave/enter when that key is also mid-merge — see #6).
5. **Huge input** — hundreds of simultaneous section changes stay O(n) in the diff and don't allocate per-pair.
6. **Merge motion non-collision** — a key that is *both* leaving the list (merged, per `merge_motion.js`'s `leave`) and would otherwise be flagged as a section move in the same frame: the move diff excludes any key already claimed by a leave/enter so the two choreographies never both try to animate the same row. (Logic-level test against the diff function's exclusion set; the real wiring that feeds it `merge_motion`'s in-flight keys is for the follow-on ticket, but the exclusion contract must exist and be tested now since it shapes the API.)
7. **Collapsed/off-screen destination** — the diff reports old section id + new section id for each move (not DOM positions), so a consumer can route it through `scrollPlan`-style "where" logic later; test that the reported pair is correct even when a synthetic "section" in the sample data is marked collapsed in the sample state.
8. **`prefers-reduced-motion`** — each of the 2-3 phase-list builders, given `reduced: true`, returns the short fade/instant-move-plus-highlight variant (same contract as `leave(reduced)`/`enter(reduced)` in `merge_motion.js`), never the full travel phases.
9. **Repeats/concurrency** — calling the diff function twice with the same two frames (e.g. a re-render with no new data) is idempotent: same output, no accumulating state leaking between calls (pure function, not a stateful queue, for the diff itself).

Decision needed from Gil, so the PR's **Decisions section** (not prose) will ask:

```markdown
## Decisions
<!-- marvin:decisions -->
### motion: Which section-change motion?
- [ ] A: Slide — the row slides along the list to its new position
- [ ] B: Lift and land — the row lifts, travels, lands with a brief highlight
- [ ] C: Crossfade and trace — the row crossfades out/in with a "moved to X" trace line
```

(Single required choice; no other open design question — timing/easing follow whichever of `merge_motion.js`'s existing constants fit the picked option, speed matched the same way #757 round 2 matched round 1.)

## Task List

1. Read `dashboard/src/lib/merge_motion.js`, `docs/design/merge-animation-757/merge_motion.js`, `docs/design/864-projects-shipped/projects_shipped.js` + `sample_data.js` fully (beyond what's summarized above) before writing new phase-list code, so timing/easing constants aren't reinvented.
2. Create `docs/design/<slug>/section_motion.js` (classic IIFE script, no build step, `globalThis.SectionMotion`, mirroring `merge_motion.js`'s header comment style): a pure `diffSections(prevFrame, nextFrame, { excludeKeys })` returning move/enter/leave-ignored entries, plus three phase-list builders (`planSlide`, `planLiftAndLand`, `planCrossfadeTrace`), each with a `reduced` branch.
3. Write `docs/design/<slug>/section_motion.test.js` covering tests 1–9 above; run red-green against step 2's implementation.
4. Create `docs/design/<slug>/sample_data.js` shaped like the Workshop Now feed (`workshop_feed.js`'s `EMPTY` shape: prs/tickets/projects/running/queue/proposals/machines), covering: a 10-item simultaneous move, a flip-and-back pair, a stale-data no-op pair, a collapsed-section destination, and at least one key mid-merge (to exercise the exclusion in test 6) — no private names, per `feedback-no-private-names-in-public-repos`.
5. Build `docs/design/<slug>/index.html`: a scene/option picker (dashed buttons, as in `864-projects-shipped`'s `#view=` pattern) that plays each of the three options back to back on the same sample data, with a dark/light-is-N/A note (dashboard is dark-only per the 757 README) and a Reduce Motion toggle defaulting to the OS setting.
6. Write `docs/design/<slug>/record.mjs` (adapted from `merge-animation-757/record.mjs`): headless-Chrome frame seeking + ffmpeg, one GIF/MP4 per option (normal + reduced-motion), so the PR carries real recordings, not just a static screenshot, since the acceptance criterion is motion itself.
7. Write `docs/design/<slug>/README.md` documenting the three options, how to open it (`marvin-show docs/design/<slug>/index.html --pr <N>`), and how it's made — following the 757/864 README structure.
8. Open the PR with the Decisions block from above, the recordings embedded/linked, and no changes under `dashboard/src/` or `dashboard/test/` outside the new `docs/design/<slug>/` files — confirming the first acceptance box ("Mock-ups PR first; Gil picks one option") is the only one this PR closes.
9. Once Gil answers, file the follow-on ticket (parented to #1655, same split as #757→#838) scoped to: wiring the chosen `section_motion.js` plan into `WorkshopTab.jsx`/`workshop_feed.js` (tracking each render's previous `{key→section}` the way `useMergeMotion` tracks `prevItems`), the merge-motion exclusion handoff (test 6's contract, now live), and real-dashboard screenshots/recording — carrying the remaining acceptance criteria.