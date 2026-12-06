## North-star fit

**Reuses:** the whole shape of this ticket already exists in the repo for the sibling check it's modeled on — `secret-scan`:
- `lib/required_checks.py:load` + `.github/required-checks.json` already wire a new check into CI, the merge gate and branch protection for free (`lib/project_profile.py:with_required_checks`, `lib/branch_protection.py:settings`) — adding a `workflows` entry is the *entire* mechanism for AC #2, no new plumbing.
- `.github/run-check.sh` is the one runner CI and the gate both already call — reused unchanged.
- `lib/rule_checks.py:pre_commit` is the existing "checked when written, not first at merge" hook (secrets/instance/decisions today) — the ticket's "pre-commit for `.github/**`" is a fourth category added to that same function, not a new mechanism.
- The gitleaks precedent (`lib/tests/test_leak_scan.py`, `.github/secret-scan.sh`, CI's checksum-pinned curl install) is the template for "offline, checksum-pinned binary, `requires` governs whether a Mac without it can pass blind" — I copy that shape for zizmor rather than inventing a new one.
- `lib/tool_requirements.py`'s `requires_tool` marker + `MARVIN_REQUIRE_TOOLS=1` is reused as-is for the new tests; `lib/project_profile.py:have` needs **no change** — it already falls through to generic `shutil.which(capability)` for any tool name it doesn't special-case.
- `site.yml` already has a top-level `permissions: contents: read` block with narrower per-job grants — that's the existing pattern `ci.yml` is missing and will copy.

**Why this is the simplest sufficient approach:** one new pure-Python module (`lib/zizmor_scan.py`) mirroring `lib/rule_checks.py`'s own `ci()`/`pre_commit()`-callable shape, called from three places (CI job, merge gate via `required-checks.json`, pre-commit via `rule_checks.py`) instead of writing three separate scripts. No new bash script, no new CI concept, no change to `have()` or the profile schema.

**Where it spends/saves:** spends a small, fixed CI/gate budget per run (ticket's own target: <1s, <25MB) only when `.github/workflows/*` or `config/onboarding/*/ci.yml` changed (path-scoped, like `dashboard`'s check) — unrelated PRs never pay for it. Pre-commit only shells out to zizmor when staged files actually touch those paths, so it costs nothing on every other commit.

**More capable, not more passive:** this is pure guardrail infrastructure (supply-chain surface), not something a human was doing manually that gets taken away from them — it closes a real, previously-measured gap (29/29 real findings) with no change to anyone's day-to-day judgment.

**Pre-existing gap noticed, out of scope:** `with_required_checks` reads the **PR's own** `.github/required-checks.json`, so a single PR that both removes the `workflows` entry *and* adds a bad action would not be caught by the Mac merge gate (GitHub's branch-protection list is a separate, already-applied snapshot, so GitHub itself would still block it — `enforce_admins: true`). This self-modification hole is systemic to the whole required-checks design (applies equally to `secret-scan` today), not introduced by this ticket. I'm not fixing it here — flagging it for a possible follow-up ticket.

**Scope call:** "fix the onboarding templates" means fix the *pinning/permissions* issues in the 5 template `ci.yml` files (the 8 high findings they currently propagate) — not add a `workflows` CI job to every future onboarded project. The ticket's own wording ("inherits them" = inherits the *unpinned-action* problem) supports this; I'm treating it as settled, not a Decision.

No Decisions block: everything below follows directly from the ticket text plus the existing `secret-scan`/`rule_checks.py` precedent, so there's nothing left for Gil to choose between.

## Tests (written first)

The ticket has no "How we'll try to break it" section, so this list is derived from the north stars' adversarial checklist directly.

