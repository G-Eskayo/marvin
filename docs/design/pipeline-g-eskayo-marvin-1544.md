## North-star fit

**Reuses, before adding anything new:**
- `lib/ticket_pipeline.py:_order_key` (the single sort key `ticket_queue.py` already treats as the one source of truth, ADR 0053) — extended with new tuple elements, not replaced.
- `lib/dispatch_concurrency.py:DEFAULTS` / `validate()` / `load()` — the existing "config field invalid or missing → safe default, never a stall" pattern (already used for `max_total`/`max_per_project`) is the pattern the WIP cap reuses verbatim, not a new config loader.
- `lib/ticket_evidence.py:evidence_for`/`verdict` — already computed once per repo per scan inside `_unclaimed_ready_tickets` (lines 187‑210) for the "work already exists" guard; the "branch is gone" check for `review-findings` reuses that same evidence, zero new GitHub calls.
- `lib/fit_check.py:_default_judge`/`judge_if_flagged` — the existing "ask a clean Haiku judge one question, fail open on no answer" shape is reused for the pre-build supersede check (new tiny module, same call pattern: `marvin_launcher.launch("judge", ..., model="claude-haiku-4-5-20251001", tools="", permission_mode=None)`).
- `lib/run_ticket.py:_park_stuck_ticket`'s hand-off shape (needs-info + remove ready-for-agent/claim + comment with `HANDOFF_MARKER` + `mr_notification.notify_needs_you`) is mirrored (not imported — see Decisions/notes below on why) for the supersede hand-off.
- `mr_raiser.py:_default_comment_on_ticket`'s existing "clear a stale state label once real work supersedes it" line (already removes `needs-reengagement`) is extended by one more label, not duplicated.

**Simplest sufficient approach:** everything is ordering/filtering on dicts already in memory (`_order_key`, a WIP-cap filter, one config field) plus one narrow, already-fetched evidence check; the only genuinely new I/O is one Haiku call, and only for the single ticket about to be dispatched when it's old enough to need a recheck — not a sweep over the whole backlog.

**Resources:** no new per-scan GitHub calls (WIP count and finishing-kind both reuse data `_unclaimed_ready_tickets` already fetches); the one new cost is ≤1 cheap Haiku call per scan, only when the chosen ticket is stale enough to need the recheck.

**Phone-OS direction:** neutral — pure backend scheduling.

**More capable or more passive:** more capable — it stops new work from silently crowding out unfinished work and historical tickets, which is exactly Gil's stated complaint ("new on top of new"), while leaving every actual build decision to the existing agent/human flow.

**Machine:** runs inside the existing hourly scanner (`ticket_pipeline.py`), on whichever Mac runs the scan today — no new host.

**Ticket's own stated fit ("North star: 1 and 3")** checks out against the code: this is a resource-minimising scheduling refinement (1) that keeps real foundational work moving instead of starving it under new tickets (3). No correction needed.

---

## Tests to write first

From "How we'll try to break it" (plus required misuse categories):

