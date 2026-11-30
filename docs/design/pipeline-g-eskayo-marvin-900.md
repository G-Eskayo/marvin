## North-star fit

**Reuses before adding anything new:**
- `lib/ticket_stages.py` (`list_tracked_tickets`/`read_stages`/`record_stage`) is already the one durable record of every ticket-pipeline build's stage history, across every project (its JS mirror `dashboard/webhook-server/ticket_stages.js` even exports `listAllTrackedTickets()` for exactly "every tracked ticket in every project"). "Builds failing" = tickets whose latest stage event is `status: "failed"`. No new build-tracking store.
- `dashboard/webhook-server/merge.js:984-985` already writes the literal string `MAIN_RED: ...` into a gate-stage's `detail` the moment a build fails because main is red — this is the real, already-recorded text my classifier anchors on, not a guess.
- `dashboard/webhook-server/failure.js`'s `RULES`/`classifyFailure` is the proven pattern for turning a failure's own text into a stable cause code (`GITHUB_OUTAGE`, `RATE_LIMITED` reused verbatim, same vocabulary, same regexes, ported to Python — one vocabulary, not two).
- `lib/health_checks.py`'s existing check ids (`main:green`, `github:budget`, `github:gate`, `machine:<device>`, `memory:pressure`) and `lib/dispatch_concurrency.py::plan_limited()` are the existing, already-instrumented signals for the other named known roots (Mac unreachable, memory pressure, budget hard line) — no new monitoring is built.
- `lib/loops.py` (ADR 0083) is the shape to copy for *how* a derived-status module is built in this repo: pure functions, nothing stored, a thin JSON-emitting CLI (`status`), tests that inject tmp paths — `lib/tests/conftest.py` already autouse-isolates `ticket_stages.STAGES_DIR` for every test, so no new test fixture is needed either.

