## North-star fit

**Reuses before adding anything new:**
- `bench/cost_report.py`'s `_pct()` (sorted/interpolated percentile) — same technique for the 80th-percentile estimate, no new math.
- `lib/usage_report.py`'s local-scan-plus-SSH-cat-of-a-peer's-JSON pattern (`default_ssh`, `_peer_docs`, `peer_machines`) — reused verbatim for pulling other Macs' `~/.claude/logs/ticket-stages/*.json` (those files are explicitly *not* synced, per ADR 0022's allow-list, so this is the only way to see them).
- `lib/ticket_queue.py`'s `build_queue`/`running_tickets`, which already call `ticket_pipeline._order_key`/`_unclaimed_ready_tickets` — ADR 0053's "one source of truth" rule means the estimator must ride this same ordering, not re-derive it.
- `lib/device_status.py` (Tailscale-online check) + `lib/dispatch_concurrency.py` (`machine_slots`, `slots_in_use`) — already know which Macs are reachable and how many lanes are free; a sleeping Mac already shows up there as `unreachable`, so "don't count a sleeping Mac's lane" costs no new probe.
- `dashboard/src/lib/workshop_item.js`'s mock-up title regex (`/^mock-?up\b/i`) and its `took()` duration-formatting style — reused for ticket-kind classification and row text.
- `dashboard/electron/main/devices.js` / `queue.js`'s `execFile(PY, [CLI])` + short-TTL-cache bridge — reused for the one new Python-backed IPC call this needs (PR-side ETA), instead of inventing a second bridging mechanism.
- `lib/ticket_stages.py`'s append-only per-ticket JSON file and its `record_stage()` trigger hook (`_nudge_work()`) — reused as the one event-driven recompute trigger ("a stage change, a merge, a new ticket" are all, already, stage-change events through this one function).

**Simplest sufficient approach:** one cached JSON model (`~/.claude/logs/eta-model.json`), rebuilt only from `record_stage()`'s existing trigger point, read directly by a query module and CLI. No daemon, no database, no timer-driven polling — matches "updates on triggers... never on a timer" directly.

**Resource cost:** the rebuild is a local JSON scan plus a handful of short SSH calls, and only fires on a real stage write (never idle). Part 2 adds no new dashboard polling cadence — it rides the existing 10-minute `queue:list` safety refresh.

**Phone-OS direction:** `marvin eta <ticket|PR>` is one deterministic answer reachable from a CLI, an agent, or the dashboard — general and reachable from anywhere (north star 2), not a UI-only feature.

**More capable, not more passive:** it replaces Gil's own (admittedly over-optimistic) guessing with real data, and explicitly says "not enough data yet" rather than fabricating a number — it hands him a better answer, it doesn't take a decision away from him (he still reorders the queue with labels, unchanged from ADR 0053).

