## North-star fit

**Reuses:** `write()`'s existing idempotent-create guard (`lib/morning_brief.py:396`, `if path.exists(): return path`) extended to `show_today()`'s `.read` sidecar; `code_sync.py`'s union-merge mechanism for append-only shared files (ADR 0076, `UNION_MERGE_PATHS` at `lib/code_sync.py:472-478`, applied automatically by `ensure_union_rule()`); and the exact "just wrote something shared → push" idiom already shipped in `skills/handoff/scripts/trigger_code_sync.py:41-47`. `builder_of()`/`check_brief_builder()` (`lib/morning_brief.py:445-454`, `lib/health_checks.py:1868-1885`) already exist and are already tested — once `briefs/` actually syncs, Health's "which machine built today's brief" starts working cross-machine for free, no change needed there.

**Why simplest sufficient:** the only real bug is that `~/.claude/.gitignore`'s default-deny never un-ignores `/briefs/` (confirmed by reading the live file — no `!/briefs/` line, unlike `handoffs/`, `resume/`, `outbox/`), and that nothing pushes `~/.claude` after a *cron-built* brief or a *hook-triggered* read-mark (both happen outside any Write/Edit tool call, so `trigger_code_sync.py`'s PostToolUse hook never fires — confirmed: `code_sync.py push` is only ever invoked from `trigger_code_sync.py` or by hand, never on a timer). Fixing those two gaps is the entire ask.