1. **WIP cap reached, p0 bug waiting** → the bug and a main-red ticket still get returned by `_unclaimed_ready_tickets`/dispatched; a same-scan plain feature ticket (no bug/finishing/main-red/owner-decisions label) is filtered out.
2. **WIP cap reached, owner-decisions ticket waiting** → still dispatched (exempt, same as bugs).
3. **WIP cap reached, a finishing-tier ticket itself** → still dispatched (the cap limits *new* tickets, not the finishing ones being counted).
4. **A `review-findings` ticket whose PR/branch no longer exists** (no `open-pr`/`branch` evidence) → `finishing_kind` returns `None`; it sorts by its ordinary tier, never blocks or crashes the queue.
5. **A `needs-reengagement` (sent-back) ticket with no open PR yet** → still counts as finishing (sent-back rework doesn't require an existing branch).
6. **A `findings-pending` reparked ticket** → sorts in the finishing tier regardless of branch state.
7. **Two tickets, same repo, identical tier and identical `createdAt`** → deterministic order (ticket number as final tiebreak), same result called twice / from two "machines" (two independent calls on the same input).
8. **A 60-day-old ticket a later ticket supersedes** → the pre-build judge call returns `superseded=True`; `_dispatch_one` hands it to a person (needs-info, `ready-for-agent`/claim removed, comment naming the superseding ticket) and moves on to the next candidate in the same scan, never building it.
9. **A 60-day-old ticket that is NOT superseded** → judge says no; it builds normally, no hand-off.
10. **The supersede judge call fails/times out/returns garbage** → fails open: ticket builds normally (never stalls dispatch).
11. **`wip_cap` set to `0`, `-1`, `"five"`, or missing from `config/dispatch.json`** → `dispatch_concurrency.validate()` falls back to the default (5), never stalls dispatch (mirrors the existing `max_total`/`max_per_project` fallback test shape).
12. **`config/dispatch.json` itself missing or unreadable/invalid JSON** → same safe default, already covered by `dispatch_concurrency.load()`'s existing fallback — add one regression test pinning `wip_cap` specifically.
13. **Evidence facts unreadable** (`_evidence_facts` returns `None`) → finishing-kind check for `review-findings` fails open (doesn't demote a draft just because GitHub/git couldn't be read this scan).
14. **A person manually adds `priority:p0` to a plain feature ticket while the WIP cap is tripped** → it still waits (the cap isn't escaped by a priority label, only by bug/finishing/main-red/owner-decisions).
15. **Empty ready list / no finishing items open at all** → `wip_count` is 0, cap never filters anything (no regression on the common case).
16. **Existing `test_a_bare_bug_is_picked_before_a_feature_that_unblocks_two`, `test_with_the_same_priority_label_a_bug_is_picked_before_a_non_bug`** → must still pass (bug tier still beats a bare/scored feature).
17. **Existing `test_a_feature_with_a_hard_deadline_three_days_away_still_beats_a_bare_bug`** → outcome depends on Decision D1 below; whichever option is chosen, this test is updated to match deliberately, not left silently contradicted.
18. **`ticket_queue.py`'s `build_queue`** (dashboard "Next up" strip) → still produces the identical order `_order_key` produces (single source of truth, ADR 0053) after the tuple changes — regression test on `current_queue()`'s shape.

---

## Decisions

```
<!-- marvin:decisions -->
### bug_tier: Does a near hard-deadline ticket still outrank the new bug tier?
- [ ] A: No — bugs unconditionally beat every ticket in the "new tickets by priority" tier, deadlines included. Simplest reading of the ticket's literal tier list; supersedes ADR 0047/0054's "a hard deadline ≤14 days scores p0, ahead of a bare bug." The existing test `test_a_feature_with_a_hard_deadline_three_days_away_still_beats_a_bare_bug` is rewritten to expect the bug first.
- [ ] B: Yes — keep ADR 0047/0054's escape hatch: a ticket whose score (or an explicit `priority:p0` label) reaches the top tier still outranks a bare/lower-scored bug; only bugs that don't have that escape lose to the new bug tier. The existing test is kept as-is.

### recheck_age: How old must a ticket be before the pre-build supersede check runs?
- [ ] A: 30 days — matches the staleness line Gil cited in the ticket's own Purpose ("109 of 187 are over 30 days").
- [ ] B: 60 days — matches the literal example in the ticket's own break-it bullet ("A 60-day-old ticket…").
```

---

## Task List

1. `lib/ticket_policy.py`: add `FINDINGS_PENDING_LABEL = "findings-pending"` and `finishing_kind(issue, has_open_branch) -> str | None`, covering `review-findings` (only while `has_open_branch`), `needs-reengagement`, and `FINDINGS_PENDING_LABEL`. Pure, no I/O, matching the module's existing contract.
2. `lib/run_ticket.py`: in `_park_stuck_ticket`, when `findings` is non-empty, also add the `findings-pending` label (best effort, same `gh issue edit --add-label` call shape already used there).
3. `lib/mr_raiser.py`: in `_default_comment_on_ticket`, also best-effort remove `findings-pending` alongside the existing `needs-reengagement` removal, once a normal (non-draft) PR is raised.
4. `lib/dispatch_concurrency.py`: add `"wip_cap": 5` to `DEFAULTS`, and a validation rule in `validate()` (whole number ≥ 1, else fall back to default + a problem string), matching the existing `max_total`/`max_per_project` pattern.
5. `lib/ticket_pipeline.py` — `_unclaimed_ready_tickets`:
   - Compute `wip_count` from the full `issues` list (open tickets carrying `review-findings` or `needs-reengagement`), and `wip_cap` from `dispatch_concurrency.load()` (injectable for tests).
   - Inside the existing `facts is not None` evidence loop, stamp `i["_finishing"] = ticket_policy.finishing_kind(i, has_open_branch=...)` using the `ev` already computed there; when `facts is None`, stamp with `has_open_branch=True` (fail open).
   - After sorting, if `wip_count > wip_cap`, filter out tickets that are not main-red / owner-decisions / bug / finishing (`_wip_cap_exempt` helper).
6. `lib/ticket_pipeline.py` — rewrite `_order_key` to the new tuple: `(not main-red, not owner-decisions, not finishing, not bug, priority rank, not labelled, createdAt, ticket number)`, per the Decisions above for the bug/deadline interaction.
7. New `lib/spec_recheck.py`, mirroring `lib/fit_check.py`'s judge pattern: `is_stale(ticket, now, days)`, `check(ticket, candidates, judge=_default_judge) -> dict | None` (fails open on any judge failure), `_default_judge` (Haiku, `tools=""`, `permission_mode=None`).
8. `lib/ticket_pipeline.py` — `_dispatch_one`: after the existing `_retry_not_before` backoff check, call `spec_recheck.is_stale`/`check` for the candidate ticket; on a confirmed supersede verdict, hand the ticket to a person (mirroring `run_ticket._park_stuck_ticket`'s shape locally — not importing `run_ticket`, to keep the scanner process's existing dependency boundary) and return a new `"superseded"` outcome.
9. `lib/ticket_pipeline.py` — `_scan`'s dispatch loop: handle `outcome == "superseded"` the same way as `"backoff"` (pop the ticket, continue to the next candidate this same scan).
10. Write all tests from the list above in `lib/tests/test_ticket_pipeline.py` (ordering/WIP-cap/supersede), `lib/tests/test_ticket_policy.py` (`finishing_kind`), `lib/tests/test_dispatch_concurrency.py` (`wip_cap` validation), `lib/tests/test_ticket_queue.py` (dashboard queue regression), and a new `lib/tests/test_spec_recheck.py`.
11. New ADR `docs/adr/0086-finishing-tier-and-wip-cap.md`, recording the tier order, the WIP cap, the pre-build supersede check, and the explicit adjustment to ADR 0047/0054 per whichever Decision option Gil picks.
12. Update `docs/life-of-a-ticket.md`'s dispatch-order description and `CONTEXT.md` with a short new entry, once the Decisions are answered and the code matches.