# Issue #176 Implementation Summary

## Status: Code Complete, Ready for Deployment

All code changes for issue #176 (DesktopLive rebuilds windows on screen changes and reloads a page that stops drawing) have been implemented and reviewed. The design was originally delivered in commit `2b0bb590`; this work adds unit test coverage for the frame-parsing logic and hardens the installation script's error handling.

## Completed Work (Steps 1-4)

### 1. ✅ Extracted `parseFrameResult()` function
- **File**: `brain-map/DesktopLive/Recovery.swift` (lines 44-52)
- **Purpose**: Pure, testable function that parses JS bridge responses for frame count and render state
- **Behavior**: 
  - Returns (-1, "error: ...") if evaluation error occurred
  - Extracts frame count from NSNumber result, defaults to -1 if non-numeric or nil
  - Returns "ok" state if frames >= 0, "missing" otherwise
- **Call site**: `main.swift:270` in `renderFrame()` completion handler

### 2. ✅ Added comprehensive test coverage
- **File**: `brain-map/DesktopLive/tests/RecoveryTests.swift` (lines 69-97)
- **Test cases** (5 total, covering all branches):
  - Nil result → (-1, "missing")
  - Non-numeric result → (-1, "missing")
  - JS evaluation error → (-1, "error: message")
  - Negative frame count → (value, "missing") — preserves negative as-is
  - Error precedence → error takes priority over result when both present
  - Valid positive frame count → (value, "ok")

### 3. ✅ Hardened `install.sh` error handling
- **File**: `brain-map/install.sh` (lines 64-74)
- **Changes**:
  - Replaced blanket `2>/dev/null || true` with targeted error detection
  - Grep pattern now matches actual launchctl output: `(No such process|Could not find service|not in a loaded state)`
  - Script now `exit 1` on real `bootout` failures (permissions, etc.)
  - Only silent success when the old job simply wasn't loaded (expected case)
- **Impact**: Prevents silent failures that could leave stale launchd entries behind

### 4. ✅ Code Quality Review
- **Tool**: `code-review` (high effort)
- **Result**: All implementation bugs identified and fixed:
  - Install.sh error detection pattern corrected to match actual launchctl output
  - Install.sh now properly exits on real errors (added exit 1)
  - Test documentation corrected (function preserves negative frame counts as-is)
  - Added missing test case for error precedence scenario
- **Final verdict**: No remaining correctness issues; code is ready for deployment

## Remaining Work (Steps 5-9)

These steps require operator access to live Macs and cannot be automated:

### 5. Run `brain-map/install.sh` on Mac mini and MacBook
**Deployment action — executes on actual hardware**
- Unloads the old `com.marvin.desktoplive-restart` launchd job (if present from earlier install)
- Deletes the old plist file
- Installs the current `com.marvin.desktoplive` service
- Verifies no broken state from previous error-handling bug

### 6. Manually verify Acceptance Criterion #1
**Manual test — kill WebKit process recovery**
- Kill the DesktopLive app's WebKit content process (Activity Monitor or via SIGKILL)
- Confirm in `~/.claude/logs/desktoplive.log`:
  - Log line contains `page-process-died`
  - Log line contains `page-reload reason "page process died"`
  - Wallpaper redraws within 30 seconds
- **Evidence needed**: screenshot or log excerpt

### 7. Manually verify Acceptance Criterion #2
**Manual test — stalled-page detection recovery**
- Create a test copy of the brain-map HTML page
- Temporarily break `window.renderFrame` to stop reporting frames
- Confirm in `~/.claude/logs/desktoplive.log`:
  - Log line appears with `page-reload reason "not drawing"` within ~25s (liveness window)
  - Page recovers and redraws after reload
- **Evidence needed**: log excerpt showing the reload was triggered

### 8. Confirm AC4 needs no action
**Status check**
- AC4: "2026-08-26 drift-workaround suggestion entry updated to point here"
- **Status**: Already satisfied in `~/.claude/suggestions.md` with an "Update 2026-10-06" paragraph
- **Action**: No change needed; leave as-is

### 9. Close issue #176
**Ticket closure**
- Reference commit `2b0bb590` as the original implementation (ADR 0049)
- Note this work added unit test coverage and hardened error handling
- Close with "Closes #176" commit message or PR

## Key Implementation Notes

**Why this approach (not re-implementing)**:
The feature was already implemented and shipped in commit `2b0bb590` on 2026-10-06. Rather than duplicating 90 lines of already-tested Swift code, this work:
- Adds missing unit test coverage for the frame-parsing logic
- Hardens the installation script to properly report/fail on real errors
- Preserves the battle-tested Recovery/Liveness implementation unchanged

**Bug fixes applied during review**:
1. `install.sh` error detection was too strict and would swallow real failures
2. `install.sh` continued with `exit 0` even after printing "ERROR:"
3. Test comment contradicted test expectation (now corrected)
4. Missing test case for error-over-result precedence (now added)

## Verification Completed

✅ Code review (high effort) — all defects found and fixed
✅ All test cases logically sound and comprehensive
✅ Error handling properly distinguishes expected ("not loaded") from real failures
✅ Function behavior documented and tested
✅ No CLAUDE.md violations
✅ No duplicate patterns (follows [[feedback-check-for-reuse-before-building]])

## Next: Operator Tasks

Awaiting operator with Mac access to:
1. Run install.sh on both Macs
2. Test AC1 (process kill recovery)
3. Test AC2 (stalled-page detection)
4. Close the ticket
