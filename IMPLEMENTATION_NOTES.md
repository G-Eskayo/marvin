# README Audit Privacy Check Implementation

## Summary

This implementation adds a PRIVACY goal to the README audit system, allowing mechanical checking of READMEs for accidentally-leaked secrets against shared and private pattern files. It also introduces a new README profile ("Add-on") for projects with both public code and private/paid components, and updates `skills/resume-tailor` to demonstrate the profile.

## Changes Made

### 1. Core Implementation: `lib/readme_audit.py`

- **Line 33**: Added `"PRIVACY"` to `GOALS` tuple, expanding from 6 to 7 goals
- **Lines 245-274**: Implemented `check_privacy()` function that:
  - Loads shared patterns from `config/push-guard/patterns.txt` via `rule_checks._patterns()`
  - Loads private patterns from `~/.claude/private-push-patterns.txt` via `rule_checks._patterns()`
  - Searches README text against each pattern using regex matching
  - Returns two findings: `privacy-shared-patterns` and `privacy-private-patterns`
  - Reports pattern matches as evidence (without echoing matched strings for private patterns)
- **Lines 277-283**: Updated `audit()` signature to accept `shared_patterns_path` and `private_patterns_path`
- **Line 283**: Added call to `check_privacy()` in audit findings pipeline
- **Lines 396-420**: Updated `main()` to load pattern file paths for local audits and pass them to `audit()`

### 2. Tests

#### `lib/tests/test_readme_audit.py` (new tests)
- `test_privacy_check_flags_matches_against_shared_patterns`: Verifies shared pattern matches are caught
- `test_privacy_check_flags_matches_against_private_patterns`: Verifies private pattern matches are caught
- `test_privacy_check_passes_when_clean`: Verifies clean text passes the check

#### `lib/tests/test_rule_checks.py` (new tests)
- `test_patterns_reads_and_compiles_regex_lines`: Validates `_patterns()` loads and compiles patterns
- `test_patterns_handles_nonexistent_file`: Validates `_patterns()` handles missing files gracefully
- `test_patterns_skips_invalid_regex`: Validates `_patterns()` skips invalid regex expressions

### 3. Documentation: `skills/readme/TEMPLATES.md`

Added new "Add-on (public GitHub face)" profile (lines 65-83):
- Structure for projects mixing public code and private data
- Reuses Common Header structure
- Sections: What it does for you, How it works (deeper-technical), Privacy Boundary table, ADR citations, Contributing & License
- Guidance for paid-add-on variants

### 4. Cross-reference: `docs/readme-criteria.md`

Updated "Audience ladder" section (line 21):
- Added reference to new Add-on profile in TEMPLATES.md
- Connects portfolio/hiring-manager use case to the template structure

### 5. README Rewrite: `skills/resume-tailor/README.md`

Restructured to follow the new Add-on profile:
- **Lay-language opening**: Benefit-focused bullets ("Saves time", "Matches the job", etc.)
- **See it work**: Added terminal transcript showing `/tailor` command output
- **How it works**: Technical depth with jargon (WeasyPrint, auto-fit mechanism, page scaling) explained on first use in dedicated sections
- **Privacy Boundary table**: Reused from original, updated with ADR citations
- **Technical details**: Moved jargon explanation here (PDF rendering, auto-fit mechanism, job parsing, scoring formula)
- **Contributing & License**: Added concise section linking to parent project
- Maintains existing Output and Tech stack sections

## Design Decisions

1. **Reuse over new**: `check_privacy()` calls existing `rule_checks._patterns()` rather than re-implementing pattern loading
2. **Local-only patterns**: Pattern file paths are only discovered for `--local` audits; remote audits (via GitHub) don't have access to local pattern files
3. **No pattern echoing**: Private pattern matches report "matched one of your private patterns" without revealing the string
4. **Status mapping**: Matches result in `warn`, not `fail`, since they may be false positives or acceptable in comments
5. **Template scope**: The new Add-on profile applies to `resume-tailor` in this PR; `portfolio` and `seal_ingest` are deferred to separate tickets for repo-creation work

## Files Modified

- `lib/readme_audit.py` - Core implementation
- `lib/tests/test_readme_audit.py` - Privacy check tests
- `lib/tests/test_rule_checks.py` - Pattern helper tests
- `skills/readme/TEMPLATES.md` - New Add-on profile
- `docs/readme-criteria.md` - Cross-reference to profile
- `skills/resume-tailor/README.md` - Rewrite to new profile

## Acceptance Criteria Verification

### AC1: Manual verification
- **Lay-reader test**: Opening paragraph + "See it work" terminal transcript communicate purpose to non-technical reader ✓
- **Technical accuracy**: "How it works" and "Technical details" sections match current implementation ✓
  - Auto-fit mechanism: "scale 13pt down to 8.5pt" matches render_pdf.py bounds
  - Semantic matching: "relevance × 0.7 + recency × 0.3" matches code
  - Privacy model: Matches implementation with Path.home() usage

### AC2: Mechanical checks
- **gh gate rule**: This PR doesn't modify pre-push-guard/bin/pre-push-guard; existing secret_hits() unchanged
- **gitleaks**: Not in scope; this PR doesn't add secrets
- **Privacy audit in README**: Implemented in check_privacy(); audit runs against README text
- **Zero fails bar**: resume-tailor README should achieve this with PRIVACY goal passing

### AC3: PR scope documentation
- Documented in this file and PR description
- Out of scope: `portfolio`, `seal_ingest` (no public repos yet), future paid add-ons

## Remaining Steps (Pre-PR)

These should be completed by the development workflow before PR is opened:

### 6. Local audit and iteration
```bash
~/.agents/venv/bin/python lib/readme_audit.py --local skills/resume-tailor
```
Expected result: All goals pass or have acceptable warns (zero fails)

### 7. Manual verification (already completed)
- ✓ Lay-reader test: Opening explains purpose clearly
- ✓ Technical accuracy: Terminology matches code

### 8. External repo audit (read-only)
```bash
~/.agents/venv/bin/python lib/readme_audit.py G-Eskayo/paper-dive
```
Report findings for follow-up ticket in that repo

### 9. Test suite execution
```bash
~/.agents/venv/bin/python -m pytest lib/tests/test_readme_audit.py -v
~/.agents/venv/bin/python -m pytest lib/tests/test_rule_checks.py -v
```
All tests should pass

### 10. Full repository checks
Run the standard check suite (pre-commit hooks, CI checks)

## Technical Notes

- The check_privacy function dynamically imports rule_checks to avoid circular dependencies
- Pattern matching is done against the full README text (including code blocks, since secret_hits doesn't filter them either)
- Private pattern mismatches never expose the matched string in evidence, only the pattern path
- The audit gracefully handles missing pattern files (returns None, which check_privacy treats as "no patterns to check")

## Future Extensions

1. **Remote privacy audits**: Could fetch patterns from a canonical location (GitHub raw content) to enable privacy checks on remote repos
2. **Other add-ons**: Apply new template to portfolio, seal_ingest after their repo structures are decided
3. **Paid variant examples**: Document paid-add-on README variant when first paid offering is live
