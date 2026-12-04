# Plan: Workshop/MR Review never go blank, laptop reads the Mini's feed (marvin#1466)

## North-star fit

**Reuses, before adding anything:**
- `isPrimaryHost()` / `primaryHostTailscaleName()` (`dashboard/electron/main/device_identity.js`) — already the registry-driven "who is the GitHub producer" check (ADR 0032). This replaces any need to hardcode "the laptop."
- `createPeerCopies()` / `fetchCopyFrom()` (`dashboard/electron/main/peer_copy.js`, marvin#1223) — the exact "read my local stamped copy, and when it's stale *and I'm not the producer*, ask the producer's `GET /copy/<name>` once (60 s read-through cache)" mechanism already built and tested for `health-status`, `ticket-agent-proposals`, `dispatch-state`, `boards-registry`.
- `GET /copy/<name>` (`dashboard/webhook-server/copy_route.js`) — already Tailscale/loopback-gated, read-only, JSON-object-only. Adding `github-feed` to its `COPY_NAMES`/`COPY_PATHS` is a 2-line extension of a mechanism already carrying comparably sensitive data (`boards-registry`, `ticket-agent-proposals`) — not a new trust boundary.
- `readStamped()` / `fromData()` (`dashboard/electron/main/stamped.js`) — the age/staleness envelope parser. `github-feed.json` already has `host` and `alive_at`, so it parses today with no writer changes; `defaultToleranceS` lets me pass the ticket's 5-minute bar without touching the box's existing 10-minute `STALE_MS`.
- `createFeedSource()` / `feedStatus()` / `isPullOnlyNode()` (`dashboard/electron/main/github_feed.js`, marvin#954) — the box's existing feed-only read path stays untouched; its entry-parsing (`entry()`, `LIGHT`, shape validation) is factored out and reused by the new laptop path instead of being duplicated.
- `github_state.js`'s per-repo memory-first/backoff `get()` — already the "answer from last-known value, never throw past a warm cache" mechanism for direct `gh` reads; the laptop's gh-fallback reuses it unchanged.
- `saved_state.js`'s `readSaved`/`writeSaved` (marvin#236/#417) — already used by Workshop's `workshop_feed.js` (`loadSaved`/`save`) to survive an app relaunch. **Gap found:** MrReview's `OpenPrs` list has no equivalent — it only persists in the main process's in-memory `githubState`, which is lost on app relaunch. This plan closes that gap by reusing the same `saved_state.js` helpers MrReview already imports for collapse state.
- `pr_fetch_status.js`'s `prFetchBanner`/`miniBanner` (marvin#422, marvin#954) — extended with one more banner shape instead of a parallel implementation.
- `ticket_pipeline.py`'s gh-gate-pause handling (marvin#1458, PR #1459, merged the same day as this incident) — same root cause (gh-gate exit 75 on a burst cooldown), same "say why, never report empty" response shape; I'm matching its established vocabulary ("GitHub paused") rather than inventing new wording.

**Why this is the simplest sufficient approach:** every piece of infrastructure the ticket needs (producer detection, peer-copy fetch-with-fallback, a secured HTTP read route, stale-copy envelope math, last-good persistence) already exists and is unit-tested; the work is wiring, not invention. The alternative (a bespoke SSH-copy-cron for the laptop, mirroring `config/mac-mini-2012/marvin-observer-feed.sh`) would duplicate `peer_copy.js`'s job with new credentials and a new launchd timer — rejected as needless new infra for a Mac that already has full Tailscale+webhook trust.

**Where it spends/saves:** spends ~1 HTTP GET per 60 s (cached) to the Mini when the laptop is dashboard-open, in place of today's full `gh pr list` + board reads per repo per safety-refresh window — this is the 5x-call-cut direction of marvin#1463, taken one slice further without touching ticket-queue reads (out of scope here; marvin#1458/#1459 already fixed that path's "paused ≠ empty" bug separately).

**Machine:** no machine placement decision — this is dashboard (Electron) code that runs identically wherever the dashboard is open; the behavior is selected at runtime by `isPrimaryHost()`/`isPullOnlyNode()`, not by which machine builds it.

**User impact:** strictly more capable/informed — the owner stops losing visibility into real work queued on GitHub during a rate-limit blip, and stops being told "nothing here" when the truth is "can't check right now."

## Root cause (why this failed twice as "regressed" / "must-fix")

The two likely failure modes to explicitly avoid, now that the architecture is mapped:
1. **Conflating `pullOnly` with "uses a feed."** The box (`pullOnly`) and the laptop (full credential, not the producer) must stay on two different flags. `pullOnly` continues to gate *writes* (`feedOnlyGh`, `assertActsHere`, `canMergeHere`) and the check-watch skip — none of that changes for the laptop. Only a new `isHub = isPrimaryHost()` flag selects which *read* path (`createFeedSource` for the box, the new peer-feed path for the laptop, direct `gh` for the hub itself) is used.
2. **No persisted last-good state for MrReview.** Workshop already survives a relaunch via `workshop_feed.js`'s `loadSaved`/`save`; MrReview's `OpenPrs` does not. Without closing that gap, "never go blank" is only true within one running app session, not across the cold-start-during-a-pause scenario Gil actually hit (2026-12-01 10:12).

## Tests to write first

Per `docs/north-stars.md`'s "tests try to break it" and the ticket's own attack list, plus the gaps found above. Mocks are only used where the real collaborator can't be driven in-process (e.g., the real GitHub API); everywhere the real gate/file format can be exercised directly, it is.

**A. `dashboard/webhook-server/copy_route.test.js` (extend existing)**
1. `GET /copy/github-feed` from a Tailscale/loopback address returns the feed file's JSON as-is.
2. From a non-Tailscale address → 403, same as the other four names (prove no new trust hole opened).
3. File missing → 404 `"not here yet"`; file present but not a JSON object (e.g. `[]`, truncated) → 502, never echoes raw text; oversized (>2 MB) → 413. (Reuses the existing `copyRoute` test matrix verbatim for the new name.)

**B. `dashboard/test/github_feed.test.js` (extend) — the new peer-feed path, pure functions**
4. `peerCopies.read('github-feed', FEED_PATH, {defaultToleranceS: 300})` returns the **local** copy untouched when it's within 5 min and this machine isn't the producer (0 network calls — assert the injected `fetchCopy` is never invoked).
5. Local copy older than 5 min, producer reachable and its copy fresher → returns the producer's copy, labelled `from: 'producer'`.
6. Local copy older than 5 min, producer unreachable (fetch returns `null`/times out) → returns the local copy anyway, flagged `producerUnreachable: true` (so the caller knows to fall back to direct `gh`, not to trust a decade-old file).
7. No local file at all (laptop's first-ever read, no prior copy) and `isProducer()` false → same "ask the producer" path, not a crash.
8. A repo present in the feed's `repos` map but malformed (`prs.value` not an array, `board.value` missing `issues`/`prs`) fails *that repo alone* with a named `FeedError`, same contract as the existing box test ("a repo the Mini does not carry fails alone").
9. `isPrimaryHost()` true (this *is* the Mini) → the peer-feed path is never constructed; `githubFeed`/`peerFeed` are both null and the hub reads GitHub directly, unchanged from today (regression guard for the box AND the hub itself).

**C. `dashboard/electron/main/index.js`-level behavior (new test file, e.g. `dashboard/test/laptop_feed_fallback.test.js`, following the existing `src.match(...)` source-assertion style already used in `github_feed.test.js` plus an injectable-fetch unit test of the new `fetchOpenPrsWithFeedFallback`-equivalent function, exported for testing like `fetchOpenPrsFromMini`'s siblings)**
10. Feed fresh for every registered repo → **zero** calls to the injected direct-`gh` function (the literal "0 direct PR or board list calls" AC — asserted by call-count on the mock, not by grepping the real `gh-calls.jsonl`).
11. Feed stale (local **and** producer copy both past 5 min, or producer unreachable) → exactly **one** direct read per affected repo, and the result carries a label distinguishing "direct fallback" from "fresh feed" (so the banner text differs).
12. A gh-gate pause on the fallback call itself (direct `gh` exits 75, stderr `"API rate limit: interactive call deferred, cooldown until HH:MM (burst)"` — the real `bin/gh` message format) is caught the same way `github_state.js.get()` already catches any direct-read failure: last known value if one exists, else a named, non-empty error — never an uncaught rejection that bubbles to `prs === null`/"Failed to load MRs."
13. `canMergeHere`/`assertActsHere`/`startPrCheckWatch` behavior for the laptop is byte-identical before and after this change (source-assertion regression guard, same style as the existing "`pullOnly` wiring" tests) — proves write/merge/check-watch paths were never touched by the read-path refactor.

**D. `dashboard/src/lib/pr_fetch_status.js` (extend `pr_fetch_status.test.js`)**
14. A fetch status whose cause is a gh-gate cooldown (matched the same way `plainCause` already matches `/cooling down/i`) and which *does* have a `lastGoodAt` produces a banner containing "GitHub paused" and the `HH:MM` the last good read happened — the literal AC#1 wording — distinct from the existing "GitHub rate limit"/"sign-in expired" causes which have no last-good data.
15. The laptop's fallback-labelled source (`from: 'peer'`, state `stale`/`missing`) gets wording that never claims "sign in" and never claims ADR 0069 ("this machine reads GitHub only through the Mini") — that sentence is true only for the box, never for a Mac with its own credential; a regression that reused `miniBanner` verbatim for the laptop would say something false.

**E. Renderer — MrReview's cold-start persistence gap (new `dashboard/test/mr_open_prs_saved_state.test.js` or extend `MrReview`-adjacent tests)**
16. On mount, with nothing yet returned by `window.api.mr.list()`/`listStatus()` but a prior `writeSaved(localStorage, <key>, lastGoodList)` present (simulating "app was just relaunched, last session had PRs"), the list renders the saved PRs immediately, not `"Loading…"` and never the empty-list `EmptyState`.
17. A genuinely fresh install (no saved key, `window.api.mr.list()` rejects/returns errors with `lastGoodAt: null`) shows the "can't reach GitHub yet" wording, never `EmptyState`'s "No MRs waiting on you" (the ticket's explicit "fresh install" attack).
18. A later successful read overwrites the saved snapshot (`writeSaved` called with the new list) so a *second* relaunch shows the newer data, not the stale one from step 16.

**F. Misuse not explicitly named in the ticket but implied by "tests try to break it"**
19. Concurrency: two `fetchOpenPrsWithFeedFallback` calls in flight for the same repo at once (e.g., a manual refresh click during the 120 s safety poll) never issue two direct `gh` calls for the same repo — reuses `github_state.js`'s existing in-flight de-dup (`reading`/`pending` map), asserted by call count.
20. Stale state: the laptop's local file (if one ever exists from a previous run) shows an `alive_at` far in the future (clock skew) — reuses `stamped.js`'s existing `future`/never-negative-age handling; assert it's still treated as unusably stale rather than "very fresh."
21. Wrong permissions / unreadable local copy (e.g., a `0600` file owned by another user after a `chown` mistake, or a directory where a file is expected) → `readStamped` already returns `missing`, confirmed not to throw past that boundary into the IPC handler.
22. A person's mistake: `MARVIN_PULL_ONLY=1` set on the laptop by hand (debugging leftover) — the box's feed-only path and refusal messaging take over exactly as it does for the real box today (no special-casing needed, but add one test proving the override composes correctly with the new `isHub` flag rather than silently no-op'ing).

## Decisions
<!-- marvin:decisions -->
### banner-wording: Does "GitHub paused, showing data from HH:MM" replace the existing banner wording everywhere, or apply only to the gh-gate-cooldown cause?
- [ ] A: New wording only for the specific cause this ticket is about (gh-gate cooldown on a direct read, box or laptop fallback); the existing "Couldn't reach GitHub (…)", "The Mini isn't answering: …", and "showing the last known list, as of …" wording stays as-is for every other cause (auth expired, network down, Mini feed missing)
- [ ] B: Unify all "last good data shown" banners (Workshop's stale line, Review's `FetchBanner`, the box's `miniBanner`) onto one consistent phrasing pattern across every cause, closest to "GitHub paused, showing data from HH:MM," as part of this ticket

### peer-feed-route: Serve the laptop's feed read over the existing `/copy/<name>` HTTP route (marvin#1223, Tailscale-gated, no new credential) rather than a per-machine SSH-copy-cron script like the box's
- [ ] A: Use `/copy/github-feed` (recommended — reuses `peer_copy.js`/`stamped.js`/`copy_route.js` as-is, no new infra, same trust boundary already covers `boards-registry`)
- [ ] B: Build a laptop-specific SSH pull script modeled on `config/mac-mini-2012/marvin-observer-feed.sh`, with its own launchd timer and credential scoping

## Task List

1. **`copy_route.js`**: add `'github-feed'` to `COPY_NAMES` and `COPY_PATHS` (pointing at `FEED_PATH` from `github_feed.js`). Extend `copy_route.test.js` with tests A1–A3.
2. **`github_feed.js`**: factor the existing per-repo shape-validation/entry logic out of `createFeedSource()` into a small shared helper (e.g. `parseFeedEntry`), so it can be reused without duplication; add `createPeerFeedSource({ peerCopies, now, toleranceS = 300 })` built on `peerCopies.read('github-feed', FEED_PATH, { defaultToleranceS: toleranceS })`, exposing the same `openPrs(repo, {light})` / `board(repo)` / `readAt(repo)` / `status()` surface as `createFeedSource()`. Add tests B4–B9.
3. **`index.js`**: introduce `const isHub = isPrimaryHost()` alongside the existing `pullOnly`. Keep `githubFeed = pullOnly ? createFeedSource() : null` (box, unchanged). Add `const peerFeed = (!isHub && !pullOnly) ? createPeerFeedSource({ peerCopies, toleranceS: 300 }) : null`. In `fetchOpenPrs`/`getBoardData`, branch: `githubFeed` → existing box path (unchanged); `peerFeed` → new fallback function that tries the peer feed per repo, falls back to the existing direct `githubState.get(...)` read for any repo that throws, and labels `prFetch.source` as `{from: 'peer', state, fallback: true/false}`; neither → existing hub direct-read path (unchanged). Explicitly do **not** touch `ghOut`, `canMergeHere`, `assertActsHere`, or the `if (pullOnly) return` guard in `startPrCheckWatch`. Add tests C10–C13, F19, F22.
4. **`pr_fetch_status.js`**: add a banner branch for `source.from === 'peer'` (distinct wording from `miniBanner`'s ADR-0069 framing — never implies "no credential" or "sign in only through the Mini," since the laptop has its own credential and a real fallback). Thread the gh-gate-cooldown cause through to produce the "GitHub paused, showing data from HH:MM" text per the Decisions answer above. Add tests D14–D15.
5. **MrReview (`dashboard/src/components/MrReview.jsx`)**: persist the Open PR list to `localStorage` via `readSaved`/`writeSaved` from `saved_state.js` (same pattern as `COLLAPSED_KEY`, and the same shape Workshop's `workshop_feed.js` already uses), read it on mount as the initial `prs` state instead of `null`/"Loading…", and overwrite it on every successful `window.api.mr.list()` resolution. Update the empty/loading branches so a fresh install (no saved key) still shows "can't reach GitHub yet" rather than `EmptyState`. Add tests E16–E18.
6. **`stamped.js`/`peer_copy.js`**: no code changes expected (confirmed compatible with today's `github-feed.json` shape); add a regression test only if B4–B9 surface a real incompatibility.
7. Full dashboard test suite (`npm test` under `dashboard/`) plus the existing `github_feed.test.js`/`copy_route.test.js`/`pr_fetch_status.test.js` suites green before marking this ready for review, per "Full suites before a hand-merge."