## North-star fit

**Reuses before adding anything new:** no new file or mechanism — `isRedTicket` (`dashboard/webhook-server/merge_order.js:41-43`) and its Python twin `is_red_ticket` (`lib/pr_ticket_check.py:77-99`, named "the Python twin of merge_order.js's isRedTicket" in `docs/design/pipeline-g-eskayo-marvin-1094.md:8`) already exist and are called from every place that needs "is main red": `mainStateFrom` (JS merge queue), `red_ticket_warning` (the `bin/gh` PR warning), and `lib/auto_merge_regression.py:_main_green` (rung-3 auto-merge, ADR 0064). The fix shrinks each function by deleting its second branch; nothing new is introduced.

**Why this is the simplest sufficient approach:** the bug is one extra `||` clause in each of two mirrored functions. Deleting the `l.has('bug') && l.has('priority:p0') && FIX_TITLE.test(...)` branch (and its Python equivalent) removes the hold at its single choke point — every caller (`mainStateFrom`, `isFixTicket`, `red_ticket_warning`, `_main_green`) inherits the fix automatically, matching the "catch repeated mistakes, fix at the root" rule.

**Where it spends/saves resources:** pure deletion — fewer branches, fewer regex evaluations, no new code path. Saves the recurrence cost of this exact incident (20 PRs blocked ~17h on 2026-12-03).

**Phone-OS direction:** neutral — queue-correctness plumbing, not reachability.

**More capable or more passive:** more capable — Gil (or any ticket agent) can raise an ordinary ticket's priority to p0 without fear of silently freezing the merge queue; nobody has to notice and manually downgrade it under time pressure, as happened on 2026-12-03.

**Does a north star argue against it?** No. North star 1 ("shed low-priority work, keep flying"): a title-sniffing heuristic that misfires on real incidents (it mistook ticket #1094 itself, a *design* ticket, for a main-red *alarm*) is exactly the low-value complexity to shed.

I checked the ticket's own "North star" line (the ticket doesn't state one explicitly beyond "minimise resources, maximise capability") against the code — it holds; no correction needed.

## Scope found beyond the ticket's literal text

The ticket names only `dashboard/webhook-server/merge_order.js`, but the same title-sniffing branch is duplicated in `lib/pr_ticket_check.py:is_red_ticket` (the documented "Python twin"), and that function gates real merges too, not just a warning: `lib/auto_merge_regression.py:266` (`_main_green`) calls it to decide whether rung-3 auto-merge may fire. Leaving it would mean the same priority-bump-holds-everything bug still exists for auto-merge after this PR claims to have fixed it. In scope.

Also in scope (doc correctness, no behavior): `docs/agents/issue-tracker.md:31` states the red-ticket definition in prose ("a main-red ticket, or bug+p0 titled 'Main red'") — must be corrected to match, since it's a rule document other agents read.

## Decisions

<!-- marvin:decisions -->
### title-path-fate: Remove the title-matching path entirely, or keep it as a non-blocking hint?
- [ ] A: Remove it completely from both `isRedTicket` (JS) and `is_red_ticket` (Python) — only the `main-red` label counts anywhere. (Recommended: no existing Workshop UI surfaces a per-ticket "hint" today — confirmed by searching `dashboard/src/components/*` and `dashboard/src/lib/workshop_item.js`, nothing matches `main-red`/`redTicket` there — so "keep it as a hint" means building new UI with no current consumer. Simplest sufficient fix per the Colton check: delete the branch that caused the incident, add nothing.)
- [ ] B: Keep `FIX_TITLE` and surface it as a dismissable, non-blocking note on the ticket's Workshop card ("title mentions 'main red' — add the `main-red` label if this is a real alarm"), never feeding `isRedTicket`/`red`. Costs a new Workshop affordance and its own tests; no existing pattern to extend it from.
<!-- /marvin:decisions -->