**Why this is the simplest sufficient approach:** Vitals' "what needs you" column and live map don't exist as real, data-backed code yet on `main` — only a static-data mock-up (`vitals-mockup-873`, PR #1291, still DRAFT). Building a full UI wiring now would be building ahead of a view that doesn't exist, which is speculative, not sufficient. The ticket's acceptance criteria and break-it list are entirely about *grouping behaviour over data*, not about any screen. So the smallest sufficient deliverable is a pure, CLI-exposed Python module (`lib/common_cause.py`) that computes the folded rows from real, already-recorded build failures — ready for whichever future ticket wires Vitals' real "what needs you" column to call it, the same way `loops.py` was built ahead of, and now feeds, the Loops panel.

**Where it spends/saves:** Zero new monitoring infrastructure, zero new state files (status is derived fresh every call, per this repo's "derived, never stored" convention). Cost is O(tickets × stages kept) per call, same order as `loops.py::status()`. It spends a small, bounded amount of new code (one module, one CLI) to avoid a much larger, premature UI build.

**Phone-OS / capability direction:** This turns 15 separate, confusing "build failed" signals into one legible cause the owner can act on once (fix main) instead of 15 — directly serving north star 3 (raises what Gil can act on, doesn't just produce more noise) and sets up north star 2 (a reachable, legible Vitals surface) without over-building ahead of it.

**Scope note (my call, flagged, not guessed silently):** I'm scoping "builds" to ticket-pipeline build failures (`ticket_stages.py`), not the merge-queue's own PR-wait reasons (`merge_order.js`), which is a separate, already-partially-handled population (every PR blocked by the same main-red ticket already gets an identical `reason` string there). Folding that too is a straightforward follow-on if wanted; see Decision `d2`.

## Tests first (written before any non-test code)

All new tests live in `lib/tests/test_common_cause.py`, using `ticket_stages.record_stage()` against the already-isolated tmp `STAGES_DIR` (via the existing autouse fixture in `conftest.py`), plus pure unit tests for the classifier and fold function with synthetic dicts (no filesystem needed for those).

From "How we'll try to break it":
1. **Two roots at once** (main red *and* GitHub rate-limited): `active_roots()`/`fold()` returns two separate rows, each with only the failures whose own text matches that root — never merged into one row, never cross-attributed.
2. **A failure whose cause code is missing stays its own row, never folded by guess**: a failing build whose `detail` text matches no known pattern stays as its own single-item row, *even while* a known root (e.g. MAIN_RED) is independently active at the same moment — proves classification never falls back to "something is red right now, so blame that."
3. **The root clears but one blocked build still fails for its own reason**: 15 builds fail with `MAIN_RED: ...` detail; main goes green and 14 retries record a `passed` stage; the 15th's latest event is still `failed` with an unrelated detail (e.g. a real assertion failure) — the MAIN_RED row is gone (0 or absent), and that one build still shows, on its own, not folded under anything.

From the acceptance criteria directly:
4. 15 synthetic builds all failing with `MAIN_RED: ...` detail → `fold()` produces exactly one row, cause `MAIN_RED`, count 15, listing all 15 build ids.
5. Fixing main (main:green check back to green / the 15 builds' latest stage event becomes `passed`) clears that row entirely — re-running `status()` shows no MAIN_RED row and none of the 15 builds anywhere.
6. An unrelated failure recorded at the exact same timestamp as the 15 MAIN_RED ones, with non-matching detail text, is its own row (timestamp proximity must never be used to fold; only `detail` text classification does).

Misuse / adversarial cases the ticket's list didn't spell out:
7. **Bad/empty/huge/malformed input**: empty `STAGES_DIR` → `status()` returns `{"rows": [], ...}`, not an error. A stage file that is corrupt JSON, or whose latest event is missing `detail`/`status` keys, is skipped (counted as a problem, like `loops.load`'s `problems` list), never crashes the whole scan. 2,000 synthetic failing builds classify and fold in bounded time (no accidental O(n²) in the grouping step).
8. **Each dependency failing**: `health-status.json` unreadable/missing → `active_roots()` degrades to "unknown" for those roots, never raises, and classification (which is text-only, not dependent on `active_roots()` at all — see design note below) is unaffected. `~/.claude/logs/builder-billing.jsonl` (for `plan_limited()`) missing/corrupt → BUDGET_HARD_LINE detection reads as "unknown", not crash.
9. **Repeats/concurrency**: the same ticket's stage file is read twice in one `status()` call (two repos map to the same key edge case) — never double-counted. A stage file being rewritten mid-read (`record_stage`'s read-then-write race) — a transiently invalid/half-written JSON read is treated as "skip, don't crash" like `ticket_stages.read_stages` already does.
10. **Wrong permissions / machine**: a stage file naming a `machine` this Mac doesn't recognize, or a repo not in the local board registry, is still included (never filtered out by machine identity — "every Mac, every project").
11. **Stale state**: a build's `detail` recorded MAIN_RED two weeks ago, but its latest event is actually `passed` now (retried and succeeded since) — it must not appear as failing at all; only the *latest* event per ticket decides current failure, never an old one.
12. **A person's mistakes**: a ticket's stage file hand-edited to an invalid `status` value, or stages out of order (`done` then `failed`) — still just reads the latest event's literal `status`; no attempt to "fix" or reorder, consistent with `ticket_stages.py` being append-only and dumb about ordering.

Design note backing tests 2 and 8: classification of a build's cause is a pure function of that build's own recorded `detail` text alone (never cross-referenced against "what's active right now") — this is what makes "never guess a root from timing alone" structurally true rather than a hoped-for behaviour, and it's why tests 2 and 8 can be asserted independently of any health-check state.

## Decisions

<!-- marvin:decisions -->
### d1: What signal should BUDGET_HARD_LINE classify against?
- [ ] The Claude plan's own usage-limit event (`lib/dispatch_concurrency.py::plan_limited()` / `builder-billing.jsonl`) — matches a build actually being throttled to the hard line, already instrumented.
- [ ] GitHub's own request budget (`lib/health_checks.py`'s `github:budget` check) instead — "budget" read as GitHub's, not the Claude plan's.
- [ ] Both, as two separate cause codes rather than one BUDGET_HARD_LINE.

### d2: Should this ticket also fold the merge queue's own "main is red · waits for #N" PR-blocking reasons (`dashboard/webhook-server/merge_order.js`), or only ticket-pipeline build failures (`lib/ticket_stages.py`)?
- [ ] Ticket-pipeline builds only (this plan's scope) — merge-queue folding is a separate follow-up ticket.
- [ ] Both in this ticket, reusing the same `common_cause` cause codes for merge-queue PR rows too.
<!-- /marvin:decisions -->

## Task List

1. Read every call site that writes a `failed` stage event's `detail` text for a ticket-pipeline build (`merge.js`'s gate-stage calls, `sandbox_orchestration.py`/`run_ticket.py`'s planning/executing/verifying failure paths, and wherever `task_dispatch.DispatchResult.unreachable` and `dispatch_concurrency.plan_limited()` currently surface into a build's recorded failure) to confirm the exact literal wording each known root produces, anchoring the classifier's patterns on real strings, not guesses.
2. Write the adversarial test file `lib/tests/test_common_cause.py` first, covering items 1–12 above, against the not-yet-written module (red).
3. Create `lib/common_cause.py`:
   - `classify(detail: str) -> str | None`: pure text classifier, patterns ported from `failure.js`'s `RULES` (reusing `GITHUB_OUTAGE`/`RATE_LIMITED` verbatim) plus `MAIN_RED` (anchored on task 1's findings, e.g. `MAIN_RED:` prefix), `MAC_UNREACHABLE` (`unreachable`, matching the codebase-wide vocabulary), `MEMORY_PRESSURE` (memory_guard's own refusal wording), and `BUDGET_HARD_LINE` (per Decision d1).
   - `active_roots(now=None, health_path=None, billing_path=None) -> list[dict]`: reads `main:green`, `machine:*`, `memory:pressure` from `health-status.json` and `dispatch_concurrency.plan_limited()`, each `{"code", "state", "detail"}`, "unknown" on any unreadable dependency — informational only, never used for per-failure classification (keeps test 2/8 true by construction).
   - `current_build_failures(stages_dir=None) -> list[dict]`: over every tracked ticket in every repo (mirroring `listAllTrackedTickets`'s scope), the ones whose latest stage event is `status == "failed"`, each `{"repo", "number", "title", "machine", "detail", "since"}`; corrupt/malformed files become `problems`, never a crash.
   - `fold(failures) -> list[dict]`: classifies each via `classify(detail)`, groups by cause code into one row each (`{"cause", "count", "builds": [...]}`, sorted by count desc then cause), and keeps every uncaused failure as its own singleton row.
   - `status(stages_dir=None, health_path=None, now=None) -> dict`: ties the above together — `{"generated_at", "rows": [...], "active_roots": [...], "problems": [...]}` — same shape discipline as `loops.py::status()`.
   - CLI: `common_cause.py status` prints the JSON, matching `loops.py`'s `usage: ... status | fix ...` convention (no `fix` subcommand needed here — this ticket produces no fix actions).
4. Make the tests pass (green), without weakening any assertion from step 2.
5. Add a short CONTEXT.md cross-reference from the existing "Common cause" glossary entry to `lib/common_cause.py`, so the decided term points at its implementation (matching how other glossary entries link to their module).
6. Run the full Python test suite (not just the new file) to confirm nothing in `ticket_stages.py`/`health_checks.py`/`dispatch_concurrency.py` consumption broke, before opening the PR.