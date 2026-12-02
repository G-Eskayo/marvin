## North-star fit

**Reuses, before adding anything new:**
- `lib/stamped.py` / `dashboard/electron/main/stamped.js` (marvin#1223) — the envelope (`host`, `hardware_uuid`, `generated_at`, `alive_at`, `tolerance_s`) that already makes a copy say its own age and never pass as current when it isn't.
- `dashboard/electron/main/github_feed.js` + `dashboard/webhook-server/github_feed_writer.js` (marvin#954) — an event-driven (triggered by `gh_watch.js`'s existing ~20s ETag change-detector, never a new timer), coalesced, single-writer cache of every registered repo's open PRs and board (issues) data. **This already does exactly what the ticket asks for** — it's just wired to feed only the pull-only Linux box (`isPullOnlyNode`/`pullOnly` gate in `dashboard/electron/main/index.js:199-202`), not every Mac. The real gap #1463 closes is that gate, not new infrastructure.
- `dashboard/webhook-server/copy_route.js` + `dashboard/electron/main/peer_copy.js` (marvin#1223) — the GET `/copy/<name>` read-through mechanism a standby Mac already uses for `health-status`, `ticket-agent-proposals`, `dispatch-state`, `boards-registry`. Adding a fifth name (`github-feed`) is a one-line extension of `COPY_NAMES`/`COPY_PATHS`, not a new mechanism.
- `lib/ticket_pipeline.py::_open_issues()` — already the single chokepoint every Python caller funnels through: `ticket_queue.build_queue`/`current_queue` and `rework_status.collect()` both call `tp._open_issues(r)` / `tp._unclaimed_ready_tickets(r)` directly (confirmed by reading both files). Fixing this one function fixes ticket_queue, rework_status, the ticket scan, and the laptop's standby scan (`scanner_role.should_scan()`, marvin#458) for free — no changes needed in those three files at all. This is the compounding-leverage move the ticket is asking for.
- `lib/scanner_role.py`'s primary/standby pattern (marvin#458) — reused by name in the ticket's own "how we'll try to break it" ("the standby takes over the reads, marvin#458"), for who self-fetches when the producer is down.
- `bin/gh`'s existing `_State`/`gh-gate.json` lock-protected read-modify-write and `_log()` — the per-caller budget is a small addition to state already tracked there, not a new store.
- `lib/github_usage.py` — already aggregates per-caller call counts per hour from `gh-calls.jsonl` for the Metrics tab; the new budget flag rides on data it already parses.

**Why this is the simplest sufficient approach:** the infra for "one producer, stamped copies, peer-read with graceful fallback" was already built and proven for four other files (#1223) and for PR/board data specifically on one machine (#954). Generalizing an existing, tested pattern to more readers is far simpler and lower-risk than inventing a new caching layer — and matches why the measured bottleneck exists: the mechanism exists, it just isn't connected to the callers that are actually bursting (`pullOnly` gate, and three Python scripts each calling `gh` on their own).

**Where it spends vs. saves:** spends a small amount of local disk I/O (one shared JSON file per Mac, already written) and one short-TTL coalescing lock per repo on a cache-miss; saves the bulk of the ~2,750 calls/30 min (dashboard reads, ticket_queue, rework_status, standby scans) by replacing N independent `gh` calls with 1 read of a file that's already current.

**Phone-OS / capability test:** this is pure infrastructure — no behavior change a person would feel except "MARVIN doesn't stall for an hour when GitHub throttles it." Nothing here trades the user's agency for automation; it only makes already-automated reads cheaper. North star 1 (fewer calls, same information) and north star 5 (no machine overloaded by its own GitHub polling) both apply directly, as the ticket states.

**Prior attempt:** no PR exists for #1463 (checked `gh pr list --search 1463`, and this worktree's branch is at origin/main tip with no leftover commits) — the earlier attempt's code never landed, and its only trace is the issue comment ("code review found must-fix issues," no specifics). There is nothing to learn from beyond: keep this attempt's change surface small and reuse-heavy, since a large rewrite is the likeliest way to fail review again.

## Scope boundaries (explicit, to avoid repeating the previous failure)

**In scope** (directly named in "What to build" + the measured breakdown):
- Shared GitHub issue/PR state, generalized from the pull-only-box-only feed to every Mac, consumed by: the dashboard app (both Macs), `ticket_pipeline._open_issues` (→ ticket_queue, rework_status, standby scan transitively).
- Per-caller call budget accounting in `bin/gh`.
- The standby-reads-once-not-a-stampede fallback (marvin#458-style) when the producer is unreachable.

**Out of scope for this PR** (named but not committed to, to keep the diff reviewable):
- `dashboard-webhook`'s own ~135 calls + `gh api` content reads — these are the producer's intrinsic cost of being the one caller that talks to GitHub (ETag 304s are already nearly free); not a duplication to remove.
- Redirecting `lib/owner_decisions.py`'s hourly GraphQL PR/comment scan onto the shared feed — the feed doesn't carry comments, and GraphQL point cost isn't part of the REST `gh issue/pr list` volume this ticket measured. Left as a follow-up.
- Changing how the laptop's own `dashboard-webhook`/`gh_watch.js` decides to run its own change-detector loop at all (vs. being told by a primary/standby role) — the fix below gets the "no stampede" property from the *reader* side (one coalesced self-fetch per Mac) without touching that long-running Node service's own trigger logic, which is riskier to touch and not required to hit the ticket's measured target.

## Design

1. **`github-feed.json` becomes the one shared source of issue/PR data on every Mac**, not just for the pull-only box:
   - `dashboard/electron/main/github_feed_writer.js`'s output is additionally stamped with the standard envelope's `generated_at`/`hardware_uuid`/`tolerance_s` (flat keys alongside its existing `host`/`alive_at`/`repos` shape — additive, so existing readers of the unstamped shape are untouched, per `stamped.py`'s own design rationale).
   - `dashboard/webhook-server/copy_route.js`: add `'github-feed': FEED_PATH` to `COPY_NAMES`/`COPY_PATHS` (reuses the existing allow-list/size/JSON-object checks as-is).
   - `dashboard/electron/main/index.js:199-202`: replace the `pullOnly`-only gate with "am I the producer" (new `isPrimaryHost()`-based check, already imported elsewhere via `device_identity.js`). The producer Mac reads its own local feed (already kept current by the existing event-driven writer) instead of calling `gh` fresh on every board/PR-list read; a non-producer Mac tries its local feed (if within tolerance), then the producer's `/copy/github-feed` (reusing `peer_copy.js`'s `createPeerCopies`/`fetchCopyFrom`), then — only if both are stale/unreachable — does one direct `gh` read per repo per kind, itself, and writes it into its own local `github-feed.json` (short `tolerance_s`, e.g. 60s) so every other reader on that Mac in that window hits the just-written cache, not GitHub again. A per-repo file lock (same `fcntl` single-flight idiom `bin/gh` already uses for its background slots) coalesces concurrent callers into one real fetch.
   - A new `lib/github_feed.py` is the Python twin of `github_feed.js`'s `readFeed`/`feedStatus`/`createFeedSource`, plus the same three-tier read (local → peer `/copy/github-feed` over `urllib.request` → coalesced self-fetch) used by `_open_issues`.

2. **`lib/ticket_pipeline.py::_open_issues()`** tries `github_feed.open_issues(repo)` first; on a miss/stale/unreadable result it falls back to today's direct `gh issue list` exactly as now (including the existing #1458 "queue unknown, don't say empty" and retry/backoff behavior, untouched). `ticket_queue.py`'s separate `_fetch_open` (today a second, differently-shaped direct `gh issue list` call) is replaced with a call through the same `_open_issues`/feed path, cut to the fields it needs — one fewer independent call site.

3. **Per-caller call budget in `bin/gh`**: `_State`'s `gh-gate.json` gains a rolling 60-second ring of `(t, caller)` for background calls (bounded, pruned each call — same file/lock already used for cooldown state). On each call, compute this caller's share of that window's total; when a caller is clearly over its share (see Decisions below for the exact ceiling), `_log()`'s row carries `"over_budget": caller`. No call is refused for this — it's observability only, per "the log names any caller," distinct from the existing cooldown/defer mechanism which already throttles. `lib/github_usage.py`'s existing per-caller aggregation (already read by Health/Metrics) is extended to surface a caller that's repeatedly over budget as a Health row, reusing its existing `_add_call`/`callers` structure rather than a new store.

4. Primary/standby reuse (marvin#458): the "producer" for `github-feed` is the same registry-based primary (`kind: "desktop"`, matching `device_identity.js`'s `isPrimaryHost`) `scanner_role.py` already uses conceptually for the ticket scan — no new role concept, just the existing one applied to feed-production-vs-consumption.

## Tests to write first

Mapped to the ticket's "How we'll try to break it" plus misuse the section didn't spell out:

1. **30-minute measurement regression**: a test fixture replaying a `gh-calls.jsonl`-shaped log of today's call pattern against the new code path (fakes for `gh`, counting invocations) asserts the number of simulated direct `gh` calls for a fixed scenario (N dashboard reads + N ticket_queue polls + N rework_status polls, same repo, within one tolerance window) drops to 1, not N×3.
2. **Shared state stale or missing → one direct read, logged, not a stampede** (explicit AC): concurrent callers (threads/processes) against a missing/expired local feed all resolve to exactly one real fetch, and the fallback is logged by name.
3. **Producer Mac offline → standby takes over the reads, other callers don't each poll**: `/copy/github-feed` unreachable (connection refused / timeout) → self-fetch fallback, still coalesced across this Mac's own callers.
4. **Dashboard still shows a new PR/ticket within 1 min via webhook, within 5 min without one** (explicit AC): the producer's own event-driven writer path is untouched, so this is a non-regression test against `createGithubFeedWriter`'s existing coalescing, re-asserted after the gating change.
5. **Bad/empty/huge/malformed input**: `github-feed.json` that is missing, truncated, not JSON, a JSON array, over the existing `copy_route.js` size cap, or has only the old unstamped shape (legacy-reader path from `stamped.py`'s own fixtures) — each resolves to "missing/stale," never a crash, matching `stamped.py`'s documented "never throws" contract.
6. **Each dependency failing**: GitHub itself refusing (the existing `bin/gh` cooldown/defer path, unchanged) while the feed is otherwise fresh — reader must use the still-fresh feed and never trip the self-fetch fallback; conversely feed AND GitHub both down → the existing #1458 "queue unknown" behavior, not "empty."
7. **Repeats and concurrency**: two scanners (primary + standby) racing to self-fetch when both see the producer as stale at once — exactly one real `gh` call per repo per Mac, verified via the same file-lock idiom's existing tests for `bin/gh`'s background slots.
8. **Wrong permissions / wrong machine**: a pull-only node's existing `feedOnlyGh`/`assertActsHere` refusal path (ADR 0069) must be unaffected — add a regression test that the gate generalization doesn't change pull-only behavior at all (it should be a strict superset: pull-only was already "never producer," which the new `isPrimaryHost()`-based check already implies).
9. **Stale state**: a feed whose `generated_at` is in the future (clock skew) — `stamped.py`'s existing `future` handling must still flag it, not treat it as fresher.
10. **A person's mistakes**: hand-editing/deleting `~/.claude/logs/github-feed.json` while a scan is mid-read — temp-file-and-rename (already how `github_feed_writer.js`'s `atomicWrite` and `stamped.write` both work) means a reader sees the old file or the new one, never a half-write; add a test asserting this for the Python writer path added here.
11. **`bin/gh` per-caller budget**: one caller making most of a minute's calls while others make few → only the over-share caller is flagged; a quiet minute (all callers low volume) flags nobody; the flag never turns into a refusal (existing `decide()` cooldown logic is untouched and still the only thing that can defer/refuse).
12. **Outward-facing surface check**: `copy_route.js`'s new `github-feed` name must go through the exact same `allowedPeerAddress` (loopback/Tailscale-only) and GET-only checks as the existing four names — add it to the existing parametrized test rather than writing a new one, so it can't accidentally be exempted.

All tests run against real file I/O, real `fcntl` locks, and a real (loopback) HTTP server for the `/copy/` route — not a mock of the gate or the feed files, since those are exactly the collaborators whose rules matter here.

## Decisions

<!-- marvin:decisions -->
### per-caller-budget: how should bin/gh define a caller's "share" and when does it count as over?
- [ ] A flat ceiling: any single caller over 50% of a minute's total background calls (once that minute's total exceeds a small floor, e.g. 5, so one call from a quiet caller never trips it)
- [ ] A per-caller fixed cap (e.g. 20 calls/min) regardless of what others are doing, configurable per known job name
- [ ] No automatic threshold yet — just log each caller's per-minute count on every row (already basically free from the existing `_log()` row) and decide the threshold later from real data

### github-feed-tolerance: how stale can a Mac's own copy of github-feed.json get before it's "stale" (triggers a peer-copy or self-fetch)?
- [ ] 60s (matches the webhook's own ~20s change-detector cadence with margin)
- [ ] 120s (matches the existing `peer_copy.js` `CACHE_MS` used for the other four stamped files)
- [ ] 300s (closer to the existing `github_feed.js` `STALE_MS` already used for the pull-only box's "Mini isn't answering" judgment)

<!-- marvin:decisions -->

## Task List

1. Add the standard stamp envelope fields (`generated_at`, `hardware_uuid`, `tolerance_s`) to `github-feed.json`'s top level in `dashboard/webhook-server/github_feed_writer.js`, additive only (existing `host`/`alive_at`/`repos`/per-repo `at` untouched).
2. Add `'github-feed'` to `COPY_NAMES`/`COPY_PATHS` in `dashboard/webhook-server/copy_route.js`; extend its existing parametrized allow-list test to cover it.
3. Add Python `lib/machine_profile.py::is_primary_host()` / `primary_tailscale_hostname()` mirroring `device_identity.js`'s `isPrimaryHost`/`primaryHostTailscaleName` (by registry `kind: "desktop"`, matched via hardware UUID, not hostname).
4. Write `lib/github_feed.py`: `read_feed`, `feed_status`/`feed_age` (twins of the JS versions), `open_issues(repo)`/`open_prs(repo)` accessors, and the three-tier read (local → `/copy/github-feed` over `urllib.request` → coalesced single-flight self-fetch + local write), with the per-repo `fcntl` lock for coalescing.
5. Wire `lib/ticket_pipeline.py::_open_issues()` to try `github_feed.open_issues()` first, falling back to today's direct `gh issue list` + retry/backoff unchanged; confirm `ticket_queue.py`/`rework_status.py` need zero code changes (they call `_open_issues`/`_unclaimed_ready_tickets` already).
6. Replace `ticket_queue.py::_fetch_open` with a call through the same feed-backed path, cut to the fields `running_tickets` needs.
7. Generalize `dashboard/electron/main/index.js`'s `pullOnly`-only gate (lines ~199-202) to also use the feed (via local file or peer copy) whenever this Mac isn't the producer, keeping the existing pull-only-specific `feedOnlyGh`/`assertActsHere`/`canMergeHere` action-restriction logic exactly as-is (only the *read* gate changes, not the write/action rules).
8. Extend `dashboard/electron/main/peer_copy.js` (or add a small sibling) for the `github-feed` name's own freshness fields, and wire `boards.js`/`mr_repos.js`/`needs_you.js` to read through it instead of calling `gh` directly, with the one-direct-read-logged fallback.
9. Add the per-caller rolling-window tracking and `over_budget` log annotation to `bin/gh` (per the chosen Decisions answer), and extend `lib/github_usage.py`'s per-caller aggregation to surface a repeatedly-over-budget caller as a Health row.
10. Write all tests listed above (`lib/tests/test_github_feed.py`, `dashboard/test/github_feed.test.js` or extending existing peer_copy/copy_route tests, `lib/tests/test_gh_gate.py` additions).
11. Run the real before/after measurement this ticket's verification step requires: replay or live-watch `~/.claude/logs/gh-calls.jsonl` on both Macs for 30 minutes, confirm under 500 calls and 0 secondary-limit refusals.
12. Update `CONTEXT.md`'s existing #1223/#954 sections to record the generalization (producer-feed now serves every Mac, not just the pull-only box) and note the new per-caller budget field in `bin/gh`'s own docstring/comment block.