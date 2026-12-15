## North-star fit

**Reuses:** `lib/ticket_policy.py` (home of `triage_verdict`, `human_task_gaps`, `automated_comment` — `ask_quality` joins them as a sibling pure-ish rule), `lib/decisions_check.py`'s one parser indirection (`decisions_cli.js` → `dashboard/webhook-server/decisions.js`'s already-exported `pendingDecisions`, just not yet surfaced through the CLI), the `bin/gh` choke-point pattern used by `decisions_check.gate` and `pr_ticket_check.gate` (same `gate(argv, say, log, ask=...)` shape, same logged-override convention — `MARVIN_DECISIONS_OK`/`MARVIN_NO_TICKET` → `MARVIN_ASK_OK`), and `next_step.js`'s **existing** Decisions-aware stuck/yours split (`pendingAsks`/`askOrNull`), which already sends a failed-build park with no Decisions ask to `stuck` and one with a pending Decisions ask to `yours` — confirmed by reading the code, not assumed.

**Simplest sufficient:** no new label (the source plan explicitly forbids a sixth state), no dashboard production-code change for AC4 (the routing is already correct; it's untested for the exact "needs-info label but no ask" shape because the test fixture helper auto-injects a fake pending ask for every `needs-info` ticket). The only genuinely new code is the `ask_quality()` predicate, a small `lib/ask_check.py` gate mirroring two existing gates, one field added to `decisions_cli.js`'s JSON (reusing an already-exported function), and narrow call-site changes.

**Tokens/resources:** zero model calls — `ask_quality` is deterministic regex + the existing node-based Decisions parser (already paid for elsewhere). No new GitHub reads beyond what `_park_stuck_ticket`/`plan_triage` already do, except the `bin/gh` gate's one `issue view` fetch, which only fires on an actual `--add-label needs-info` call (rare) and fails open on any error, same cost profile as `pr_ticket_check.gate`.

**More capable or more passive?** Directly serves north star 3: it stops routing "MARVIN failed to build this" (G1(c) in the source plan — 63 of today's 110 needs-info tickets) into Gil's Your move as a chore with no real question, while still reaching him with a genuine ask when one exists (the signing-certificate case). It leaves the mechanism in place (not a new label) rather than inventing machinery.

**Blocked-by note (correction):** the ticket's "Blocked by" field names #1229 (the replay fixture/scorer), which is itself still open and labelled `needs-info`. Reading #1229's acceptance criteria, it scores `ticket_policy` verdicts against a hand-labelled fixture — it doesn't gate *writing* `ask_quality()` itself, only the backlog-wide accuracy claim in the restart's Phase-0→1 gate. None of #1234's four ACs depend on that fixture existing. I'm proceeding with the plan on that basis rather than treating this as blocking, and noting it so it isn't silently ignored.

## Key design decisions (made, with reasoning — not asking the owner)

1. **`_park_stuck_ticket` keeps adding `needs-info` for an ordinary build failure**, but passes a logged `MARVIN_ASK_OK` override on that `gh` call. Reason: `lib/tests/test_run_ticket.py::test_parking_adds_needs_info_before_removing_ready_for_agent` and its surrounding comment document a real, already-fixed bug (#133) — without a state label, triage treats a parked ticket as untriaged and can put it straight back to `ready-for-agent`, restarting the failure loop. Removing `needs-info` here would reintroduce that bug. The override is the existing, documented escape valve for "MARVIN owns this gap, not Gil" (AC3 literally anticipates "a logged override"), and it gives Phase-1's dry-run diff a free signal: every override logged is one more data point for "how many needs-info entries aren't real asks" (O4 in the source plan).
2. **`plan_triage` does *not* override** — when its candidate needs-info comment fails `ask_quality` (true today for every verdict, since the template is a bare missing-sections list), it simply skips emitting the `add_label`/`comment` actions for that ticket this pass. Nothing regresses (the ticket just stays `needs-triage`, outcome row 4 in the source plan), and this is the one behavior change in scope for F that measurably shrinks Your move before D/E (rules v2 / drafting) ship.
3. **A park only reaches Your move via a real Decisions block in the body**, not a bare "What we still need from you" comment list, because `next_step.js`'s `pendingAsks` only reads `t.decisions.pending` — a comment-only form-2 ask wouldn't be recognized by the dashboard's existing routing. `_park_stuck_ticket` gains an optional `ask_body: str | None` parameter (a fully-formed `## Decisions` section the caller supplies); when given and it parses with an open required question, it's spliced into the body in the *same* `gh issue edit --add-label needs-info --body-file -` call, so `ask_quality` passes without needing the override, and the dashboard already shows it in `yours`. No caller passes this today (automatically classifying "this failure is a person-only need" is future work, plausibly ticket G or a `diagnose` integration) — the parameter exists so the mechanism is real and testable now, per the ticket's own break-it case.

## Tests to write first

**`lib/tests/test_ticket_policy.py` — `ask_quality(body, comment='')`:**
- Decisions block, one open required question → passes (`[]`).
- Decisions block, every question answered → fails.
- Decisions block with only optional questions → fails (ticket's own break-it case).
- Decisions block with one option (`problems` non-empty) → fails, not treated as a real pending ask.
- Decisions block that doesn't parse at all (duplicate ids, no questions) → fails.
- `decisions_check.parse` returns `None` (node missing / subprocess error) → doesn't crash, falls through to forms 2/3, fails closed for form 1.
- "What we still need from you" list, every item ends in `?` and is specific → passes.
- Same list, every item is "more info?" → fails (ticket's own break-it case).
- Same list, mixed (some real "?" questions, some generic/non-`?`) → fails (the plan says "each ending in '?'" — all-or-nothing).
- The list heading inside a fenced code block → doesn't count (mirrors `has_break_it`'s code-fence stripping).
- Ready-for-human with a complete `## Your task` (all four fields non-empty) → passes.
- Ready-for-human `## Your task` with one empty field → fails (ticket's own break-it case).
- Empty/`None` body and empty/`None` comment → fails, no crash.
- Huge body (60 KB+) with a valid ask near the end → still detected, no timeout/crash.
- CRLF line endings, `###` heading depth, Unicode apostrophes in "we'll" → doesn't break detection (same adversarial set as #1229's fixture).
- Calling it twice with the same input gives the same result (pure, no hidden state).
- The ask can live in the comment alone (body has none) and vice versa — either satisfies it.

**`lib/tests/test_ask_check.py` (new, mirrors `test_pr_ticket_check.py`):**
- `gh issue edit N --add-label needs-info` with no ask anywhere (fetched body/comments both bare) → refused, `ASK_MISSING`, logged.
- Same call with `MARVIN_ASK_OK="<reason>"` set → passes through, logged, not refused.
- Empty-string override → does **not** bypass (same rule as `decisions_check`).
- `--add-label needs-info --body-file -` where the piped body carries a valid Decisions block → passes without needing `ask()` at all (reuses `decisions_check.body_call`).
- `--add-label needs-info` where the *fetched* latest comment (not the body) carries a valid "What we still need from you" list → passes.
- `--add-label bug` (not needs-info) → no-op, `ask()` never called.
- `issue edit` with no issue number / malformed argv → doesn't crash, fails open.
- `ask()` raising (network/auth failure) → fails open with a `say()` warning, never blocks the call.
- A person at a terminal running the same command by hand → refused the same way as an agent (no special-casing).

**`lib/tests/test_run_ticket.py` — `_park_stuck_ticket`:**
- No `ask_body` (today's shape) → still adds `needs-info` *before* removing `ready-for-agent` (existing invariant, must not regress — reuse `test_parking_adds_needs_info_before_removing_ready_for_agent`'s assertion), and the `needs-info` edit call carries `MARVIN_ASK_OK` in its environment.
- No `ask_body` → `mr_notification.notify_needs_you` is **not** called (today it always is — this is the one behavioral change here).
- Valid `ask_body` (parses, one open required question) → spliced into the same edit call's new body, no override needed, `notify_needs_you` **is** called.
- Invalid `ask_body` (e.g. one option) → falls back to the override path, no crash, no silently-claimed ask.
- A failing `gh` call anywhere in the sequence still completes the rest (reuse `test_a_failing_gh_call_never_stops_the_rest_of_the_park`'s pattern).
- The `too_vague` park path (same function, different `headline`) behaves identically — no `ask_body` by default, so also override-path/Stuck.

**`lib/tests/test_ticket_agents.py` — `plan_triage`:**
- A needs-info verdict whose auto-comment fails `ask_quality` → no `add_label`/`comment` actions emitted; ticket untouched this pass.
- A needs-info verdict whose comment *would* pass (future-proofing, once D/E exist) → actions emitted as today.
- ready-for-agent / ready-for-human verdicts are unaffected (no `ask_quality` call at all).
- The `recheck` branch (ticket already owned needs-info) is unaffected regardless of `ask_quality`.

**`dashboard/test/workshop_now.test.jsx` — `next_step.js ticketStep`:**
- A park (`column: 'blocked'`, `reason: 'Pipeline failed at ...'`) with `needs-info` and **no** `decisions.pending` (explicit `decisions: null`, overriding the test helper's default injection) → section `'stuck'`, not `'yours'`.
- The same park **with** a genuine `decisions.pending` ask → section `'yours'` (locks in the signing-certificate break-it case).
- A park with `needs-info` and decisions `{pending: [], answered: true}` (MARVIN must act on answers) → still `'stuck'`/`'marvin'`, not `'yours'` (existing behavior, add explicit coverage tied to this ticket).

## Decisions

No open question for the owner: the two judgment calls above (override vs. skip; Decisions-block-only for park asks) are implementation-scoping calls justified by existing invariants and dashboard plumbing, not product choices, so they're made rather than parked.

## Task List

1. `dashboard/webhook-server/decisions_cli.js`: add `pending: pendingDecisions(parseDecisions(body))` to its JSON output (reuses the existing exported `pendingDecisions`).
2. `lib/ticket_policy.py`: add `ask_quality(body, comment='') -> list[str]` (forms 1–3 from section 4 step 3), reusing `decisions_check.parse`, `human_task_gaps`, and a new small "What we still need from you" list extractor + generic-filler denylist.
3. `lib/ask_check.py` (new): `gate(argv, say, log, env=os.environ, ask=None)`, mirroring `decisions_check.gate`/`pr_ticket_check.gate`; detects `issue edit ... --add-label needs-info`, prefers a same-call `--body`/`--body-file` (via `decisions_check.body_call`), else fetches via `ask()`; `MARVIN_ASK_OK` override.
4. `bin/gh`: wire `ask_check.gate` into `main()` alongside the `decisions_check`/`pr_ticket_check` gates.
5. `lib/run_ticket.py`: `_park_stuck_ticket` gains `ask_body: str | None = None`; no-ask path passes `MARVIN_ASK_OK` via `env=` on the needs-info edit call and skips `notify_needs_you`; valid-`ask_body` path folds it into the same call's `--body-file` and keeps `notify_needs_you`.
6. `lib/ticket_agents.py`: `plan_triage` computes the needs-info comment first, calls `ask_quality`, and skips the `add_label`/`comment`/category actions for that ticket when it fails.
7. `dashboard/test/workshop_now.test.jsx`: add the three `ticketStep` cases above (no production `next_step.js` change expected, but verify before assuming).
8. Run the full Python + dashboard suites (per the full-suites-before-hand-merge rule) and confirm no regression in `test_run_ticket.py`'s existing park ordering/comment tests.