I deliberately **do not** reuse the discarded prior attempt's new conflict-resolution machinery for `briefs/*.md`/`.built-by` (a new `BRIEF_DAY_RE`, `_brief_pick_side`, and an 8-test two-clone harness file) — that WIP sits backed up on `main` at commit `ccc9268c` (leftover from this same ticket, abandoned after the issue timed out verification 3 times). It solves a **build-race** between the two Macs, which is `#458`'s concern (closed, already mitigated by its SSH-probe fallback gate), not `#464`'s ask (pure delivery + read-state of what's already built). The residual, now-rare chance of both Macs independently writing different content for the same day is still **not silent**: `briefs/<day>.md` stays outside `UNION_MERGE_PATHS`/`AUTO_RESOLVE_RE`, so it falls to the existing generic conflict path that already stops for a person on `lexicon.md` today (ADR 0076's closing line). Adding new resolver code for an edge case outside this ticket's scope is exactly what the Colton check would flag — I'm shipping the smaller form that covers the same principle.

**Where it spends/saves:** zero model calls (pure plumbing) and no new processes — one extra bounded `code_sync.py push` subprocess call, at most once per machine per day on each of the two write paths (a cron build, a first daily read-mark), reusing a mechanism that already runs. North star 1.

**User capability:** strictly additive — Gil sees the same brief and consistent read-state regardless of which Mac he opens first, no manual step. Pure plumbing, no coaching-vs-automating tension.

**No decisions needed for Gil:** every choice here follows directly from ADR 0067 (Mini-primary/MacBook-fallback), ADR 0076 (union-merge shape) and ADR 0022 (allow-list pattern, self-hosted `~/.claude` repo). No Decisions block.

## Tests to write first

In `lib/tests/test_morning_brief.py` (reusing its existing `monkeypatch.setattr(mb, "BRIEFS", tmp_path)` fixture style, lines 137-230):

1. `show_today()` writes the `.read` sidecar only once: call it twice with different `now` on the same calendar day; the `.read` content from the first call is unchanged after the second (mirrors `write()`'s own `.md` idempotency guard — repeats/concurrency).
2. `show_today()` returns `None` when today's `.md` doesn't exist even though **yesterday's** does, and writes no `.read` (direct test for "yesterday's brief is never shown as today's" — stale state).
3. `show_today()` returns `None` and writes no `.read` sidecar when nothing exists for today at all (brief not yet built — empty-input misuse).
4. `build()` calls an injected `_push_claude(run=...)` exactly once after a genuinely new write (assert the fake's call args match `[..., "push", str(CLAUDE)]`), and not at all when `write()` short-circuited because today's file already existed (call `build()` twice with the same `now`; call count stays 1 — repeats).
5. `show_today()` calls the injected `_push_claude(run=...)` exactly once, on the call that actually creates `.read`, and not on a later same-day call (repeats).
6. `_push_claude()` never raises — two parametrized cases where the injected `run` fake raises a plain `Exception` and `subprocess.TimeoutExpired` (each dependency failing).
7. `build()` and `show_today()` both complete normally and return their usual value even when the injected `run` fake fails (push failure must never block the brief itself — extends the existing "push failures are non-fatal" contract to both call sites).

In `lib/tests/test_code_sync_union.py` (reusing its real two-clones-one-bare-origin `macs` fixture and `_publish`/`_assert_unstuck` helpers — never mocking git, lines 38-93):

8. `/briefs/*.read` merges via the union driver: both clones independently create today's `.read` sidecar with different timestamp content before either has synced (mirrors `test_a_file_new_on_both_macs_in_scope_merges_too`); after `cs.pull(b)`, the result contains both machines' content, `_assert_unstuck(b)` holds, and `cs.union_review_open()` is empty.
9. **Characterization, no new code expected:** a genuine add/add conflict on `briefs/<day>.md` — both clones independently write different content for the same day before syncing — still stops for a person exactly like `lexicon.md` does today (`CONFLICT merging origin/main` logged, B's content safe in its own commit, no stash left, keeps stopping on a second pull) — mirrors `test_a_conflict_outside_the_scope_still_stops_for_a_person_with_nothing_lost`. Confirms adding `.read` to the union set doesn't accidentally widen auto-resolution to the brief body/sidecar.
10. A `.read` sidecar carrying literal `<<<<<<<` conflict markers from a bad hand-resolution is still caught by the existing marker guard — regression characterization, no code change expected.

**Not writing:** a test pinning the live `SessionStart` hook's pull-before-report ordering. It's already structurally guaranteed by `session_start_chain()` (`lib/marvin_hooks.py:56-65`, which always appends `report` last) and already covered by `lib/tests/test_marvin_hooks.py:68`'s `_SESSION_START.endswith(...session_start_report.py)` assertion — adding a second test for the same guarantee is redundant, not a gap.

## Task List

1. `lib/morning_brief.py` — `show_today()`: only write the `.read` sidecar if it doesn't already exist (mirror `write()`'s `.md` idempotency guard at line 396).
2. `lib/morning_brief.py` — add `_push_claude(run=subprocess.run) -> None`, copying `trigger_code_sync.py:41-47`'s exact subprocess-CLI call shape (`venv_python code_sync.py push ~/.claude`), swallowing all exceptions including timeouts.
3. `lib/morning_brief.py` — `build(now=None, sources=None, run=subprocess.run)`: check `brief_path.exists()` before calling `write()`; call `_push_claude(run)` only when the file didn't already exist (a real new write happened).
4. `lib/morning_brief.py` — `show_today(now=None, run=subprocess.run)`: call `_push_claude(run)` only on the branch that actually creates the `.read` sidecar (not when it already existed).
5. `lib/code_sync.py` — add `"/briefs/*.read"` to `UNION_MERGE_PATHS` (line ~477), with a short comment (mark-read sidecars: union both machines' read times). Leave `briefs/*.md` and `*.built-by` untouched — out of scope, falls to the existing generic conflict path.
6. Write all tests above: the 7 additions to `lib/tests/test_morning_brief.py`, the 3 additions to `lib/tests/test_code_sync_union.py`. Run the full `lib/tests/` suite plus `lib/tests/test_health_checks.py`'s brief-builder coverage — no hand-merges, full suites first ([[feedback-full-suites-before-hand-merge]]).
7. Open the PR against `G-Eskayo/marvin` with these code+test changes, naming "Closes #464."
8. **Outside this PR, on the live `~/.claude` checkout (flag to Gil before running — changes real sync state on both Macs immediately):** add `!/briefs/` to `~/.claude/.gitignore`'s "Un-ignore directories" block, same treatment as `handoffs/`/`resume/`/`outbox/`, with a short comment matching the file's existing style. Commit and `code_sync.py push ~/.claude` so both Macs pick it up on their next pull.