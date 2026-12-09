## North-star fit

**Reuses, with no new generic infrastructure needed:**
- `.github/required-checks.json` + `lib/required_checks.py` + `.github/run-check.sh` (marvin#826) — adding one new `"workflows"` entry *is* "wired into CI, the merge gate's check list" (`lib/required_checks.py`'s own docstring: "one list, read by GitHub CI, the merge gate and branch protection"). No new wiring code — the existing generic tests (`test_every_required_check_is_a_ci_job_with_the_same_name`, `test_each_ci_job_for_a_shared_check_runs_it_through_the_runner_not_its_own_copy`, `test_marvin_has_no_drift` in `lib/tests/test_required_checks.py`) already enforce correctness for any new entry.
- `.github/secret-scan.sh` (ADR 0071, marvin#1101) — exact skeleton to copy for `.github/workflows-check.sh`: refuse with exit 3 if the tool isn't on PATH rather than pass blind (lines 15-20), same checksum-pinned curl install block already used twice in `ci.yml` (lines 65-70, 140-144) — copy it a third time for zizmor rather than build an installer abstraction (two existing call sites already duplicate it; a third follows the same convention).
- `lib/rule_checks.py::pre_commit()` (marvin#826 step 2) — this **is** the repo's existing pre-commit hook (installed by `rule_checks.py install`, already live). "pre-commit for `.github/**`" is one new helper called from inside it, not a new hook mechanism. Its `main()` already fails open on a broken/missing local check ("committing anyway... CI's Rules check still applies" — `lib/rule_checks.py:188-190`), so a missing local `zizmor` reuses that existing fail-open contract for free.
- `lib/branch_protection.py` (marvin#826 step 6) — already refuses (`NotSafe`) to add a check to GitHub's required list until it has a green run on `main`. Satisfies "wired into... the merge gate's required checks" with zero new code; just needs re-running once after merge.
- `site.yml`'s existing top-level `permissions: contents: read` (`.github/workflows/site.yml:32-34`) — the shape to copy into `ci.yml`'s top level, since this repo already has one correct example of it.
- `lib/project_profile.py::have()` — generic `which(capability)` fallback already resolves a `"requires": ["zizmor"]` entry with no new code, exactly as it does today for `gitleaks`/`jq`/`node`.

**Simplest sufficient approach:** every piece of "what to build" maps onto an existing, already-tested pattern; the only genuinely new file is `.github/workflows-check.sh` (a copy-adapt of `secret-scan.sh`), one new JSON entry, one new CI job, a handful of YAML edits (pin/permissions/persist-credentials) across 7 files, and one new helper in `rule_checks.py`. No new abstraction, no new hook-install mechanism, no new generic "run an external scanner" layer.

**Resources:** path-scoped (`"paths": [".github/**", "config/onboarding/*/ci.yml"]`, mirroring the existing `"dashboard"` check's path-scoping), so most PRs never run it — matches the ticket's own "<1s, 25MB" cost budget and north star 1. The local pre-commit pass only runs when `.github/**` is staged, so an unrelated commit pays nothing.

**More capable, not more passive:** this makes a real, previously-invisible supply-chain weakness (pinned-to-mutable-tag actions, a token that outlives jobs that don't need it) visible and enforced at three points instead of trusted by habit — closer to "resist and fail closed" (north-stars.md guiding principles) for an acknowledged outward-facing surface (fork PRs trigger these workflows).

**Note on the two prior failed attempts:** both comments record only "mixed... after 3 iterations" with no specifics on what actually disagreed. There's nothing in the issue to diagnose from, so this plan treats it as a fresh, faithful implementation rather than guessing at what differed, and leans on actually running the real `zizmor` against the real files (not just fixtures) before claiming AC#1 met — "verified, not assumed."

**No Decisions section:** everything above is directly derivable from existing code and the ticket's own explicit gate ("zero high and zero medium... low is reported, not gating"). Nothing here needs the owner to pick between options.

## Tests to write FIRST

No "How we'll try to break it" section exists on this issue — the list below is built from the north-star "tests try to break it" checklist, since this is explicitly an outward-facing supply-chain surface (fork PRs run these workflows).

**New: `lib/tests/test_workflow_scan.py`** (mirrors `lib/tests/test_leak_scan.py`'s structure exactly — real `zizmor`, `@pytest.mark.requires_tool("zizmor")`, scratch repo fixture):
1. The real `.github/workflows/*.yml` and every real `config/onboarding/*/ci.yml` report 0 high / 0 medium through `workflows-check.sh` — this *is* AC#1, run as a test against the actual post-fix files, not a synthetic stand-in.
2. A planted unpinned action (`uses: actions/checkout@v4`, a tag not a SHA) in a scratch workflow is caught (nonzero exit, finding names the line) — the automated equivalent of AC#3's "test PR," since CI is the one judge, not a hand-opened PR.
3. A planted workflow with no `permissions:` block is caught (medium finding, nonzero exit).
4. A planted checkout with default `persist-credentials` (true) on a job that never pushes is caught.
5. A minimal, fully-pinned, permissioned, `persist-credentials: false` fixture workflow passes clean (0 exit) — positive-path mirror of test 1, independent of `main` drifting later.
6. Without `zizmor` on PATH, the script refuses (exit 3, clear stderr) rather than silently reporting clean — mirrors `test_without_gitleaks_it_refuses_instead_of_passing`.
7. A workflow with only a low-severity finding exits 0 but still prints it (low is reported, never gating — "3 of 6 low were false positives").
8. Malformed/empty/huge input: an empty `ci.yml`, an invalid-YAML workflow, and a large generated matrix each produce a clear error/finding or a bounded failure, never a silent pass and never an uninformative crash.
9. A legitimately-elevated job (`site.yml`'s `deploy`: `pages: write, id-token: write`) keeps its needed per-job permissions after the top-level tightening — a person's mistake (over-tightening) would break real Pages publishing; the test asserts those permissions are still present post-fix.
10. Every pinned SHA keeps a trailing version comment and is 40 hex characters (catches a truncated/garbled hash — "a person's mistakes").
11. Running the script twice in a row on unchanged files gives the same clean result both times (idempotent, no stray temp state) — repeats/concurrency.
12. The script scans current file content regardless of `$MARVIN_BASE` (unlike the diff-based secret scan) — a workflow fixed earlier never re-flags on stale base pointers, and a deleted/unreachable `$MARVIN_BASE` doesn't skip the scan — stale state.
13. `test_the_workflows_check_is_on_the_required_list` (mirrors `test_the_rules_check_is_on_the_required_list`): asserts `where == "both"` and `"zizmor" in requires`, so it can't quietly become CI-only or lose its tool requirement.

**Extend `lib/tests/test_rule_checks.py`** (real temp git repo + real commits, per its existing fixture):
14. Staging an unpinned-action change under `.github/workflows/` blocks the commit (`pre_commit()` returns not-ok).
15. Staging the identical unpinned-action content under `config/onboarding/` (outside `.github/**`) does **not** trigger the local hook — pre-commit's scope is `.github/**` only per the ticket; the CI/gate job is what catches templates.
16. Staging a change with nothing under `.github/` never invokes `zizmor` at all (no wasted cost — north star 1).
17. With `zizmor` absent from PATH, staging an unpinned `.github/` change does **not** block the commit (fails open, reusing the existing `main()` exception-catch contract), confirmed alongside a note that the CI/gate check still refuses it later.

**Existing generic coverage, no new test needed (confirm, don't duplicate):**
- `missing_on_main`/`NotSafe` in `lib/tests/test_branch_protection.py` already generically refuses adding any new check name to GitHub's required list before it has run green on `main` — covers AC#2's timing for free.
- `lib/project_profile.py`'s generic `requires`/`have()` tests already cover a missing declared tool blocking the merge gate for any check, including this one once `"zizmor"` is in its `requires` list.

## Task List

1. Install `zizmor` locally and read its actual `--help`/docs to confirm the real flag names for offline mode, severity/confidence gating, and exit codes — write the script against the verified contract, not a guessed one.
2. Resolve the current commit SHA for each already-pinned tag in use (`actions/checkout@v4`, `actions/setup-python@v5`, `actions/setup-node@v4`, `actions/upload-artifact@v4`, `actions/upload-pages-artifact@v3`, `actions/deploy-pages@v4`) — pin to the commit matching the version already in use, no surprise bumps.
3. Write the failing tests above (`lib/tests/test_workflow_scan.py`, extensions to `lib/tests/test_rule_checks.py`) before writing the implementation they test.
4. Create `.github/workflows-check.sh`, modeled on `.github/secret-scan.sh`: refuse (exit 3) if `zizmor` isn't on PATH; run it offline against `.github/workflows/*.yml` and each `config/onboarding/*/ci.yml`; fail on any high/medium finding; print low findings without failing.
5. Add the `"workflows"` entry to `.github/required-checks.json` (`name: "Workflow security (zizmor)"`, `where: "both"`, `requires: ["zizmor"]`, path-scoped to `.github/**` and `config/onboarding/*/ci.yml`).
6. Add the matching `workflows` job to `.github/workflows/ci.yml`: `actions/checkout` with `persist-credentials: false`, the checksum-pinned `zizmor` install block, then `.github/run-check.sh workflows`.
7. Add the same checksum-pinned `zizmor` install to the `python-tests` job's "Tools the tests declare" step, so the `@pytest.mark.requires_tool("zizmor")` tests run for real under `MARVIN_REQUIRE_TOOLS=1`.
8. Pin every `uses:` line (commit SHA + version comment), add a top-level `permissions: contents: read`, and set `persist-credentials: false` on every checkout that doesn't push, across `.github/workflows/ci.yml`, `.github/workflows/site.yml`, and all five `config/onboarding/*/ci.yml` templates — widen permissions per-job only where genuinely needed (`main-red`, `site.yml`'s `deploy`/`report`).
9. Extend `lib/rule_checks.py`: add a `workflow_problems(repo, staged)` helper, called from `pre_commit()` only when a staged path starts with `.github/`, shelling out to a local `zizmor` on the current (not just staged-diff) workflow content; let a missing binary fail open per its existing exception contract.
10. Run the full new/changed suite locally, and separately confirm the real `zizmor` genuinely reports 0 high / 0 medium against `main`'s post-fix files (AC#1) — not just the synthetic fixtures.
11. After this PR merges and the new check has one green run on `main`, run `python lib/branch_protection.py apply G-Eskayo/marvin` to add "Workflow security (zizmor)" to GitHub's required status checks (AC#2) — flag this explicitly as a required follow-up the PR itself cannot complete.
12. Add a short ADR entry (style of ADR 0071) recording the new rule — every `uses:` pinned to a commit hash, gated by zizmor at CI/gate/pre-commit — so it's a recorded decision, not tribal knowledge.