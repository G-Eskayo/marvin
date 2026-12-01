## North-star fit

**Existing pattern reused:** `bin/gh` already treats `--body-file` as a first-class, safe form — `ui_evidence_refusal()` (`bin/gh:276-279`) special-cases `call["body_file"]`, and `lib/pr_images.py`'s `parse_pr_call()` already parses it out of argv. The gate (CONTEXT.md: *"`bin/gh` is the choke point for writes to GitHub"*) already expects this convention; the three docs just haven't caught up to it. Nothing new is built — only the seed templates and MARVIN's own copy are brought in line with what the choke point already supports and with the already-settled memory fix (`gh-body-file-not-heredoc-substitution`, PR #429).

**Simplest sufficient approach:** edit three `.md` files only — no scripts, no new tooling. The ticket's own triage pass already checked `lib/`'s `--body` callers (`run_ticket.py`, `mr_raiser.py`, `denial_diagnosis.py`, the webhook server) and found they pass argv lists, which are already safe; the acceptance criteria don't ask for script changes, so none are made.

**Cost:** near-zero — a handful of doc-line edits, no new abstractions, no test suite to run (verified below).

**North star:** 4 (tool for tools) — every repo onboarded via `setup-matt-pocock-skills` inherits the safe convention from here on, and `docs/agents/issue-tracker.md` stops contradicting MARVIN's own settled memory.

**More capable, not more passive:** this removes a standing trap (a ticket/PR body with inline code silently losing or mangling content, or running a stray command) that a person would otherwise have to notice and re-file by hand.

**Machine:** no execution needed beyond doc edits; stays in this worktree.

**Scope note (why this attempt should succeed where two didn't):** both prior attempts failed verification — iteration 1 on `"no tests changed"`, iteration 2 on `"code review found must-fix issues."` `test_change_rule.kind()` only classifies a path as `"code"` if it matches a code glob **and** ends in `CODE_EXT` (`.py`, `.js`, `.sh`, etc. — `lib/test_change_rule.py:21,54`). None of the three target files are code by that test (all `.md`), so touching only them makes `check()` return `(True, "no code changed")` automatically — no test, and no stated-reason override, is needed. The most likely explanation for the first failure is a prior attempt also touching a script (the "grep for scripts" part of the *original*, pre-triage ticket text); the corrected "What to build" section explicitly says that's already been checked and is out of scope. This plan stays strictly inside the four acceptance criteria to avoid repeating either failure mode.

## Tests

None. The ticket's "How we'll try to break it" section states `Docs-only: exempt`, and the change touches only three `.md` files — ADR 0063 gate 2 (`lib/test_change_rule.py`) doesn't require a test when no "code" path changes, and that holds here by construction (verified above against the actual classifier, not assumed). There is no script, parsing, or runtime behavior to attack; the content itself is checked for accuracy against `bin/gh`'s real `--body-file` handling (confirmed above) and against real shell command-substitution semantics (confirmed: `$(cat <path>)`'s captured output is not re-scanned for further substitution, so backticks/`$(` in the file's content stay literal when passed to `--description`/`--message`).

## Decisions

None. Every change the ticket asks for is fully specified (exact flags, exact three files, exact lines, one sentence on argv-list safety, one line on backtick titles) — nothing here needs the owner to choose between options.

## Task List

1. **`skills/setup-matt-pocock-skills/issue-tracker-github.md`** (inside the fenced template, current lines 10, 14, 16, 20-28):
   - Line 10: append a sentence to the `**CLI**` line noting that on MARVIN machines `gh` resolves to the `~/.agents/bin/gh` gate and should be called as `gh`, not `/opt/homebrew/bin/gh` directly.
   - Line 14: `gh issue create --title "..." --body "..." [--label ...]` → `gh issue create --title "..." --body-file <path> [--label ...]`.
   - Line 16: `gh issue comment <number> --body "..."` → `gh issue comment <number> --body-file <path>`.
   - In **Consumer rules**: add one bullet — write markdown bodies to a temp file and pass `--body-file`; never `--body "..."` or `--body "$(cat <<EOF …)"` (backticks/`$(` in double quotes run as commands); a call that passes argv as a list, not a shell string, is already safe.
   - Add one more bullet: a title containing backticks goes in single quotes.

2. **`skills/setup-matt-pocock-skills/issue-tracker-gitlab.md`** (current lines 14, 16, 20-27):
   - Line 14: `--description "..."` → `--description "$(cat <path>)"`.
   - Line 16: `--message "..."` → `--message "$(cat <path>)"`.
   - In **Consumer rules**: add the equivalent bullet worded for `glab` — `glab` has no `--body-file` equivalent, so write the body to a file and pass it with `--description "$(cat <path>)"` / `--message "$(cat <path>)"`; command-substitution output isn't re-parsed, so backticks/`$(` in the file content stay literal; argv-list calls are already safe.
   - Add the same single-quote-title bullet.

3. **`docs/agents/issue-tracker.md`** (current lines 9, 11, 15-39):
   - Line 9: `gh issue create --title "..." --body "..." [--label ...]` → `--body-file <path>`.
   - Line 11: `gh issue comment <number> --body "..."` → `--body-file <path>`.
   - In **Consumer rules**: add the same two bullets as the GitHub seed (body-file/never-inline/argv-safe, and backtick-title-single-quotes), placed with the other CLI-usage rules near the top of the section.

4. Read-check all three files after editing: fenced code blocks in the two seed templates still close correctly, flag/line numbers mentioned in the ticket match what was actually changed, and no other file is touched.