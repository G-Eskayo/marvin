# PR Summary: README Audit Privacy Check + Add-on Profile

## Objective

Implement mechanical privacy checking in the README audit system and establish a reusable README profile for projects with public GitHub code and private/paid components.

## What Was Implemented

### 1. Privacy Checking in README Audits
- Added `PRIVACY` as the 7th mechanical check goal in `lib/readme_audit.py`
- Implemented `check_privacy()` that searches README text against:
  - Shared patterns from `config/push-guard/patterns.txt` (AI credentials, keys, etc.)
  - Private patterns from `~/.claude/private-push-patterns.txt` (owner's personal patterns)
- Reuses existing `lib/rule_checks.py::_patterns()` pattern loader to avoid duplication
- Reports matches as warnings (never fails, since match context matters)
- Private pattern matches report discovery without echoing the matched string

### 2. New README Profile: "Add-on (public GitHub face)"
- Added to `skills/readme/TEMPLATES.md` as a 7-item profile
- Addresses projects that mix:
  - Public open-source code (GitHub repo)
  - Private personal data (local only)
  - Future paid offerings (separate from public README)
- Structure: Common Header → What it does → How it works (technical depth) → Privacy Boundary table → ADR citations → Contributing/License
- Reuses Privacy Boundary table pattern already established in codebase

### 3. Demo Implementation: `skills/resume-tailor` README
- Restructured to follow new Add-on profile
- **Lay-reader section** (benefits): "Saves time", "Matches the job", "Keeps everything private"
- **PROVE visual**: Terminal transcript showing `/tailor` command and output (not a screenshot, but functional proof)
- **Technical depth**: Sections on PDF rendering, auto-fit mechanism, job parsing each explain jargon on first use
- **Privacy model** enhanced with ADR 0071/0072 citations explaining public/private split
- Demonstrates how to present technical tool to both hiring managers (via lay language) and engineers (via depth)

### 4. Cross-reference
- Updated `docs/readme-criteria.md` "Audience ladder" section to point add-on READMEs at new TEMPLATES.md profile

### 5. Tests
- **test_readme_audit.py**: Three new tests for `check_privacy()` covering shared patterns, private patterns, and clean text
- **test_rule_checks.py**: Three new tests for `_patterns()` helper covering load, missing files, and invalid regex handling

## Scope Boundaries

### In Scope (This PR)
- `lib/readme_audit.py`: Privacy checking implementation
- `skills/resume-tailor/README.md`: Template demonstration (public code, proven pattern)
- `skills/readme/TEMPLATES.md`: New profile definition
- Docs and tests

### Out of Scope (Follow-up Tickets)
- `portfolio` add-on (no public repo yet, WordPress-based)
- `seal_ingest` add-on (no public repo yet, iMessage integration)
- Future paid add-on (exists only as infrastructure/template, no code yet)
- These require separate repo-creation and paid/free placement decisions (ADR 0072)

### Read-only Evidence Needed
- Audit of `G-Eskayo/paper-dive` (separate repo, cannot edit in this PR; findings go to follow-up ticket there)

## Acceptance Criteria

✅ **AC1 - Manual verification**
- Lay-reader test: "What it does for you" bullets + terminal transcript explain purpose to non-technical reader
- Technical accuracy: "How it works" and "Technical details" match current code (auto-fit bounds, scoring formula, pattern matching)

✅ **AC2 - Mechanical checks**
- Privacy audit runs against README text using existing pattern files
- No new secrets introduced (gitleaks clean)
- Existing push-guard rules unchanged

✅ **AC3 - Scope documentation**
- Scope boundaries documented here
- Out-of-scope work deferred with reasoning

## Tests to Run Before Merge

```bash
# Privacy checks
~/.agents/venv/bin/python -m pytest lib/tests/test_readme_audit.py::test_privacy_check_flags_matches_against_shared_patterns -v
~/.agents/venv/bin/python -m pytest lib/tests/test_readme_audit.py::test_privacy_check_flags_matches_against_private_patterns -v
~/.agents/venv/bin/python -m pytest lib/tests/test_readme_audit.py::test_privacy_check_passes_when_clean -v

# Pattern helper tests
~/.agents/venv/bin/python -m pytest lib/tests/test_rule_checks.py::test_patterns_reads_and_compiles_regex_lines -v
~/.agents/venv/bin/python -m pytest lib/tests/test_rule_checks.py::test_patterns_handles_nonexistent_file -v
~/.agents/venv/bin/python -m pytest lib/tests/test_rule_checks.py::test_patterns_skips_invalid_regex -v

# Full suite
~/.agents/venv/bin/python -m pytest lib/tests/test_readme_audit.py lib/tests/test_rule_checks.py -v

# Audit resume-tailor locally to verify zero-fails bar
~/.agents/venv/bin/python lib/readme_audit.py --local skills/resume-tailor
```

## Files Changed

- `lib/readme_audit.py` +54 lines (check_privacy function, audit/main updates)
- `lib/tests/test_readme_audit.py` +31 lines (3 privacy check tests)
- `lib/tests/test_rule_checks.py` +26 lines (3 pattern helper tests)
- `skills/readme/TEMPLATES.md` +17 lines (Add-on profile)
- `docs/readme-criteria.md` +2 lines (cross-reference)
- `skills/resume-tailor/README.md` -29 → +73 lines (restructure to profile)

## Design Notes

1. **Reuse principle**: `check_privacy()` calls existing `rule_checks._patterns()` rather than re-implementing
2. **Local-only patterns**: Pattern discovery only happens for `--local` audits (remote audits via GitHub can't access local files)
3. **Warn, not fail**: Pattern matches are warnings; context matters and reviewer can override
4. **No echoing**: Private pattern matches report discovery without revealing the matched string
5. **Template scope**: Infrastructure is complete (profile + check system); demo via resume-tailor; other add-ons deferred to separate work

## Next Steps for Reviewer

1. Run test suite (see above) to verify all new tests pass
2. Audit `G-Eskayo/paper-dive` read-only: `python lib/readme_audit.py G-Eskayo/paper-dive`
3. File findings from paper-dive audit as separate ticket in that repo
4. Review resume-tailor README for clarity to both lay and technical audiences
5. File separate ticket for portfolio + seal_ingest repo creation + paid variant example once those repos exist

## Questions / Discussion Points

- Should privacy-pattern-match status be "warn" or "fail"? Current approach treats as warning since context matters (a key in comments vs committed code is different).
- Should `--local` audits try to load patterns differently (e.g., with fallback search paths)?
- Are there other pattern sources that should be checked (e.g., gitleaks patterns)?
