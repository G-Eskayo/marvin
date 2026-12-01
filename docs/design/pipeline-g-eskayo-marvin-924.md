## North-star fit

**Reuses, before adding anything new:**
- `docs/design/answers-are-approval-924/answer_state.js::answerState`/`canPress` — the exact button rule (merge / send-back / send / disabled / two-step), already signed off by Gil on PR #934 (merged) with 30 passing tests in `dashboard/test/answers_are_approval_proto.test.js`. This gets ported into production rather than re-derived.
- `dashboard/webhook-server/decisions.js::BUILT_MARK` / `answersAsBuilt` — the "(built here)" marker and "does this answer match what's built" check already exist (landed for marvin#987/#1261) and are already the merge-time source of truth via `decisions_cli.js` → `lib/owner_decisions.py` → `owner_decisions_gate.js`. Not re-implemented; only extended to also expose `built` per-option and a `plan` flag.
- `dashboard/electron/main/decisions_submit.js::sendBackForOptions` + its dialog-free `mr:sendBackForOptions` IPC (`index.js:1230`) — the existing precedent for a decisions-driven "send back" that skips the native confirm dialog `mr:deny` otherwise requires (ADR 0025 covers Deny's *manual* terminal actions; a decisions-driven send-back is the owner's explicit answer, already a confirmation). The new "Send back with answers" path mirrors this shape instead of reusing the dialog-gated `mr:deny` directly.
- `describePrState` (`dashboard/src/lib/prState.js`) stays the single ranked-conditions function; `ApproveDenyActions` (`MrReview.jsx`) already calls it itself, so hiding the header Approve propagates to `MrDetail.jsx` and `WorkshopItem.jsx` for free — no changes needed in either.
- `Decisions.jsx`'s existing `submitSlot` portal (#863) is reused unchanged; the one new button just renders into it like `Submit decisions` does today.

**Why this is the simplest sufficient approach:** acceptance criterion 1 (mock-up + sign-off) is already done — PR #934 merged with Gil's `(x)` answers to `look`, `unbuilt-answer`, `text-answer`, `merge-failed`, `header-line`. Nothing in that mock-up's design is still open. The remaining work is porting a already-tested pure function into the real data path and wiring two existing IPC-shaped actions (approve, send-back) behind it — not inventing new UX.

**Where it spends/saves:** spends a moderate one-time implementation cost (one pure-logic port + parser extension + two components); saves a click on every future Decisions PR (Submit, then Approve, collapses to one press) and removes a known foot-gun (pre-ticking like #858).

**Phone-OS fit:** more general/reachable — the owner's answer *is* the action everywhere this card renders (PR detail, Workshop item, eventually Mobile), one fewer round trip.

**More capable, not more passive:** the owner still makes every call (merge vs. rebuild vs. ballot); the change removes a redundant confirmation click, not a judgment step.

**Machine:** no execution-machine question here — pure JS web/Electron app code, built and tested in this worktree like any other dashboard PR.

---

## Current state (checked, not assumed)

- Acceptance criterion 1 ("Mock-up PR with all three states and Decisions for any invented wording") is **done**: PR #934, merged, with Gil's sign-off answers in its Decisions section. `git log --all --grep=924` shows no other attempt — the stuck-sweep comment on the issue is just an idle-claim release, not a denied build.
- Acceptance criteria 2–4 are **not built**: `dashboard/src/components/Decisions.jsx` still renders only "Submit decisions"; `dashboard/webhook-server/decisions.js` has no plan-marker support and no `built` flag on options; `dashboard/src/lib/prState.js` has no "answers are the approval" branch.

## Design for the remaining work

1. **`dashboard/webhook-server/decisions.js`** — extend `parseDecisions`:
   - Add `DECISIONS_PLAN_MARKER = '<!-- marvin:decisions plan -->'`; `sectionRange` recognizes either marker as the section start; `parseDecisions` returns `plan: true` when the plan marker was used (`false` otherwise), alongside the existing `present`.
   - Each option gets `built: BUILT_MARK.test(o.label)` (reusing the existing regex), label itself stays the raw markdown text (needed for exact round-trip with `applyAnswers`/`validateAnswers`, which match by literal label).
   - `summarizeDecisions` picks up `plan`/`built` for free since it spreads `parseDecisions`'s result.
   - `BUILT_MARK`/`answersAsBuilt` themselves are untouched — the merge-time gate keeps working exactly as today (criterion 4).

2. **New pure module, `dashboard/src/lib/decision_action.js`** — port `answerState`/`canPress` verbatim from `docs/design/answers-are-approval-924/answer_state.js` (same inputs/outputs: `{decisions, picks, notes, plan, status, failure} → {action, label, reason, missing, picks, unsent, busy}`), adapted to read `built` from the real parsed options instead of the mock-up's synthetic ones. The mock-up's module can then be deleted or left as a frozen design artifact (decide at task time — not a user-facing decision).

3. **`dashboard/src/components/Decisions.jsx`**:
   - Compute `decisionAction(questions, draft, notes, { plan: decisions.plan, status, failure })` from the new module.
   - For `action` ∈ {`merge`, `send-back`, `send`}: render **one** button (`decisionAction.label`), disabled when `busy`/`disabled`.
   - Keep today's "Submit decisions" rendering only for `action === 'two-step'` (old-format PRs — no behavior change there, satisfying the mock-up's "old-format PRs keep today's two steps" row).
   - `onPress`: submit only the *changed* answers (existing `changedAnswers`/`submit` call) first; then, by action:
     - `merge`: call the approve machinery (extracted per point 5) to actually merge.
     - `send-back`: call a new `window.api.mr.sendBackWithAnswers({ url, ticketNumber, reason })` mirroring `sendBackForOptions`'s shape.
     - `send`: nothing further — answers are saved, nothing merges (ballot).
   - Render each `built` option with a small "Built here" badge instead of the literal `(built here)` text; the badge never affects the raw `label` sent back to GitHub.
   - `initialDraft` needs a new-format branch: for a new-format (`anyBuilt`, not `broken`) question, an untouched pick shows the built option selected on screen but **not ticked** in the description until press — ported from `answer_state.js::effectivePicks`/`unsent` — fixing the #858 pre-ticking bug for real, not just in the mock-up.

4. **`dashboard/webhook-server/decisions.js` / `dashboard/electron/main/decisions_submit.js`** — add `sendBackWithAnswers({ prUrl, ticketNumber, reason }, { exec, deny })`, same shape as the existing `sendBackForOptions` (ticket present → `deny({ action: 'send_feedback', ... })`; else → plain `gh pr comment`). Wire a new `ipcMain.handle('mr:sendBackWithAnswers', ...)` in `index.js` next to `mr:sendBackForOptions` (no confirm dialog, matching that existing precedent), and expose it in `preload/index.js`.

5. **Approve-trigger reuse** — extract the status/progress/queued/merged state machine currently inline in `ApproveDenyActions` (`MrReview.jsx:222-314`) into a small shared hook (e.g. `useApprove(pr, { onApproved })`), used by both the header's Approve button and `Decisions.jsx`'s "Merge with these answers" button, so merge-queue/memory-wait/interrupted/reengaged handling isn't duplicated.

6. **`dashboard/src/lib/prState.js`** — after the existing `dec?.pending?.length` branch, add: when `pr.decisions?.present` and it's new-format (has any `built` option, no single-choice question with two built options) and not vague/broken, **hide** `approve` and set `note: 'Your answers decide it'` for every state reached afterward (ready/stacked/waiting-checks/tests-after-rebase/etc.) — `deny` stays as today. Old-format PRs (`decisions.plan` false and no `built` anywhere, or a broken built-marking) are untouched, preserving today's two-step Approve/Deny.

7. **Server-side merge gate** (`decisions_gate.js`, `owner_decisions_gate.js`, `lib/owner_decisions.py`) — **no changes**; this is the existing safety net for criterion 4 ("merge gate still refuses unanswered required Decisions") and must keep passing unmodified, proven by re-running `decisions.test.js` and `lib/tests/test_owner_decisions.py` (or equivalent) without edits.

8. **`docs/agents/decisions-format.md`** — document the two markers (`(built here)` on an option line, `<!-- marvin:decisions plan -->` for a mock-up/plan PR) and the one-button behavior, replacing the current silence on both.

## Decisions for the owner

None. PR #934 already carries every open question this ticket raised (`look`, `unbuilt-answer`, `text-answer`, `merge-failed`, `header-line`), all answered `[x]` and merged. Re-reading the signed-off table against the current code, nothing new surfaced during this design pass that isn't already settled there.

## Tests to write first

Mapped to the ticket's "How we'll try to break it" plus the mock-up's already-signed-off behavior table, plus misuse the ticket's list didn't name:

1. **`dashboard/test/decisions.test.js`** (extend `parseDecisions`/`summarizeDecisions`):
   - a PR with no "built here" markers (old format) → `plan: false`, no option `built: true` → falls back to two-step (this is the ticket's named fallback case).
   - the plan marker (`<!-- marvin:decisions plan -->`) is recognized as `present: true, plan: true`; a stray `(built here)` on a plan PR's option still yields `plan: true` (nothing pre-selected).
   - a `(built here)` marker never changes `label` (round-trips byte-identical through `applyAnswers`/GitHub).
   - `BUILT_MARK`/`answersAsBuilt` regression: untouched by this change (existing fixtures in `dashboard/test/fixtures/as_built/*` still produce the same results).

2. **`dashboard/test/decision_action.test.js`** (port of `answers_are_approval_proto.test.js`, against the real module): every case already there —
   - untouched built answers merge in one press; re-picking the same thing still counts as yours (unsent clears).
   - pick-any reordered/added/dropped; an optional question cleared to nothing is no answer.
   - any changed pick-one, pick-any, or optional answer → send-back, reason names both answers.
   - any note (even on a matching answer) → send-back; a whitespace-only note is not a note.
   - a written `(text)` answer → send-back; whitespace-only text does not.
   - answering a question nothing was built for → send-back (can't match built).
   - a label not on the option list is ignored, not taken as an answer (malformed/stale input).
   - a required question with no built default and nothing picked → disabled, "Answer N more".
   - a pick-one with two ticks is not an answer (disabled).
   - a plan/ballot PR: nothing pre-selected, required answers must be picked, button is "Send answers" and never merges even with a note.
   - a plan PR with a stray built marker still pre-selects nothing (marker ignored for plans).
   - a pick-one question with two built-marked options is broken → falls back to two-step (format repair needed, not a merge).
   - pressing twice: busy state while sending, second press ignored (`canPress` false).
   - a merge that fails after answers saved: answers stay, failure shown, button becomes "Try the merge again", retries only the merge (not a resubmission).
   - a changed answer discovered only after a prior failed merge → send-back, not a retry.
   - inputs are never mutated (defensive copy check).
   - **misuse the ticket's list missed**, added here:
     - empty `decisions` / `null` input → `two-step`, no crash (bad/empty input).
     - a huge malformed options array (duplicate labels, 0 options on a choice question) → doesn't throw, falls back sanely (already partially covered by `parseDecisions`'s own `problems`, but `decision_action` must not crash if handed one anyway).
     - concurrent presses from two renderer instances (simulated: two `answerState` calls with the same stale `picks` after a GitHub-side change) — covered via `followGithub`/`submitOutcome`'s existing stale-sig detection in `decisions_view.test.jsx`, extended for the new action states.

3. **`dashboard/test/decisions_view.test.jsx`** (extend): the one-button render for each action; the "Built here" badge never leaks the literal `(built here)` text into the rendered button or option; an untouched built option shows selected but `data-unsent`/equivalent until pressed (no GitHub PATCH fires); pressing "Send back with answers" calls `sendBackWithAnswers`, not `mr:deny`, and shows no native-dialog expectation; pressing "Merge with these answers" calls the shared approve path exactly once even on a double-click (debounce/busy).

4. **`dashboard/test/decisions_submit.test.js`** (extend): `sendBackWithAnswers` — ticket present → `deny` called with `action: 'send_feedback'`; no ticket (hand-made PR) → plain `gh pr comment`; a `deny` dependency failure surfaces as a result error, same shape as `sendBackForOptions`'s existing failure path (each dependency failing).

5. **`dashboard/test/pr_state.test.js`** (extend): new-format Decisions present + fully answered + CI passing → `approve: 'hidden'`, `note: 'Your answers decide it'`, `deny: 'enabled'`; same but CI failing/conflicting/needing images → those existing blocking states still win (ranking unchanged, Decisions doesn't override a harder block); old-format Decisions present → today's `decisions-pending`/`ready` behavior unchanged (regression guard).

6. **`decisions.test.js` / existing Python gate tests** — explicit regression test: a required decision left unanswered still produces `DECISIONS_PENDING` at `assertDecisions`/the merge server, proving criterion 4 holds even though the client path changed (wrong permissions / stale-state case: client says ready, merge server re-checks and still refuses — already covered by `decisions_gate.js`'s own fresh read, add one test that simulates the client racing ahead of GitHub's stored body).

7. **`dashboard/test/mr_groups.test.js`, `workshop_item.test.jsx`** — spot-check: a new-format fully-answered Decisions PR still groups under "Needs you" and still renders inside the Workshop next-step bar's `submitSlot` exactly as before (no layout regression).

## Task List

1. Extend `dashboard/webhook-server/decisions.js`: add `DECISIONS_PLAN_MARKER`, `plan` flag on `parseDecisions`'s result, `built` flag per option; write/extend `decisions.test.js` first per the list above.
2. Port `answer_state.js` into `dashboard/src/lib/decision_action.js`, wired to the real `built`/`plan` fields; port `answers_are_approval_proto.test.js` into `dashboard/test/decision_action.test.js` plus the added misuse cases.
3. Add `sendBackWithAnswers` to `decisions_submit.js`, the `mr:sendBackWithAnswers` IPC handler in `index.js`, and its `preload/index.js` exposure; extend `decisions_submit.test.js`.
4. Extract the approve/merge status machine from `ApproveDenyActions` (`MrReview.jsx`) into a shared `useApprove` hook; update `ApproveDenyActions` to use it (no behavior change — regression-tested by the existing `MrReview`/`mr_detail` tests staying green).
5. Update `Decisions.jsx`: new-format single-button rendering via `decision_action.js`, new-format `initialDraft` (built-default-but-unsent), "Built here" badge, wiring to submit → merge/send-back/send; extend `decisions_view.test.jsx`.
6. Update `prState.js`: hide header Approve and set the "Your answers decide it" note for new-format, fully-answered Decisions PRs, without disturbing the existing ranked blockers; extend `pr_state.test.js`.
7. Update `docs/agents/decisions-format.md` with the two markers and the one-button behavior.
8. Full dashboard suite run (`vitest`) plus the Python decisions-gate tests, confirming no regressions; spot-check `mr_groups.test.js`/`workshop_item.test.jsx` placement is unchanged.
9. Build the real PR with screenshots of the real app (not the mock-up) showing all three states (merge/send-back/ballot) per `feedback-simulator-screenshots-in-tickets`/showing-things conventions, referencing PR #934's sign-off as the design source.