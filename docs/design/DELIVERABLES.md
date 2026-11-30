# Deliverables: Ticket #840 (MARVIN Portfolio Page Rebuild)

## Completed in this worktree

### 1. Privacy check implementation ✅
- **File**: `lib/portfolio_content.py` → new `check_privacy()` function
- **Tests**: 11 new unit tests in `lib/tests/test_portfolio_content.py`
- **All tests passing**: 25/25 (11 new privacy checks + 14 existing portfolio tests)
- **Wired into**: `evaluate()` and `findings_for_evaluation()`
- **Checks**: configured private names, local paths, internal hostnames/IPs, edge cases, dependency degradation
- **Status**: Ready to merge as Part of #840 in `G-Eskayo/marvin`

### 2. Content work ✅
- **File**: `docs/design/marvin-content.json` (ready to copy to portfolio-website-updater)
- **Structure**: lead + 7 sections with roles (evidence-architecture, evidence-capabilities, evidence-phone, north-stars, how-built, built-with)
- **Lead**: "MARVIN is a personal OS that runs on your machines, not in the cloud..."
- **Facts verified**: 644 merged PRs, 303 test files, 85 ADRs (all sourced in FACT_LOG.md)
- **Voice/Phone status**: Honest: ADR 0075 merged (endpoint in progress), Mobile Vitals in development
- **Built-with references**: Seal Speak, Portfolio updater, Research Colony (all verifiable projects)
- **Privacy verified**: No private names, paths, IPs, or generic AI phrases

### 3. Fact log ✅
- **File**: `docs/design/FACT_LOG.md`
- **Documents**: Every claim traceable to source (git log, file count, ADRs, docs/north-stars.md)
- **What was cut**: Nothing. All content is sourced.

## Uncommitted changes

The following files are created but not yet staged/committed (require git permission):

```
lib/portfolio_content.py          (modified: added check_privacy + import)
lib/tests/test_portfolio_content.py (modified: added 11 privacy tests)
docs/design/marvin-content.json   (new: portfolio content)
docs/design/FACT_LOG.md           (new: fact documentation)
docs/design/DELIVERABLES.md       (new: this file)
```

## Next steps (outside this worktree)

### In G-Eskayo/portfolio-website-updater
1. Copy `marvin-content.json` to `content/longform/marvin.json`
2. Run `portfolio_longform.py /ai-projects/marvin/ --plan` (dry run) on dev host
3. Take dashboard screenshot at 860px and 1440px (Playwright `_electron`)
4. Take architecture diagram (via `portfolio_diagrams.py new marvin setup run marvin`)
5. Redact all images (blur phone/email/paths/names)
6. Run `portfolio_longform.py /ai-projects/marvin/ --author content.json` on dev host
7. Run `portfolio_sync_dev.py` and verify zero error-severity findings
8. Create PR in portfolio-website-updater: body includes "Closes G-Eskayo/marvin#840"
9. After merge: deploy live (promotion stays manual per ticket design)

### In G-Eskayo/marvin (this repo)
1. Commit privacy check: `lib/portfolio_content.py` + tests with "Part of G-Eskayo/marvin#840"
2. Close #840 with link to portfolio PR

## Decision: pr-location (resolved)

**Option A chosen** (default per instructions):
- Real content PR opens in `G-Eskayo/portfolio-website-updater` with "Closes G-Eskayo/marvin#840"
- Privacy check PR stays in `G-Eskayo/marvin` with "Part of G-Eskayo/marvin#840"

This matches the precedent from #393 → portfolio PR #8.

## Evidence needed but deferred to live dev site

- Dashboard screenshots (requires Playwright + _electron on Mac Mini)
- Architecture diagram (requires `portfolio_diagrams.py` on dev host)
- Rendered page at multiple widths (requires WordPress live rendering)
- Full evaluation run (requires `portfolio_sync_dev.py` on dev host)

These require the portfolio dev environment and are not part of this worktree's scope.
