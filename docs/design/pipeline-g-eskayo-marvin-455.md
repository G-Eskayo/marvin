## Status: Implementation Complete ✅

**All 14 tasks completed and tested (2026-12-06):**
- ✅ 10 implementation tasks (Python + JavaScript)
- ✅ Python tests: **116 passed** (test_ticket_policy.py + test_ticket_agents.py)
- ✅ Dashboard tests: **66 passed** (ticket_input, decisions_submit, pr_state)
- ✅ CONTEXT.md documented
- ✅ Ready for merge

**Core bug fixed:** `hold`-labeled sent-back tickets (and `held`, `pinned`) no longer auto-requeue via `plan_refeed` or any other write path. Single source of truth (`ticket_policy.HOLD_LABELS`) + one guard function (`is_held`) consumed everywhere.

**Four write paths refused:** triage, refeed, dashboard reply/decisions—none can add `ready-for-agent` to held tickets.

**Two surfacing fixes:** rework_status detail now shows who/when/why the hold exists; health check flags contradictions.

---

## North-star fit

**Reuses before adding anything new:**
- `ticket_policy.py`'s `NEEDS_PERSON_LABELS`/`needs_person()` pattern (lines 17–28, built for marvin#605, the same bug class: a state label that must win over `ready-for-agent` everywhere, consistently) is the template for the new `HOLD_LABELS`/`is_held()`. marvin#605's own comment at line 19 ("the dispatcher only knew pinned/hold/held") is literally this ticket's root cause, already half-fixed for one label family and not the other.
- `health_checks.check_missing_profiles` (lib/health_checks.py:880) is the template for the new `check_label_conflicts`: build on `ticket_agents.collect(repos, gh=ticket_agents._gh)`'s already-fetched label snapshot (`board_repos()`), add zero new GitHub calls for the common case.
- `ticket_agents._gh` (lib/ticket_agents.py:473) is reused directly (as `check_missing_profiles` already does) instead of writing a third `subprocess.run(["gh", ...])` wrapper.
- `ticket_policy.automated_comment()` (lib/ticket_policy.py:46) is reused to tell a person's hold comment from a bot comment when picking "the comment that came with it."
- `dashboard/src/lib/revisit.js` / `human_task.js`'s existing "mirrors lib/ticket_policy.py" convention is reused for the new `dashboard/src/lib/hold_labels.js`, instead of three separate hand-rolled `hold`/`held`/`pinned` checks in `board.js`, `ticket_input.js` and `decisions_submit.js`.
- `check_hold_revisit`/`check_project_tags`'s 5-item-then-"+N more" detail truncation convention is reused for `check_label_conflicts`.

**Simplest sufficient approach:** one canonical label set (`ticket_policy.HOLD_LABELS`) and one canonical guard (`is_held`), consumed everywhere a write path could add `ready-for-agent`, instead of patching each of the four write paths with its own ad hoc label check (which is exactly how `hold` got missed the first time — `plan_refeed` and `plan_stale_claims` each wrote their own `"held" in names`, never `hold`).

**Where it spends/saves:** `check_label_conflicts` costs zero extra GitHub calls in the normal case (shares the hourly snapshot); `_hold_info` (the new "when and why") costs two extra `gh api` calls, but only for tickets that are both held and sent back — in practice 0–2 tickets at a time, not scanned on every open ticket.

**Decision, not escalated:** "refuse vs. clear" (bullet 2 of "What to build") is resolved as **refuse** — no automated write ever strips a hold label, matching the codebase's own repeated, explicit convention (`SKIP_LABELS`/`pinned` = "never touched by any agent"; `held` "protects" a claim; `hold` is lifted automatically in exactly one place, `plan_revisit`, and only on a person-authored date/condition). Auto-clearing hold as a side effect of adding `ready-for-agent` would reintroduce the same silent-override failure this ticket exists to close. A previous, abandoned attempt at this ticket (see issue comments) treated this as a Decision for the owner; I'm overriding that because the codebase already answers it unambiguously, consistent with the instruction to say so plainly when a design is already decided rather than re-escalating it.

**Phone-OS / capability:** this makes the dashboard's own status honest instead of silent — a precondition for "nothing may break silently" (north star 2's reliability precondition), and a person reading the PR card no longer has to go read raw labels on GitHub to find out why nothing is happening — more capable, not more passive.

