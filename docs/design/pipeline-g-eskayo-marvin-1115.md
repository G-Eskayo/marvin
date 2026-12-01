## North-star fit

**Reuses, before adding anything new:**
- `ciState(rollup, { ignore })` and `gateCheckNames()` (`dashboard/webhook-server/ci_status.js`) — the `ignore` option already exists (marvin#1099) and is already used correctly at merge time (`merge.js:906`, `assertChecksGreen(prUrl, exec, { ignore: gateCheckNames(...) })`). The bug is that two *display* call sites never pass it: `mr_review.js`'s per-PR `checks:` field (`ownBlocker`'s `ciState(pr.statusCheckRollup)` call, and the one building the card's `checks`). Fixing the display to match what merge-time already does is the simplest sufficient fix for acceptance criterion 1 — no new mechanism.
- The conflict-repair pattern (`lib/conflict_repair.py` + `ticket_pipeline.py::_try_conflict_repair` + `~/.claude/logs/conflict-repair.json` + `merge_facts.js::readRepairFailures`) is the exact shape needed for "read annotations, try a fix once per head SHA, remember it": a Python scan step does the gh mutation and writes a small sha-keyed JSON state file; the dashboard only *reads* it. I'm adding a sibling `lib/check_rerun.py` + `check-rerun.json` + `merge_facts.js::readCheckRerunState`, not a new mechanism.
- `required_checks.py::load()` (the `where` field) gives the gate-covered-name list on the Python side, reusing the same `where()` repo→clone lookup `conflict_repair.py` already uses in `ticket_pipeline.py`.
- `lib/ticket_pipeline.py::_failing_checks` already excludes CANCELLED/TIMED_OUT/STARTUP_FAILURE/ACTION_REQUIRED from triggering a real rebuild (its docstring already says so) — confirmed live: PR #935's "Python tests" was gate-covered *and* its conclusion wouldn't have tripped `_failing_checks` anyway. So the real send-back path was never exercised for that incident; the "sent back for rework" claim was **only ever in the dashboard's static text** (`prState.js`). That narrows the fix considerably.

**Simplest sufficient approach:** confine the fix to display logic wherever possible; only add new (Python-side) machinery for the genuinely new capability — detecting a no-runner annotation and re-running the job once. Deliberately **not** touching `webhook-server/merge.js`/`assertChecksGreen`: Approve stays hidden in every "GitHub couldn't run it" sub-state, exactly as it is today for `checks-failed`, so no PR can reach a merge attempt whose outcome the fix hasn't verified is safe. (One place where this is a real product choice, not an implementation detail, is flagged below as a Decision.)

**Tokens:** spends a small, bounded amount of new work (one Python module, ~130 lines, mirroring an existing one) plus display wiring; saves recurring owner attention on every runner outage (the actual cost named in the ticket — "False alarms like this cost owner attention on every runner outage").

**Phone-OS direction:** neutral-to-positive — one less case where the dashboard says something untrue, which matters for an assistant the owner needs to trust without re-verifying on GitHub.

**User capability:** leaves the owner more capable — PRs stop manufacturing false "sent back" alarms and false Approve-blocks for a GitHub-side problem that was never the code's fault; the owner no longer has to go check GitHub by hand to find out MARVIN was wrong.

## Files read (current state, before any edit)

`dashboard/electron/main/mr_review.js`, `dashboard/webhook-server/merge_order.js`, `dashboard/src/lib/prState.js`, `dashboard/webhook-server/ci_status.js`, `dashboard/webhook-server/merge_facts.js`, `dashboard/webhook-server/index.js`, `dashboard/webhook-server/pr_snapshot.js`, `dashboard/webhook-server/gh_watch.js`, `dashboard/electron/main/pr_order.js`, `dashboard/electron/main/mr_repos.js`, `dashboard/electron/main/instance.js` (partial), `dashboard/webhook-server/merge.js` (`assertChecksGreen`/`CI_FAILED`/reengage region), `lib/conflict_repair.py`, `lib/ticket_pipeline.py` (`_failing_checks`, `_requeue_conflicted_prs`, `_try_conflict_repair`), `lib/required_checks.py`, `.github/required-checks.json`, `docs/agents/decisions-format.md`, plus the relevant test files (`dashboard/test/pr_state.test.js`, `mr_review.test.js`, `mr_repos.test.js`, `gate_flaky_rerun.test.js`, `lib/tests/test_conflict_repair.py`). A live `gh pr list --json statusCheckRollup` confirmed the real shape of `CheckRun` entries (no `databaseId`; `detailsUrl` carries both the run id and the check-run/job id via `/actions/runs/{run_id}/job/{job_id}`, and job id == check-run id for Actions-based checks, which is what the annotations endpoint needs).

## Decisions

<!-- marvin:decisions -->
### approve-escalation: When a re-run also finds no runner, should Approve become available?
- [ ] A: Keep Approve hidden, same as today's `checks-failed`. The card explains what happened and names it as needing you; Deny stays available; you'd merge from GitHub directly if you want to override MARVIN here.
- [ ] B: Enable Approve as an informed override (same shape as the existing `github-outage` card), and also teach the merge gate's `assertChecksGreen` (`webhook-server/merge.js:906`) to treat a *persisted* no-runner failure as retryable rather than `CI_FAILED`, so pressing Approve doesn't itself trigger a false send-back.

## Tests to write first

Mapped to the ticket's "How we'll try to break it" + its Attacks-equivalent list, plus the misuse cases the section didn't spell out.

**Gate-covered checks are informational (`mr_review.js`, `prState.js`):**
1. A PR whose only failing GitHub check is gate-covered (e.g. "Python tests") → `checks.state` is not `'failing'`, `ownBlocker` doesn't say "GitHub checks failed", `describePrState` returns `kind: 'ready'`, `approve: 'enabled'`, and a note names the ignored check's real GitHub result.
2. Same, but the gate-covered check is still *pending* on GitHub (not failing) → no false note; behaves as `passing`/`ready` as it does today (bounds the new note to failing, not pending, per the ticket's wording).
3. A PR with one gate-covered failure *and* one real, uncovered failure → still `checks-failed` for the uncovered one; the gate-covered one still only shows as a note (mixed case).
4. A non-MARVIN repo (no `.github/required-checks.json`, no gate): `gateCovers` is `null`/empty, behavior is byte-for-byte unchanged from before this ticket.
5. `required-checks.json` missing or malformed on this machine: `gateCheckNames()` already fails closed to `[]` (existing behavior) — assert nothing in the new code path throws when that happens.

**No-runner failures are named (`lib/check_rerun.py`):**
6. Annotation message "The job was not acquired by Runner of type hosted even after multiple attempts" → classified `no_runner`.
7. Annotation message "This check was cancelled by GitHub" → classified `no_runner`. A plain "This check was cancelled" with no "by GitHub" wording, or cancelled by a named person → classified `real_failure` (not treated as no-runner).
8. `gh api .../annotations` returns 404 → `real_failure`, no rerun attempted.
9. `gh api .../annotations` returns `200` with an empty list (logs still processing) → `real_failure`, no rerun attempted.
10. A failing check with a genuine pytest/vitest failure annotation *and* a separate "runner capacity" warning-level annotation → still `real_failure` (the capacity warning alone never flips it).
11. `detailsUrl` missing or not matching the expected `/runs/{id}/job/{id}` shape (a `StatusContext` entry, or a malformed URL) → `real_failure`, never a crash.

**One re-run per head SHA (`lib/check_rerun.py`, wired into `ticket_pipeline.py`):**
12. First scan sees a no-runner failure on a fresh head SHA → exactly one `gh run rerun <id> --failed` call; state file records `rerun_requested` for that `repo#number` + sha + check name.
13. A second scan tick on the *same* sha, check still showing the same failed run → no second `gh run rerun` call (state already `rerun_requested`, not re-attempted).
14. The re-run's new attempt also completes as no-runner → state transitions to `still_no_runner` exactly once; a further scan tick does not call `gh run rerun` again ("it never loops").
15. `gh run rerun` itself exits non-zero (refused: rate limit, permissions) → state records `rerun_refused` with the reason; no retry storm on subsequent scans for the same sha.
16. A new commit is pushed (head sha changes) after a previous no-runner episode → state resets for the new sha; a fresh no-runner failure on the new sha gets its own single re-run.
17. Two different PRs (and two different repos) hitting the same scan tick, each with a no-runner failure on the same literal commit sha (edge case, e.g. a cherry-pick) → each gets its own re-run, keyed by `repo#number`, not by sha alone.
18. A check that is gate-covered is never passed to the annotations/rerun logic at all (the gate already re-runs it itself at merge time — no duplicate re-run mechanism for the same check).
19. `pr.get("headRefOid")` missing/empty, or `statusCheckRollup` is `None`/`[]`/malformed entries (missing `name`/`status`/`conclusion` keys) → `attempt()` returns cleanly, writes nothing, never raises.
20. State file is corrupt JSON or unreadable on disk → `_load` fails closed to `{}` (matches `conflict_repair.py`'s existing `_load`), one more rerun attempt happens rather than crashing the scan.

**The card never claims a send-back that didn't happen (`prState.js`):**
21. `ci.state === 'failing'` with only real (non-no-runner) failing checks → detail text names the checks, no "sent back for rework" sentence anywhere.
22. `ci.state === 'failing'` with only no-runner names, not yet retried → `kind: 'checks-not-run'`, message "GitHub couldn't run `<name>` (no runner). Re-running it.", `approve: 'hidden'`, `deny: 'enabled'`.
23. Same, but the rerun itself was refused → message says the re-run couldn't start, with the reason; still `approve: 'hidden'`.
24. Same, but the rerun also found no runner → message says GitHub still couldn't run it and this needs the owner; `approve`/`deny` per the Decision above.
25. `pr.sentBack` true (a real `needs-reengagement` label) → unchanged: the existing `sent-back` branch fires first, as today; `checks-not-run`/`checks-failed` are never reached for that PR.
26. Mixed: one real failure + one no-runner failure on the same PR → `checks-failed` (the real one), per "a real failure... still a failure"; the no-runner name is not mentioned as if it were the whole story.

**Misuse / adversarial, not named in the ticket:**
27. `gh api` or `gh run rerun` calls never embed user-controlled strings as shell-interpreted arguments (they already go through `subprocess.run([...])` argv lists, never a shell) — a PR title or branch name containing shell metacharacters must not affect the command.
28. Concurrent scans: `check_rerun.attempt()` called twice in quick succession for the same `repo#number`+sha (e.g. two Macs' scans overlapping) — the second call's `gh run rerun` would itself be idempotent-ish, but the *state write* must not corrupt the JSON file under concurrent writers (match `conflict_repair.py`'s existing non-atomic-write risk tolerance — document, don't newly introduce a worse failure mode).
29. A huge `statusCheckRollup` (many entries, e.g. a matrix build) — `attempt()` must not make an unbounded number of `gh api` calls per scan if most entries are passing (only failing, non-gate-covered `CheckRun`s reach the annotations call).

## Task List

1. **`lib/check_rerun.py` (new):** `NO_RUNNER_RE`, `classify_check(repo, name, details_url, gh)`, `attempt(repo, pr, gate_covers, gh=..., state_path=None)` writing `~/.claude/logs/check-rerun.json`, mirroring `conflict_repair.py`'s `_load`/`_save`/`STATE_PATH` shape. Covers tests 6–11, 19, 20, 27, 29.
2. **`lib/tests/test_check_rerun.py` (new):** tests 6–20, 27–29, using `monkeypatch.setattr` on `STATE_PATH`/`gh` the same way `test_conflict_repair.py` does.
3. **Wire into `lib/ticket_pipeline.py`:** add `import check_rerun`, `import required_checks`, a `_gate_covers_for(repo)` helper (reusing the existing `where()` lookup), and a call inside `_requeue_conflicted_prs`'s loop (before computing `red`) that attempts rerun/classification and excludes `no_runner` names from `red`. Covers test 12–18 end-to-end through the scan.
4. **`lib/tests/test_ticket_pipeline.py`:** extend with the equivalent of tests 12–18 at the `_requeue_conflicted_prs` level (a no-runner failure is never sent back for rework; a real failure still is).
5. **`dashboard/webhook-server/merge_facts.js`:** add `readCheckRerunState()` next to `readRepairFailures()`, reading `check-rerun.json` into `{ "repo#n": { sha, checks } }`.
6. **`dashboard/electron/main/mr_review.js`:** import `gateCheckNames` from `ci_status.js` and `engineRepo` from `./instance.js`; add a `gateCoversFor(repo)` helper; fix `ownBlocker` to call `ciState(pr.statusCheckRollup, { ignore: gateCoversFor(pr.repo || MARVIN_REPO) })`; in `listPipelinePrs`'s per-PR map, compute `ciIgnored`, the raw `ignored` (failing gate-covered names) and, via an injected `checkRerun = readCheckRerunState` param, the `noRunner` names + their state for this PR's current head sha; set `checks: { ...ciIgnored, ignored, noRunner, noRunnerState, runs, checkedAt }`. Covers tests 1–5.
7. **`dashboard/src/lib/prState.js`:** rewrite the `ci.state === 'failing'` branch to split real vs. `noRunner` failing names, add the `checks-not-run` kind with the three sub-messages (pending/refused/still-no-runner) per the Decision above, and drop the "sent back for rework" sentence from the genuine-failure case too (it's always false by the time that branch runs, since `pr.sentBack` already returned earlier). Add the gate-covered note to the `ready` branch's `notes`. Covers tests 21–26.
8. **`dashboard/test/pr_state.test.js` / `mr_review.test.js` / `mr_repos.test.js`:** add the JS-side halves of tests 1–5 and 21–26 (fixture rollups + `checks` objects, `describePrState` assertions).
9. **If Decision B is chosen:** patch `webhook-server/merge.js`'s `assertChecksGreen` call (or add a pre-check before it) to read `check-rerun.json` and treat a `still_no_runner`/gate-covered-only failure as retryable rather than `CI_FAILED`, plus the corresponding `merge.test.js` cases. (Skipped entirely under Decision A.)
10. **Recurrence probe (lower priority, end of this ticket):** one small counter — append one line per dashboard poll tick to `~/.claude/logs/mr-review-states.jsonl` counting cards by `kind` (reusable for future probes, not single-purpose), so the 2026-11-26 recurrence check can read off how often `checks-not-run` and the gate-covered note actually fire.