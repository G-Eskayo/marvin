## North-star fit

**Reuses, before adding anything new:**
- `lib/supersession.py`'s `_files()`/`default_roots()` shape for enumerating the context DB (`.md` only, dir-or-file, deduped) — triage's defaults scope (`~/.agents` docs/skills/CONTEXT.md/ADRs, `~/.agents/instance/docs`, `host_os.memory_dir()`) is `default_roots()` plus `skills/`, so I extend that root list rather than writing a new walker.
- `lib/inbox.py`'s `suggestions` pile (ADR 0083) as the bucket — same place `audit` and `architecture-review` write (triage default, explicit "no new store"). `import_text`/`parse_suggestions` already give content-keyed dedup for free (the same contradiction found twice collapses to one item with zero new code).
- `skills/architecture-review/scripts/background_architecture_review.py` and `skills/self-improve/scripts/background_review.py` for the fork-to-review shape: `marvin_launcher.launch("background-analyst", prompt, tools="Read,Write,Edit", permission_mode="bypassPermissions")`, a staging file imported into the inbox after the call, and the same failure handling (non-zero/timeout → raise, don't advance state, retried next run — this *is* "stops cleanly and resumes next run," no special-casing needed).
- `lib/rule_checks._patterns()` (the compiled `config/push-guard/patterns.txt` + `~/.claude/private-push-patterns.txt` regexes already used by the pre-push guard) to screen staged findings for secret-looking lines, instead of writing a new pattern set.
- `lib/job_units.py` + `config/jobs/*.json` (the portable scheduled-job primitive, marvin#911) for the quarterly launchd job, plus `low_priority: true` and a `lib/job_catalog.py` entry — the only token-budget-pacing primitive that actually exists today.
- `lib/job_events.reported` decorator for run reporting, exactly as `background_architecture_review.py` does.

**Why this is the simplest sufficient approach:** the only genuinely new mechanism is a small checkpoint ("which files are covered at which mtime") that recomputes *pending* files fresh each run instead of keeping a chunk-index cursor (architecture-review's approach). A recomputed-pending design is self-healing when the file set changes between runs and makes AC1 ("every file at least once") and AC3's "later run sweeps only files changed since" direct properties of the same data structure, rather than two separate mechanisms.

**Where it spends/saves:** the pending-files check means a quarterly run after the first full pass does an LLM call only for files that changed — most runs after the first will do near-zero work. That's the resource-minimizing path (north star 1). The real budget governor (#872) isn't built yet (only `plan_usage.py`'s recording slice exists), so I'm not inventing a fake integration with it — `low_priority` + cataloguing is the honest interim stand-in; once #872 ships, this job is already declared for its priority ordering.

**User impact:** queues findings for Gil's review, never auto-edits docs — leaves him more in control of his own knowledge base, not more passive, and it's infrastructure every other skill's self-consistency depends on (north star 4).

**Machine:** mini (background automation host, ADR 0032), same as every other sweep.

**No ADR added** — `audit` and `architecture-review`'s own background runners didn't get dedicated ADRs either; the rationale lives in the script's docstring + a new `SKILL.md`, consistent with that precedent.

## Decisions

None needed. The 2026-12-03 triage comment already resolved every ambiguity that blocked prior attempts (bucket, scope, re-runnability, reuse) as defaults derived from existing code, and I checked each against the current code — they still hold. Manufacturing a decision question here would violate "Choices need options" being used only for real open choices.

## Tests first (deterministic parts; the model call is injected via a fake `runner`)

1. Fresh checkpoint → `pending_files()` returns every enumerated file.
2. A covered file (mtime recorded) drops out of `pending_files()` on the next call — "later run sweeps only files changed since."
3. Touching a covered file (mtime changes) puts it back into `pending_files()`.
4. Looping `run_once()` with a fake runner until pending is empty covers every originally-enumerated file at least once (AC1, direct).
5. A chunk that succeeds advances the checkpoint only for *its* files; a second, not-yet-run chunk's files remain pending — a crash between chunks loses no completed work and repeats nothing.
6. The same finding text staged twice (two chunks, or a retried chunk after a crash) lands as exactly one inbox item (reuse of `inbox`'s keyed add).
7. A file over the size cap is skipped, logged, excluded from the rendered chunk prompt, run doesn't crash.
8. A file with undecodable bytes is skipped and logged, run completes normally.
9. A secret-looking line in the model's staged output (matches a `config/push-guard/patterns.txt` pattern) is dropped before import; the rest of that run's clean findings still land.
10. `marvin_launcher.launch` returning non-zero / timing out / reporting a usage-limit: checkpoint untouched, the function raises, `main()` exits 1, and the next `run_once()` retries the identical chunk — no chunk is ever silently marked done on failure.
11. Two overlapping `run_once()` calls against the same checkpoint file (simulated race) never lose one's progress to the other's write (file-locked read-modify-write, reusing `inbox.locked()`'s flock pattern).
12. A corrupt/unreadable checkpoint file is treated as "nothing covered yet" (logged), not a crash.
13. A hand-edited checkpoint referencing a path no longer in the enumerated file set is ignored harmlessly.
14. All target roots empty/missing → `pending_files()` is `[]`, run exits cleanly logging "nothing to sweep," no inbox writes, no crash.

## Task List

1. Create `skills/context-sweep/SKILL.md` (frontmatter + scope: context-DB contradiction/redundancy/QA-gap sweep, quarterly, not user-triggered, points at `architecture-review`'s entry format instead of duplicating it).
2. Write `skills/context-sweep/scripts/background_context_sweep.py`:
   - `target_roots()` / file enumeration reusing `supersession._files()` over `CONTEXT.md`, `docs/`, `skills/`, `instance/docs/`, `host_os.memory_dir()`.
   - Checkpoint load/save (`~/.claude/context-sweep/checkpoint.json`) with file-lock, corrupt-file tolerance, and `covered`/`skipped` maps keyed by path→mtime.
   - `pending_files()` (freshness diff) and a fixed-size `next_chunk()`.
   - Per-file size/encoding probe that routes unreadable/huge files into `skipped` (logged, excluded) instead of `pending`.
   - Review prompt template (contradictions/redundancy/QA-gaps, staging-file destination) modeled on `background_architecture_review.py`'s `REVIEW_PROMPT_TEMPLATE`/`INBOX_DESTINATION`.
   - `run_once(runner=None)`: picks the next pending chunk (or logs "nothing to sweep" and returns), calls `marvin_launcher.launch(..., runner=runner)`, scrubs staged findings against `rule_checks._patterns()`, imports the clean remainder via `inbox.import_text`, advances the checkpoint only on success, logs a "full sweep complete" line when pending hits empty.
   - `main()` wrapped in `@job_events.reported("context-sweep", "Context DB sweep")`, same failure-logging shape as `background_architecture_review.py`'s `_fail()`.
3. Write `skills/context-sweep/scripts/tests/test_background_context_sweep.py` covering the 14 cases above, with `inbox.default_root` and the checkpoint path monkeypatched to a tmp dir (mirroring `test_background_architecture_review.py`'s `isolated_claude_home` fixture) and a fake `runner` passed into `marvin_launcher.launch`.
4. Add `config/jobs/context-sweep.json` (`every_s: 7776000` ≈ quarterly, `low_priority: true`, command pointing at the new script).
5. Add a `"context-sweep"` entry to `lib/job_catalog.JOBS` (`machine: "mini"`, `goal: "ns1"`, `reporter: "the inbox's suggestions pile"`, `healthy: "last run exit 0"`, `consumer: "the session-start report (suggestion count)"`).
6. Run the new test file plus the existing `lib/tests/test_job_units.py`, `skills/architecture-review/scripts/tests/test_background_architecture_review.py`, and `lib/tests/test_rule_checks.py` to confirm no regressions in the shared pieces being reused.