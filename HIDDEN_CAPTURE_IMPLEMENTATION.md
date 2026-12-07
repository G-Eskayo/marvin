# Hidden Capture Feature Implementation Summary

## Overview
Implemented hidden evidence capture mode for MARVIN's dashboard. When running `MARVIN_EVIDENCE_CAPTURE=1` without `MARVIN_EVIDENCE_VISIBLE=1`, the app:
- Hides the dock icon
- Renders without showing the window
- Prevents throttling the renderer
- Disables app focus stealing in show windows

## Changes Made

### 1. capture_mode.js - New Functions
Added two new pure-logic functions following the exact pattern of `isEvidenceCapture`:

- **`isEvidenceVisible(env)`**: Returns true only when `MARVIN_EVIDENCE_VISIBLE=1` (with trim)
- **`hiddenCapture(env)`**: Returns true when capture is on AND visible is off

### 2. capture_mode.test.js - Tests
Added comprehensive tests (8 new test cases) for both new functions:
- Tests for MARVIN_EVIDENCE_VISIBLE in isolation
- Tests for hiddenCapture logic (all combinations of capture/visible flags)
- All tests pass ✓

### 3. index.js - Main App Wiring
Three integration points:

#### a) Import and dock hiding (line 164, 187)
```javascript
import { isEvidenceCapture, hiddenCapture, installCaptureGuard } from './capture_mode.js'
...
if (hiddenCapture(process.env)) app.dock?.hide()
```

#### b) createWindow() - Hidden mode options (lines 393-417)
- Compute `const hidden = hiddenCapture(process.env)` 
- Add `paintWhenInitiallyHidden: true` to BrowserWindow options when hidden
- Add `backgroundThrottling: false` to webPreferences when hidden
- In ready-to-show handler: only call `show()` if not hidden

#### c) createShowWindows wiring - focusApp no-op (line 1328)
```javascript
focusApp: hiddenCapture(process.env) ? () => {} : () => app.focus({ steal: true })
```

### 4. hidden_capture_wiring.test.js - Integration Tests
Created new test file with 8 test cases verifying:
- focusApp is a no-op when hidden capture is enabled
- paintWhenInitiallyHidden and backgroundThrottling options are set correctly
- ready-to-show handler doesn't show window when hidden
- app.dock is hidden
- Correct behavior in all combinations

### 5. polling_guard.test.js - Allowlist Entry
Added allowlist entry for the `backgroundThrottling` property name (which contains "ttl" and triggered a false positive):
```javascript
'electron/main/index.js': { 
  interval: [1, `starts ${CHECK_WATCH}`],
  ttl: [1, 'backgroundThrottling property name: Electron option for hidden capture, not a TTL (false positive on name pattern)']
}
```

## Test Results
- ✅ 225 test files passed
- ✅ 3885 tests passed (includes 8 new capture_mode tests + 8 wiring tests)
- ✅ No regressions in existing tests

## Manual Verification Checklist
When building and running the app:

1. **Hidden capture (default)**: `MARVIN_EVIDENCE_CAPTURE=1`
   - [ ] No window appears
   - [ ] App not in frontmost
   - [ ] Dock icon is hidden
   - [ ] Screenshot is non-blank (renderer not throttled)
   - [ ] Timers continue (no pause)

2. **Visible capture**: `MARVIN_EVIDENCE_CAPTURE=1 MARVIN_EVIDENCE_VISIBLE=1`
   - [ ] Window appears and is visible
   - [ ] App can be in frontmost
   - [ ] Dock icon is not hidden
   - [ ] Normal behavior

3. **Normal launch**: No env vars set
   - [ ] Window appears and is visible
   - [ ] All normal functionality works
   - [ ] No behavior change from before

## Files Modified
- `dashboard/electron/main/capture_mode.js` - Added functions
- `dashboard/test/capture_mode.test.js` - Added tests
- `dashboard/test/hidden_capture_wiring.test.js` - New test file
- `dashboard/electron/main/index.js` - Main app wiring (3 locations)
- `dashboard/test/polling_guard.test.js` - Allowlist entry

## Architecture Notes
- All new logic is pure functions (no side effects in capture_mode.js)
- Functions follow exact pattern of existing `isEvidenceCapture`
- Wiring at app initialization (early in index.js startup)
- No changes to screenshot capture script or PR evidence pipeline
- Backward compatible - existing code paths unchanged
