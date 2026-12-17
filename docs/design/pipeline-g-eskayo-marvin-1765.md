## North-star fit

**Reuses, before adding anything:**
- The lock itself: `lib/dispatch_concurrency.py:save()`'s existing `fcntl.flock` body (added in commit `ff1ef0ed` on this same PR) already serializes every `save()` call — the recovery logic slots inside that same critical section, no new locking primitive.
- The injected-subprocess convention already used twice in this exact file — `credit_ready_remote(host, run=None)` and `slots_in_use_remote(host, machine, run=None)` — reused for the new git calls (`run=None`, defaulting to `subprocess.run`), so tests can inject a fake without a real git dependency when testing failure paths, and use real git otherwise.
- The injected-clock convention already used in this file — `mark_plan_limited(home=None, now=None)` — reused for the corrupt-archive's timestamp, so tests control it deterministically.
- The `subprocess.run(["git", ...], cwd=repo, capture_output=True, text=True)` shape from `lib/code_sync.py:_git`/`_git_ok` — mirrored (not imported; `code_sync.py` isn't a dependency of this config module) for the new git-read helper.
- `lib/supersession.py` / `docs/agents/decisions-format.md` for the earlier-answers and reply format — no new tooling.

**Simplest sufficient approach:** the owner picked "Recover" over "Refuse"/"Reset" specifically because git already holds a known-good copy of this tracked, synced file — so recovery is "scan this file's own git history for the newest revision that still parses and validates, merge the caller's patch on top of it, write it, and keep the broken bytes alongside for a look." No new storage, no new config schema, no new process — just one more branch inside `save()`'s existing read→merge→validate→write pipeline. `load()` stays untouched and side-effect-free (a mere read of a corrupt file still returns `DEFAULTS`, as today) — recovery is a repair action, and the only function that already writes is `save()`; shelling out to git or renaming a file as a side effect of `get`/`load()` would surprise every other caller of this module.

**Tokens/resources:** bounded — git history scan capped at a small constant (20 revisions) per `save()` call on a corrupt file, which is the rare case, not the hot path; normal (non-corrupt) saves are completely unaffected.

**Capability:** removes the trap where a half-written sync silently resets every machine's concurrency to defaults (today's behavior) or stops dispatch cold (the rejected "Refuse" option) — directly serves north star 5 ("every machine works, none overloaded"). Leaves the owner more capable: nothing is lost, nothing needs his manual repair, and he's told what happened.

**Where this plan is intentionally not building something:** it does not wire the "repaired" notice into the dashboard UI (only into CLI stderr via an injectable `report` callback). No acceptance criterion or Decision asks for that, and the dashboard's `setConcurrency` (`dashboard/electron/main/dispatch_concurrency.js`) already discards stderr on success — adding a UI toast would be new scope invented, not requested. Flagging this choice rather than silently narrowing it.

No new Decisions section needed — the owner already chose "Recover" on PR #1564; everything below carries it out.

## Earlier-answer reconciliation

