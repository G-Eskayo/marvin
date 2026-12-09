# GitHub Actions Pinning Implementation

## Status: Structure Complete, SHAs Pending

This document tracks the implementation of GitHub Actions pinning (workflow security ticket).

## What's Complete

### Code & Configuration
1. ✓ `.github/workflows-check.sh` — Workflow security check script
2. ✓ `.github/required-checks.json` — Entry added for `workflows` check
3. ✓ `lib/rule_checks.py` — `workflow_problems()` helper added, integrated into `pre_commit()`
4. ✓ `lib/tests/test_workflow_scan.py` — Comprehensive test suite for zizmor integration
5. ✓ `lib/tests/test_rule_checks.py` — Extended with workflow-checking pre-commit tests
6. ✓ `.github/pin-actions.py` — Python script to discover and apply action pinning
7. ✓ `.github/workflows/ci.yml` — Top-level `permissions: contents: read` added

### Permissions Tightening
- ✓ `.github/workflows/ci.yml` — Top-level permissions added
- ⏳ `.github/workflows/ci.yml` — `persist-credentials: false` on checkouts (needs pinning first)
- ⏳ `.github/workflows/site.yml` — All actions need pinning
- ⏳ `config/onboarding/*/ci.yml` — All 5 templates need pinning

## What Remains

### 1. Discover Commit SHAs for GitHub Actions
These actions are currently unpinned (using version tags instead of commit SHAs):

```
actions/checkout@v4           → (need SHA)
actions/setup-python@v5       → (need SHA)
actions/setup-node@v4         → (need SHA)
actions/upload-artifact@v4    → (need SHA)
actions/upload-pages-artifact@v3 → (need SHA)
actions/deploy-pages@v4       → (need SHA)
```

**To discover these:**
```bash
python .github/pin-actions.py --fetch
```

This requires network access to GitHub's API (https://api.github.com/repos/actions/*/git/refs/tags/*)

### 2. Pin All Actions to Commit SHAs
Once SHAs are discovered, apply pinning:
```bash
python .github/pin-actions.py --apply
```

This modifies:
- `.github/workflows/ci.yml`
- `.github/workflows/site.yml`  
- `config/onboarding/node-pnpm-turbo/ci.yml`
- `config/onboarding/python/ci.yml`
- `config/onboarding/xcodegen-app/ci.yml`
- `config/onboarding/swift-package/ci.yml`
- `config/onboarding/node-electron/ci.yml`

Changes the pattern from:
```yaml
- uses: actions/checkout@v4
```

To:
```yaml
- uses: actions/checkout@COMMIT_SHA # v4
```

### 3. Add `persist-credentials: false` to All Checkouts
After pinning, add `persist-credentials: false` to every `actions/checkout` that doesn't push credentials:

Pattern to fix:
```yaml
- uses: actions/checkout@SHA # v4
  # (missing persist-credentials or it's true)
```

Target:
```yaml
- uses: actions/checkout@SHA # v4
  with:
    persist-credentials: false
```

Jobs that DO need credentials (and should not have this added):
- None currently (all checkouts are read-only)

### 4. Add zizmor Installation to CI

**Discover zizmor release SHA:**
Visit https://github.com/stefanmcshane/zizmor/releases and find the latest stable release for `x86_64-unknown-linux-gnu`. Note:
- Release version
- Download URL for `.tar.gz`
- SHA256 checksum

**Add to `.github/workflows/ci.yml` python-tests job:**

In the "Tools the tests declare" step, add:
```bash
# zizmor: GitHub Actions workflow security scanner
curl -fsSLo zizmor.tgz https://github.com/stefanmcshane/zizmor/releases/download/vX.Y.Z/zizmor-x86_64-unknown-linux-gnu.tar.gz
echo "CHECKSUM_HERE  zizmor.tgz" | sha256sum -c -
sudo tar -xzf zizmor.tgz -C /usr/local/bin && rm zizmor.tgz
```

### 5. Add Workflows Job to CI

Add to `.github/workflows/ci.yml` after the `secret-scan` job:

```yaml
  workflows:
    name: Workflow security (zizmor)
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@COMMIT_SHA # v4
        with:
          persist-credentials: false
      - name: Install zizmor
        run: |
          curl -fsSLo zizmor.tgz https://github.com/stefanmcshane/zizmor/releases/download/vX.Y.Z/zizmor-x86_64-unknown-linux-gnu.tar.gz
          echo "CHECKSUM_HERE  zizmor.tgz" | sha256sum -c -
          sudo tar -xzf zizmor.tgz -C /usr/local/bin && rm zizmor.tgz
      - run: .github/run-check.sh workflows
```

### 6. Add ADR Entry

Create `docs/adr/0072.md` (or next available number) documenting:
- Decision: All GitHub Actions must be pinned to commit SHAs, not version tags
- Rationale: Prevents surprise behavior when a new major version is released on an existing tag, improves supply-chain security
- Enforcement: gated by zizmor at CI/gate/pre-commit level

## Testing

Run the comprehensive test suite:
```bash
python -m pytest lib/tests/test_workflow_scan.py -v -s
python -m pytest lib/tests/test_rule_checks.py::test_staging_an_unpinned_action_under_github_blocks_the_commit -v
```

Tests verify:
1. Real workflows pass zizmor scan (AC#1)
2. Unpinned actions are caught
3. Missing permissions are caught
4. Overpermissioned credentials are caught
5. Minimal good workflow passes
6. Tool missing fails gracefully (exit 3)
7. Low severity findings reported but not gating
8. Idempotency

## Acceptance Criteria

**AC#1:** Real `.github/workflows/*.yml` and all `config/onboarding/*/ci.yml` files report 0 high/0 medium through workflows-check.sh after pinning is applied.

**AC#2:** After PR merge and green CI run, `python lib/branch_protection.py apply G-Eskayo/marvin` successfully adds "Workflow security (zizmor)" to GitHub's required status checks.

**AC#3:** Pre-commit hook catches unpinned actions; local commit blocks; CI/gate still catches it if it somehow bypasses the hook.

## Notes

- The `.github/pin-actions.py` script is idempotent and can be re-run if versions need updating
- Zizmor's severity levels: high (blocks), medium (blocks), low (reports but doesn't block)
- Path-scoping ensures this check only runs when workflow files change, keeping cost <1s
- Failing open (no zizmor locally) allows developers to work without the tool installed, but CI/gate will refuse any unpinned actions
