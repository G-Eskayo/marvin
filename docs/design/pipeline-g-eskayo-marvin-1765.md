Not needed for the plan — this is a backend-only change with no UI to show. I have enough to finalize the plan.

## North-star fit

**Reuses:** the module's own `_safe(reader, *args)` guard pattern (`lib/dispatch_concurrency.py`, already used by `can_start_another` for `disk_free_gb`/`github_budget_pct`/`credit_ready` — "a dependency that can't be read never blocks") for the new git-recovery call; the `git -C <repo> show HEAD:<rel>` read pattern from `lib/box_memory_export.py:_head_text`; the `git rev-parse --show-toplevel` pattern from `lib/sandbox_orchestration.py:449`/`lib/pr_shots.py:123`; the file's existing injectable-parameter style (`path`, `home`, `now`, `reader`) for testability, applied here as a new `now` param on `save()`. No new module, no new dependency.

**Simplest sufficient approach:** scope the "Recover" behavior to `save()` only (the decision literally asks "what should `dispatch_concurrency set` do"), leaving `load()`'s existing silent-default behavior untouched — every other call site (guards, `get`) stays a zero-cost local read, and only the one codepath that can actually lose a setting pays for a git subprocess, and only when the file is truly unparseable (not merely holding invalid field values, which `validate()` already handles per-field).

**Token/compute cost:** adds one `git show` + one `git rev-parse` subprocess call, but only on the already-rare "corrupt file" branch of `save()` — never on the hot path (`load()`, guards, every normal `set`).

**User capability:** the owner's note ("what does this system need to be working?") is answered in-repo, not just in prose — a corrupt sync no longer silently erases `parallel`/`machine_slots`/`box_builds` and no longer blocks dispatch; the owner keeps his settings and is told what happened, which is strictly more capable than today's silent reset.

**Decisions needed from the owner:** none. The product choice (Recover) is already made; the remaining calls (scope to `save()` only, quarantine-even-on-no-history, stderr as the "tell you" channel, injectable `now`) are implementation details consistent with the chosen option's literal spec, not open product questions.

## Tests to write first (`lib/tests/test_dispatch_concurrency.py`)

Against a real disposable git repo in `tmp_path` (not mocked — git is the real collaborator here):

1. `save()` recovers an unparseable file's settings from the last git-committed copy and merges the patch on top (not DEFAULTS).
2. The broken file is quarantined as `<name>.corrupt-<timestamp>`, original bytes preserved, original path now holds the repaired config.
3. The caller is told via stderr (mentions corrupt + recovered + quarantine filename).
4. Extend `test_save_starts_from_defaults_when_file_unreadable`: when there's no git history at all, still quarantine + notify, but fall back to DEFAULTS (never silently).
5. Extend `test_save_with_invalid_existing_config_starts_from_defaults_and_merges`: valid-JSON-but-bad-values is **not** "corrupt" — no quarantine file, no stderr message (per-field defaulting only).
6. Extend `test_save_starts_from_defaults_when_file_missing`: a missing file is not "corrupt" either — no quarantine, no recovery attempt, no stderr message.
7. Recovery returns `None` (fallback to defaults, still quarantined/notified) when the committed HEAD copy is *itself* unparseable.
8. Recovery returns `None` gracefully when git is unavailable (`FileNotFoundError` from `subprocess.run`, monkeypatched) — no exception.
9. Quarantine naming is collision-safe when two corruptions happen with the same injected `now`.
10. Quarantine failure (rename raises `OSError`, monkeypatched) doesn't block the repair — `save()` still succeeds.
11. Two concurrent `save()` calls on the same corrupt file serialize through the existing `flock` and recover exactly once, without a race or double-quarantine.
12. Sanity check against the real repo: `_recover_from_git(dc.PATH)` (uncorrupted) returns the currently-committed config, proving the mechanism works end-to-end on the actual shipped file, not just synthetic repos.

## Task List

1. Enter/create the worktree for branch `pipeline/g-eskayo/marvin#1440` (this plan was written from the `#1765` worktree; implementation happens on the other branch).
2. Write the 12 tests above in `lib/tests/test_dispatch_concurrency.py` (red first).
3. Add `import sys` to `lib/dispatch_concurrency.py`; add `_recover_from_git(target: Path) -> dict | None` (git rev-parse --show-toplevel → git show HEAD:<rel> → json.loads → validate()[0], no internal try/except — relies on caller's `_safe()`).
4. Add `_quarantine(target: Path, now: datetime | None = None) -> Path | None` (collision-safe rename, best-effort, never raises).
5. Rewrite `save()`'s base-loading step: missing file → DEFAULTS (unchanged); existing-but-unparseable → `_safe(_recover_from_git, target)`, quarantine the broken file either way, print the stderr notice, fall back to DEFAULTS only if recovery truly found nothing; existing-and-valid-JSON → unchanged (`validate()` per-field, as today). Add `now: datetime | None = None` param threaded to `_quarantine`.
6. Update `save()`'s and the module's docstrings to describe the Recover behavior and cite the decision.
7. Run the full `lib/tests/test_dispatch_concurrency.py` suite (and the broader pytest suite per the full-suite-before-hand-merge rule) until green.
8. Commit on `pipeline/g-eskayo/marvin#1440`, referencing `#1440` and the PR.
9. Amend `~/.claude/projects/-Users-gileskayo/memory/feedback-laptop-one-slot-while-working.md`: add an "Amendment (2026-12-16)" note correcting "it replaces the whole file" to reflect merge-on-set (shipped via #1471, independent of this PR), so the memory stops citing a stale pre-fix behavior.
10. Post a PR #1564 comment carrying `<!-- marvin:decisions-addressed -->`: answer the owner's note (git-tracked HEAD is always a good copy, so recover-then-reapply beats both silently resetting and refusing to run), name the commit, state no screenshots were retaken because this is a non-UI backend change, and note the memory amendment from step 9.
11. Mark PR #1564 ready for review (draft blockers are now all cleared).