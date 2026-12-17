Good — confirms no new Decisions section is needed here since Recover was already chosen; my reply just needs `<!-- marvin:decisions-addressed -->`. Now I have everything needed to write the plan.

## North-star fit

**Reuses:** `lib/dispatch_concurrency.py`'s existing dependency-injection convention for every I/O boundary (`reader`, `is_alive`, `run` on `credit_ready_remote`/`slots_in_use_remote`) — the module's own docstring states "every reader is injected, so rules are tested without a network or disk" (lines 4-5). The new git-lookup will follow the same pattern (`git_show=None` param, default a real subprocess call) rather than inventing a different testing style. It also reuses the just-landed exclusive-lock (`_lock_path`/`fcntl.flock` from ff1ef0ed) to serialize recovery instead of adding new locking, and the existing atomic-write (`tempfile.mkstemp` + `os.replace`) instead of a new write path.

**Simplest sufficient approach:** the owner's answer is narrow — "corrupt (not valid JSON)" only, not "any invalid config." So recovery hooks in at exactly one branch point (`json.loads` raising inside `save()`'s load step), leaving every other path (missing file, semantically-invalid-but-parseable JSON) exactly as today. No new file, no new module — this is a few functions added to the one file that already owns this concern.

**Token/resource cost:** spends a few extra lines and one `git show` subprocess call only on the rare corrupt-file path (never on the hot path of a normal `set`). Saves future cost: without this, a bad sync silently resets `max_total`/`machine_slots`/`box_builds` to defaults on whichever machine next calls `set`, which would need to be diagnosed by hand later (this is the exact failure mode the owner flagged).

**User capability:** the owner gets his settings back automatically instead of having to notice "why did my concurrency settings reset" and manually re-enter them — more capable, not more passive, since nothing is hidden: the broken file is kept on disk (`*.corrupt-<time>`) and the CLI says what happened.

