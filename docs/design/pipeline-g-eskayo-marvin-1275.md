## North-star fit

**Reuses before adding anything new:**
- `dashboard/electron/main/merge_failover.js` (`mergeMachines`, `approveOnAnyMachine`, `backupForMemory`, `askReady`/`askForget`) — marvin#762/#940 already built ordered-machine failover, unreachable-detection (via `approve_stream.js`'s `unreachable()`/connect-timeout helper), and a "backup takes it, primary drops its copy" exchange. #1275 generalizes this from *per-click, memory-only, single-PR* failover into a *persistent, any-reason, whole-queue* lease — it does not reinvent the detection or routing primitives.
- `dashboard/webhook-server/merge_queue.js` (`createQueueStore`'s temp-file-then-`renameSync` atomic write) and `merge_progress.js` (`createInflightStore`/`writeJsonAtomic`) — the lease file reuses this exact atomic-write pattern, not a new one.
- `dashboard/webhook-server/merge_host_announce.js` (`announceMergeHost`/`relayMergeHostUp`) — the one-notice-per-takeover and the box's "neither can merge" report reuse this POST-to-peers/relay-to-dashboard shape (today it announces "a Mac came back up"; this adds the symmetric "a Mac went down" / "lease changed hands" signal).
- `lib/peer_care.py` (`probe`/`classify`/`handle`, trigger set: `watch-ipn`, code-sync-end, `expect-back`, manual) — marvin#763's no-polling trigger set is reused as-is for the "existing peer-down signal," not rebuilt.
- `dashboard/webhook-server/merge.js` (`mergePr`, `runDiskFirstAid`, `memoryGuardCheck`) — the laptop already runs this identical gate code today (ADR 0032: `dashboard-webhook` runs on both Macs from the same synced repo). "Same gate on both" is **already true by construction**; nothing new is needed there except deciding *whether* to run it.
- `dashboard/webhook-server/merge_stage_relay.js` (`createLiveMerges`, stage relay) — already relays in-flight merge progress cross-machine, which is what lets a new lease-holder see "was a merge actually running on the old holder" without a new channel.
- `lib/merge_backup.py` (`verdict`/`gather`) — the shape to imitate for "renewed while healthy" (disk/memory/process checks), though its specific fitness criteria (power/at-home/idle) are #940's, not reused verbatim.

**Simplest sufficient approach:** a small lease file (`~/.claude/logs/merge-lease.json`, same atomic-write idiom already used twice in this directory) plus one new module (`merge_lease.js`) that both webhook processes consult at the same points they already act (Approve, queue drain, the existing triggers) — no new daemon, no polling timer, no new transport.

**Where it spends/saves:** spends one small JSON file and a handful of existing-shaped HTTP calls per trigger (already paid for at Approve/queue-drain time); saves the owner's hand-merges and the silent stall the ticket's Purpose section describes. No new background cron.

**Phone-OS direction:** more OS-shaped — the merge "service" survives a single node dying, matching north star 5 (every machine works, none overloaded) and north star 2's reliability precondition.

**Where it runs:** the lease logic runs on the Mini and MacBook Pro (both already run `dashboard-webhook`); the box only reports, per ADR 0069 (pull-only, never holds merge credentials) — confirmed against the ticket's own text, no correction needed.

**User capability:** purely infrastructure reliability, not a judgment call taken from the owner — leaves him more capable (no hand-merge babysitting) without removing any decision he currently makes.

---

## Decisions

```markdown
<!-- marvin:decisions -->
### lease_ttl: How long can the Mini go without renewing before the lease is considered lapsed?
- [ ] A: 60 seconds (fast failover, more sensitive to a brief network blip)
- [ ] B: 180 seconds (matches the peer-care probe's own ~15s bound with margin for retries)
- [ ] C: 300 seconds (slow failover, tolerates longer blips before moving merging to the laptop)

### peer_down_wiring: How should the laptop learn "the Mini is down" without polling, beyond its own Approve/queue-drain-time probe?
- [ ] A: Add `macbook-pro-1` to `config/peer_care.json`'s `watch` map for `mac-mini-1`, so the laptop becomes a full peer-care watcher (gets the existing fix-ladder too: restart-tailscale, wake, tell-owner) whenever it happens to be awake
- [ ] B: Leave peer-care's watch topology as-is (2012 + Mini only, per #768/#769's "the laptop isn't reliably on" reasoning), and instead have the 2012's existing `peer_care.handle()` POST a lightweight "mini-down" signal to the laptop's webhook (new endpoint mirroring `merge_host_announce.js`'s `/merge-host-up`) purely to prompt a lease re-check, with no fix-ladder duties added to the laptop

### box_report_grace: How long does the box wait after seeing the Mini down, with no laptop takeover confirmed, before telling the owner "neither can merge"?
- [ ] A: Same window as lease_ttl (one lapse period)
- [ ] B: 2x lease_ttl (gives the laptop one full retry window before alarming)
```

---

## Tests to write first

Mapped to the ticket's "How we'll try to break it," plus the misuse categories the section didn't name explicitly:

1. **Split brain — Mini comes back mid-takeover** (ticket bullet 1): two real HTTP servers (Mini, laptop) racing `POST /approve` for the same PR after the laptop has claimed an expired lease; assert only one actually runs `mergePr` (the other forwards or refuses `ALREADY_MERGING`/lease-mismatch), reusing `merge_failover.test.js`'s real-server style.
2. **Laptop sleeps while holding the lease** (ticket bullet 2): simulate the holder going silent past `lease_ttl`; assert the Mini reclaims it on its own next trigger (not a timer) and resumes draining the synced queue.
3. **Approval on the laptop while the Mini holds the lease** (ticket bullet 3): `POST /approve` to the laptop's webhook with a fresh (unexpired) Mini-held lease; assert it is forwarded to the Mini's `/approve`, never run locally, reusing `approveOnAnyMachine`'s send/forward shape.
4. **Merge interrupted by a takeover** (ticket bullet 4): a PR mid-`mergePr` on the Mini when it goes unreachable; after laptop takeover, assert the PR either completes once (GitHub-state-authoritative, per #1106's existing idempotency argument) or is cleanly requeued — never a second merge of an already-merged PR (assert against a real `gh pr view` fixture/mock showing `MERGED`).
5. **Bad/empty/huge/malformed input**: a corrupt or truncated `merge-lease.json` (same style as `createQueueStore`'s existing try/catch-fallback test); a `/approve` body with no `pr_url`; an oversized lease-check payload.
6. **Each dependency failing**: lease file unwritable (disk full — ties into the existing disk-first-aid path); the peer-down POST target (laptop) itself unreachable when the box tries to relay it; `gh`/GitHub itself unreachable during the post-takeover re-check.
7. **Repeats and concurrency**: two near-simultaneous `claim()` calls from the same machine (idempotent — second is a no-op, not a double-renew); the queue-mirror pull racing a local `drain()` write.
8. **Wrong permissions / wrong machine**: the box (`mac-mini-2012`) attempting to claim the lease must be refused outright (never a merger, per ADR 0069) even if it somehow sends a claim request.
9. **Stale state**: a lease file left over from a previous crash claiming a long-expired holder; a mirrored queue file that's older than the live holder's — assert the stale copy never overwrites a fresher one and never double-runs a PR already in `lastMerged`.
10. **A person's mistakes**: the owner manually `gh pr merge`s a PR that's mid-queue on the current holder — assert the queue's existing "merged or closed elsewhere... dropped from the queue" path (already in `merge_queue.js`'s `evaluate()`) still applies cleanly after a takeover.
11. **The box's own report**: box sees Mini down, laptop never claims (also asleep) — assert the owner is told once, not repeatedly, past `box_report_grace`.
12. **Reporting correctness**: Vitals' enriched `/merge-queue` response always names the *current* holder and the *reason* it changed (expired/unreachable vs. handed back), verified with a snapshot test per state transition.

Verify fails when any of the above changes without its matching test changing.

---

## Task List

1. **Lease store** — new `dashboard/webhook-server/merge_lease.js`: `leasePath()` (`~/.claude/logs/merge-lease.json`), `createLeaseStore(file, {now})` with `current()`, `renew(ownerId)`, `claim(ownerId, {reason})`, `release(ownerId)`; atomic write via the existing temp-file-then-rename idiom from `createQueueStore`/`createInflightStore`.
2. **Health gate for renewal** — a `isHealthyToHoldLease()` check in `merge_lease.js` wired to the existing `runDiskFirstAid`/memory-guard signals already in `merge.js`, so the Mini stops renewing (lets the lease lapse) when it's genuinely unhealthy, not just "process up."
3. **Renew on existing triggers** — wire `renew()` into `index.js`'s existing per-request/per-kick paths (the same triggers `mergeQueue.kick`/`drain` already respond to: Approve, GitHub change pings, startup) — no new timer.
4. **Direct probe helper** — extract/export the bounded connect-timeout "unreachable" check already in `dashboard/electron/main/approve_stream.js` so the webhook-server side (not just the Electron GUI) can reuse the identical primitive for "a merge request that finds the Mini unreachable."
5. **Server-side `/approve` lease check** — in `index.js`'s `/approve` handler, before calling `mergeQueue.approve`: if the lease is held by someone else and reachable, forward the POST to that holder's `/approve` (reusing the forward-POST shape from `merge_host_announce.js`); only call `claim()` and proceed locally when the lease is lapsed *and* a direct probe of the current/expected holder fails.
6. **Queue mirroring** — extend `createQueueStore` with a `replace(repo, {items, failed, lastMerged})` mirror-write; a non-holder's webhook pulls the holder's existing `GET /merge-queue` on the same triggers (not a new poll loop — the response already contains everything) and mirrors it locally, so the moment it claims the lease, `drain()` runs unmodified against an already-current queue.
7. **In-flight continuity** — on claim, consult the already-relayed `liveMerges`/`merge-progress` state (`merge_stage_relay.js`) for the outgoing holder's repo; re-queue (not blindly re-run) any PR shown running there, relying on `mergePr`'s existing GitHub-state-authoritative idempotency (#1106) rather than new resume/rollback logic.
8. **Box-exclusion guard** — explicit refusal if a claim/renew request's machine id resolves to the registry's cold/pull-only kind (`mac-mini-2012`), per ADR 0069.
9. **Peer-down wiring** — implement whichever option the `peer_down_wiring` Decision picks: either add `macbook-pro-1` to `config/peer_care.json`'s `watch`, or add a new lightweight "mini-down" relay POST from `peer_care.handle()` to the laptop's webhook (mirroring `merge_host_announce.js`).
10. **Box reporting** — extend `peer_care.py`'s existing `notify_owner`/`tell_message` path: after `box_report_grace` past a Mini-down classification with no confirmed laptop takeover (checked via the laptop's enriched `/merge-queue`), tell the owner once, per incident (reusing the existing incident-budget bookkeeping already in `handle()`).
11. **Reporting/Vitals** — enrich the existing `/merge-queue` response's `machine` field into `{id, since, reason}` sourced from `merge_lease.js`'s `current()`; one owner notice per takeover, fired the same detached-spawn way `rebuild_check.js`'s `createRebuildCheckTrigger` fires `dashboard_rebuild.py`, targeting `mr_notification.py`.
12. **Tests** — write all twelve tests above first (vitest for the JS lease/forward/mirror logic alongside `merge_failover.test.js`/`merge_queue.test.js`'s existing style; pytest for the box-report and peer-care wiring alongside `test_peer_care.py`/`test_merge_backup.py`), then implement against them.
13. **Design doc + ADR** — write up the lease shape and the two Decisions above as a short ADR before the PR, per the ticket's own "design first" pattern (matches #763's own acceptance criteria: "Design doc and ADR... approved before building").