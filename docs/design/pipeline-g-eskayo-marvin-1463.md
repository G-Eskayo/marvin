## North-star fit

**Reuses, before adding anything new:**
- `dashboard/electron/main/github_feed.js` (`readFeed`, `feedStatus`, `createFeedSource`, `STALE_MS`) — the read-side of "one GitHub read, many consumers," already built for marvin#954. Its Python twin is what's missing.
- `dashboard/webhook-server/github_feed_writer.js` (`createGithubFeedWriter`) — the single coalesced writer. `feed.repos[repo].board.value.issues` is already a **superset** of what `lib/ticket_pipeline._open_issues()` needs (`number,title,labels,createdAt,updatedAt,body` ⊂ `number,title,state,stateReason,labels,body,url,createdAt,updatedAt,closedAt`), and `feed.repos[repo].prs.value` already matches `ticket_evidence`'s open-PR field needs. No new feed shape for those — just a Python reader.
- `dashboard/electron/main/peer_copy.js` + `dashboard/webhook-server/copy_route.js` (`COPY_NAMES`) + `lib/stamped.py` — the exact marvin#1223 mechanism the ticket names. Adding `github-feed` as a 5th allow-listed name is a one-line, well-precedented change; Python needs only the fetch-side port (`peer_copy.js`'s `read()`/`fetchCopyFrom()`), since `lib/stamped.py` already has `from_data`/`read`/`newer`.
- `lib/scanner_role.py` (`should_scan`, heartbeat handover, marvin#458) — already *is* the primary/standby takeover the ticket asks for ("the standby takes over the reads"). No new leader election.
- `lib/ticket_pipeline._unclaimed_ready_tickets(repo, issues=None)`'s existing injected-`issues` parameter (#324) — kills `ticket_queue.current()`'s own internal duplicate issue-list read without new plumbing.
- `bin/gh`'s existing locked `_State`/`_append`/`_log` (rotation, atomic write) — reused for the new per-caller counter instead of a new locking scheme. `lib/github_usage.py` is the existing consumer of `gh-calls.jsonl`/`gh-budget.jsonl` for Metrics — the new signal feeds that, not a new report.

**Why this is the simplest sufficient approach:** every piece the ticket asks for (shared state, ETags, webhooks-as-trigger, standby takeover, per-caller budget) already has a working, tested implementation on the Node/webhook side, built for a narrower case (the pull-only box, marvin#954/#1223). The gap is that the Python pipeline (`ticket_queue.py`, `ticket_pipeline.py`, `ticket_evidence.py`, `board_registry.py`) and the producing Mac's *own* dashboard never learned to read it — they each still call `gh` directly. Porting the read side instead of rebuilding it is strictly less code and inherits already-battle-tested staleness/fallback semantics.

**Where it saves:** measured 2,750 calls/30 min → after this, the only direct GitHub calls left on a healthy pair of Macs are the webhook-server's own ~20s-cadence change-watch (already ETag'd, already counted in the "135" baseline) plus occasional one-shot fallbacks on a feed miss. Tokens/compute: zero new background processes — this rides the existing change-watch's own trigger instead of adding a poller.

**Phone-OS direction:** more reliable, cheaper GitHub reads are a precondition for anything proactive (north star 2's "reliable... nothing may break silently") — a stalled dispatch loop from rate-limit cooldown is exactly the kind of silent breakage that direction can't tolerate.

**More capable or more passive:** purely infrastructural; no user-facing behavior changes except the dashboard staying responsive instead of hitting cooldowns. Nothing here reduces anyone's agency.

**Machine:** this ticket is `claimed:mac-mini` but the fix touches both Macs' processes identically (shared code in `~/.agents`); no machine-specific branching needed beyond what `scanner_role`/`device_identity` already carry.

## Decisions

<!-- marvin:decisions -->
### webhook_scope: Should this ticket also stop the laptop's webhook-server from independently polling GitHub when the Mini is healthy?

ADR 0032 already documents `dashboard-webhook` running on **both** Macs simultaneously as a known, temporary, non-north-star-aligned state, explicitly pending ticket #112 (webhook consolidation). That dual change-watch (continuous, all day, both Macs) is likely the single largest contributor to the 2,750/30min count — bigger than any one Python script's per-cycle reads.

- [ ] A: In scope here — gate the laptop's `startChangeWatch`/`githubFeedWriter` behind `scanner_role`-equivalent primary/standby logic (new JS port), so only the healthy primary's webhook actually talks to GitHub; the laptop's webhook serves its local dashboard purely from a peer-copy read. Bigger win, but edges into #112's territory.
- [ ] B: Out of scope — leave `dashboard-webhook` as ADR 0032 describes (both Macs poll independently) and limit this ticket to the Python callers (`ticket_queue`, `ticket_pipeline`, `ticket_evidence`, `board_registry`) plus cross-Mac peer-copy for *those*. Smaller, safer, but leaves a known double-poll in place until #112 ships separately.

## Tests first

Mapped to the ticket's "How we'll try to break it" plus misuse cases it didn't list.

**Ticket's own break-it cases:**
1. `test_github_feed.py` / extend `test_ticket_queue.py`, `test_ticket_pipeline.py`: with a fresh feed present, `_open_issues`/`_fetch_open`/`ticket_evidence.gather` make **zero** `gh` calls for a registered repo.
2. 30-minute volume check: a scripted harness (reuses `lib/github_usage.py`'s existing `gh-calls.jsonl` parser) replays N simulated `ticket_queue`/`ticket_pipeline`/`rework_status` invocations over a window with a fresh feed and asserts the direct-call count stays under a small fixed ceiling, never scaling with invocation count.
3. Feed **stale or missing** → exactly **one** direct `gh` call, logged distinctly (not silently indistinguishable from "repo unreadable"), and the result self-heals the local feed so a second caller in the same window doesn't repeat it.
4. **Producer offline** (peer fetch times out / connection refused): standby's own `scanner_role.should_scan()` already governs whether it scans at all; when it does, it falls back to its own direct read (writing its own local feed) rather than looping on an unreachable peer. Assert no repeated peer-fetch storm.
5. Dashboard-facing regression guard: existing `test/polling_guard.test.js` keeps passing (no new `setInterval`/poll loop introduced) — the new Python reads ride the existing 20s change-watch trigger, not a new timer.

**Misuse / adversarial cases (ADR 0063):**
6. Corrupt/truncated `github-feed.json` → treated as missing, not a crash (mirrors `readFeed`'s existing JS behavior; Python port needs the identical guard + test).
7. Feed is valid JSON but wrong shape (array, `repos` missing, `repos` not an object) → missing, not a `KeyError`.
8. Requested repo absent from an otherwise-healthy feed → treated as a per-repo miss (one direct call for that repo only), not a whole-feed failure.
9. Peer reply that is an array, a string, has no timestamp, or is `null` → ignored, falls back to local (mirrors `peer_copy.test.js`'s existing table test; Python port runs the equivalent cases).
10. Peer reply over size limit (mirrors `copy_route.js`'s 413/`MAX_BYTES`) → treated as unreachable, not partially parsed.
11. Concurrent callers (`ticket_queue.py` + `ticket_pipeline.py` + `rework_status.py` all firing within the same second) racing to self-heal-write the feed on a miss → one direct call for that repo, not three; atomic write never leaves a half-written file for a concurrent reader.
12. Wrong permissions: feed file unreadable (0000) or the log directory not writable → fallback path still reads the data, just skips the self-heal write, logged once, not every call.
13. Clock skew: feed's `generated_at`/`alive_at` in the future → not treated as "freshest," per `stamped.py`'s existing `future` flag.
14. A person's mistake: someone manually deletes `~/.claude/logs/github-feed.json` mid-run, or runs `gh issue list` by hand at a terminal — the interactive call must never be captured into the per-caller budget counter (existing `priority_of`/`sys.stdin.isatty()` distinction, extended, not replaced).
15. Per-caller budget: one caller hammering `gh` (e.g. a runaway loop) gets named in the log; several callers each making a few calls in the same minute do **not** false-positive. Low-traffic windows (below a floor) never flag anyone.
16. `ticket_evidence.gather`'s new `merged_prs` feed entry: GitHub refusing that one sub-fetch doesn't blank out the already-good `prs`/`board` entries (same "keep last good entry" contract `github_feed_writer.js` already tests).
17. `board_registry.discover()`'s label cache: a repo whose labels change (gains `ready-for-agent` after being passed over) is picked up once the cache's tolerance expires, not stuck forever on a stale "no board" verdict.

## Task List

1. **`lib/github_feed.py`** (new): Python port of `electron/main/github_feed.js`'s read side — `read_feed()`, `feed_age()`, `feed_status()`, `open_issues(repo)` (reads `repos[repo].board.value.issues`), `open_prs(repo)` (reads `repos[repo].prs.value`), `merged_prs(repo)`, same `STALE_MS`/`FeedError` contract. Tests: cases 6–8, 13.
2. **`dashboard/webhook-server/github_feed_writer.js`**: extend `readRepo()` to also fetch and store `merged_prs: {at, value}` per repo (one more `gh pr list --state merged` call, riding the existing coalesced/change-driven refresh — no new timer). Extend `github_feed_writer.test.js` for case 16.
3. **`lib/ticket_pipeline._open_issues(repo)`**: try `github_feed.open_issues(repo)` first; on miss/stale, keep today's direct `gh issue list` call, then self-heal-write it into the local feed (atomic temp-file + rename, mirroring `atomicWrite`/`stamped.write`). Tests: cases 1, 3, 11, 12.
4. **`lib/ticket_queue.py`**: `_fetch_open` reads via `lib/github_feed.py` the same way; `current_queue()` passes the already-fetched `issues` through to `running_tickets()`'s fetch instead of a second `gh issue list` (reusing `_unclaimed_ready_tickets(repo, issues=None)`'s existing injection pattern). Tests: case 1, plus a regression test that `current()` makes at most one issue read per repo.
5. **`lib/ticket_evidence.gather`**: open-PR and open-issue reads go through `lib/github_feed.py`; merged-PR read goes through the new `merged_prs` feed entry (task 2) with the same miss/self-heal fallback as task 3. Test: case 16.
6. **`lib/board_registry.discover()`**: cache each repo's label-list result into `repos[repo].labels: {at, value}` in the same feed file with a longer tolerance (e.g. 6h); only call `gh label list` for a repo whose cached entry is missing or past tolerance. Test: case 17.
7. **Cross-Mac peer copy for the feed:** add `github-feed` to `webhook-server/copy_route.js`'s `COPY_NAMES`/`COPY_PATHS`. New `lib/peer_copy.py` (stdlib-only HTTP GET, port of `peer_copy.js`'s `fetchCopyFrom`/`read`), used by `lib/github_feed.py` when the local copy is stale and this Mac isn't the producer (reusing `lib/stamped.py` for the comparison, same as the JS side). Tests: cases 4, 9, 10.
8. **`bin/gh` per-caller budget:** add a rolling per-caller-per-minute counter to the existing locked `_State` (pruned to 60s, keyed by `_caller()`); on each logged call, if this caller's share exceeds a fixed multiple of an equal split and the window total is above a floor, append one row to a new `~/.claude/logs/gh-caller-budget.jsonl` (same size-cap/rotation as `_append`). Never blocks. Tests: cases 14, 15.
9. **(Pending Decision `webhook_scope`)** If A: port a primary/standby check into the webhook-server (reusing `scanner_role`'s heartbeat semantics, not a new leader election) and gate `startChangeWatch`/`githubFeedWriter.refreshAll` on it on the standby Mac. If B: skip, leave `dashboard-webhook` as ADR 0032 describes.
10. **Measurement:** before/after 30-minute `gh-calls.jsonl` counts on both Macs (test 2's harness, run for real once the above lands), confirming <500 calls/30 min and 0 secondary-limit refusals over a normal working hour — the ticket's actual acceptance bar.