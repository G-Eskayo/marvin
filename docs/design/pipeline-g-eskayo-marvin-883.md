## North-star fit

Reuses, before adding anything new:
- `ticket_pipeline._unclaimed_ready_tickets(repo=...)` (lib/ticket_pipeline.py:986) — the same ready-count already used by `check_parallel_dispatch` (lib/health_checks.py:968-996) — for the "ready-for-agent tickets > 0" half of the signal.
- `project_profile.dispatchable_repos()` / `profile["machines"]` (lib/project_profile.py:323,133) — the same dispatch-on / per-machine scoping `check_unrunnable_profiles` and `check_missing_profiles` already use (lib/health_checks.py:830-871) — so a project with dispatch off, or a machine not listed for it, is never even evaluated (no new "is this on?" logic).
- `ticket_stages` (lib/ticket_stages.py) — `record_stage(issue_number, "done", "passed", f"PR raised: {pr_url}", ...)` (lib/run_ticket.py:426) is the one place a PR "raised by the pipeline" (not by a person or chat) is already recorded, per repo and per machine, on disk, surviving a restart. Reading it instead of asking GitHub for PRs is both cheaper (no GraphQL call) and automatically correct for "a PR raised by a person doesn't count" — a human merge never writes this event.
- `ticket_stages`'s `stage`/`status`/`detail`/`machine`/`timestamp` fields for "the last N runs failed at one stage" — no new failure taxonomy; it's the field already written by `run_ticket.py:371-424`. N reuses `run_ticket.MAX_CONSECUTIVE_FAILURES` (=3), the same number the pipeline itself already treats as "this is a streak."
- `failure_breaker.tripped(project=repo)` and `failure_breaker.code_trip()` (lib/failure_breaker.py) — the same breaker/stale-code reads `check_pipeline_breaker` already does (lib/health_checks.py:469-528), for the "breaker tripped" / "stale code" reasons.
- `dispatch_concurrency.can_start_another(...)` (lib/dispatch_concurrency.py:159-175) and `memory_guard.check(...)` (lib/memory_guard.py:132) — the existing, already-tested disk/GitHub-budget/missing-tools and memory guard reads — for the "machine guard refusing" reason, instead of inventing new guard logic.
- `ticket_agents.due_for_repo(repo)` (lib/ticket_agents.py:514) and `ticket_policy`'s existing hard/soft deadline day-bands (lib/ticket_policy.py:197-218, ADR 0047) — for "red only when it has also blocked something else (a deadline)" (CONTEXT.md:525), instead of a new red-escalation rule.
- The cross-machine SSH pattern of `check_pipeline_breaker` / `check_sync_stuck` (reachability-gated, "asleep Mac is skipped, not failing") — for reading a *remote* machine's own ticket-stages/guard state, since `~/.claude/logs` is per-machine, not synced (job_events.py docstring).
- The "one nudge per episode" state-and-`alerted`-flag pattern already built for code-sync-stuck (`code_sync.py:993-999`, read back in `purpose_metrics._sync_stuck_episodes`) — for "one nudge to the owner... never a repeating alarm" (ADR 0080 I5), instead of a new notification-dedup mechanism.
- `RESULT_TEMPLATE` / `_result()` / `_unknown()` and the existing `id` naming convention (`profile:missing:{repo}`, `sync:stuck:{machine}:{repo}:{action}`) — this check becomes `purpose:pipeline:{repo}:{machine}`, a plain new function in `lib/health_checks.py`, the file the ticket itself says to land in ("until [Vitals] ships, a Health check with the same id").

Nothing new is invented for failure classification, PR detection, deadline weighting, or per-episode notification dedup — all four are existing, already-tested mechanisms being read, not re-derived.

Simplest sufficient approach: one pure function per (repo, machine) that answers "ready>0 and stale?" from already-written logs, ordered through the four reasons the ticket specifies, with no new background job — it runs inside the existing Health sweep health_checks.py already has (no new scheduling, no new log format).

Token/resource cost: zero network calls for the common case (green — most repos have a recent PR or no ready tickets): everything read is local JSON already on disk. Only the "machine guard" tier touches `dispatch_concurrency`'s disk/GitHub-budget readers, which are themselves cheap local reads, with GitHub REST called at most once (budget), same as today's `check_github_budget`. Cross-machine reads are SSH, same cost as the existing breaker/sync checks.