**Machine:** no machine-specific code; runs wherever `dispatch_concurrency.py` already runs (both Macs, via the dashboard's `execFile` or direct CLI).

## Decisions

None needed — the owner already chose **Recover** on PR #1564's Decisions block (2026-12-14T18:33:49Z). This plan implements that choice; no new ambiguity requires his input.

## Earlier-answer check

`~/.claude/projects/-Users-gileskayo/memory/feedback-laptop-one-slot-while-working.md` cites marvin#1440, but only for *merge-on-set* behavior (shipped via #1471, already amended 2026-12-16 to say so). It says nothing about corrupt-file handling. **Kept, not amended** — unrelated to this decision; I'll say so explicitly in the PR reply rather than silently skipping it.

## Tests to write FIRST

All in `lib/tests/test_dispatch_concurrency.py`, following the existing `tmp_path` + injected-reader style:

1. `test_save_recovers_from_git_when_file_is_corrupt_json` — corrupt file + injected `git_show` returning valid last-good JSON → merge happens onto the **recovered** config (assert a distinguishing field from the recovered copy, not `DEFAULTS`, survives into the result).
2. `test_save_quarantines_corrupt_file_and_reports_repair` — after recovery: original corrupt bytes now live at `<name>.corrupt-<timestamp>` (byte-for-byte), `target` holds the new merged JSON, and an injected `report: list` receives a human-readable notice naming the quarantine file.
3. `test_save_falls_back_to_defaults_when_corrupt_and_git_has_no_good_copy` — `git_show` returns `None` (not tracked / git unavailable — "each dependency failing") → still quarantines the corrupt file (evidence kept), still writes successfully, but reports "no good copy in git either, reset to defaults" and the result matches today's old Reset values for untouched fields.
4. `test_save_treats_valid_json_with_bad_values_as_invalid_not_corrupt` — regression guard: `{"parallel": "nope", ...}` (parseable JSON, bad values) must NOT call `git_show` at all and must still reset-to-defaults exactly as `test_save_with_invalid_existing_config_starts_from_defaults_and_merges` already asserts — "corrupt" stays scoped to JSON-parse failure only, per the owner's wording.
5. `test_save_recovers_from_empty_file` — empty string content (bad/empty input) is also a JSON-parse failure → same recovery path as malformed JSON.
6. `test_save_recovers_from_huge_garbage_content_without_crashing` — large (e.g. 1 MB) non-JSON payload (huge/malformed input) doesn't hang or crash; recovers normally.
7. `test_quarantine_avoids_clobbering_an_existing_corrupt_file_at_the_same_timestamp` — inject a frozen `now`; two corruptions "at the same instant" (repeats) get distinct quarantine filenames, neither overwrites the other.
8. `test_save_repair_is_stateless_across_separate_corruptions` — two independent corrupt-then-recover cycles on the same target (stale-state / repeats) each work correctly; no cached recovery state leaks between calls.
9. `test_save_never_destroys_the_corrupt_file_if_the_merged_patch_is_invalid` — corrupt file + an invalid patch (e.g. `max_total: 0`) → `ValueError` raised, **and** the original corrupt bytes are still at `target` untouched (no quarantine, no write) — guards the ordering (validate before any rename).
10. `test_save_never_destroys_the_corrupt_file_if_the_final_write_cannot_happen` — wrong permissions: make `target.parent` read-only (or inject a `tempfile.mkstemp` failure) so the atomic write can't happen → the corrupt file is still intact at `target` afterward (quarantine-rename only happens once the tmp file is already written, ordered right before `os.replace`).
11. `test_cli_set_reports_repair_on_stderr_while_stdout_stays_pure_json` — drives `_cli(["set", ...])` (capsys) with a corrupt real-looking target: stdout is still exactly one JSON line (so `dashboard/electron/main/dispatch_concurrency.js`'s `JSON.parse(await run(...))` keeps working — a person's mistake would be assuming this still holds without a test), stderr carries the repair notice.
12. Keep `test_save_starts_from_defaults_when_file_unreadable` passing unchanged (it uses a bare `tmp_path`, outside the repo, so the real default `git_show` naturally returns `None` via `relative_to` failing — no git subprocess runs in tests); I'll amend its docstring to say it now exercises the "no git copy available" fallback leg, not "corrupt files always reset," so a future reader isn't misled.

No new test needed for true concurrent overlap — the existing exclusive `fcntl.flock` (already tested by #1440's lock-path tests) already serializes every `save()` call, corrupt or not.

## Task List

1. Add `_quarantine_corrupt(target, now=None) -> Path` to `lib/dispatch_concurrency.py`: renames `target` to `<name>.corrupt-<UTC timestamp>`, uniquifying on collision.
2. Add `_git_show_default(path) -> str | None`: resolves `path` relative to the repo root (via `_REPO_CONFIG`'s parents), returns `None` if outside the repo or `git show HEAD:<rel>` fails/times out, else its stdout.
3. Add `_load_or_recover(target, git_show) -> tuple[dict, str | None, Path | None]`: returns `(base_settings, notice_or_None, pending_quarantine_path_or_None)` — OSError (missing/unreadable) → `(DEFAULTS, None, None)`; valid JSON → `(validate(raw)[0], None, None)`; JSON-parse failure → try `git_show`; recovered-and-parseable → `(validate(recovered)[0], notice, target)`; recovery unavailable → `(DEFAULTS, fallback_notice, target)`.
4. Rewrite `save()` to: accept new `report: list[str] | None = None` and `git_show=None` kwargs; call `_load_or_recover` inside the existing lock; validate the merge *before* touching disk; write the tmp file; only then (if `pending_quarantine`) rename the corrupt file aside; then `os.replace(tmp, target)`; append any notice to `report` if given.
5. Update `_cli`'s `set` branch to pass `report = []`, print the JSON result to stdout unchanged, then print each notice to stderr.
6. Update the module docstring and `save()`'s docstring to describe the Recover behavior (mirroring the existing documentation style).
7. Write the 12 tests above.
8. Run the full `lib/tests/test_dispatch_concurrency.py` plus the broader pytest/vitest suites (per `feedback-full-suites-before-hand-merge`) before pushing.
9. Push the commit to `pipeline/g-eskayo/marvin#1440` (the PR #1564 branch), linking/closing nothing extra since #1564 already tracks #1440.
10. Post the PR reply on #1564 carrying `<!-- marvin:decisions-addressed -->`: name the commit, state what changed, note the memory-amendment check (kept, unrelated), and state the screenshots are unchanged ("backend-only change, no UI, screenshots stand").