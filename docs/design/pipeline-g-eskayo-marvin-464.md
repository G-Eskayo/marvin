## North-star fit

**Reuses:** the entire delivery mechanism already exists and is proven — `lib/code_sync.py`'s bidirectional git sync of `~/.claude` (ADR 0022), its union-merge pattern for append-only files (ADR 0076, `UNION_MERGE_PATHS`), its scoped in-place-conflict auto-resolver (`_resolve_scoped_conflicts`/`_auto_resolvable`, used today for `suggestions.md` and memory notes), and the exact "just wrote something shared, trigger a push" idiom already shipped in `skills/handoff/scripts/trigger_code_sync.py:20-47`. `lib/morning_brief.py`'s `write()` already has the idempotent-create pattern (`if path.exists(): return path`) I'm extending to `show_today()`'s `.read` sidecar. Nothing new is invented except one regex and one small resolver branch for a conflict shape (two machines independently building the same day's brief) that no existing path covers, and that the ticket explicitly requires ("one wins deterministically").

**Why simplest sufficient:** the brief folder is excluded from sync today purely by omission from `~/.claude/.gitignore`'s allow-list — `config/launchd/com.marvin.morning-brief.plist:5` already carries a forward-looking comment ("`~/.claude/briefs syncs to the MacBook after the Mini builds`") anticipating exactly this fix. Un-ignoring `/briefs/` the same way `handoffs/`, `resume/`, `outbox/` already are is a one-line change, not a new sync mechanism. The only genuinely new logic is the primary-wins tie-break for the rare case both Macs build independently — and ADR 0067 already decided "the Mini builds once... the MacBook builds only if the Mini hasn't," so "primary's copy wins on collision" isn't a new design choice, it's that decision's direct consequence.

**Where it spends/saves:** zero model calls (the brief pipeline is pure data-gathering, no LLM involved) and zero new processes — the extra `code_sync.py push ~/.claude` call after a build is a single subprocess invocation once or twice a day, reusing a mechanism that already runs on every session start. Discarding a losing fallback-built brief costs nothing to "reconstruct" (same deterministic inputs, no model run) — a genuinely disposable artifact, not a costly one.

**Who it runs on:** no change to which machine runs what — Mini stays primary builder (ADR 0067), MacBook stays fallback; this only fixes delivery of what each already produces.

**User capability:** strictly additive — Gil sees the same brief regardless of which Mac he opens first, with no new manual sync step. No coaching-vs-automating tension here; this is pure plumbing.

No decisions block: every open question below resolves directly from ADR 0067 (primary wins), ADR 0076 (union-merge shape), and ADR 0022 (allow-list pattern) — nothing here needs Gil's judgment call.

**Two-part delivery, important to call out:** the code change (push below) lands in a normal PR to `G-Eskayo/marvin`. The `~/.claude/.gitignore` edit does **not** — `~/.claude` is a separate, self-hosted repo (ADR 0022's `~/.claude-sync.git`, not GitHub), so that one-line allow-list change has to be made directly on a live `~/.claude` checkout and shipped via `code_sync.py push ~/.claude`, not through this PR. I've flagged it as its own task below rather than folding it into the PR's file list.

## Tests to write first

In `lib/tests/test_morning_brief.py` (reusing its existing fixture style, `monkeypatch.setattr(mb, "BRIEFS", tmp_path)`):
1. `show_today()` writes `.read` only once: call it twice with different `now` values on the same day; assert the `.read` file's content from the first call is unchanged after the second (idempotent, matches `write()`'s own `.md` guard).
2. `show_today()` returns `None` when today's `.md` doesn't exist, even when yesterday's does (stale-brief guard — direct test for "yesterday's brief is never shown as today's").
3. `build()` pushes `~/.claude` exactly once after a genuinely new write, via an injected `run=` fake (assert called with `["...", "push", "<home>/.claude"]`-shaped args), and does **not** call it when `write()` short-circuits because today's file already exists (call `build()` twice with the same `now`; push-fake call count == 1).
4. `build()` never raises when the injected `run=` fake raises/times out (push failure is non-fatal to the brief itself).
5. `show_today()` on a fallback-built local file (content/shape identical to a primary build, different `.built-by` reason) still shows correctly — regression guard that fallback output isn't treated specially by the display path.

In `lib/tests/test_code_sync_union.py` or a new `lib/tests/test_code_sync_brief_conflict.py` (reusing the real-two-clones-one-bare-origin harness from `test_code_sync_union.py:38-81`, never mocking git itself):
6. `/briefs/*.read` merges via the union driver: both clones independently create today's `.read` with different timestamps, publish, pull — result has both lines, no conflict markers, no stuck episode logged.
7. Add/add collision on `briefs/<day>.md` + `.built-by`: mac_a built as primary (`"<label>: primary"` sidecar), mac_b built independently as fallback (`"<label>: fallback: covering for the primary"` sidecar) with different `.md` bodies, before either synced. Publish mac_b, pull on mac_a → mac_a ends up with **mac_a's own (primary) content**, no conflict markers, sync-log shows a clean "merged" outcome, not a stuck/CONFLICT entry.
8. Same scenario with roles reversed (mac_b is primary, mac_a is fallback, mac_a pulls) → mac_a ends up with **mac_b's (primary) content**, i.e. the fallback's local copy is replaced deterministically, not kept.
9. Ambiguous case — both sides' sidecars say `"primary"` (corrupted/impossible state) → falls through to the existing generic conflict path (stops for a person, does *not* silently guess); same for both saying something other than `"primary"`.
10. Missing sidecar on one side (`.built-by` absent entirely, only `.md` conflicts) → treated as no-signal, falls through safely rather than crashing.
11. A brief file carrying literal `<<<<<<<` conflict markers (a person's bad hand-resolution) is still caught by the existing generic marker guard (`_files_with_conflict_markers`) — confirms the new path doesn't bypass that protection; no code change expected, this is a regression/characterization test.
12. `health_checks.builder_of()`/`check_brief_builder()` reads correctly after a plain pull (no local build) — confirms "Health shows which machine built today's brief" holds on the non-building Mac too.

Settings/wiring regression (new small test, e.g. in `lib/tests/test_session_start_sync_block.py` or alongside it):
13. Assert `~/.claude/settings.json`'s `SessionStart` hook command string still pulls `~/.claude` *before* invoking `session_start_report.py` (string-order assertion) — guards the ordering this whole design depends on from silently regressing.

## Task List

1. `lib/morning_brief.py` — `show_today()`: only write the `.read` sidecar if it doesn't already exist (mirror `write()`'s existing `.md` idempotency guard).
2. `lib/morning_brief.py` — add `_push_claude(run=subprocess.run)`, copying `trigger_code_sync.py`'s exact subprocess-CLI call shape (`venv_python code_sync.py push ~/.claude`), swallowing all exceptions.
3. `lib/morning_brief.py` — `build()`: accept `run=subprocess.run`; check `brief_path.exists()` before calling `write()`; call `_push_claude(run)` only when the file didn't already exist (i.e. a real new write happened, primary or fallback).
4. `lib/code_sync.py` — add `"/briefs/*.read"` to `UNION_MERGE_PATHS`.
5. `lib/code_sync.py` — add `BRIEF_DAY_RE` (`^briefs/(\d{4}-\d{2}-\d{2})\.(md|built-by)$`) and `_brief_pick_side(repo, day)` (reads both sides' `.built-by` blobs at index stages 2/3, returns `"ours"`/`"theirs"` when exactly one says `"primary"`, else `None`).
6. `lib/code_sync.py` — extend `_auto_resolvable()` to also match `BRIEF_DAY_RE`.
7. `lib/code_sync.py` — extend `_resolve_scoped_conflicts()`'s loop: add an `elif BRIEF_DAY_RE.match(f)` branch that calls `_brief_pick_side`, returns `None` (abort to manual resolution) on an ambiguous result, otherwise picks `ours`/`theirs` content for `f`; skip appending a review `item` for this branch (no human follow-up needed, unlike the keep-both branches).
8. Write all tests listed above (`lib/tests/test_morning_brief.py` additions, new `lib/tests/test_code_sync_brief_conflict.py`, the settings-ordering test), run the full `lib/tests/` suite plus `lib/tests/test_health_checks.py`'s brief-builder coverage — no hand-merges per [[feedback-full-suites-before-hand-merge]].
9. Open the PR against `G-Eskayo/marvin` with these code+test changes, naming "Closes #464."
10. **Outside this PR, on the live `~/.claude` checkout:** add `!/briefs/` to `~/.claude/.gitignore`'s "Un-ignore directories" block (same treatment as `handoffs/`/`resume/`/`outbox/` — full contents sync, no deeper re-ignore needed), with a short comment matching the file's existing style. Commit and run `code_sync.py push ~/.claude` so the Mini and MacBook both pick it up on their next pull. Flag this live-infra step to Gil before running it, since it changes real sync state on both Macs immediately.