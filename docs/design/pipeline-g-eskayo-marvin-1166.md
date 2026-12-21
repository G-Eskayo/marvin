## North-star fit

**Reuses**: `morning_brief._deadlines()` (`lib/morning_brief.py:109-117`) and the shared catalog overrides file it already reads (`~/.claude/catalog/overrides.json`, also read by `ticket_agents.due_for_repo` at `lib/ticket_agents.py:515-523`, which is dispatch's single read path per `lib/ticket_pipeline.py:722-725`). The ticket's own "what to build" names this exact pair ("the deadline source the morning brief reads (`_deadlines()`, catalog overrides)"), so the generalization happens in the file that already serves both consumers — no second mechanism. For topics, I reuse slice 1's already-shipped output verbatim: `sbir_monitor.normalise()` (`skills/research-colony/scripts/sbir_monitor.py:113-125`) already carries `pre_release/opens/qa_ends/closes` per matched, listed topic in its persisted state (`load_state()`, line 196); nothing new has to fetch or compute those dates. For the compliance calendar, the ticket itself names `overrides.json` as the mechanism to extend — a non-repo key (e.g. `"sbir-compliance"`) with a `milestones` list is already harmless today: `project_catalog.load_overrides`/`display_name` and the dashboard only ever look up overrides by a *discovered* project id (`lib/project_catalog.py:364-370, 398-411`), so an inert key is simply never touched by them. Building a second, parallel instance-config file for compliance (rejected) would contradict the ticket's explicit instruction to extend catalog overrides, and would be a second place to look for the same kind of fact.

**Simplest sufficient approach**: one function (`_deadlines`) learns to emit several `{project, milestone, date, hard}` rows instead of one, from three read-only sources — catalog overrides' legacy `due` (unchanged shape), catalog overrides' new `milestones` list, and slice 1's topic state — merged, then the existing horizon filter applies uniformly. `due_for_repo`/`score_ticket`/`ticket_pipeline.py` need **zero changes**: dispatch keeps reading only `due`/`dueHard`/`dueExcludes`, so a project's multiple milestones don't need to collapse into one signal (see Decision `dispatch-milestones`). No new files, no new CLI, no write path into the hand-maintained overrides file (topics are merged in at read time, the same way `project_catalog` merges per-machine discovery with overrides today — discovery/merge-on-read is an established pattern here, not a new one).

**Token/resource cost**: zero model calls (same as today — the brief is built from files MARVIN already has). One extra `json` read of a small per-machine state file at brief-build time (once a day), no network calls added.

**Phone-OS direction**: neutral — this is backend data-shape work behind an existing proactive surface (the brief), not new surface area.

**More capable or more passive**: more capable — a missed SBIR Q&A window or a lapsed SAM registration is exactly the kind of "nothing important is missed, with no checking by hand" case north star 3 names, and the work stays MARVIN's monitoring/surfacing while every registration/attestation/signature stays human (unchanged, per the ticket's own "Always human, never automated" line — this ticket doesn't touch that boundary at all).

## Decisions

<!-- marvin:decisions -->
### topic-hard: Which of a matched SBIR topic's four milestones should score as a *hard* deadline in the brief?
- [ ] A: Only "closes" (can't submit after it) — pre-release, opens and Q&A-ends show as soft
- [ ] B: "closes" and "Q&A ends" are both hard (after Q&A ends you lose the ability to ask the agency anything)
- [ ] C: All four are hard

### dispatch-milestones: Should ticket dispatch's deadline weight (`due_for_repo` / `score_ticket`, ADR 0047) become milestone-aware in this ticket, or stay on the legacy single `due`?
- [ ] A: Stay on `due`/`dueHard` only — a project's extra `milestones` are shown in the brief but don't change ticket scoring (no changes to `ticket_agents.py`/`ticket_policy.py`)
- [ ] B: `due_for_repo` collapses a project's `due` + `milestones` to the single chronologically-nearest one and feeds that into dispatch as today

*(Default built below: A/A for both, as the minimal, lowest-risk reading — the plan can be flipped by a follow-up commit if the owner picks differently; nothing about the brief's own display changes either way.)*

## Tests (written first)

In `lib/tests/test_morning_brief.py` (currently has no test that exercises `_deadlines()`/`OVERRIDES` directly — only hand-built `deadlines` lists fed to `render()` — so this adds real coverage of the reader, using `monkeypatch.setattr(mb, "OVERRIDES", tmp_path/...)`, same style as `monkeypatch.setattr(mb, "BRIEFS", tmp_path)` already in that file):

1. A project with only the legacy `due`/`dueHard` renders exactly as today (regression; locks backward compatibility explicitly, not just through `_sources()` stubs).
2. A project with a `milestones` list (no `due` at all) emits one dated row per milestone, named, with its own hard/soft flag.
3. A project with *both* `due` and `milestones` shows both (the unnamed legacy one plus the named ones).
4. **A past date**: a milestone whose date has passed is dropped while a sibling milestone on the same project still shows; a project whose milestones are *all* past disappears with no error.
5. **Two milestones on the same day**: both appear, neither clobbers the other.
6. **A malformed overrides file**: one project's single malformed milestone (missing `date`, unparsable date string, or `milestones` not a list) is skipped on its own — every other project's valid entries still render. A totally corrupt/unreadable JSON file degrades the catalog-overrides portion to empty (matching `ticket_agents.due_for_repo`'s existing `except (OSError, json.JSONDecodeError)` precedent at `lib/ticket_agents.py:518-519`) without raising out of `_deadlines`.
7. **Dates in other time zones**: a milestone's day-count is computed with the same `_days_until` used for `due` today (reused, not reimplemented), checked with `now` given a non-UTC local offset.
8. **SBIR topics add their milestones automatically**: a fake `sbir_monitor` state (`monkeypatch.setattr(sm, "STATE_DIR", tmp_path/"state")`, matching the pattern already in `skills/research-colony/scripts/tests/test_sbir_monitor.py:79-82`) with one matched, listed topic inside the horizon shows its topic code + each present milestone name, with no catalog-overrides entry at all.
9. An **unmatched** topic, and a matched-but-no-longer-`listed` topic, are not shown.
10. **A milestone moved by the agency**: writing an updated `dates.closes` into the state file between two calls changes the next brief's output — no stale caching.
11. **A dependency failing**: `sbir_monitor.load_state` raising (file permission error, corrupt JSON) leaves catalog-overrides deadlines intact; the reverse also holds (a corrupt overrides file doesn't blank topic milestones) — the two sources degrade independently.
12. `closes` renders hard, the other topic milestone kinds render soft (documents Decision `topic-hard`'s default, A).
13. **A compliance-calendar-shaped target**: a `milestones` entry under a key that matches no real catalog project (e.g. `"sbir-compliance"`) still renders in the brief — confirms "project or target" generalization with no project-specific code path.

In `lib/tests/test_ticket_agents.py` (no production change expected here under the default decisions — this is a characterization test locking in that default):

14. `due_for_repo` on an override entry that has *both* `due` and a `milestones` list returns exactly the same `{date, hard, excludes}` as the `due`-only case — milestones are present but inert for dispatch (documents Decision `dispatch-milestones`'s default, A).

No dashboard/`ticket_policy.py`/`ticket_pipeline.py` test changes: those surfaces are untouched by the default decisions.

## Task List

1. `lib/morning_brief.py`: split `_deadlines()` into three pieces — `_override_deadlines()` (catalog overrides: legacy `due`/`dueHard` plus the new `milestones` list, each malformed entry skipped individually, whole-file corruption caught the same way `ticket_agents.due_for_repo` already does), `_sbir_topic_deadlines()` (imports `sbir_monitor` via the `ENGINE/skills/research-colony/scripts` path — mirroring `lib/box_memory_review.py:38-39`'s worktree-safe `parents[1]`-relative pattern, not `Path.home()` — reads `load_state()`, emits one row per present date for every topic that is both `matched` and `listed`, labelled "pre-release"/"opens"/"Q&A ends"/"closes", `closes` hard per the default decision), and `_deadlines(now)` itself reduced to merging both lists and applying the existing horizon filter via `_days_until` (unchanged function, reused as-is for tz correctness).
2. `lib/morning_brief.py` `render()`: change the "Today" loop to show `f"{project} — {milestone}: …"` when a row carries a milestone name, and the current unqualified `f"{project}: …"` when it doesn't (so existing hand-built `deadlines` fixtures without a `"milestone"` key keep rendering identically via `.get("milestone")`).
3. Write the tests in `lib/tests/test_morning_brief.py` listed above (1-13), then make them pass.
4. Add the `due_for_repo` characterization test (14) to `lib/tests/test_ticket_agents.py`; confirm it passes with zero changes to `lib/ticket_agents.py` or `lib/ticket_policy.py`.
5. Update `CONTEXT.md:1004-1008` (the catalog-overrides field list) to mention `milestones` alongside `due`/`dueHard`, and add one sentence to `lib/morning_brief.py`'s module docstring describing the three-source merge and the non-repo "target" convention for compliance items (documentation only, no new mechanism).
6. Run the full `lib/tests/` and `skills/research-colony/scripts/tests/` suites; confirm no regressions in `test_ticket_policy.py`/`test_ticket_agents.py`/`test_morning_brief.py`/`test_sbir_monitor.py`.