**`lib/tests/test_zizmor_scan.py`** (new, mirrors `test_leak_scan.py`):
1. A clean fixture (`.github/workflows/good.yml`: SHA-pinned actions + version comment, `permissions:` present) → `ci()` returns 0.
2. A fixture with a tag-pinned action (`uses: actions/checkout@v4`) → returns 1, report names it (**the AC #3 scenario, as an automated regression**).
3. A fixture missing the top-level `permissions:` block → returns 1.
4. A SHA-pinned action with no trailing version comment → returns 1 (our own convention, not a zizmor rule — zizmor only checks the ref, not the comment).
5. A finding zizmor reports as low severity → returns 0, but the finding still appears in the printed report ("reported, not gating").
6. **Bad/malformed input:** invalid YAML, and a deliberately huge generated workflow file → no unhandled traceback, a clear failure message, respects a timeout.
7. **Dependency failing:** `zizmor` not on `$PATH` → refuses with a distinct message/code, never silently passes (mirrors `test_without_gitleaks_it_refuses_instead_of_passing`).
8. **Wrong permissions:** a `zizmor` on `$PATH` that isn't executable (chmod 000) → handled as "missing", not a raw `PermissionError`.
9. **Repeats:** running the scan twice in a row on the same fixture gives an identical verdict (no stateful side effects).
10. **A person's mistakes / safety:** the scan never invokes zizmor's `--fix` (assert the constructed command line never contains `fix`), and never modifies the files it scans (mtimes/content unchanged after).
11. A copy of each `config/onboarding/*/ci.yml` *before* this ticket's fixes, scanned directly, fails — proves the scanner actually covers the template files, not just `.github/workflows/`.
12. `test_the_gate_and_ci_both_run_it_through_run_check` (mirrors the existing one in `test_leak_scan.py`): `required-checks.json`'s `workflows` entry has `requires: ["zizmor"]`, `where: "both"`; `ci.yml` runs `.github/run-check.sh workflows`.

**`lib/tests/test_rule_checks.py`** (extend):
13. Staging a workflow file with an unpinned action blocks `pre_commit()` (`ok is False`, report names `workflows:`).
14. Staging an unrelated file never invokes zizmor at all (monkeypatch it to raise if called — proves the path filter, not just "it happens to pass").
15. **Stale state / wrong order:** stage a *good* file, then make a further **unstaged** edit that breaks it → `pre_commit()` still passes (judges the index, via `git show :<path>`, not the dirty working tree). And the mirror: stage a *bad* file, then unstaged-fix it on disk → `pre_commit()` still fails.
16. **Dependency failing, scoped:** monkeypatch `zizmor` missing *and* plant a real secret in the same staged change → the secret still blocks the commit; the missing-zizmor condition alone does not (other rule categories keep working — zizmor's absence can't be used to also silence the secret scan).

**`lib/tests/test_required_checks.py`** (one-line extension): widen `test_marvin_has_a_list_and_every_check_is_well_formed`'s `>=` set to include `"workflows"`, so the entry can't silently disappear later (ratchet, same spirit as the instance-rule "grandfathered list only shrinks"). The three existing generic tests (`test_every_required_check_is_a_ci_job_with_the_same_name`, `test_each_ci_job_for_a_shared_check_runs_it_through_the_runner_not_its_own_copy`, `test_marvin_has_no_drift`) already prove AC #2 once the entry + job exist correctly — no new test needed for that.

## Task List

1. Write the test files above first (red).
2. `lib/zizmor_scan.py`: `installed()`, `TARGETS` (`.github/workflows/`, `config/onboarding/*/ci.yml`), `scan(paths)` (runs `zizmor --format json`, splits findings by severity, gates on high/medium, reports low), the version-comment regex check, `staged_workflow_files(repo)`, `extract_staged(repo, paths)` (via `git show :<path>` to a tempdir, for index-correct pre-commit checks), `ci(repo)`, `pre_commit_problems(repo, staged)`, `main(argv)` with a `ci` subcommand.
3. `.github/required-checks.json`: add the `workflows` check (`id: "workflows"`, `name: "Workflows"`, `command: ["python", "lib/zizmor_scan.py", "ci"]`, `requires: ["zizmor"]`, `paths: [".github/workflows/*", "config/onboarding/*/ci.yml"]`, `timeout_s: 120`).
4. `.github/workflows/ci.yml`: add the `workflows` job (checkout with `persist-credentials: false`, an `--affected` skip step like `dashboard-tests`, checksum-pinned zizmor binary install, `run-check.sh workflows`); add top-level `permissions: contents: read`; add `persist-credentials: false` to every other `checkout` step (none of these jobs push).
5. `lib/rule_checks.py`: wire `zizmor_scan.pre_commit_problems` into `pre_commit()` as a 4th category, wrapped so a missing/broken zizmor can't suppress the secrets/instance/decisions checks; update the module docstring.
6. Fix `.github/workflows/ci.yml` and `.github/workflows/site.yml`: pin every `uses:` to a full commit SHA with a `# vX.Y.Z` comment (resolve real hashes via `gh api repos/<owner>/<action>/commits/<tag>` or `zizmor --fix` at implementation time — not fabricated here), add `persist-credentials: false` to `site.yml`'s remaining checkouts.
7. Fix the 5 `config/onboarding/*/ci.yml` templates: add `permissions: contents: read`, `persist-credentials: false` on checkouts, pin every `uses:` to a SHA + version comment.
8. Run the real `zizmor` locally against `.github/workflows/` and each `config/onboarding/*/ci.yml` and iterate until 0 high / 0 medium (AC #1) — this is the step the prior failed attempt likely skipped or faked.
9. `brew install zizmor` on each merge-gate Mac (operational step, same as gitleaks/ripgrep today — no bootstrap script change, per existing convention).
10. Open a throwaway branch/PR against the real repo adding one unpinned action to a workflow; confirm the `Workflows` check actually fails and blocks merge on GitHub; close/delete the throwaway branch (the literal, end-to-end proof for AC #3 that no unit test can fully substitute for).
11. Run the full Python + dashboard suites (merge-gate parity, per repo convention) before handing off.