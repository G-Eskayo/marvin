## North-star fit

**Reuses:** the whole architecture this ticket needs already exists and is already proven in production for this exact Mini↔laptop pair:
- `github_feed.js`'s `createFeedSource`/`isPullOnlyNode`/`feedStatus` (box's feed-only read path, `electron/main/index.js:195-301`) — the entry/openPrs/board extraction logic is pure and reusable once separated from its file-read caching.
- `peer_copy.js`'s `createPeerCopies().read(name, localPath, {defaultToleranceS})` + `webhook-server/copy_route.js`'s `GET /copy/<name>` (marvin#1223) — the *exact* mechanism already moving `health-status.json`/`ticket-agent-proposals.json`/`dispatch-state.json`/`boards/registry.json` from the Mini to this laptop today, tolerance-checked, Tailscale-gated, "newer of local-vs-producer" already solved, and already tested with "no local file at all" (`peer_copy.test.js`: *"no file here and the producer answers"*).
- `createGithubState`'s in-memory last-good-value-on-failure (`github_state.js`) and `pr_fetch_status.js`'s `prFetchBanner`/`miniBanner` + `WorkshopTab.jsx`'s saved-state-first `readSources`/`loadSaved` (`workshop_feed.js`) — these **already implement acceptance criterion 1** for the pull-only box and largely for the direct-read path (last-good value kept on failure, "Can't read X: showing the last known list, as of HH:MM", "nothing saved from an earlier read yet"). The 2026-12-01 incident Gil reported was the laptop making *direct* calls at all (criterion 2), not a gap in criterion 1's banners — confirmed by reading `MrReview.jsx:799-808`, `WorkshopTab.jsx:244-266`, `mr_repos.js:29-38` (per-repo try/catch, never throws to the caller).

**Simplest sufficient approach:** add one more name (`github-feed`) to the existing `/copy/` allow-list and reuse `createPeerCopies().read()` exactly as Health already does — no new SSH key, no new launchd/systemd job, no new credential. The box's separate scp-based copy (`config/mac-mini-2012/marvin-observer-feed.sh`) stays untouched; it exists only because the box has no GitHub credential at all (ADR 0069) and may run with no Electron process. The laptop has neither constraint, so the lighter, already-running, on-demand HTTP path is the correct fit, not a second instance of the box's heavier mechanism. This is flagged as a Decision below since the ticket's wording names `createFeedSource` and the box's precedent, and a wrong design choice is exactly what sank #1238 three times.

**Resource cost:** spends nothing new at idle (reuses an existing endpoint + existing 60 s read-through cache); saves GitHub calls (north star 1) by cutting the laptop's PR-list/board calls to zero when the Mini's feed is fresh, falling back to today's existing direct-call path only when it isn't. Runs the extra read-through entirely inside the already-running Electron main process on the laptop — no new always-on service (north star 5).

**User impact:** leaves Gil **more capable, not more passive** — Workshop/Review keep working (and keep being truthful about their own staleness) when GitHub itself is rate-limiting MARVIN, instead of him having to notice an empty screen and ask whether the Mini is down.

## Files read

`dashboard/electron/main/github_feed.js`, `index.js` (relevant sections), `github_state.js`, `mr_repos.js`, `peer_copy.js`, `stamped.js`, `device_identity.js`; `dashboard/webhook-server/copy_route.js`, `refresh_relay.js`, `index.js` (change-watch section); `dashboard/src/lib/pr_fetch_status.js`, `workshop_feed.js`, `saved_state.js`; `dashboard/src/components/MrReview.jsx`, `WorkshopTab.jsx`; `config/mac-mini-2012/marvin-observer-feed.sh`; `CONTEXT.md` (Stamped copies section); issues #1466, #1238, #1463 (full history incl. failed-build findings).

## Decisions

<!-- marvin:decisions -->
### feed-transport: How does the laptop get the Mini's `github-feed.json`?
- [ ] A: On-demand HTTP, reusing the existing peer-copy mechanism — add `github-feed` as a 5th name to `webhook-server/copy_route.js`'s `COPY_NAMES`/`COPY_PATHS` (today: health-status, ticket-agent-proposals, dispatch-state, boards-registry) and call it via `electron/main/peer_copy.js`'s `createPeerCopies().read()`, already wired into `index.js` as `peerCopies`. No local file on the laptop at all; no new scheduled job.
- [ ] B: A new periodic file copy, matching the box's own mechanism — a new script + launchd plist (paralleling `config/mac-mini-2012/marvin-observer-feed.sh`'s SSH/scp copy on a timer) that writes `~/.claude/logs/github-feed.json` on the laptop, then an unmodified `createFeedSource()` read from that path exactly as the box does today.

## Tests (written first)

Per **How we'll try to break it** plus the usual misuse sweep. Reusing `peer_copy.test.js`'s and `github_feed.test.js`'s existing fixture/mocking conventions.

