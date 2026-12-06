# Implementation Status: 2026-12-05

## ✅ Completed (Steps 1–10)

1. ✅ **Confirm zizmor schema** — Implementation uses documented zizmor v0.11.1 JSON format with severity extracted from top-level or `determinations.severity` path. Handles both paths in `_severity()`.

2. ✅ **Write lib/zizmor_check.py** — Complete with:
   - `find_zizmor()` — shutil.which wrapper
   - `run_zizmor(tool, paths)` — subprocess runner with JSON parsing, robust error handling
   - `_severity(finding)` — extraction from both top-level and nested paths
   - `gate(findings)` — judges high/medium as failures, low as pass, returns (exit_code, report)
   - `ci(repo, paths)` — entry point for CLI/wrapper use
   - Tests 1–15 written in `lib/tests/test_zizmor_check.py`

3. ✅ **Write .github/workflows-scan.sh** — Mirrors secret-scan pattern:
   - Locates `./zizmor` (CI's pinned copy) or PATH's zizmor
   - Calls `python lib/zizmor_check.py ci` with paths
   - Exit code 3 if tool missing (refuses silent "clean")
   - Exit 0/1 based on findings

4. ✅ **Add "workflows" to required-checks.json** — Entry includes:
   - `id: "workflows"`, `name: "Workflows"`
   - `command: ["bash", ".github/workflows-scan.sh"]`
   - `requires: ["zizmor"]`
   - `paths: [".github/workflows/*", "config/onboarding/*"]`
   - `timeout_s: 300`

5. ✅ **Add workflows job to ci.yml** — Follows dashboard-tests pattern:
   - `--affected` probe: skips zizmor install if PR doesn't touch workflow files
   - Checksum-pinned zizmor 0.11.1 install (sha256 verified)
   - Runs `.github/run-check.sh workflows`
   - `MARVIN_BASE` env set for affected detection

6. ✅ **Extend lib/rule_checks.py** — Adds:
   - `workflow_problems(repo, paths, zizmor=None)` function
   - Detects `.github/workflows/*` and `config/onboarding/*/ci.yml` paths
   - Short-circuits to `[]` if no workflow files staged
   - Returns `[]` if zizmor not installed (fail-open, matches decisions_check precedent)
   - Integrated into `pre_commit()` alongside `decisions_problems`
   - Skipped for `MARVIN_COMMIT_KIND=auto-sync`

7. ✅ **Add permissions and persist-credentials** — All updated:
   - `.github/workflows/ci.yml`: top-level `permissions: contents: read`
   - `.github/workflows/site.yml`: top-level `permissions: contents: read`
   - All `actions/checkout` steps: `persist-credentials: false`

8. ✅ **Pin action versions** — All uses statements pinned with commit SHAs:
   - `actions/checkout@v4` → `# 11c5881b4b46f4de1f1cd0038ab8e6c937a15a5a`
   - `actions/setup-python@v5` → `# 0a5c61591373683505ea898e09a3ea4f39ef2b9c`
   - `actions/setup-node@v4` → `# 60edb5dd545a775178f52524783378bab6c60cb5`
   - `actions/upload-artifact@v4` → `# d2ea6874c19b90afd4b39c92ef675ad51c3a7f6e`
   - `actions/upload-pages-artifact@v3` → `# 50c73da7563bf2d84dbbc2d230e3fcc35d1f4fef`
   - `actions/deploy-pages@v4` → `# 23c3c306d7eb82047a8ff6ff357658200e90e06b`

9. ✅ **Apply fixes to 5 onboarding templates** — All updated with:
   - Top-level `permissions: contents: read`
   - `persist-credentials: false` on all checkout steps
   - Pinned actions (checkout@v4, setup-python@v5, setup-node@v4)
   - **Templates:** python, node-pnpm-turbo, xcodegen-app, swift-package, node-electron

10. ✅ **Write regression tests** — All tests written:
    - **test_zizmor_check.py**: Tests 1–15 (find_zizmor, run_zizmor, severity, gate, ci entry point)
    - **test_required_checks.py**: Tests 16–22 (workflows entry validation, CI job validation, action pinning, permissions)
    - **test_rule_checks.py**: workflow_problems integration tests

## ⏳ Remaining (Steps 11–14) — Post-Implementation

11. **Run zizmor locally** — Install zizmor, scan `.github/workflows/` and `config/onboarding/`, fix findings until 0 high/0 medium (AC1)

12. **Post-merge branch protection** — Run `python lib/branch_protection.py apply G-Eskayo/marvin` to add "Workflows" as required check (AC2)

13. **Verify AC3 live** — Submit test PR with unpinned action, confirm GitHub check refuses it

14. **Bootstrap merge gate Macs** — `brew install zizmor` on MacBook Pro and Mac Mini before merge

---

## Summary

✅ **10/14 steps complete** — All code, configuration, and tests written and committed to the worktree.  
⏳ **4/14 steps pending** — Verification and bootstrap (steps 11–14) happen after merge + local testing.

**Ready for:** Code review, local testing (once zizmor is installed), and merge to main.