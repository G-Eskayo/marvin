## North-star fit

**Reuses:** `v1()`'s grouped/capped list body (`docs/design/1755-dashboard-lay-user/index.html`) gets extracted into a shared helper so variant 3's "you" tile renders the *same* code path instead of its own flattened list — that's the literal mechanism for "opening into 1," not a re-description of it. The header help affordance hooks into `header(sub)`, the one function already shared by all three variants, so one change reaches all of them (DRY, matches the file's own existing pattern). Screenshot retake reuses `lib/pr_shots.py` (marvin#735, the one way PR images get pinned by commit SHA) rather than hand-rolling a new link-and-commit step. Driving the mock-up headlessly reuses `tools/browser/browser_ctl.py`, the one persistent CDP-attached browser tool already in the repo, rather than writing a one-off Playwright script (`bench/aesthetics_ab.py`'s inline pattern would duplicate what this tool already does).

**Simplest sufficient approach:** no new scaffolding, no test framework added for a file whose own commit (`86421703`) is already marked `No-test-reason: prototype, deleted once Gil picks` — a throwaway HTML mock-up doesn't earn a permanent JS test suite. The two real pieces of production code this work touches (`browser_ctl.py`'s URL-scheme check and a new `resize` command) are small, general, and get ordinary pytest coverage since they outlive this ticket.

**Resource cost:** a few lines of HTML/JS edit, two small Python additions with tests, one `pr-shots` re-run, one PR comment. No new services, no new infra.

**Phone-OS direction:** neutral — this is pre-build mock-up iteration, not shipped dashboard code yet.

**More capable or more passive:** more capable — it turns an ambiguous owner note ("make sure undo behaves correctly for every proper and improper way to trigger it") into an enumerated, checkable list that the real dashboard build can inherit verbatim, instead of a vague aspiration nobody can verify later.

**Ticket's own stated fit:** none stated (it's a process ticket, not a feature ticket) — nothing to correct.

---

## What I found

PR #1756's Decisions, already submitted by the owner:
- **direction:** `3` as home, opening into `1` for "Does anything need me?"
- **words:** plain words everywhere — **already true** in the current file (checked: no "Approve"/"Merge" leftover in any button, label, or tile; "merge" only appears inside plain-English fixture titles like "the Mac mini can't merge"). Nothing to change here.
- **tour:** first open + again from a "?" menu — **not built**: the tour currently fires only from the prototype's own bottom control bar (explicitly "not part of the design"), with no auto-first-open and no in-design "?" menu entry (only per-section hover tooltips, which are a different thing).
- **undo:** 10 seconds — **built**, but with real gaps against "correct behavior for all proper and improper ways":
  - no focus management: after acting, focus lands nowhere near the Undo button, so a keyboard-only user has no realistic way to reach it inside the 10s window (the one concrete, demonstrable defect).
  - `reset()` and the variant/tile switcher don't clear `state.lastAct` / cancel the pending timer; it currently stays harmless only by accident (the status banner's `display:none` happens to also hide the stray Undo button), not because the state machine makes it impossible. That's exactly the kind of "works by luck" thing the owner's note is flagging.
  - the 10s expiry is silent (DOM node just vanishes); nothing clears the lingering status line, so a user could still be looking at "OK'd ... Undo" text with no working button.

- `variant 3`'s tile="you" view currently renders a flat, uncapped list — the direction decision requires it to behave like variant 1 (grouped, capped, ends in "You're done for now ✓"), not its own simplified view.
- Default variant is `'1'`; must become `'3'`.
- Two memory files cite ticket #1755 "by relation" (`lib/supersession.py`'s own distinction), not by matching a Decision id — neither restates an answer to `direction`/`words`/`tour`/`undo`; both are the epic's originating complaint/pointer. **Verdict: keep both, unchanged**, with that reason stated in the PR reply — no amendment needed.
- `tools/browser/browser_ctl.py`'s `navigate` command force-prepends `https://` to anything not already `http(s)://`, so it can't open a local `file://` mock-up at all — a pre-existing gap that blocks using the repo's one browser tool to drive/screenshot this file. Needs a minimal fix (recognize any existing `scheme://`, not just http/https) as a precondition for doing the verification and screenshot work at all.

## Decisions

None. Every open point above is an implementation detail consistent with the owner's already-made picks (how to build "3 opens into 1," where a help entry lives, how to retake screenshots), not a fork in direction — resolved myself per the task's standing instruction to make a reasonable call rather than ask.

## Tests I will write/run FIRST