1. **`dashboard/test/github_feed.test.js` (extend):** the PR/board entry-extraction logic, once pulled out of `createFeedSource`'s file-reading closure into a pure function taking a feed object directly, behaves identically for a feed object handed to it in-memory as it does today for one read from disk — same `FeedError`s for a missing repo, an unreadable PR array, an unreadable board shape. (Pure regression check that the refactor changed nothing observable; existing tests for `createFeedSource` itself must keep passing unmodified.)
2. **`dashboard/test/copy_route.test.js` (extend, if it exists, else add minimal case to an existing webhook-server test):** `GET /copy/github-feed` serves `~/.claude/logs/github-feed.json` under the same rules as the other four names — non-Tailscale/non-loopback caller gets 403, non-GET gets 405, missing file gets 404, non-JSON-object content gets 502 with no echoed text, oversized file gets 413.
3. **New `dashboard/test/github_feed_hybrid.test.js` (or extend `peer_copy.test.js`) covering the laptop's read path:**
   - Feed fresh (within 5 min) and Mini reachable → PR list and board come from the feed; the injected direct-`gh` stub is **never called** (proxy for "0 direct calls," matching the acceptance bullet).
   - Feed stale (older than 5 min) → exactly one direct read per repo through the existing `githubState`-backed path, and the result is labelled as a direct/fallback read (not silently indistinguishable from a feed read).
   - Mini unreachable (peer fetch returns null) → same direct fallback, labelled "Mini unreachable," not conflated with "GitHub itself is down."
   - A specific repo missing from an otherwise-fresh feed → that one repo falls back to a direct read while the rest still come from the feed (no repo silently drops off the list).
   - The direct-read fallback itself refuses (GitHub rate-limited, network down, `gh` exit 75) → last-good value for that repo is kept (via `github_state.js`, unchanged), never an empty slot.
   - No feed and no last-good direct value yet (fresh install/fresh process) → distinct "can't reach GitHub yet" state, not "0 PRs."
   - A burst of concurrent `fetchOpenPrs`/`getBoardData`/light-list calls inside the 60 s peer-copy cache window → exactly one `/copy/github-feed` HTTP call (reuses `peer_copy.js`'s existing read-through cache, already tested).
   - The feed file exists but is malformed JSON / not an object / `repos` not an object → treated as "stale/missing," not a crash (same contract `readFeed` already guarantees for the box).
   - This machine *is* the Mini (primary host) or *is* the pull-only box → hybrid path never engages; behavior is provably unchanged from today (regression guard on the existing two branches).
4. **`dashboard/test/pr_fetch_status.test.js` (extend):** the new hybrid states render a banner distinct from the existing `miniBanner` (fresh-via-feed: quiet info line; stale/unreachable-fell-back-to-direct: amber, names it as a direct read; nothing anywhere yet: red, "can't reach GitHub yet" wording) — and the existing box (`source.from === 'mini'`) and plain-direct (`source` null) cases are provably unchanged (snapshot/regression).
5. **`dashboard/test/mr_repos.test.js` (regression):** `listOpenPrsAcrossRepos` itself needs no change — confirm the hybrid per-repo callback (feed-or-direct) composes with it exactly as the existing pure-direct and pure-feed callbacks already do, one project's outage still never hides another's.
6. **WorkshopTab/`workshop_feed.test`-equivalent:** feed-sourced PR data flowing through `readSources`/`saved_state.js` still gets the existing "last known list, as of HH:MM" / "nothing saved yet" treatment unchanged (regression — this is where criterion 1 already lives; just confirm the new source doesn't bypass it).
7. **Misuse sweep not explicitly in the ticket:** `peer_copy.js`'s already-tested cases (hostile/malformed reply, array instead of object, producer's copy older than stale local — N/A here since no local file, concurrent reads) carry over for free since `github-feed` goes through the same `read()`; explicitly re-run `it.each` malformed-reply cases against the `github-feed` name too, not just `health-status`.

## Task List

1. Pick **feed-transport** (Decision above); this plan proceeds assuming A, flag if B is chosen so step 4/6 change.
2. `dashboard/electron/main/github_feed.js`: extract the pure entry/openPrs/board-extraction logic out of `createFeedSource`'s closure into standalone functions operating on a feed object; make `createFeedSource` a thin wrapper over them (box's behavior byte-for-byte unchanged, test 1 proves it).
3. `dashboard/webhook-server/copy_route.js`: add `github-feed` → `~/.claude/logs/github-feed.json` to `COPY_NAMES`/`COPY_PATHS` (test 2).
4. `dashboard/electron/main/index.js`: add `hybridFeed = !pullOnly && !isPrimaryHost()`; build the per-repo feed-or-direct callback (feed entry if fresh and present, else the existing direct `ghListOpenPrs`/`githubState` path) for both `fetchOpenPrs` and `getBoardData`; thread through `peerCopies.read('github-feed', FEED_PATH, { defaultToleranceS: 300 })` once per call, cached by `peer_copy.js`'s existing 60 s window (test 3, 5, 7).
5. Extend `prFetch`'s status shape with the new source states (fresh-via-feed / stale-fell-back / unreachable-fell-back) so the renderer can tell them apart.
6. `dashboard/src/lib/pr_fetch_status.js`: add the hybrid banner states alongside the existing `miniBanner` (test 4).
7. Confirm `WorkshopTab.jsx`/`workshop_feed.js` need no code change — the hybrid source flows through the same `readSources`/saved-state path already (test 6); if a gap turns up, fix there rather than adding a parallel mechanism.
8. `CONTEXT.md`'s "Stamped copies" section: add `github-feed.json` as the fifth name in the enumerated list, and note the new non-producer/non-pull-only ("hybrid") read role next to the existing pull-only description.
9. Run the full test suite (dashboard + Python) before marking done, per the merge-gate/hand-merge rule.
10. Verify live on the laptop with `gh-calls.jsonl`: Mini feed fresh → 0 direct PR/board calls from this process; stop the Mini (or force staleness) → exactly the expected per-repo direct fallback, labelled in the UI.