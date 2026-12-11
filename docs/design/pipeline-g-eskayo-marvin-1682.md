## North-star fit

**Reuses, before adding anything new:**
- `footprint.py`'s `ticket_footprint()`, `pr_footprint()`, `overlap()` (marvin#1677, already merged) — the whole overlap algorithm. Nothing new is written here; #1682 only has to feed it already-fetched dicts.
- `~/.claude/logs/github-feed.json` (the merge server's PR cache, `dashboard/webhook-server/github_feed_writer.js`, shape confirmed in `lib/purpose_metrics.py:150-205` and its tests `lib/tests/test_open_prs_conflicting.py`). Its PR rows already carry `files` (`prListArgs` in `dashboard/electron/main/mr_repos.js:59`), so reading it costs zero new GitHub calls — exactly the tradeoff ticket #1678 (same PRD #1676, already merged) already made for its own purpose-metric. I reuse that same file and accept the same known gap it already accepted: a non-producer Mac's copy can be stale or missing, which AC5 ("a stale PR cache holds nothing and says why") already requires me to handle as a plain, logged no-op rather than a false hold.
- `ticket_pipeline._live_runs()` (already exists) for "a running build" — no new process read.
- `ticket_pipeline._LAST_FACTS` pattern (module-level `repo -> computed state` cache set as a side effect of `_unclaimed_ready_tickets`, read back by `_close_shipped`) — I add a twin, `_LAST_HELD`, rather than changing `_unclaimed_ready_tickets`'s return type (keeps every existing caller unchanged).
- `sandbox_orchestration._branch_for` (already imported in `ticket_pipeline.py`) to exclude a ticket's own in-flight PR from its own overlap check — the same exclusion idea already used at `ticket_pipeline.py:207-208` for evidence.
- The Workshop's existing reason/verb machinery: `ticket_queue.py`'s `current()` (`running`/`queue` rows already flow to `dashboard/electron/main/queue.js` → `dashboard/src/lib/workshop_feed.js` → `dashboard/src/lib/next_step.js`'s `buildNow`/`ticketStep`). I add one more row-list, `held`, through that exact pipe, and one more early-exit branch in `ticketStep` (next to the existing `held` label check at `next_step.js:96-100`), rather than inventing a new UI surface.
- `generated_paths.rules_for(repo)` for the ignore list `overlap()` already takes.

**Simplest sufficient approach:** no new Python module, no new store, no new GitHub call, no new label write. The hold is recomputed fresh every scan from state that's already read (open issues' bodies, the PR cache, the running-process set), so it "clears on merge/close/new commits, never on a timer" for free — the next scan simply no longer finds the overlap once the feed/process state has moved on. This matches the ticket's own North-star fit, and I've now checked that claim against the actual code (footprint.py, the feed writer, `_live_runs`) rather than taking it on faith.

**Where it spends vs saves:** ~0 extra tokens/compute per scan (one in-process footprint comparison over data already in hand) vs. saving a full rebuild-and-conflict-repair cycle (the thing #1676 exists to stop).

**Correction to the ticket's own "Files" list:** it names only `lib/ticket_pipeline.py`, `lib/ticket_queue.py` and "dashboard workshop feed." Tracing the actual data path from `ticket_queue.py`'s JSON to the screen, "dashboard workshop feed" is at minimum three files, not one: `dashboard/electron/main/queue.js` (passes the new `held` field through, currently drops anything not `queue`/`running`), `dashboard/src/lib/workshop_feed.js` (same — `EMPTY`/`readSources` only know `running`/`queue` today), and `dashboard/src/lib/next_step.js` (`buildNow`/`ticketStep` — this is the only place that decides a ticket's verb/section, and it has no concept of a footprint hold yet, so without this change a held ticket would still read as "Ready / next up" in the Now view, which would be actively wrong). I'm listing these explicitly below rather than leaving "workshop feed" vague.

**Leaves the owner more capable, not more passive:** the owner stops discovering conflicts after the fact in MR Review; the Workshop now states the real reason and the specific PR up front (north star 3).

## Decisions

None needed — PRD #1676 already recorded the pickup policy ("Main-red fixes and owner-answer work are never held… otherwise, overlap with a running build or an open PR holds"), and #1682's own "What to build"/acceptance criteria are concrete enough to implement directly. The one place I had to resolve ambiguity myself (see "cycle" test below) is an implementation detail, not a product choice, so it's noted inline rather than put to a vote.

**Note on an ambiguous break-it case:** #1682's own list includes "A ticket waiting on a PR that itself waits on this ticket's PR: a cycle is reported, never a silent deadlock." Stacking doesn't exist yet in this ticket's scope, so a PR can never literally "wait on" a ticket here — the only way this can arise concretely is a ticket's own in-flight PR (a review-findings/sent-back ticket's draft, or a freshly-claimed ticket's PR) overlapping itself, since overlap is symmetric. I'm treating that as the real case: **a ticket's own open PR (`pipeline/<repo>#<n>`, via `sandbox_orchestration._branch_for`) is always excluded from its own overlap check**, so it can never hold on itself. I did not find a scenario where two *other* nodes can mutually wait on each other within #1682's scope (running builds are never themselves re-checked once claimed, so no directed cycle can form), so no separate cycle-detection code is added beyond this self-exclusion — tested explicitly below.

## Tests (written first)

**From "How we'll try to break it":**
1. Two tickets picked in the same scan that overlap each other, with neither yet running/PR'd: both still go to dispatch as today (ordering/scan-lock is what prevents the double start — this ticket adds no ticket-vs-ready-ticket hold).
2. A ticket overlapping an open PR: the PR merges/closes between `_unclaimed_ready_tickets` reading the feed and the ticket actually starting — next scan re-reads the feed; if the PR's gone, the hold clears (test by rebuilding the feed without that PR between two calls).
3. A held ticket whose blocking PR is force-pushed to a different file set: feed `files` changes, overlap recomputed from scratch next scan, hold clears.
4. A ticket labelled `main-red`: never held even though its footprint overlaps every open PR.
5. A ticket labelled `owner-decisions`: never held, same as above.
6. The feed file missing: hold check for PR-overlap silently skips (logs why), ticket still dispatches if nothing else holds it — never held "on a guess."
7. The feed file stale (its repo's `prs.at` older than the staleness window): same — no hold, reason logged.
8. A ticket with no `## Files` section / only prose (`footprint.unknown == True`): not held, and flagged (logged + a `filesUnknown` marker carried through so the Workshop/queue row can show it).
9. A glob that matches everything (`**`): also `unknown` per footprint.py — not held, flagged, never treated as overlapping everything.
10. A running build on a *different* repo: never causes a hold (overlap is repo-scoped).
11. A ticket's own open PR (its pipeline branch) overlapping its own footprint: excluded, never holds itself (the "cycle" case above).
12. A main-red ticket that overlaps everything: confirms #4 under load (many PRs, all files touched).

**Misuse cases the section didn't spell out, that north star / ADR 0063 call for:**
13. Empty open-PR list for the repo (0 of 0 open PRs): no hold, not an error.
14. A PR in the feed with no `files` key at all (feed written before `files` existed, or a repo not using `--json files`): `pr_footprint` returns `unknown=True`; `overlap()` must not treat "unknown" as "overlaps nothing" *or* "overlaps everything" — assert it never holds a ticket against an unknown-footprint PR (mirrors #1677's own "unknown is not empty" rule).
15. Two running builds on the same repo, in two different `_live_runs()` entries, both with real footprints: a third ready ticket overlapping either one is held, naming the correct one (not conflated).
16. `_live_runs()` returns `None` (a machine unreadable): the running-build half of the check is skipped (never guesses at "nothing running"), matching the existing rule at `_live_runs()`'s own docstring; PR-overlap half still runs independently.
17. 500+ files on one PR (footprint.py already handles this per its own tests; confirm the pipeline-level loop doesn't choke or become O(n²) badly across many PRs/tickets in one scan — a repo with e.g. 60 open PRs and 20 ready tickets).
18. Concurrency: two scans (two Macs) read the feed at the same instant and both compute the same hold for the same ticket — idempotent, no double-write, no crash (there's nothing to "write" since this is computed fresh, but confirm `_LAST_HELD` as a module global is per-process and doesn't leak between repos/tests).
19. A stale claim / dead process shows up in `_live_runs()` for a ticket that's actually finished: out of scope for #1682 to fix (that's `_live_runs`'s own contract) — test only that a stale-but-reported running ticket still produces a *reason that names it*, never a bare "held, no reason."
20. `ticket_queue.current()`/`build_queue`-equivalent: a held ticket never appears in the dispatchable `queue` list (position), but does appear in the new `held` list, exactly once, with `reason` and `waitsFor`.
21. `next_step.js` `ticketStep`: a ticket present in `sources.held` is reported as `{owner:'nobody', section:'waiting', verb:"Waits for #N (same files)"}` — *not* `'Ready'`/`'next'` (the regression this ticket would otherwise introduce, since removing it from `queue` alone would make `ctx.queued.get(key)` miss and fall through to the `ready-for-agent` branch).
22. `next_step.js`: a ticket in both `held` and carrying the `hold`/`held` *label* (a person's pin) — the label wins (unrelated feature, must not be shadowed).
23. `queue.js`/`workshop_feed.js`: a missing/old `held` field in the Python JSON (back-compat with a cache written before this ticket) defaults to `[]`, never throws.

**Prior art reused for the harness itself:** `lib/tests/test_footprint.py`'s fixtures (`_ticket`, `repo`) for footprint inputs; `lib/tests/test_open_prs_conflicting.py`'s `_feed`/`_pr` helpers for feed fixtures; `lib/tests/test_ticket_pipeline.py`'s existing `_unclaimed_ready_tickets` monkeypatch style (fake `gh`, fake issues) for the pipeline-level tests; `dashboard/test/*.test.js`'s existing `buildNow`/`ticketStep` unit style for the JS tests (real collaborators faked at the same seams the codebase already fakes them at — e.g. a real `Footprint`/`overlap()` call against constructed ticket bodies and PR dicts, not a mocked overlap function, since mocking that would hide exactly the bug this ticket exists to catch).

## Task List

1. **`lib/ticket_pipeline.py`** — add `_held_for_overlap(repo, candidates, issues)`: for each candidate not labelled `main-red`/`owner-decisions`, compute its `footprint.ticket_footprint(body)`; skip (don't hold, log+flag) if `unknown`; read the repo's open PRs from `~/.claude/logs/github-feed.json` (new small helper `_feed_prs(repo)`, modeled on `purpose_metrics.conflicting_prs`'s read/staleness logic but returning the raw PR rows, not counts), excluding the candidate's own pipeline branch; check `footprint.overlap()` against each PR footprint and against each same-repo entry from `_live_runs()` (body pulled from the already-fetched `issues` list); return `(still_ready, held_rows)`.
2. Wire `_held_for_overlap` into `_unclaimed_ready_tickets`, right before `ready.sort(key=_order_key)`: split `ready` into dispatchable vs held, store held rows in a new module-level `_LAST_HELD: dict[str, list[dict]]` (twin of `_LAST_FACTS`), continue with the dispatchable subset.
3. Add tests (1–19 above) in `lib/tests/test_ticket_pipeline.py`, plus a new `lib/tests/test_pickup_hold.py` if `_held_for_overlap` warrants isolated unit tests separate from the full `_unclaimed_ready_tickets` integration tests.
4. **`lib/ticket_queue.py`** — add `current_held(repos)` reading `tp._LAST_HELD` (populated as a side effect of `current_queue()`'s `ready()` calls) into the same row shape as `build_queue` plus `reason`/`waitsFor`/`files`; wire into `current()` as `{"running":..., "queue":..., "held": current_held(...)}`.
5. Add/extend `lib/tests/test_ticket_queue.py` for test 20.
6. **`dashboard/electron/main/queue.js`** — pass through `r.held || []` in `getQueue()`'s parsed value (test 23).
7. **`dashboard/src/lib/workshop_feed.js`** — add `held: []` to `EMPTY`, read `open.queue?.held`/`queue.value.held` into `value.held` in `readSources` (test 23).
8. **`dashboard/src/lib/next_step.js`** — accept `held` in `buildNow`'s sources destructure, build a `Map<key, {reason, waitsFor}>`, pass as `ctx.heldForFiles`; in `ticketStep`, check it right after the existing label-`held` check and before the `queued` check, returning `step('nobody', 'Waits for #N (same files)', 'waiting', { waitsFor })` (tests 21, 22).
9. Extend `dashboard/test/*.test.jsx`/`.test.js` for `buildNow`/`ticketStep`/`workshop_feed`/`queue.js` (tests 21–23).
10. Render `waitsFor` as a link where the row/detail view already renders inline PR/ticket links (`WorkshopItem.jsx`'s existing `<a href={pr.url}>PR #{pr.number}</a>` pattern, `WorkshopItem.jsx:210`) — point it at the PR's `url` for a PR-kind hold, or an internal `itemTarget` nav for a build-kind hold.
11. Run the full Python + dashboard suites (not just the new tests) before calling this done, per the hand-merge rule already in effect.