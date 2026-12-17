## Decisions Addressed

**Corrupt config recovery:** owner chose **Recover** (ADR 0052 amendment, 2026-12-16). When `config/dispatch.json` fails
JSON parsing, `save()` reads the last-good committed version from git, so real machine settings stay alive instead of
silently resetting to defaults or stalling dispatch. If recovery fails, behavior is unchanged (merge onto DEFAULTS).

## North-star fit

**Reuses, before adding anything new:**
- `lib/code_sync.py:_blob` (`git show <spec>` via `subprocess.run(..., capture_output=True, text=True)`) — the pattern for reading a file's last-committed content, reused for the new `_last_good_from_git` helper.
- This module's own dependency-injection convention (`credit_ready_remote`/`slots_in_use_remote`: `run=None; run = run or subprocess.run`) — reused so `_last_good_from_git`/`save()` stay testable without mocking what a mock could hide (per north-star testing rule), and so the real git collaborator is exercised in tests via a throwaway repo rather than faked.
- `lib/dispatch_concurrency.py:_lock_path`/`_REPO_CONFIG` (added by PR #1564's already-reviewed round) and `PATH = Path(__file__).resolve().parents[1] / "config" / "dispatch.json"` — reused to compute a `_REPO_ROOT` the same way, so recovery only ever fires for files actually tracked in *this* repo, never for a test's `tmp_path` file (no new subprocess cost on the hot/test path).
- `docs/adr/0069-...md`'s `## Amendment (date): <title>` heading convention — reused to record this decision in ADR 0052 (the doc of record for `config/dispatch.json`) instead of leaving it only in a PR comment.
- `docs/agents/decisions-format.md` / `lib/owner_decisions.py` (`<!-- marvin:decisions-addressed -->` reply marker, marvin#607) — reused exactly for the PR reply; no new mechanism.
- `lib/supersession.py`'s "by relation, not by id" distinction — used to correctly classify the one earlier-answer hit the ticket lists (see below) as unrelated-but-already-current, not something this decision needs to restate.

**Why simplest sufficient:** one detection branch (file exists, reads as text, `json.loads` fails → try git, else defaults — unchanged for every other case: missing file, unreadable file, or valid-but-wrong-shaped JSON all keep today's exact behavior). No new "replace wholesale" mode, no retention/cleanup machinery for backup files (not asked for, not blocking, added only if it ever becomes a real problem), no dashboard surfacing beyond what the CLI already does for `set` failures.

**Resources:** one extra local `git show` call only on the rare path where the live file fails to parse, and only when the target is actually this repo's tracked config; no new process, no network, no change to the common-case cost of `save()`/`load()`.

**Capability:** keeps real machine-slot/guard settings alive across a corrupt sync instead of silently resetting them to defaults (which could under- or over-provision a machine with nobody noticing) or stopping dispatch outright — directly serves north star 5 ("every machine works, none overloaded"). It's a correctness fix, not something the user does by hand, so it doesn't trade away capability for passivity.

**Decisions section:** none needed. The owner's only open question (corrupt-config behavior) is already answered (**Recover**, ticked); nothing else in this round is ambiguous — the backup filename/location is the owner's own literal wording (`dispatch.json.corrupt-<time>`, i.e. beside the tracked file, confirmed deliberate since it's a rare forensic artifact, unlike the lock file the earlier review rejected from `config/` for appearing on *every* `save()` call), and I'm not inventing a retention policy.

## Tests (written first, in `lib/tests/test_dispatch_concurrency.py`)

Against the real collaborator (a throwaway `git init`'d repo in `tmp_path`, monkeypatching `dc._REPO_ROOT` to it) rather than mocking `subprocess.run`, except where I need to simulate git itself failing:

1. `test_save_recovers_from_git_when_config_is_corrupt` — real tiny git repo, commit a good config, corrupt the working copy (`"{not json"`), call `save({"max_total": 4}, target)`; assert the result merges the patch onto the *last good* committed settings (not DEFAULTS), the corrupt text is preserved verbatim at `<name>.corrupt-<timestamp>`, and `on_repair` fires with that backup's path.
2. `test_save_falls_back_to_defaults_when_git_has_no_good_copy` — corrupt file, target never committed to git (or not under `_REPO_ROOT` at all) → existing behavior unchanged: defaults, no backup file, `on_repair` not called. (This is `test_save_starts_from_defaults_when_file_unreadable`'s exact existing setup — confirms no regression.)
3. `test_save_falls_back_to_defaults_when_git_itself_fails` — inject a `run` that returns a nonzero exit (git binary missing / not a repo / detached HEAD with no such path in HEAD) → defaults, no backup, no crash.
4. `test_save_falls_back_to_defaults_when_committed_copy_is_also_invalid` — committed "good" copy is itself unparseable (double failure) → defaults, never raises.
5. `test_save_leaves_valid_but_wrong_shaped_json_alone` — live file is valid JSON but the wrong type at the top level (e.g. a JSON array) → today's silent per-field defaults behavior is unchanged, no recovery attempted, no backup created (this is **not** "not valid JSON", so out of the decision's scope — regression guard against over-broadening the trigger).
6. `test_second_save_after_recovery_does_not_recreate_a_backup` (repeats) — corrupt file, `save()` once (repairs it), `save()` again with a different patch → exactly one `*.corrupt-*` file total exists, and the second patch merges onto the *repaired* config, not onto defaults.
7. `test_concurrent_set_calls_during_recovery_still_serialize` (concurrency) — reuses the `_hold_lock`-style external-flock pattern from PR #1564's own new `test_concurrent_set_calls_do_not_lose_an_update`: hold the lock externally over a corrupt file, start a thread calling `save()`, assert it blocks until released, then that recovery + merge happened exactly once.
8. `test_save_refuses_unwritable_target_without_losing_the_backup` (permissions/dependency failure) — recovery succeeds and the backup is written, but the final atomic write of the repaired+merged config fails (e.g. a read-only directory); best-effort/skipped on a CI user that ignores permissions (root), otherwise asserts the exception propagates and the already-written `.corrupt-*` backup is still there (nothing silently lost).
9. `test_last_good_from_git_returns_none_for_a_path_outside_the_repo` (misuse) — a `tmp_path` target never spawns `git` at all (asserted via an injected `run` that raises if called), confirming no subprocess cost on the common test/non-repo path.
10. `test_backup_filenames_do_not_collide_within_the_same_second` (stale state) — two corruptions in a tight loop (monkeypatched same-second clock) still produce two distinct, non-clobbering backup files — covered by using a microsecond-resolution timestamp.

Not adding: a test for "file exists but is unreadable due to permissions" triggering recovery — that's a different failure mode than "not valid JSON" the owner's decision names, so it's explicitly left on today's existing behavior (falls to defaults, as now) rather than silently widened.

## Task List

1. `lib/dispatch_concurrency.py`: add `_REPO_ROOT = Path(__file__).resolve().parents[1]` next to `PATH`; add `_last_good_from_git(target: Path, run=None) -> dict | None` (resolve `target` relative to `_REPO_ROOT`, `git show HEAD:<relpath>`, `validate(json.loads(...))[0]`, `None` on any failure — never raises).
2. In `save()` (inside the existing `fcntl.flock` block from PR #1564): replace the plain `base = load(target)` with the exists → read → `json.loads` branch described above; on `json.JSONDecodeError` try `_last_good_from_git`; track `repaired` and the raw corrupt text for backup; thread a new `run=None` passthrough and a new `on_repair=None` callback parameter (called with the backup `Path` once the whole save succeeds) — `save()`'s return value (`clean` dict) is unchanged, so no caller breaks.
3. Write the backup file (`target.with_name(f"{target.name}.corrupt-{stamp}")`, microsecond timestamp) only after `validate()` passes with no problems, right alongside the real atomic write — so a rejected patch leaves nothing on disk, same as today.
4. `lib/dispatch_concurrency.py` `_cli`: on `set`, pass an `on_repair` that prints `"repaired <target> from git; corrupt copy kept as <backup>"` to stderr before the normal JSON-on-stdout success output.
5. Update the module docstring and `save()`'s docstring to describe the recovery behavior.
6. `.gitignore`: add `config/*.corrupt-*` so a repair's backup never shows as an untracked artifact to commit/sync, mirroring the reasoning that already moved the lock file out of `config/`.
7. `docs/adr/0052-parallel-ticket-dispatch-toggle.md`: add `## Amendment (2026-12-16): corrupt config/dispatch.json recovers from git instead of resetting to defaults`, recording the owner's chosen option and why (Recover, not Refuse or Reset — keeps real settings alive instead of silently losing or blocking them).
8. `docs/design/pipeline-g-eskayo-marvin-1440.md` / `-tasks.md`: append the recovery design and its task steps to the existing doc (same PR's own convention), replacing the "No Decisions section" framing with a short note that the Decisions section *was* answered and this is that implementation.
9. Write the tests above first (confirm each fails pre-change, passes post-change), then implement steps 1–6.
10. Run `pytest lib/tests/test_dispatch_concurrency.py` in full, including the pre-existing suite, to confirm no regressions.
11. Confirm `~/.claude/projects/-Users-gileskayo/memory/feedback-laptop-one-slot-while-working.md` needs no further edit: it's a "by relation" hit (cites #1440, not the `corrupt-config` decision id), already carries an `Amendment (2026-12-16)` correcting the unrelated merge-on-set claim it used to make, and never discussed corrupt-file behavior — so it's **kept as is**, explicitly, in the PR reply.
12. Push to `pipeline/g-eskayo/marvin#1440` (PR #1564's branch), then post the PR reply carrying `<!-- marvin:decisions-addressed -->`: answer the owner's question (what the system needs to keep working → not losing real settings or stalling dispatch → why Recover was right), name the commit, state no screenshots were retaken because no UI changed, and state the memory-amendment check's outcome (item 11).
13. Close ticket #1765 (or let the scan close it) once the PR reply is posted and the commit is pushed.