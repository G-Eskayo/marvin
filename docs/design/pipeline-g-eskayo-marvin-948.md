## North-star fit

**Reuses, before adding anything new:**
- `lib/ticket_stages.py` (`read_stages`, `list_tracked_tickets`, `record_stage`) — the per-ticket stage-event history already on disk (478 tickets today) is the entire "learns from history" data source; no new log format.
- `lib/ticket_queue.py` (`build_queue`, `current_queue`, `running_tickets`) + `lib/ticket_pipeline.py` (`_order_key`, `_unclaimed_ready_tickets`, `MARVIN_MACHINES`) — the real dispatch order and running set, so "queue position" uses the one place that order is computed, never a second copy.
- `lib/dispatch_concurrency.py` (`load`, `effective_limit`, `slots_in_use`) — the existing "lanes" concept from ADR 0052 (machine slot ceilings, parallel on/off), reused as-is for "spread over the lanes that are actually free."
- `lib/health_checks.py`'s cached `~/.claude/logs/health-status.json` (`write_status`/`STATUS_PATH`, the `machine:<id>` severities the sweep already produces every 15 min) — reused to know a Mac is asleep, instead of a fresh SSH probe per estimate.
- `lib/running_tickets.py`'s local/remote-over-ssh, fail-soft pattern — reused to read **both** Macs' `ticket-stages` directories, because the same ticket number can have partial attempts on each Mac (ADR 0052's least-loaded-machine pick).
- `dashboard/src/lib/next_step.js` (`buildNow`, `durationText`, `stripFor`) and `dashboard/src/lib/workshop_feed.js` (`readSources`'s `Promise.allSettled`, `NOW_TOPICS` trigger set, fail-soft "keep last known value") — the Now view's existing pure, trigger-driven architecture (ADR 0080 I4). The estimator is a new *source* this pipeline already knows how to batch and recompute on trigger; it does not re-derive next_step's owner/section logic (that's I4's one choke point, and #860, not this ticket).
- `dashboard/electron/main/queue.js`'s exact shape (`execFile` + TTL cache + JSON) — the template for the new `eta.js` IPC wrapper.
- `bin/marvin-show` / `bin/marvin-ask`'s thin-bash-wrapper-over-a-venv-python-script convention — the template for `bin/marvin-eta`.
- `dashboard/src/lib/workshop_item.js` (`barText`, `barWho`, `historyRows`, `took`) and `WorkshopTab.jsx`'s `metaFor`/`clock`/`durationText` — the exact formatting idioms ("25 min", "2 h", "3:40 pm") to extend, not reinvent.

**Simplest sufficient approach:** no new database, no new sync stream, no new GitHub calls on any hot path. Training data comes entirely from files already written locally; the only new `gh` calls are one-off, on-demand CLI lookups (`marvin eta <n>` resolving a bare number), never on the dashboard's trigger loop — CONTEXT.md's "GitHub request budget" incident (ADR 0052) is exactly the failure mode this avoids.

**Where it saves/spends:** spends nothing extra per build (kind/size are computed from data the pipeline already has in hand at claim time — `ticket["title"]`, `labels`, `body` — zero marginal GitHub calls); spends one new `ssh ... cat ticket-stages/*` read per Mac per dashboard trigger (cheap, same pattern `running_tickets.py` already pays). Saves Gil's own time re-deriving "when will this land" by hand, and saves tokens by never calling an LLM for the estimate (pure percentile arithmetic).

**Phone-OS direction:** proactive, always-current scheduling info reachable the same way from `marvin eta` (agents, interactive sessions) and the dashboard — one source of truth, no guessing, which is the OS-shaped property north star 2 asks for.

**More capable or more passive:** more capable — Gil gets a number he can plan around (and can see when it's "not enough data yet" rather than a false one), without removing any judgment call from him; MARVIN still asks him to approve/decide, it only tells him *when*.

**Correction to the ticket's own text:** `marvin eta 938` (with a space) doesn't match this repo's actual CLI convention — every existing command is `bin/marvin-<name>` (`marvin-show`, `marvin-ask`, `marvin-cold`...), and no unified `marvin` dispatcher exists (ADR 0080's own `marvin next` is likewise aspirational, not built — #860 is still open). I'm building `bin/marvin-eta` to match the real convention; the ticket's phrasing is the loose/spoken form.

## Decisions

None needed. Everything in "What to build" is either explicit in the ticket text or has one clearly-correct answer under the north stars (e.g., percentile tiering falls back to a coarser cohort rather than refusing — "leans over, but measured" explicitly wants a usable number over a refusal once *any* tier has ≥5 real runs; outlier trimming is a correctness requirement the ticket names directly, not a preference). The one genuinely cosmetic choice — exactly how the estimate text reads in the rows and on the item page — is already assigned by the ticket itself to the PR, as a Decision with before/after screenshots (since #862/#863's approved mock-ups don't show it); it does not belong in this plan.

## Tests first

Python (`lib/tests/test_eta.py`, extending `lib/tests/test_ticket_stages.py` and `lib/tests/test_ticket_pipeline.py`):

1. **One huge outlier (a day-long hung build) among several ~20 min runs doesn't blow out the 80th-percentile estimate** — the outlier-trim guard, named explicitly in the ticket.
2. **A Mac asleep (its `machine:<id>` cached severity isn't green) is excluded from free lanes** — the queue simulation only spreads across the awake Mac.
3. **A brand-new project/kind/size with zero runs anywhere up the fallback chain (project+kind+size → project+kind → kind → global) reads "not enough data yet"**, never a fabricated number, never an exception.
4. **The queue reorders**: inserting a higher-priority ticket ahead of another (via `_order_key`) changes the second ticket's simulated start/finish on the next recompute (no stale number survives the trigger).
5. **Two Macs' logs overlap for one ticket number** (a failed attempt on one Mac, a later successful attempt on the other): the history reader merges both without double-counting or dropping either; one Mac unreachable over ssh falls back to local-only (fail-soft, like `running_tickets.py`).
6. **Bad/empty/huge/malformed input**: a corrupt or truncated `ticket-stages/*.json` is skipped like `read_stages` already does; a CLI argument that is not a ticket or PR in the target repo prints a plain "not found," never a traceback; 200 synthetic tickets and 0 tickets both compute without timing out.
7. **Each dependency failing**: missing/corrupt `config/dispatch.json` degrades to `dispatch_concurrency.DEFAULTS` (already proven, reused as-is); missing/stale `health-status.json` degrades to "assume reachable" (mirrors `_reachable(None, dev)`'s existing contract); a partially-unreadable project in the live queue is skipped, not fatal (mirrors `ticket_queue.build_queue`'s existing behavior).
8. **Repeats/concurrency**: reading a stage file mid-write (transient partial JSON) is treated as corrupt-and-skipped, not a crash; `classify_kind`/`classify_size`/`estimate_*` are pure — same input twice gives the same output, no file writes, safe to call concurrently.
9. **Wrong machine**: running on a machine absent from `machine_slots` (the box, a new onboarded Mac) falls back to one lane, no `KeyError` (mirrors `effective_limit`'s existing default).
10. **Stale state**: a dead-PID task record in `dispatch/tasks/` is never counted as an occupied lane (reuses `slots_in_use`'s own reaping, not a reimplementation).
11. **A person's mistakes**: `marvin eta 938` where 938 is actually a PR (or vice versa) resolves correctly by trying issue-then-PR; a ticket whose machine died mid-build (no events in a while, not in `running_tickets.current()`, not in the live queue) reports "stuck / no estimate," not a confidently wrong number.
12. **Backtest leakage**: the 30-day backtest trains each estimate only on history strictly before that item's own start (walk-forward); a synthetic test where training on "future" rows would visibly change the answer must fail if leakage is present.

JavaScript (`dashboard/test/eta_text.test.js` new; extend `dashboard/test/workshop_now.test.jsx`, `dashboard/test/workshop_item.test.jsx`):

13. `etaText` produces the three mock-up phrasings (MARVIN-is-on-it / Up-next / Your-move) and omits text for `stuck`/`waiting` sections.
14. "Not enough data yet" renders as a plain, honest string, not a blank or a wrong-looking number.
15. A failed `eta` source (IPC/exec error) keeps the previously-fetched estimates on screen (same `Promise.allSettled` fail-soft contract `readSources` already documents for `prs`/`tickets`/`queue`/`proposals`), never blanking rows.
16. Item page: `barText` carries the eta phrase when present; the accuracy line renders the percentage + overshoot figure when the backend provides it, and nothing when it doesn't.

## Task List

1. `lib/ticket_stages.py`: add optional `kind`/`size` kwargs to `record_stage()` (stored like `title`/`run_id`); add a small `ticket_meta(events)` reader returning the first non-null `title`/`kind`/`size` across a ticket's events.
2. `lib/eta.py` (new): `classify_kind(ticket)` and `classify_size(ticket)` — pure, from `title`/`labels`/`body` already in hand at claim time; zero new GitHub calls.
3. `lib/ticket_pipeline.py`: thread `kind=`/`size=` from `eta.classify_kind/size(ticket)` through both `_claim()` call sites (~L1148, ~L1214) and `_claim()`'s own signature.
4. `lib/eta.py`: history reader — merge local + remote (`ssh`) `~/.claude/logs/ticket-stages/*.json` (mirrors `running_tickets.py`); split each ticket's events into attempts at each `claimed` event; derive `build_ms` (claimed → first `done`) and `review_ms` (first `done` → terminal `done`/failure), tagging outcome.
5. `lib/eta.py`: percentile engine — group by (repo, kind, size) with tiered fallback to (repo, kind) → (kind) → global; 80th percentile with an outlier-trim guard; "not enough data yet" below n=5 at every tier reached.
6. `lib/eta.py`: queue simulation — `ticket_queue.current_queue()`/`running_tickets.current()` + `dispatch_concurrency.load()/effective_limit()/slots_in_use()` + cached `health-status.json` reachability, spreading queued tickets' build estimates across free, awake lanes in `_order_key` order.
7. `lib/eta.py`: `estimate_ticket(repo, number)` / `estimate_pr(repo, number)` combining the above (mid-build remaining time, queued start+finish, PR awaiting-review/merge time).
8. `lib/eta.py`: `backtest(days=30)` — walk-forward, no leakage — returning `{within_pct, typical_overshoot}`.
9. `lib/eta.py` CLI (`argparse`): `eta.py <number> [--repo OWNER/NAME] [--backtest [DAYS]] [--stats]`, resolving ticket-vs-PR with one on-demand `gh` call. `bin/marvin-eta`: thin wrapper (mirrors `bin/marvin-show`).
10. `dashboard/electron/main/eta.js` (new, mirrors `queue.js`): `execFile` + TTL cache around `eta.py --now`; new `ipcMain.handle('eta:now', ...)` in `index.js`.
11. `dashboard/src/lib/workshop_feed.js`: add `eta` to `EMPTY` and to `readSources()`'s `Promise.allSettled` batch, fail-soft.
12. `dashboard/src/lib/eta_text.js` (new, pure): `etaFor(item, etaMap, now)` / `etaText(item, section, now)`.
13. `dashboard/src/components/WorkshopTab.jsx`: `metaFor()` appends `etaText(...)` for the `marvin`/`next`/`yours` sections.
14. `dashboard/src/lib/workshop_item.js` + `WorkshopItem.jsx`: `barText` carries the eta phrase; add the accuracy line near the life strip/history.
15. Run `lib/eta.py --backtest 30` against real history; put the within%/overshoot figures in the PR per AC2.
16. PR: include screenshots of the rows/item page plus a Decisions section on the exact microcopy/placement (per the ticket's own instruction — the approved #862/#863 mock-ups don't show this).
17. Scope note for the PR, not a code task: the "Projects" row (#864) is **out of scope** — that view doesn't exist yet (still OPEN, unmocked); `estimate_ticket`/`estimate_pr` are written so #864 can consume them unchanged once it ships.
18. Run the full Python and dashboard test suites (north-star "Main green: CI is the one judge" / `feedback-full-suites-before-hand-merge`) before the PR.