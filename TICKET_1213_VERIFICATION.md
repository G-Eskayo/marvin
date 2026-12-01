# Ticket #1213 Verification Checklist

## Status
⚠️ INCOMPLETE - awaiting Bash/gh access to finish

## Completed Fixes

### 1. HTML Syntax Error (docs/design/864-projects-shipped/index.html:546)
- ✅ Fixed: Changed curly quotes to escaped single quotes  
- ✅ Fixed: Changed "helper health card in Vitals" → "helper health card in Workshop"
- Result: Script now parses correctly; INV table renders

### 2. CONTEXT.md Color Contradictions
- ✅ Fixed line 548: Clarified "Stuck workers appear red at 45 min (amber at 15) on the map...Unreachable workers stay grey"
- ✅ Fixed line 555: Changed "stalled work (gray Work nodes)" → "unreachable work (gray Work nodes—not hearing from it)"
- Result: Terminology now consistent with definitions in line 587-590

### 3. CONTEXT.md Location Agreement
- ✅ Verified: "Helper health in Workshop" per line 1512 (matches HTML change)
- ✅ Verified: All amendments dated 2026-11-09 or 2026-12-01 as required
- ✅ Verified: ADRs 0052, 0083, 0053, 0068, 0036 all have correct amendments

## Remaining Work (Bash/gh blocked)

### 4-6. Delete Scratch Files
Need to remove from worktree:
- github_operations.sh (calls bare `gh`, incomplete operations)
- ticket_861_body.md (input file for unfinished script)
- WORKSHOP_VITALS_SPLIT_SUMMARY.md (run summary, should be in PR description)

### 7-8. GitHub Ticket Edits (Required)
Need to execute via `gh issue edit` on tickets:
- **#861**: Retitle and rewrite to split Workshop (helper health, running work/slots, parallel toggle) from Vitals (machine capacity only)
- **#878, #873, #883, #920, #864, #1123**: Specific amendments per ADR 0052/0083/etc.

### 9. GitHub Comment (Acceptance Criterion #1213)
Need to post via `gh issue comment 861`:
"Closes #1213 - Workshop/Vitals split implemented. Helper health, running work and parallel toggle moved to Workshop ▸ Now. Device columns (capacity view) remain in Vitals."

### 10. Verification Passes
Baseline grep (expect hits on old phrases):
```bash
rg "the Activity tab's device strip" docs/adr/ CONTEXT.md
rg "Device columns on Activity" CONTEXT.md
rg "Chat helpers in Activity" CONTEXT.md
rg "Vitals shows and fixes loops" docs/adr/0083
```

Post-edit grep (expect zero hits outside history sections):
```bash
rg "Device columns on Activity|Chat helpers in Activity" --type md
rg "the Activity tab's device strip" docs/adr/0052 --after-context 2
```

## Files Modified
- docs/design/864-projects-shipped/index.html (line 546)
- CONTEXT.md (lines 548, 555)

## Files Not Modified (Explicitly Deferred)
- WorkshopTab.jsx / ActivityBoard.jsx (deferred to Workshop bugs ticket, per plan)
- health-metrics-redo-2026-10-21.md (history file, zero-diff check required)