Ticket's "How we'll try to break it":
1. *"The notes contradict a chosen option: say so instead of guessing"* → re-fetch PR #1756's current Decisions block immediately before committing (not from this read), diff against what's assumed above; abort and report if it changed.
2. *"The PR changed since the decisions"* → same re-read, applied to the whole PR body/branch head, not just the Decisions block, right before pushing.

Misuse categories not in that list, applied to the two pieces of real code I'm adding:

`tools/browser/browser_ctl.py` (`resize` command + `navigate` scheme fix) — pytest, written first:
3. `navigate` with an existing scheme (`file://...`, `http://...`) passes through unchanged; a bare host still gets `https://` prepended (regression guard for existing behavior).
4. `navigate` with empty string / malformed URL (`"not a url"`) — defined, non-crashing behavior.
5. `resize` with non-numeric, negative, zero, and huge (e.g. 999999) width/height — rejected or clamped, not a silent bad call to CDP.
6. `resize` called before `start` (dependency not running) — same "Daemon not running" failure path as the existing commands, not a different crash.
7. `resize` called twice in a row (repeat) — idempotent, no error on the second call.

Mock-up undo correctness — driven headlessly via `browser_ctl.py` against the real file (not a mock of the DOM), one pass before my fix to confirm each gap, one pass after to confirm it's closed; recorded in the PR reply, matching how "Back" was verified for the original commit:
8. Proper: OK an item, click Undo inside 10s → item restored, counts (line-to-be-added, "N left") revert exactly.
9. Improper — expired: let the 10s elapse, confirm the button is gone and the status line no longer implies Undo is available (currently it doesn't clear — this is the fix).
10. Improper — double-trigger: click Undo, then immediately try to invoke it again (second click / repeated Enter) → no double-restore, no error.
11. Improper — navigate away mid-window: act, switch variant (or tile) before 10s, come back → Undo state is deliberately cleared, not left dangling by accident.
12. Improper — reset mid-window: act, hit Reset before 10s → no stray timer touches the fresh state later.
13. Improper — concurrent actions: act on item A, then before 10s act on item B → only B is undoable; A stays gone (single-undo-slot behavior is intentional, not a race).
14. Improper — keyboard-only: after acting, Tab from the action button → Undo is reachable within a small number of tabs, not lost at the bottom of the page (the fix: move focus to it after acting, same pattern `goBack()` already uses for the reopened row).
15. Improper — back/Esc mid-window: act, press Esc → Undo banner either persists correctly (still clickable, still correct target) or is intentionally cleared; not half-broken.

## Task List

1. Fetch PR #1756's current head and Decisions block fresh (test 1–2 above) to confirm nothing changed since this read; abort/report if it has.
2. `tools/browser/browser_ctl.py`: fix `navigate` to pass through any existing `scheme://` unchanged (only default to `https://` when none given); add a `resize <width> <height>` command using Playwright's viewport override over the existing CDP attach. Write tests 3–7 first, then the fix.
3. On branch `design/1755-lay-user-mockups`, `docs/design/1755-dashboard-lay-user/index.html`:
   a. Extract `v1()`'s grouped/capped/"You're done" list body into a shared helper; have both `v1()` and `v3()`'s `tile==='you'` branch call it, so "opening into 1" is the same code path, not a look-alike.
   b. Change the default variant from `'1'` to `'3'`.
   c. Add one "? Help" entry to the shared `header(sub)`, wired to `showTour()`.
   d. Auto-fire the tour on first load via a `localStorage` flag scoped to this prototype; make the existing `resetBtn` clear that flag too, so Reset re-demonstrates "first open" on demand (reuses the existing control instead of adding a new one).
   e. Fix undo correctness: move focus to the `#undo` button right after an action; explicitly clear `state.lastAct` and cancel `window._undoT` in `reset()` and in the variant/tile-switch handler instead of relying on the CSS hiding it by accident; clear `state.status` (not just remove the button) when the 10s window lapses.
   f. Update the per-screen explanatory notes and the README's "Verdict" line to describe the chosen combination rather than "comparing three directions," and leave the 1/2/3 switcher in place for reference.
4. Run headless checks 8–15 against the edited file via `browser_ctl.py` (before/after the undo fix); note results.
5. Retake the 1100px/820px screenshots with `browser_ctl.py resize` + `screenshot`, pin them to the new commit with `lib/pr_shots.py` (re-pin per the look-change it causes).
6. Commit on `design/1755-lay-user-mockups` with `No-test-reason: prototype, deleted once Gil picks` (unchanged precedent) plus a note that undo was verified headlessly per the scenarios above; push.
7. Reply on PR #1756 with the `<!-- marvin:decisions-addressed -->` marker: what changed, per-decision; the two memory files explicitly kept (not amended) with the "by relation, not an answer to these ids" reason; confirmation the screenshots were retaken and pinned to the new commit.