**Machine:** runs identically on whichever Mac is dispatching (own stages read locally, peers' over SSH); no new machine affinity.

**Where it argues against itself:** north star 5 — a lane on a sleeping Mac is exactly the kind of "spare capacity that isn't really spare" the north star warns about; the test list below holds the estimator to that.

---

## Tests to write first

From "How we'll try to break it":
1. A single huge outlier (a build that hung a day) does not move the 80th-percentile estimate, but still counts toward the sample-count gate.
2. A machine `device_status` reports unreachable/asleep contributes zero free lanes to the queue-position math, even though its `machine_slots` config says it has capacity.
3. A project/kind pair with zero or `<5` historical samples returns `{confident: False, reason: "not enough data yet"}`, never a number.
4. Inserting a new ticket ahead in `_order_key` order changes a later ticket's computed start/finish between two calls (no caching/memoization hides the reorder).
5. Merging local + a peer's SSH-dumped stage events for the same ticket does not double-count a duration when both copies contain the identical event.

Misuse the section didn't name:
6. Malformed/truncated JSON in one ticket-stages file is skipped, not fatal to the whole model build (mirrors `ticket_stages.read_stages`'s existing `except (JSONDecodeError, OSError)` contract).
7. Empty stages directory (brand-new machine) → model builds with zero samples everywhere, never raises.
8. `gh` unreachable while classifying a ticket's kind/size → classification degrades to "unsized"/best-effort kind, estimate still returns (with a wider/less confident basis), never throws.
9. SSH to a peer times out or refuses → that peer's events are skipped, not fatal (same shape as `usage_report._peer_docs`'s `except (OSError, ValueError, subprocess.SubprocessError)`).
10. Two `record_stage()` calls trigger a model rebuild concurrently → the written `eta-model.json` is never left half-written/corrupt (atomic write, same as every other `*.json.write_text` convention in this codebase) and a second immediate rebuild is idempotent (same output).
11. `eta-model.json` itself is missing, empty, or corrupt on read → treated as "no model yet," rebuilds on demand, never crashes a caller.
12. `marvin eta` given a nonexistent ticket number, a bare number that's ambiguous across onboarded repos, and a full GitHub URL — each resolves or fails with a plain message, never a traceback.
13. A ticket whose stage log shows `done` before `claimed` (clock skew / hand-edited log) is excluded from that duration's samples rather than producing a negative duration.
14. The accuracy grading ("within estimate N% · typical overshoot ×1.3") is computed only from tickets that have both a recorded estimate-at-claim-time and a `done` event — a ticket still in flight never counts as a miss.

## Decisions

<!-- marvin:decisions -->
### size: How should a ticket be sized before it has a PR, for the historical bucket the estimator groups it into?
- [ ] A: Don't size unbuilt tickets — group history by project + kind only; size still shown as a breakdown in the backtest report, just not used to pick which bucket a new ticket lands in
- [ ] B: Estimate size from the ticket body's length (character-count terciles) at claim time
- [ ] C: Add a real `size:S`/`size:M`/`size:L` label, set at triage time, same convention as `docs/agents/triage-labels.md`

### docs-kind: How should a "docs" ticket be recognized, since no `docs` label exists today (unlike the mock-up title regex, which already works)?
- [ ] A: Drop the separate "docs" bucket for now — anything that isn't `bug`-labelled or mock-up-titled is "feature"
- [ ] B: Add a real `docs` label, created the same way the five triage labels were (`project_onboard apply`)
- [ ] C: Heuristic match on title/path keywords (`README`, `docs/`, `ADR`) with no new label

## Task List

1. `lib/ticket_stages.py`: add a `dump()`/CLI mode that prints every locally tracked ticket's full event list as one JSON array (for the cross-machine SSH read in step 2).
2. New `lib/eta_model.py`: `read_all_events()` (local `list_tracked_tickets`/`read_stages` + each reachable peer's `ticket_stages.py dump` over SSH, reusing `usage_report.py`'s `default_ssh`/`peer_machines`), with dedup of identical cross-machine events (test 5, 9).
3. `lib/eta_model.py`: `stage_durations(events)` → minutes for build/review/merge (queue wait only when a `createdAt` is supplied by the caller); skip missing/out-of-order stages (test 13).
4. `lib/eta_model.py`: `classify(issue_or_pr)` → `(kind, size)` per the Decisions above; degrade gracefully when `gh` is unreachable (test 8).
5. `lib/eta_model.py`: `percentile_80(samples)` with the outlier-trim rule (median-relative cap) before taking the percentile, keeping the untrimmed count for the `n >= 5` gate (test 1, 3).
6. `lib/eta_model.py`: `build_model()` → per (project, kind[, size]) `{p80_minutes, n}` for each duration bucket, written atomically to `~/.claude/logs/eta-model.json` with `generated_at`; handle missing/corrupt/empty inputs (test 6, 7, 11).
7. Hook `ticket_stages.record_stage()` to call `eta_model.maybe_rebuild()` the same fail-soft way it already calls `_nudge_work()` (event-driven, never a timer); verify idempotent/concurrency-safe (test 10).
8. New `lib/eta.py`: `queue_eta(repo, number)` — sums the 80th-percentile totals of every queued item ahead (from `ticket_queue.current_queue()`, in `_order_key` order) spread over free lanes, where free lanes come from `device_status.device_statuses()` (reachable) ∩ `dispatch_concurrency` slot config minus `slots_in_use` (test 2, 4); returns `{confident: False, reason: "not enough data yet"}` when the model has no usable samples for that bucket.
9. `lib/eta.py`: `record_actual()` — on a `done` stage write, compare the estimate captured at claim time against actual elapsed and append to `~/.claude/logs/eta-actuals.jsonl`; `accuracy_report(days=30)` for the backtest numbers the PR must report (test 14).
10. `lib/eta.py`: CLI entry resolving `<number | #number | owner/repo#number | GitHub URL>` to one line of output, including the ambiguous-bare-number case (test 12).
11. New `bin/marvin-eta`, matching `bin/marvin-show`'s thin-wrapper pattern.
12. `lib/ticket_queue.py`: attach an `eta` field to each row of `running_tickets()` and `build_queue()` via `lib/eta.py`.
13. `dashboard/src/lib/next_step.js`: thread `item.eta` through from the `running`/`queue` sources; add `etaText(item, now)` producing the three Now-view phrasings ("done in about… (by…)", "starts in about… · done by about…", literal "not enough data yet").
14. `dashboard/src/components/WorkshopTab.jsx`: append `etaText(...)` into `metaFor()` for sections `marvin`/`next` (minimal diff, same place `durationText` is already appended).
15. New `dashboard/electron/main/eta.js` (+ IPC handle `eta:forPr`, preload method), following `devices.js`/`queue.js`'s `execFile(PY, [CLI])` + cache pattern, calling `lib/eta.py`'s per-PR entry point.
16. Locate the Node PR-list builder that `mr:list` reads and attach `.eta` to PRs in the `yours` section with pending decisions, for the "MARVIN can finish about… after you answer" row text; wire into `WorkshopTab.jsx`'s `metaFor()` for section `yours`.
17. `dashboard/src/lib/workshop_item.js`: add an `estimateLine(resolved, model)` (estimate + range + the accuracy line) for the item page (#863).
18. PR description: report the 30-day backtest (share within estimate, typical overshoot) per acceptance criteria.