Capability: this directly targets the gap Gil named — 50+ ready tickets and no PR for a day, with every individual part looking fine. Today nothing correlates "ready work exists" with "nothing came out the other end"; this makes that correlation itself a first-class, always-on check instead of something Gil has to notice by hand.

## Decisions

None needed. The owner already answered the one open question in the issue (window = 24 hours). The remaining implementation choices below are ordinary engineering judgment calls, not product choices, so I'm deciding them rather than asking:
- **N for "last N runs"** = 3, reusing `run_ticket.MAX_CONSECUTIVE_FAILURES` rather than a new constant.
- **Red-escalation threshold** = a hard deadline per `ticket_agents.due_for_repo()` that is overdue or within 30 days, reusing `ticket_policy`'s own existing hard-deadline day-bands (ADR 0047) rather than a new threshold.
- **Nudge dedup** = one `alerted` flag per (repo, machine) episode, reset once a fresh PR lands or ready drops to 0, mirroring `code_sync.py`'s existing stuck-episode pattern.

## Tests (written first)

From "How we'll try to break it":
1. Ready tickets but dispatch off for the project → no missed-purpose row at all (repo not in `project_profile.dispatchable_repos()`).
2. No ready tickets (ready == 0), window long elapsed → green/no row, regardless of PR staleness.
3. A PR raised by a person or chat (no `ticket_stages` "done/passed/PR raised:" event exists for it) → still reports missed purpose; only a pipeline-raised PR event clears it.
4. One Mac asleep/unreachable (reachability dict says so) → that machine reads as skipped, not failing/red, for its repos.
5. Logs missing or corrupt (`ticket-stages` dir absent, or a stage file is unparsable JSON) → severity `unknown`, never green.
6. Clock skew between Macs → a remote machine's own timestamps are used for its own staleness judgment, not the local machine's clock, and a small tolerance is applied before calling it skewed/unreadable.
7. A window that spans a restart → ticket-stages and pipeline-failures logs are files, not in-memory state, so a restart mid-window changes nothing; assert the same result before/after re-invoking with a fresh process.

From the Acceptance criteria:
8. Replaying Mac mini's 2026-10-29/30 fixture logs → amber (yellow) within the 24h window, reason text containing "the last 3 runs timed out at verifying" (ticket-stages fixture with 3+ consecutive `verifying`/`failed` events whose detail contains "timed out").
9. Breaker-tripped fixture (3+ distinct tickets, same signature, within `failure_breaker.WINDOW_HOURS`) → reason names the signature and ticket numbers.
10. Stale-code fixture (checkout behind `CODE_STALE_GRACE_HOURS`) → reason is the stale-code fix text from `failure_breaker.code_trip()`.
11. Disk/GitHub-budget/missing-tools guard fixture (via injected readers into `dispatch_concurrency.can_start_another`) → reason is that guard's own message.
12. No stage events at all for (repo, machine) in the window → reason "no run was dispatched" (the generic fallback), distinct from the "ran but failed" reasons.
13. It appears in the Health check registry under id `purpose:pipeline:{repo}:{machine}`, and `notify()` fires exactly once across repeated sweeps of the same unresolved episode (the dedup/`alerted` test), then fires again if the episode clears and a new one starts.

