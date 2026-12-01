## North-star fit

**Reuses:** `dashboard/webhook-server/merge_stage_relay.js`'s `createStageRelay`/`allowedPeerAddress`/`stageFanOut` (per-peer serialized-queue push with quiet backoff after a failure, loopback/Tailscale-only guard) and `merge_host_announce.js`'s fan-out-to-all-registered-peers shape — both already solve "push one event to every other registered Mac, best-effort, fire-and-forget." `dashboard/electron/main/device_identity.js`'s `peerHosts()` is reused unchanged as the one source of "who are my peers." `lib/peer_care.py`'s existing trigger plumbing (`tailscale-back`, `im-back`, `expect-back`, the per-peer `fcntl` lock) is reused as the "a peer reconnected" signal for catch-up, so no new clock is added. `lib/job_events.py`'s `_mutate` (lock → read → modify → atomic `os.replace`) is reused as the pattern for the one piece of genuinely new state (a receiver's per-origin watermark) and for adding the locking that `lib/ticket_stages.py` / `ticket_stages.js` currently lack (today's read-modify-write race is small but this ticket adds a second concurrent writer, so it has to be closed). Ticket-stage events already carry a `machine` field and already merge two languages' writes into one file (per its own docstring) — this is extended, not replaced.

**Why simplest sufficient:** no hub, no new scheduled job, no new transport (port 7878 already exists on every registered Mac and is already reachable only from loopback/Tailscale). One push channel (`POST /activity-push`) and one pull channel (`GET /activity-events?since=`) cover all three local-only stores named in the ticket (`activity.jsonl`, ticket-stages JSON, job-events JSON) instead of three bespoke relays. Ordering per sender is free (the serialized per-peer queue already guarantees it), so dedup only needs a single `(origin machine → highest seq applied)` watermark per receiver, not a seen-set.

**Resource cost:** push is O(peers) tiny POSTs per event, same shape as the existing merge-stage relay; catch-up is one bounded GET per peer per reconnect trigger, not a clock. No new persistent daemon. New durable state is two small per-machine files (a seq counter, a watermark map), both gitignored under `~/.claude/logs/` or `~/.agents/var/` like everything else in this subsystem.

**Phone-OS direction:** direct hit — "every map shows the same work with no hub" is exactly the reliability property a phone client will also need (ADR 0020, north star 2): nothing to point at one machine.

**More capable or more passive:** more capable — Gil currently loses the Mini's work from the laptop's map/dashboard unless he's physically looking at the Mini; this makes the two views trustworthy without him doing anything.

## Tests (written first)

Ticket's "How we'll try to break it":
1. A push lost mid-flight (peer unreachable, timeout, or a 5xx) is not lost permanently — it is delivered by the next reconnect's catch-up.
2. Both Macs offline from each other for an hour, then reconnected: catch-up fires exactly once from the reconnect trigger, delivers the whole backlog since the watermark, produces no duplicates.
3. A burst of 500+ map events: the serialized per-peer send queue doesn't drop or reorder them, the receiving `activity.jsonl` still trims to its existing 500-line cap, and node-lighting order on the receiver matches emission order despite the trim.
4. Three machines (the Linux box) in the peer set: fan-out is O(peers) and generic — not hardcoded to exactly two — and the box is included or excluded per Decision `box-trust` below, not by accident.

Misuse the ticket's list didn't name:
5. Dedup: the identical `(machine, seq)` event delivered twice (a live push racing a catch-up pull) is applied exactly once.
6. Out-of-order arrival (seq N+2 lands before N+1, e.g. two retries racing) is accepted without corrupting the watermark; the gap is closed by the next catch-up.
7. Malformed push body (bad JSON, wrong shape, oversized, a `machine` field naming a different registered device than the sender's address resolves to) is refused (400), never applied, never crashes the receiver — mirrors `cleanStageMessage`'s existing validation.
8. Push from an address that isn't loopback or a Tailscale range is refused (403) — reuse of `allowedPeerAddress`, tested against this new route too.
9. A push for a device not present in `marvin-network.json` (unregistered/spoofed `machine`) is rejected, never silently trusted into a store readers treat as authoritative.
10. The receiver's own local writer (e.g. `ticket_stages.record_stage` on this Mac) races a peer's push for the same ticket file at the same instant: both events land, neither clobbers the other — requires the new lock.
11. A person's mistake: the watermark file or a ticket-stages file is missing, truncated, or hand-edited between runs — treated as watermark 0 / empty history, not a crash, and the next catch-up recovers it (bounded, not an unbounded resend of all history forever).
12. Repeats/concurrency: two triggers (e.g. `tailscale-back` and the 30-minute code-sync heartbeat) both decide to catch up the same peer at once — the existing per-peer `peer_care` lock (or an equivalent one scoped to the catch-up) lets only one run.
13. No polling loop (ticket's own acceptance criterion as a test): a static check that the catch-up/pull path is only ever called from the existing trigger call sites (`peer_care.handle`, `im_back`, `expect_back`, local record-write functions) and that no new `time.sleep`-loop, `setInterval`, or launchd/cron timer calls it.
14. Wrong permissions: the webhook refuses the new routes exactly like `/merge-stage` does today when the caller isn't an owner Mac — no new auth bypass introduced.

## Decisions

<!-- marvin:decisions -->
### box-trust: Should the Linux box (mac-mini-2012) push and receive activity events like a full peer?
- [ ] A: Full peer — same push/pull as the two Macs, no extra check. Simplest, matches "every Mac pushes its own activity," and the box already watches `mac-mini-1` under ADR 0081.
- [ ] B: Receives everything (sees the Mini/laptop's map and dashboard) but its own pushed events are sanitized the same way `box_memory_review.py` sanitizes box-sourced memory (size cap, plain-value/control-character checks, known shape) before being applied — no full quarantine queue (this is display data, not memory), but not trusted raw either, since ADR 0082 treats the box as running untrusted code.
- [ ] C: Excluded for now — the box is not in `peerHosts()`'s target list for this feature; revisit if/when it starts running tickets of its own.

## Task List

1. Add locking to the two existing writers that this ticket makes concurrent (`lib/ticket_stages.py::record_stage`, `dashboard/webhook-server/ticket_stages.js::recordStage`) — reuse `job_events.py`'s lock-read-modify-atomic-replace shape, mirrored in Node with an equivalent advisory lock.
2. Add a durable per-machine outgoing sequence counter (`lib/activity_seq.py`, mirrored in `dashboard/webhook-server/activity_seq.js`, one shared lock-protected state file so both languages allocate from the same counter) and have every event emission site (`ticket_stages.record_stage`/`recordStage`, `job_events.job_run`/`_Run._mutate`, `skill_activity.py`'s `activity.jsonl` append) tag its event with `{machine, seq}`.
3. Add the webhook routes: `POST /activity-push` (apply one event to the right local store if `seq > watermark[origin]`, update the watermark) and `GET /activity-events?since=N` (this machine's own events with `seq > N`, scanning its own ticket-stages/job/activity.jsonl stores, capped per response). Guard both with `allowedPeerAddress` and a registered-device check on `machine`.
4. Add the receiver-side watermark store (`~/.claude/logs/activity-watermarks.json`, one lock-protected read-modify-write) and the apply logic per event kind:
   - ticket-stage → append into the existing per-ticket `STAGES_DIR` file (shared format, already carries `machine`).
   - job-event → write into a machine-qualified sibling file (`<job>.<machine>.json`) in `JOBS_DIR`; extend `dashboard/electron/main/jobs.js::listJobs` to read and label these.
   - map line → append into local `activity.jsonl` with the origin `machine` added to its schema, trimmed to the existing `MAX_LINES` cap exactly as today.
5. Add the push side: a generalized version of `createStageRelay` (per-peer serialized queue, quiet backoff) wired to the three emission sites from task 2, POSTing to every peer from `peerHosts()` (Node) / the Python equivalent of that same registry read (mirrors `session_work.remote_peers`).
6. Add the catch-up pull: on `peer_care`'s existing "peer came back" triggers (`tailscale-back`, `im-back`, `expect-back` succeeding), one bounded `GET .../activity-events?since=<watermark>` against that peer, applied through the same apply logic as task 4, under the peer's existing per-peer lock.
7. Apply Decision `box-trust`'s answer: include/sanitize/exclude `mac-mini-2012` in the peer list used by tasks 5 and 6.
8. Wire the acceptance criteria end to end: confirm `brain-map/template.html`'s map lights from a pushed line, `dashboard/electron/main/activity.js`'s Activity tab shows a pushed ticket-stage event, and `jobs.js` shows a pushed job run — on both the Mini and the laptop, each direction.
9. Write the tests from the list above, plus update `docs/agents/domain.md` / CONTEXT.md's "Shared truth" entry if this changes any of its wording, and add a short ADR recording this design (there's no existing ADR for this specific mechanism).