I'll implement against **A** (matches the ticket's primary instruction — "Remove the title path, **or** keep it..." lists removal first, and it's the lower-cost, lower-risk option); the PR carries this block so Gil can pick B with one click, which would turn step 1 below into "keep `FIX_TITLE` exported but stop feeding it into `isRedTicket`; add the Workshop note" instead. Nothing here blocks starting the work.

## Tests first

From the ticket's "How we'll try to break it" (one named test) plus misuse it didn't name:

1. **The named test:** an open `bug`+`priority:p0` ticket titled `"Main red root cause 1: GitHub CI is the one judge of main…"` (the literal title of real ticket #1094) with GitHub CI on main's head `passing` → `mainStateFrom({issues, mainCi: 'passing', headSha}).red` is `false`, and `mergeOrder([pr], mainState, queue).next` is **not** blocked by it (no PR says `waits for #N` naming that ticket). Replaces the now-wrong assertion in `dashboard/test/merge_queue_main_state.test.js:42-46`.
2. Same shape, Python side: `pt.is_red_ticket({"labels": ["bug","priority:p0"], "title": "Main red root cause 1: ..."})` → `False`. Replaces `lib/tests/test_pr_ticket_check.py:250-252` (`test_is_red_ticket_with_bug_p0_and_title`).
3. **Auto-merge gate**, the real hold this bug also causes: `lib/tests/test_auto_merge_regression.py:303-304` (`test_main_green_...` with a bug+p0-titled issue and `GREEN_RUN`) currently asserts `_main_green(...) is False` — flip to `True`: a title-only match must not block rung-3 auto-merge either.
4. **The main-red label still works** (regression guard, don't just delete coverage): `isRedTicket`/`is_red_ticket` with label `main-red` alone (no bug/p0/matching title) → `True`, and still holds `mergeOrder`/`_main_green`. (`dashboard/test/merge_order.test.js:64-66`'s existing `red` fixture already covers this; keep it as-is.)
5. **Bad/empty/huge input:** `isRedTicket(null)`, `isRedTicket({})`, `isRedTicket({labels: null})`, `isRedTicket({labels: 'not-an-array'})` → `false`/no throw (JS has no such guard today for `null` issue — `labelNames` already defends via `item?.labels || []`; add an explicit test). Python side already has `test_is_red_ticket_defensively_handles_missing_data` (keep, still passes — it tests the label-only path, untouched).
6. **Case-insensitivity on the one remaining signal:** `lib/tests/test_pr_ticket_check.py:260-261` (`test_is_red_ticket_case_insensitive_on_labels`) currently proves case-insensitivity via the bug+p0+title path with *no* `main-red` label — that input must now return `False`. Rewrite it to prove case-insensitivity on the `main-red` label itself (e.g. `{"labels": ["MAIN-RED"]}` → `True`), since that's the only path left.
7. **A ticket with `main-red` label but an unrelated title** (e.g. "Flaky image upload") still counts as red — proves the fix didn't accidentally start requiring the title too.
8. **A closed ticket matching the old title+label combo** → still `false` (closed tickets never count) — extend existing closed-ticket coverage (`merge_order.test.js:130-133`) with a bug+p0-titled, closed case.
9. **Two tickets, one real (label) one a title-only false alarm:** `dashboard/test/merge_order.test.js:149-156` (`'with two red tickets...'`) currently uses a second ticket (#979) that only qualifies via title+bug+p0 — rewrite so only ticket #978 (`main-red` label) is red, #979 (bug+p0, matching title, no label) is not, and assert the PR closing #979 does **not** jump the queue while the PR closing #978 does.
10. **The "also goes" test** (`merge_order.test.js:83-89`) mixes an incident-ticket case (keep, unaffected) with a hand-filed bug+p0 "Main red: vitest" case that currently asserts `handFiled.red === true` — flip to `false` and assert the PR closing it does **not** become `next` (it merges in normal queue order, not as the red-queue jumper).
11. **The `bin/gh` warning text** (`red_ticket_warning`, `lib/pr_ticket_check.py:112-132`): a PR body with `Part of #N` where #N is bug+p0-titled-but-unlabeled → no warning at all now (previously warned "Main merges are blocked" — a false claim after this fix). Add a test in `lib/tests/test_pr_ticket_check.py` covering this.
12. **Repeats/concurrency:** `mainStateFrom` called twice with the same issue list → same `red`/`redTickets` each time (pure function, already true; add one assertion rather than new machinery).
13. **Each dependency failing:** `_main_green`'s `gh` call for `issue list` throwing → still fails closed (`False`), unaffected by this change but re-run as regression (`lib/tests/test_auto_merge_regression.py` already has this pattern for other failures — confirm it still passes untouched).

Test against the real collaborator where possible: dashboard tests already use real `mainStateFrom`/`mergeOrder` (not mocks) over fixture issue/PR objects — no behavior is hidden behind a mock here; Python tests call the real `pt.is_red_ticket`/`amr._main_green` with a fake-but-shape-correct `gh`.

## Task List

1. `dashboard/webhook-server/merge_order.js`: in `isRedTicket`, delete the `(l.has('bug') && l.has('priority:p0') && FIX_TITLE.test(...))` branch — `main-red` label only. Remove the now-unused `FIX_TITLE` export and its line comment at `merge_order.js:40` (update to "CI's own (label main-red, lib/main_red.py), or a person's hand-filed ticket — also marked by the main-red label, never by wording").
2. `lib/pr_ticket_check.py`: mirror the same deletion in `is_red_ticket` (drop the `bug`+`priority:p0`+`FIX_TITLE` branch, keep `main-red` label check); remove the unused `FIX_TITLE` regex; update the module docstring (line 18-19) and `is_red_ticket`'s own docstring (line 78) to drop "or bug+p0 titled 'Main red'".
3. `docs/agents/issue-tracker.md:31`: update "a red ticket (a main-red ticket, or bug+p0 titled 'Main red')" → "a red ticket (labelled `main-red`)".
4. `dashboard/test/merge_queue_main_state.test.js`: rewrite the hand-filed-title assertions at lines 42-46 per test 1 above; rename the `it(...)` description to drop "or a hand-filed bug+p0 'Main is red'".
5. `dashboard/test/merge_order.test.js`: update the three affected `it` blocks (lines 83-89, 149-156, plus add a new one for test 1/7/8) per tests 4, 7, 8, 9, 10 above.
6. `lib/tests/test_pr_ticket_check.py`: update `test_is_red_ticket_with_bug_p0_and_title` → rename/rewrite to assert `False` (test 2); rewrite `test_is_red_ticket_case_insensitive_on_labels` to use the `main-red` label (test 6); add the `red_ticket_warning` no-longer-warns test (test 11).
7. `lib/tests/test_auto_merge_regression.py`: flip the assertion at lines 303-304 to `True` (test 3); rename its `it`/`def` name away from "bug_p0_title_blocks" wording.
8. `lib/auto_merge_regression.py:253-254`: update `_main_green`'s docstring (currently says "the main-red label, or a hand-filed bug+p0 'Main is red'") to say "the main-red label only".
9. Run the full dashboard (`vitest`) and Python (`pytest lib/tests/test_pr_ticket_check.py lib/tests/test_auto_merge_regression.py`) suites, plus the full suites per "Full suites before a hand-merge" discipline, before opening the PR.
10. `CONTEXT.md`: add a dated entry (2026-12-04, marvin#1546) near the existing "GitHub CI is the one judge of main (2026-12-02, marvin#1094)" entry, recording that `isRedTicket`/`is_red_ticket` now count only the `main-red` label — the bug+p0+title path let a priority bump on ticket #1094 itself hold all 20 open PRs for ~17h on 2026-12-03, and the fix removed that path rather than scoping it narrower.
11. Open the PR with the Decisions block above verbatim, `Closes #1546`.