Misuse the ticket's list missed, added here:
14. Empty/garbled `ticket_agents.due_for_repo()` (malformed catalog override) → red-escalation degrades to yellow (never crashes, never silently escalates on bad data).
15. Huge ticket-stages history (thousands of events across hundreds of files for one repo) → the scan stays bounded (reads only the most recent N relevant events per (repo, machine), not the whole history).
16. Repeated/duplicate stage events (a retried `record_stage` call writing the same event twice, e.g. from a crash-and-retry) → doesn't double-count toward N or toward the breaker's distinct-ticket count.
17. Wrong-repo stage file matched by a naive glob (`stage_key` collision, e.g. a repo name that's a prefix of another's) → `parse_stage_key()` is used for exact matching, not a substring glob.
18. A profile whose `machines` list is empty (already flagged by `check_unrunnable_profiles`) → this check doesn't also report it as missed-purpose (no machine is ever "the one that should have raised a PR").
19. The home repo (`G-Eskayo/marvin`, dispatched on every machine regardless of its profile's `machines` list) → evaluated per actual `MARVIN_MACHINES`, not per its (possibly empty) profile machines list.
20. `failure_breaker.tripped()` / `can_start_another()` raising (unreadable guard) → never blocks or crashes the check; it degrades to the next-lower-specificity reason, same as `_safe()` already guarantees elsewhere.

## Task List

1. Add `PIPELINE_PURPOSE_WINDOW_HOURS = 24` and helpers in a new `lib/pipeline_purpose.py`: `_last_pr_at(repo, machine)` (scan `ticket_stages.STAGES_DIR` via `parse_stage_key`, filter `stage=="done"`, `status=="passed"`, `detail.startswith("PR raised:")`, `machine==machine`, return max timestamp or `None`).
2. Add `_recent_failures(repo, machine, n=run_ticket.MAX_CONSECUTIVE_FAILURES)`: the last `n` `status=="failed"` stage events for (repo, machine) across all tracked tickets, newest first, bounded (no full-history scan beyond what's needed to fill `n`).
3. Add `_reason(repo, machine, now)`: the ordered lookup — (a) `failure_breaker.tripped(project=repo)` → breaker signature text; (b) `failure_breaker.code_trip()` scoped to `machine`, then (if `dispatch_concurrency.load()["parallel"]`) `can_start_another(machine, ...)`'s disk/budget/tools message, then `memory_guard.check(...)` → guard text; (c) `_recent_failures` grouped by `stage` → "the last N runs failed at {stage}: {detail}"; (d) no stage events at all in the window → "no run was dispatched"; (e) unreadable logs → `unknown`.
4. Add `_eligible_machines(repo, profile)`: `MARVIN_MACHINES` for the home repo, else `profile["machines"]`; skip repos with an empty machines list (already covered by `profile:no-machines`).
5. Add `_red_escalation(repo, now)`: true when `ticket_agents.due_for_repo(repo)` has `hard` and the date is overdue or within 30 days; `False`/degrade-to-yellow on any unreadable/malformed due-data.
6. Add the per-episode nudge state (`~/.claude/logs/pipeline-purpose-state.json`, keyed by `f"{repo}:{machine}"`, `{since, alerted}`), mirroring `code_sync.py`'s stuck-episode shape; call `notify.notify(...)` once per episode, clear the entry when the repo's ready count drops to 0 or a fresh PR lands.
7. Add `check_pipeline_purpose(reachability=None, remote=None)` to `lib/health_checks.py`: for each repo in `project_profile.dispatchable_repos()`, for each eligible machine (local directly; remote over SSH via a small `pipeline_purpose.py --local --json` CLI entry point, same pattern as `failure_breaker.py --json`, gated by `_reachable()`), build one `_result("purpose:pipeline:{repo}:{machine}", ...)` row when ready>0 and `_last_pr_at` is `None` or older than the window, severity `red` if `_red_escalation` else `yellow`/`unknown`.
8. Add `lib/tests/test_pipeline_purpose.py` covering tests 1-20 above, using `tmp_path`/`monkeypatch` on `ticket_stages.STAGES_DIR`, `failure_breaker.LOG_PATH`, and injected readers, matching the isolation style already used in `lib/tests/test_ticket_pipeline.py` and `lib/tests/test_health_checks.py`.
9. Build the fixture for AC1 from the Mac mini's actual 2026-10-29/30 shape (synthetic ticket-stages JSON with 3 consecutive `verifying`/`failed`/"timed out" events for `G-Eskayo/marvin`) and assert the exact reason wording.
10. Wire `check_pipeline_purpose` into whatever currently aggregates `check_*` functions into the Health sweep/`health-status.json` (the same place `check_missing_profiles`/`check_parallel_dispatch` are wired), so it surfaces without a new registration mechanism.
11. Give this PR its own `## Purpose metric` section (the fit-check gate requires one): measure = a new `purpose_metrics.MEASURES` entry counting missed-purpose episodes caught vs. ready-ticket-days with no PR, baseline from replaying the 2026-10-29/30 history, target "this check fires before 25h elapse" — register it in `purpose_metrics.py` alongside the existing probes, reusing that registry rather than inventing a second one.