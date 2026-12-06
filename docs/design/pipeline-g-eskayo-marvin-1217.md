## North-star fit

**Reuses, before adding anything new:**
- `lib/rule_checks.py`'s `pre_commit()`/`decisions_problems()` pattern (fail-open-with-a-note when the backing tool isn't installed, same as `decisions_check.refusal()` does for `node`) — the new `.github/**` pre-commit wiring is one more `problems += [...]` line in that function, not a new hook.
- `.github/secret-scan.sh` + its CI job's checksum-pinned `curl | sha256sum -c -` install — the exact template for a new `.github/workflows-scan.sh` and the new CI job's zizmor install step.
- `.github/workflows/ci.yml`'s `dashboard-tests` job (`--affected` probe, then an unconditional final `run-check.sh` call that itself no-ops when unaffected) — the template for the new `workflows` job, so it skips zizmor's install on PRs that touch neither `.github/**` nor `config/onboarding/**`.
- `.github/workflows/site.yml`'s existing `permissions: contents: read` (top-level) + narrower per-job grants (`pages: write`, `issues: write`) — `ci.yml` gets the identical shape; nothing novel invented for permissions scoping.
- `.github/required-checks.json` / `lib/required_checks.py` / `lib/project_profile.py::with_required_checks` / `lib/branch_protection.py` — adding one `"workflows"` entry is what makes the job required by CI, the merge gate (`missing_here()`'s existing `requires` mechanism) and (after a manual `branch_protection.py apply`) GitHub branch protection, with no new plumbing.

**Why this is the simplest sufficient approach:** every piece the ticket asks for already has a working twin in this repo (secret-scan for "offline scanner behind a required check", decisions_check for "fail open locally, fail closed at the gate"). The only genuinely new code is a thin, pure, unit-testable severity gate (`lib/zizmor_check.py`) that turns zizmor's JSON into a pass/fail — everything else is wiring an existing mechanism to a fifth check.

**Resources:** the scan is offline and the ticket's own budget is <1s/<25MB; no new always-on process, no SARIF/Code-Scanning upload (not asked for, would spend more for a UI nobody requested — Watts check: a feature nobody consumes). Token cost is near-zero: five YAML edits plus one small, mockable Python module.

**Phone-OS fit:** n/a — this is engine CI hygiene, not user-facing.

**More capable or more passive:** more capable — it closes a real, already-measured supply-chain hole (29/29 real findings in the 2026-11-09 trial) without taking any judgment away from a human; the gate just stops a known-bad pattern from merging, the same as the secret scan already does.

## Required reading check

Read `docs/north-stars.md` (fit above), `CONTEXT.md` (no recorded decision conflicts; ADR 0036/0058 cover onboarding mechanics but not workflow content), `docs/adr/0071-public-engine-private-instance.md` (secret-scan precedent), `docs/agents/decisions-format.md` (used below). No ADR currently records a decision this plan would contradict.

## Tests to write first

The ticket has no "How we'll try to break it" section, so these come from the outward-facing checklist (north-star guiding principle) applied to each new surface:

**`lib/zizmor_check.py` (pure `gate()` — no subprocess, fast, no tool needed):**
1. One `high` finding → gate refuses, report names the rule id and location.
2. One `medium` finding, zero `high` → gate refuses.
3. Only `low`/`informational`/unrecognized-case severity strings (`"Low"`, `"LOW"`) → gate passes, findings still printed in the report (reported, not gating).
4. Empty findings list → gate passes with a clean message.
5. Malformed finding (missing `determinations`, missing `severity`, non-dict entry, `null`) → treated as unknown-severity, never crashes, never silently passes without appearing in the report.
6. Huge input (thousands of findings) → still terminates and reports counts, not every finding verbatim (output stays bounded, as `_failure_lines`'s 60-line cap does elsewhere in this repo).

**`run()`/tool invocation (the dependency-failure cases):**
7. `zizmor` binary missing on PATH → CI/gate path (`ci()`/`.github/workflows-scan.sh`) fails loudly ("refusing to report clean without it", mirroring `secret-scan.sh`'s exit 3), never silently "0 findings".
8. zizmor exits nonzero but prints no parseable JSON (crash, truncated output, wrong binary) → treated as a hard failure, not "clean".
9. zizmor times out → hard failure, not a false pass.

**Pre-commit wiring (`lib/rule_checks.py`):**
10. Staged change touches `.github/workflows/ci.yml` and zizmor is installed and finds a high → commit refused, message includes it.
11. Staged change touches only files outside `.github/**` → zizmor never even invoked (cheap no-op; verifies the short-circuit, so the "fast, ~2s" pre-commit budget holds).
12. Staged change touches `.github/**` but zizmor isn't installed on this machine → commit is **not** blocked (fails open, matching `decisions_check`'s precedent for a missing backing tool) — and this failure-open is deliberate, not a crash: assert no exception propagates.
13. `MARVIN_COMMIT_KIND=auto-sync` with a `.github/**` change → the workflow check is skipped, same as `decisions_problems` (judges work, not sweeps).
14. Repeated commits touching the same already-clean `.github/**` file twice in a row → still runs (no caching bug that goes stale).

**Required-checks / CI wiring (mirrors `test_required_checks.py`'s existing style exactly):**
15. `"workflows"` check is well-formed in `.github/required-checks.json` (`required_checks.load(ROOT)` style test).
16. `ci.yml` has a job named `"Workflows"` that runs `.github/run-check.sh workflows` (not its own copy) — `test_each_ci_job_for_a_shared_check_runs_it_through_the_runner_not_its_own_copy` extended.
17. `required_checks.ci_drift(ROOT) == []` still holds after the addition.
18. A PR that changes only `lib/` (no `.github/**`, no `config/onboarding/**`) → `run-check.sh workflows --affected` prints `false` (the job skips zizmor's install step).
19. A PR that changes `config/onboarding/python/ci.yml` only → `--affected` prints `true` (templates stay covered going forward, satisfying the AC that 0 high/medium holds "on the templates", not just once).

**Content correctness (a person's mistake / malformed input to the workflow files themselves):**
20. Every `uses:` line across `.github/workflows/*.yml` and `config/onboarding/*/ci.yml` matches `uses: [^@]+@[0-9a-f]{40}` (a regex test, catches a future PR that reintroduces a tag pin — this is the automatable half of the "test PR with an unpinned action is refused" AC, run on every CI run, not just a manual probe).
21. `ci.yml` and `site.yml` have a top-level `permissions:` key, and no job widens it beyond what it needs (e.g. `build`/`workflows`/`rules`/`python-tests`/`dashboard-tests`/`secret-scan` all read-only; only `main-red`, `deploy`, `report` carry extra scopes, and only the ones they already use).
22. Every `actions/checkout` step across those same files sets `persist-credentials: false` (checked the same way as #20/#21, so a future unpinned/over-permissioned step added later fails CI immediately, not just at the next zizmor trial).

Items 20–22 double as the regression guard against the exact findings the 2026-11-09 trial already named, independent of zizmor's own behavior — belt-and-braces since zizmor's real JSON schema can't be verified from this sandboxed session (no network, no installed binary here; confirmed empirically during implementation instead, task 1 below).

## Decisions

None. The ticket fully specifies severity thresholds (0 high/medium gates, low reported-only), scope (`.github/**` for pre-commit, templates for the CI/gate check), and mechanism (checksum-pinned, required check). One judgment call I made without escalating: `workflows` stays **out** of `main-red`'s `needs: [...]` list, matching the existing precedent that `secret-scan` (the other post-hoc security gate) is also excluded — it's a required check either way, so nothing merges on failure; it just doesn't also open a "main is red" ticket. Reversible in one line if Gil wants otherwise.

## Task List

1. Confirm zizmor's real `--format json` schema and CLI flags (severity field path, an `--offline`-equivalent flag name, exit codes) against an actual `zizmor --version` install (`brew install zizmor` — this planning session has no network/Bash access to do it; the implementing session will). Fix `_severity()` in `lib/zizmor_check.py` to match if it differs from the assumed `determinations.severity` path, and capture one real JSON sample as a test fixture.
2. Write `lib/zizmor_check.py`: `find_zizmor()`, `run_zizmor()` (subprocess, raises loudly on missing/crashed/unparseable output — never silently "clean"), pure `gate(findings)`, and a `ci()`/CLI entry point. Tests 1–9.
3. Write `.github/workflows-scan.sh` (mirrors `.github/secret-scan.sh`): locates `./zizmor` (CI's pinned copy) or PATH, calls `python lib/zizmor_check.py ci .github/workflows config/onboarding`, passes its exit code through.
4. Add the `"workflows"` entry to `.github/required-checks.json` (`id`, `name: "Workflows"`, `command: ["bash", ".github/workflows-scan.sh"]`, `requires: ["zizmor"]`, `paths: ["config/onboarding/*"]`, a short `timeout_s`).
5. Add the `workflows` job to `.github/workflows/ci.yml`, mirroring `dashboard-tests`'s affected-probe-then-run shape, with a checksum-pinned zizmor install step (mirrors the gitleaks install in `secret-scan`/`python-tests`).
6. Extend `lib/rule_checks.py`: add `workflow_problems(repo, staged, zizmor=find_zizmor())` (short-circuits to `[]` when nothing staged touches `.github/**`; returns `[]`, not a crash, when zizmor isn't installed), wire it into `pre_commit()` alongside `decisions_problems` (skipped for `auto-sync`). Tests 10–14.
7. Add top-level `permissions: contents: read` to `.github/workflows/ci.yml` (site.yml already has this); add `persist-credentials: false` to every `actions/checkout` step in both workflow files that doesn't push (all of them).
8. Pin every `uses:` action in `.github/workflows/ci.yml` and `.github/workflows/site.yml` to its current tag's full commit SHA, with the tag kept as a trailing comment (`actions/checkout`, `actions/setup-python`, `actions/setup-node`, `actions/upload-artifact`, `actions/upload-pages-artifact`, `actions/deploy-pages`).
9. Apply the same three fixes (pin actions, top-level `permissions: contents: read`, `persist-credentials: false`) to each of the 5 onboarding templates (`config/onboarding/{node-pnpm-turbo,python,xcodegen-app,swift-package,node-electron}/ci.yml`).
10. Write the regression tests 15–22 (`lib/tests/test_required_checks.py` extensions + a new `lib/tests/test_zizmor_check.py` + a small content-regex test covering both workflow files and all 5 templates for #20–22).
11. Run `zizmor` (once installed) against `.github/workflows/` and `config/onboarding/` locally; fix any remaining real findings until 0 high/0 medium, satisfying AC1.
12. After merge: run `python lib/branch_protection.py apply G-Eskayo/marvin` to add `"Workflows"` to GitHub's required status checks (fulfils AC2; `apply` itself refuses if main hasn't run the check yet, so this is a deploy-time step, not part of the PR).
13. Manually verify AC3 (a test PR adding an unpinned action is refused) against the real GitHub check once `Workflows` is required — tests 20 covers the automatable half; this is the live confirmation.
14. Prerequisite, not code: `zizmor` must be `brew install`ed on every Mac that runs the merge gate (MacBook Pro, Mac Mini) before this PR merges, or `missing_here()` will block every PR on the new required check — same bootstrapping step already done for `gitleaks`.