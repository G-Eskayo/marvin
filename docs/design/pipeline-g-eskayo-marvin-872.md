## North-star fit

**Reuses before adding anything new:**
- `lib/plan_usage.py` (`report`/`summarize`/`_week`/`_five_hour_windows`, merged already in #1042/#1050) — the plan budget's use/limit/reset/pace comes straight from here; no new plan-reading code.
- `lib/dispatch_concurrency.py` (`can_start_another`'s guards, `credit_ready_local`, `mark_plan_limited`/`plan_limited`, `effective_limit`, `credit_slots`, `log_billing`) — the disk/GitHub-floor guardrail and the plan→credit fallback the ticket asks for are already built; the governor composes them rather than re-implementing.
- `bin/gh`'s `gh-gate.json` (`budget.core`/`budget.graphql`/`.reset`, refreshed every `BUDGET_TTL`s, already logged to `gh-budget.jsonl`) — this *is* "the gh gate's budget record" the ticket names; read it, don't re-query `gh api rate_limit`.
- `lib/failure_breaker.py`'s `code_trip()` — a **live check, nothing stored**, is the exact shape needed for the new plan-limit hold (comment #2); I extend the same pattern instead of inventing a second kind of trip.
- `skills/route/scripts/auto_route_hook.py` — the once-per-session `UserPromptSubmit` notice (state file keyed by `session_id`, fires once, fails open) is the budget notice's pattern, verbatim.
- `lib/session_work.py`'s `hookSpecificOutput {"permissionDecision": "ask", ...}` — the only mechanism a `PreToolUse` hook actually has today; reused for the 95%-warn and 99%-confirm steps.
- `lib/notify.py` / the one alert path (ADR 0083) — reused for Auto mode's "done or needed" message; no second notification channel.
- `lib/main_red.py`'s `main-red` label — reused as the "fix work" exemption signal, instead of inventing a new label.
- `lib/job_catalog.py` / `lib/job_events.py` — the catalog gets a `tier` field instead of a parallel list; the shed check is added at each background job's own early-return point, the same shape `ticket_pipeline._code_pause` and `brief_fallback`/`morning_brief_fallback` already use.

**Simplest sufficient approach:** one new pure module, `lib/budget_governor.py`, that *reads* four existing data sources and returns a step (`clear`/`soft`/`warn`/`hard`) per budget and overall — no new daemon, no new log format beyond one small state file for "last known step" and one for the Auto on/off flag. Every enforcement point (background jobs, the breaker, the pipeline scan, two Claude Code hooks) calls into this one module rather than each re-deriving lines.

**Where it spends/saves:** spends a few tokens per interactive prompt (one hook call, usually a cheap no-op after the first). Saves materially by stopping the exact failure in comment #2 (tickets burning planner calls into a known-dead 5-hour window) and by letting Auto mode use otherwise-wasted Mac idle time and credit (north star 5).

**More capable or more passive?** The guardrails are invisible machinery (pass/fail), not a UI the owner has to tend — they let him walk away (his own stated want in comment #1) without MARVIN silently stalling or quietly burning budget. Nothing here removes a judgment call he'd otherwise make; it removes *babysitting* a limit he already told it to respect.

**Machines:** governor logic runs wherever its caller runs (both Macs, matching `plan_usage`'s per-Mac file + peer-merge pattern) — there is no new "host" for it.

**Scope boundary (Watts check):** the Workshop▸Now "Auto throttle" **switch UI** was only mocked up in PR #1041 for sign-off and was never merged; this ticket builds the governor and its *Claude Code hook* enforcement (what the AC actually tests), not a dashboard React card — that's unbuilt surface nothing in the AC exercises, and building it now would be output the AC doesn't consume.

**Known hook limitation (don't fake it):** I checked every existing hook script (`lib/session_work.py`, `lib/chat_helpers.py`, `lib/marvin_hooks.py`) for any input-mutation capability. None exists — every hook response is `permissionDecision: allow|deny|ask` plus a reason; there is no `updatedInput`-style field anywhere in this codebase's hook usage. **A `PreToolUse` hook cannot force a sub-agent's model choice.** The ticket's "sub-agents and mechanical steps use a cheaper model" at the soft line is implementable for *pipeline builds* (dispatch already chooses a model/billing mode per machine) but **not** for an interactive session's `Agent`/`Task` calls via hooks. I'm recording this as an open limitation rather than faking a mutation — see Decisions.

## Tests to write first

From "How we'll try to break it":
1. Stale/unavailable reading → governor reports `"unknown"`, carries forward the **last known step**, never reports `0%`/`clear` from no data.
2. A reset time passes mid-shed → the next read resumes automatically (no stuck state).
3. Two Macs' readings for the same budget (plan and credit) → merged, not double-counted, matching `plan_usage`'s existing max-of-matching-window merge.
4. A budget's limit changes (plan upgrade) → `used_pct` is read from the source's own percentage, never a hard-coded limit the governor could go stale on.
5. Clock skew across a reset boundary (`resets_at` in the past, or `now` after a stale `resets_at`) → treated as reset-already-happened, not as still-held.

From the AC:
6. `line_state(pct)` edges: 0, 89.9, 90.0, 95.0, 99.0, 100, >100 for each of soft/warn/hard.
7. Simulated 89/90/95/99%: background jobs still running at 89, paused at 90+; notice appears at 90, warn-before-big-task at 95, hard-line ask at 99; order holds (none of the later actions fire before the earlier line is crossed).
8. A running build already in flight at 99% is left alone (never killed); a new one is refused.
9. `main-red`-labeled tickets dispatch at every line, including hard.
10. GitHub <20% or disk <15GB blocks new builds regardless of plan/credit state (already covered by `dispatch_concurrency` tests — extend, don't duplicate).
11. Credit under pace with 5 days left → governor recommends pulling queued work forward (extra credit slots), only when Auto is on; Auto off → no change from today's fixed caps.
12. Credit over pace → recommends slowing (no extra slots), Auto on only.
13. Notice fires once per session, not on every prompt (mirrors `test_auto_route_hook.py`'s fired-once test).
14. 95%-warn and 99%-confirm hook responses are `ask`, never silently `allow` or `deny` — and only for big-task tool calls (`Agent`/`Workflow`), not every tool.
15. `failure_breaker.signature()`: "hit your 5-hour limit" / weekly-limit text → `"plan-limit"`, distinct from `"model-unavailable"`; 3 plan-limit failures never trip the breaker (`NEVER_TRIPS`).
16. `failure_breaker.plan_limit_trip(project)`: returns a trip while a recent plan-limit failure exists for that project and `resets_at` hasn't passed; `None` once it has — live, nothing stored, matching `code_trip`.
17. `failure_breaker.clear(project=...)` / CLI `clear --project <repo>`: clears only that project; a bare `clear` (no project) keeps clearing everything (back-compat); clearing marvin doesn't touch marvin-voice and vice versa (this is literally the bug in comment #2).
18. `job_catalog` jobs with no `tier` default to `"core"` (never silently shed) — a typo or missing field must fail safe, not fail paused.
19. Misuse: budget_governor state files missing, corrupt JSON, concurrent writers (two Macs flipping Auto at once) — same `flock` + temp-file-replace pattern as `dispatch_concurrency.save`, tested for a torn/concurrent write.
20. Wrong permissions / unwritable log dir → governor read path never raises (mirrors `plan_usage.record`'s try/except shape); write path (Auto toggle) surfaces the error to its caller instead of pretending to succeed.

## Decisions
<!-- marvin:decisions -->
### hook-model-limit: Sub-agent "cheaper model" at the soft line — hooks can't rewrite tool input
- [ ] A: Accept the gap for now — soft-line enforcement covers background jobs, the notice, the 95%/99% confirm; interactive sub-agents keep their normal model until a future Claude Code hook feature allows input mutation
- [ ] B: Use denial-with-instruction — the `PreToolUse` hook denies an `Agent` call at the soft line with a reason telling the caller to retry naming a cheaper model explicitly; relies on the calling model reliably complying, and costs a round trip on every helper launch while throttled
> **Note:** I checked every hook script in this repo; none can mutate a tool's input today — this is a real platform gap, not a design choice, and B trades reliability/tokens to approximate the ask.

### catalog-tier: Which jobs shed first at the soft line
- [x] Research → digests → sweeps → other analysis jobs (architecture-review, auto-fix, verify-digest-fix, sbir-monitor, process-quarantine-reviews), in that order; everything else (pipeline, code-sync, dashboard-webhook, cron-health, data-collection jobs) stays core
> **Note:** this only sets the `job_catalog.py` `tier` field, a one-line-per-job value changeable later without touching the governor itself — picking it myself rather than blocking the plan on it.
<!-- /marvin:decisions -->

## Task List

1. `lib/budget_governor.py`: `line_state(pct, soft=90, hard=99, warn=95)`; `Budget` shape `{name, status, used_pct, resets_at, pace, step}`; `last_known(name)`/`record_known(name, step)` against a small locked state file (mirrors `dispatch_concurrency`'s read-modify-write) so "no reading" never shows `0%`.
2. `read_plan_budget()` — wraps `plan_usage.report()`, picks the `binding_limit` window, applies `line_state`.
3. `read_github_budget()` — reads `~/.claude/logs/gh-gate.json`'s `budget` (fallback: last row of `gh-budget.jsonl`); no live `gh api` call (avoid spending the budget to read it).
4. `read_idle_compute_budget()` — `dispatch_concurrency.slots_in_use()` (local + peers, reusing its remote-read helper) vs `effective_limit` summed across registered machines; no pace/reset (north star 5 framing: low use = waste, not relief).
5. Thread a `billing` field through `lib/ticket_stages.py`'s stage recording (`os.environ.get("MARVIN_BILLING")`, already exported by `builder_auth.sh`) — the minimal piece both this ticket and #842 need to attribute `cost_usd` by billing mode; `read_credit_budget()` sums `api`-billed `cost_usd` since the cycle's renewal day (config value) across both Macs, over $100, with `None` cost never counted as $0.
6. `governor_state()` — combines the four budgets into one overall step (max severity among *known* budgets only) plus the Auto on/off flag (new tiny state file, default off, get/set CLI mirroring `dispatch_concurrency.py get|set`).
7. `lib/job_catalog.py`: add `tier` (`"core"`|`"background"`, default `"core"`) per the catalog-tier decision; export `shed_order()` (background jobs, declared order).
8. Shed guard: one function `budget_governor.background_gate(job_name) -> (bool, reason)`; call it at the top of `skills/improve/scripts/daily_digest.py`, `skills/research-colony/scripts/run_colony.py`, `lib/cleanup_sweep.py` mains (the three the ticket names), returning/early-exiting with a reason when tier is `"background"` and the soft line is hit (via `job_events`-style early return where the script already has one, else a plain early `return`).
9. `lib/failure_breaker.py`: `signature()` — detect "hit your 5-hour limit" / "weekly limit" text as `"plan-limit"`, split from the generic `"model-unavailable"` regex; add `"plan-limit"` to `NEVER_TRIPS`.
10. `failure_breaker.plan_limit_trip(project, now=None, usage=None)` — live check (no storage) pairing a recent `"plan-limit"` failure for `project` with `plan_usage`'s `resets_at`; wire it into `ticket_pipeline._scan` alongside `code_trip()`, pausing only that project, lifting itself once the window resets.
11. `failure_breaker.clear(project=None)` + CLI `clear --project <repo>`; `tripped()`'s reset logic treats a project-scoped clear as resetting only that project, an unscoped clear as resetting all (back-compat with today's manual-success-row workaround).
12. `ticket_pipeline._scan`: hard line → no new ticket starts except `main-red`-labeled tickets; soft/warn don't change dispatch counts directly (that's Auto's job); always apply the already-existing disk/GitHub floor via `can_start_another`.
13. Auto-on pace lever: `budget_governor.credit_pace(usage) -> "under"|"on"|"over"`; when Auto is on and `"under"`, temporarily raise the in-memory `credit_slots` `ticket_pipeline._scan` already computes (same spot as `_credit_readiness`'s `extra`); when `"over"`, drop it to 0. No effect when Auto is off.
14. Auto-on completion/need message via `lib/notify.py`'s one alert path, fired once per "owner away" stretch (reuse whatever existing away/idle signal `peer_care.py` or `session_work.py` already tracks — no new presence detection).
15. `lib/budget_notice_hook.py` (`UserPromptSubmit`): once per `session_id` (state file, same shape as `auto_route_hook.py`), print the one-line notice at soft line and the warn-before-big-task line near 95%; wire into `.claude/settings.json` under `gate interactive`.
16. `lib/budget_task_guard.py` (`PreToolUse`, matcher `Agent|Workflow`): `ask` with reason at 95% ("queue it or run on the credit?") and at 99% ("needs your yes"); never `deny` (running work still starts if approved), never touches background/non-interactive launches.
17. Tests (items 1–20 above) in `lib/tests/test_budget_governor.py`, extensions to `lib/tests/test_failure_breaker.py`, `lib/tests/test_job_catalog.py`, `lib/tests/test_dispatch_concurrency.py`, `lib/tests/test_ticket_stages.py`, and `lib/tests/test_budget_notice_hook.py` / `test_budget_task_guard.py`.
18. Vitals read path: expose `governor_state()` as JSON via CLI (`budget_governor.py state --json`) so a future Vitals/Workshop card (not this ticket) can read use/lines/pace/sheds without touching this module's internals.