`~/.claude/projects/-Users-gileskayo/memory/feedback-laptop-one-slot-while-working.md:1` already carries an **"Amendment (2026-12-16)"** note correcting it to merge-on-set (#1471) and no longer restates pre-fix "replaces the whole file" behavior. It doesn't reference the corrupt-config/Recover decision at all (different question — merge-on-set vs. corrupt-file handling). Nothing further to amend; the PR reply will say so explicitly to close this checklist item.

## Tests (written first, in `lib/tests/test_dispatch_concurrency.py`)

1. `test_save_recovers_last_good_from_git_when_file_is_corrupt_json` — real `git init` in `tmp_path` (matches the `_git`/`_git_ok` pattern already used by `test_code_sync_*`), commit a valid `dispatch.json`, overwrite the working copy with `"{not json"`, call `dc.save({"max_total": 5}, p)`; assert the result merges the committed config's other fields with the patch (not `DEFAULTS`).
2. `test_save_archives_corrupt_file_with_original_bytes_intact` — after recovery, a `dispatch.json.corrupt-<ts>` file exists next to it with the exact pre-recovery bytes; `dispatch.json` itself now parses and matches the merged result.
3. `test_save_scans_back_past_a_bad_commit_to_find_the_last_good_one` — commit a good config, then commit a second, syntactically-broken revision as the new HEAD for that path, corrupt the working copy; recovery must skip the bad HEAD commit and use the earlier good one.
4. `test_save_skips_a_historically_valid_json_revision_that_fails_current_validation` — a committed revision that is valid JSON but now fails `validate()` under this PR's tightened schema (e.g. an unknown top-level key) must not be treated as "good"; recovery keeps scanning past it.
5. `test_save_falls_back_to_defaults_when_corrupt_and_git_has_no_history_for_the_file` — rename/repurpose the existing `test_save_starts_from_defaults_when_file_unreadable` to this name and docstring: a corrupt file with no git repo at all (plain `tmp_path`, no `git init`) still degrades to `DEFAULTS` exactly as before — the untouched regression case, now documented as "no git available," not "the normal case."
6. `test_save_falls_back_to_defaults_when_git_itself_fails` — inject a fake `run` that raises/returns nonzero for every git call; same fallback, no crash (dependency failing).
7. `test_save_reports_the_repair` — pass `report=` callback; assert it fires exactly once, naming the archive file, only on the recovered path (not on ordinary saves).
8. `test_save_does_not_recover_when_file_is_valid_json_even_if_different_from_git` — a working file that parses fine but differs from git's last commit must never trigger recovery (sanity: recovery is keyed on "fails to parse," not "differs from git").
9. `test_save_missing_file_never_shells_out_to_git` — the plain "file doesn't exist" (`OSError`) path is unaffected and must not invoke git at all; assert via a spy `run` that's never called.
10. `test_load_on_a_corrupt_file_still_returns_defaults_without_touching_the_file` — `load()` alone (the `get` CLI path) must not archive, rewrite, or shell out to git; the corrupt file is byte-for-byte unchanged after a plain `load()` call.
11. `test_save_with_invalid_patch_onto_recovered_base_raises_and_archives_nothing` — if the merged (recovered-base + patch) result still fails `validate()`, `save()` raises `ValueError` as today, and no `.corrupt-<ts>` file is created and the original corrupt file is untouched (fail-closed; nothing written, nothing archived, on an invalid patch).
12. `test_second_save_after_recovery_is_an_ordinary_merge_not_another_recovery` — call `save()` twice on the same path; the first recovers, the second (file now valid) behaves as a normal merge and creates no second archive file.
13. `test_archive_name_does_not_collide_on_repeated_corruption` — corrupt the file twice (with an injected `now` held constant or advanced by a second) and recover twice; the two archive files never overwrite each other.
14. `test_save_raises_and_leaves_original_corrupt_file_untouched_when_archive_write_fails` — monkeypatch the archive write to raise `OSError` (wrong permissions / full disk); `save()` propagates the exception, the original corrupt `dispatch.json` is still there and still corrupt (no partial repair).
15. `test_save_recovers_the_real_shipped_config_shape` — using the real `config/dispatch.json` content (already used as a fixture by `test_shipped_config_survives_partial_update_preserving_other_nested_fields`) as the "last good" git commit, confirm recovery round-trips its real nested sections (`machine_slots`, `box_builds`, `guards`) correctly, not just a toy config.

Misuse the ticket's two meta-points cover procedurally (re-read the PR before acting, don't guess past the notes) — already satisfied by fetching `FETCH_HEAD` of `pipeline/g-eskayo/marvin#1440` fresh in this session and reading the owner's note and chosen option verbatim before designing.

## Task List

1. On the PR's branch (`pipeline/g-eskayo/marvin#1440`, currently at `ff1ef0ed`) — reset this worktree's branch to that commit (not `main`), since this is a continuation of that same open PR, not a new one.
2. Write the 15 tests above in `lib/tests/test_dispatch_concurrency.py`; confirm each new one fails against the current code (recovery doesn't exist yet) and `test_save_starts_from_defaults_when_file_unreadable` is renamed/repurposed per item 5.
3. In `lib/dispatch_concurrency.py`: add `_repo_root(path, run=None)` and `_last_good_from_git(path, run=None, limit=20)` next to the existing `credit_ready_remote`/`slots_in_use_remote` injected-subprocess helpers; scan up to `limit` revisions newest-first, skip any that fail to parse or fail current `validate()`, return the first clean dict or `None`.
4. Add `_archive_corrupt(target, content, now=None)`: writes `content` verbatim to `target.with_name(f"{target.name}.corrupt-<ts>")`, suffixing `-2`, `-3`, ... on collision; returns the path written.
5. Rewrite `save()`'s existing `base = load(target)` line: read the file directly, catch `OSError` → `DEFAULTS` (unchanged), catch JSON `ValueError` → try `_last_good_from_git`; if found, validate it as `base` and remember to archive+report after a successful validate of the merged result; if not found, fall back to `DEFAULTS` as today. Keep validate-before-write ordering so an invalid patch still writes/archives nothing.
6. Add `run=None`, `report=None`, `now=None` keyword-only parameters to `save()` (all optional, defaulting to current behavior for every existing caller).
7. Wire `_cli`'s `set` branch to pass `report=lambda msg: print(msg, file=sys.stderr)`.
8. Update the module docstring and `save()`'s docstring to describe the corrupt-file recovery path in one sentence, next to the existing lock sentence.
9. Run `pytest lib/tests/test_dispatch_concurrency.py` (and the full suite per the merge-gate requirement) until green.
10. Extend `docs/design/pipeline-g-eskayo-marvin-1440.md` with a short "Decision: corrupt config" note recording the owner's chosen Recover option and this implementation, rather than creating a new design doc for ticket #1765 (same underlying work, same branch).
11. Push the commit(s) to `pipeline/g-eskayo/marvin#1440`, mark PR #1564 ready for review (it's currently a draft).
12. Reply on PR #1564 with the `<!-- marvin:decisions-addressed -->` marker: name the commit, state the Recover behavior now shipped, confirm the one earlier-answer hit (the memory file) needed no further amendment and why, and say explicitly there are no screenshots because this PR has no UI surface change.
13. Confirm issue #1765 self-closes once #1564 is addressed (per `lib/owner_decisions.py`), or close it manually if it doesn't.