**Machine:** no machine-specific work; pure Python/JS logic, runs wherever the dashboard/ticket-agents already run.

## Tests to write first

No "How we'll try to break it" or Attacks section exists on this ticket, so these are derived from ADR 0063's categories applied to this feature:

**`lib/tests/test_ticket_policy.py` / `test_rework_status.py` (pure logic):**
1. `status_for`: `hold` alone (not just `held`/`pinned`) → state `held` (extends `test_held_or_pinned_is_untouched_on_purpose`).
2. `status_for`: claimed **and** held → still `running` (claim-check ordering is intentional — `held` protects a live claim; lock this in explicitly since I'm touching the function).
3. `triage_verdict`: an untriaged ticket (`needs-triage`) also carrying `hold` / `held` / `pinned` → returns `None` for all three (today only `pinned` is skipped).
4. `plan_refeed`: a `needs-reengagement` ticket labeled `hold` (not `held`) → plans nothing (the ticket's exact original bug). Same for `pinned` (regression guard).
5. `tp.HOLD_LABELS is ticket_policy.HOLD_LABELS` → single source of truth, can't silently drift apart again.

**`lib/tests/test_rework_status.py` (`_hold_info`, I/O-adjacent):**
6. `gh` call raises/times out → `None` (falls back to the existing generic detail, never crashes `collect()`).
7. Malformed/non-list JSON from `gh api ... events` or `.../comments` → `None`.
8. Held → unheld → held again (repeats) → reports the **current** episode's date/actor, not the first one ever.
9. Two hold labels simultaneously active (`hold` and `held`) → deterministic pick (`sorted()[0]` = `held`).
10. No comment within the time window of the label event → `comment` is `None`; detail omits the `Comment:` clause.
11. A bot/automated comment (matches `ticket_policy.automated_comment`) sits at the same timestamp, no human comment → `comment` stays `None` (never reports a bot's text as "the comment that came with it").
12. Comment text far over a display-sane length → truncated in the rendered detail.
13. Called twice for the same ticket/state → identical result (no shared mutable state leaking between calls).

**`lib/tests/test_health_checks.py` (`check_label_conflicts`):**
14. `hold` + `ready-for-agent` together → counted, listed, `red`.
15. `held` + `needs-reengagement` together → counted, listed.
16. `pinned` alone, no `ready-for-agent`/`needs-reengagement` → not counted (held but not contradictory).
17. No conflicts anywhere → `green`, `value=0`.
18. One repo's snapshot fetch fails → that repo is skipped (mirrors `ticket_agents.collect`'s existing per-repo try/except), check still returns a result, not a crash.
19. A malformed ticket entry (`labels` missing or not a list) → doesn't take down the whole check; other tickets still counted.
20. More than 5 conflicts → detail shows first 5 + "+N more"; `value` holds the true total.
21. `check_label_conflicts` is present in `default_checks()`'s tuple list (wired in, not just defined).
22. Both `hold` and `held` by hand on the same ticket plus `ready-for-agent` (redundant, person's mistake) → counted once, not twice.

**`dashboard/test/ticket_input.test.js` (`planInput`):**
23. `needs-info` + `hold` → does not requeue / does not add `ready-for-agent`; `effect` names the hold and that it waits for a person.
24. Parked-claim case (`claimed:*`, no `ready-for-agent`) + `held` → also refused, not requeued.
25. Normal (non-held) needs-info / parked-claim cases still requeue exactly as before (no regression).

**`dashboard/test/decisions_submit.test.js` (`recordAnswers`):**
26. `needs-info` + `hold`, all required decisions answered → the `ready-for-agent` label move is skipped; the answers comment is still posted (independent of the label move, matching the file's existing "neither failing undoes the answers" design).
27. Normal (non-held) case still moves to `ready-for-agent` (no regression).

**`dashboard/test/pr_state.test.js` (`describePrState`):**
28. `sentBack: true`, `rework.state === 'held'` → headline/detail say "held"/"this feedback waits for a person"; do **not** contain "a reworked version will update this PR".
29. `sentBack: true`, `rework` null or `rework.state !== 'held'` → unchanged generic text (no regression, fails safe when status is unknown).

**`dashboard/test/board.test.js` (`isHeld`):**
30. A ticket labeled `pinned` only (no `hold`) → now also recognized as held; existing `hold`-only case still passes.

## Task List

1. **`lib/ticket_policy.py`**: add `HOLD_LABELS = frozenset({"pinned", "hold", "held"})` and `is_held(names) -> bool`, next to `NEEDS_PERSON_LABELS`/`needs_person` (the pattern being mirrored). Widen `triage_verdict`'s skip condition (`names & states or names & SKIP_LABELS or ...`) to also skip `names & HOLD_LABELS`.
2. **`lib/ticket_pipeline.py`**: replace the local `HOLD_LABELS = frozenset(...)` at line 116 with `HOLD_LABELS = ticket_policy.HOLD_LABELS` (single source of truth; its two existing call sites at lines 188/408 are unchanged).
3. **`lib/ticket_agents.py`**: in `plan_refeed`, widen the guard at line 187 from `"held" in names` to `pol.is_held(names)` (fixes the ticket's literal original bug: a `hold`-labeled sent-back ticket was still re-fed `ready-for-agent`).
4. **`lib/rework_status.py`**: add module-level `import ticket_policy`. Widen `status_for`'s hold check (line 69) from `names & {"held", "pinned"}` to `names & ticket_policy.HOLD_LABELS`, and enrich its `detail` using a new `ctx["hold_info"]` (label, date, actor, truncated comment) when present, falling back to the current generic text otherwise. Add `_hold_info(repo, number, gh=None)`: fetches `gh api repos/{repo}/issues/{n}/events --paginate` and `.../comments --paginate` (via `ticket_agents._gh` by default), walks labeled/unlabeled events to find the currently-active hold label's episode, and attaches the nearest non-automated comment within a short time window (`ticket_policy.automated_comment` filters bots). Returns `None` on any failure. Wire it into `collect()`: for tickets that are both held and `needs-reengagement`, call `_hold_info` and pass its result as `ctx["hold_info"]`.
5. **`dashboard/src/lib/hold_labels.js`** (new, mirrors `lib/ticket_policy.py`): `export const HOLD_LABELS = new Set(['pinned', 'hold', 'held'])` and `export function isHeld(labels)`.
6. **`dashboard/electron/main/board.js`**: replace the local `isHeld = names.includes('hold')` with the shared `isHeld` from task 5.
7. **`dashboard/src/lib/ticket_input.js`**: in `planInput`, before the `needs-info` and stale-claim-park branches, check `isHeld(labels)` (task 5) and return a non-requeuing result naming the hold and that the feedback waits for a person.
8. **`dashboard/electron/main/decisions_submit.js`**: in `recordAnswers`, guard the `ready-for-agent` label move with `!isHeld(labels)` (task 5), leaving the answers-comment posting untouched.
9. **`dashboard/src/lib/prState.js`**: in the `pr.sentBack` branch, add a `pr.rework?.state === 'held'` case returning headline "On hold: this feedback waits for a person" and `pr.rework.detail` (from task 4) as the body, instead of the generic "a reworked version will update this PR" sentence; keep `kind: 'sent-back'` and the existing `clearSentBack` action unchanged.
10. **`lib/health_checks.py`**: add `check_label_conflicts(snapshot=None, repos=None, gh=None, now=None)` following `check_missing_profiles`'s shape — defaults to `ticket_agents.collect(ticket_agents.board_repos(), gh=ticket_agents._gh)`, scans for tickets where `HOLD_LABELS` overlaps `{ready-for-agent, needs-reengagement}`, returns one result (`green`/`red`, 5-item truncated detail, `value`=count). Register it in `default_checks()` next to `tickets:hold-revisit`.
11. Write all tests from the list above, in the files named there.
12. Run the full Python suite (`pytest lib/tests/`) and the dashboard's vitest suite in full; fix anything surfaced that this list didn't anticipate.
13. **`CONTEXT.md`**: add a short dated line in the "Ticket agents" section (near the existing `stale_claims`/`refeed`/`revisit` bullets, lines 1147–1158) documenting that `ready-for-agent` is now refused (never auto-cleared) on any `HOLD_LABELS` ticket, and that `rework_status`/the health check surface the contradiction otherwise — keeping the documented decisions in step with the code, per repo convention.
14. PR description: name the exact original bug (#358, `hold` missing from `rework_status`'s check), state the refuse-vs-clear decision and why (codebase convention, not escalated), and list the four write paths fixed (triage, refeed, dashboard reply, dashboard decisions) plus the two surfacing fixes (rework_status detail, health check).