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