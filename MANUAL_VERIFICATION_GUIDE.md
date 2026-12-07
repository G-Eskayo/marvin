# Hidden Capture Feature - Manual Verification Guide

After building the app, verify the hidden capture feature with these steps:

## Setup
Build the dashboard app normally:
```bash
cd dashboard
npm run build
```

## Test 1: Hidden Capture (Default Behavior)
Run with hidden capture enabled but not visible:
```bash
MARVIN_EVIDENCE_CAPTURE=1 npm run start
```

**Verify:**
- [ ] No window appears on screen
- [ ] App does not appear in frontmost app (Activity Monitor or Cmd+Tab shows it's not active)
- [ ] Dock icon is hidden (check Dock - MARVIN not visible)
- [ ] Dashboard is rendering (check with debugging or screenshot capture)
- [ ] Timers continue running normally (not frozen)
- [ ] Can capture a screenshot successfully without modal dialogs

## Test 2: Visible Capture
Run with both capture and visible flags:
```bash
MARVIN_EVIDENCE_CAPTURE=1 MARVIN_EVIDENCE_VISIBLE=1 npm run start
```

**Verify:**
- [ ] Window appears and is visible on screen
- [ ] App can be brought to frontmost with show windows
- [ ] Dock icon is visible in Dock
- [ ] All normal dashboard functionality works
- [ ] `marvin show` windows work correctly and can focus the app

## Test 3: Normal Launch
Run without any evidence capture env vars:
```bash
npm run start
```

**Verify:**
- [ ] Window appears and is visible (normal behavior)
- [ ] Dock icon is visible
- [ ] All normal dashboard functionality works
- [ ] No change from before this feature was added
- [ ] `marvin show` windows work correctly

## Test 4: Screenshot Pipeline Integration
If the pipeline's screenshot step is available, verify:
```bash
# This is typically called by the MR pipeline
MARVIN_EVIDENCE_CAPTURE=1 npm run start
# Wait for the screenshot to be captured
# Kill the process
```

**Verify:**
- [ ] Screenshot was captured successfully (check in evidence output)
- [ ] Screenshot is non-blank and usable
- [ ] No error dialogs or uncaught exceptions logged
- [ ] The app didn't interfere with the user's normal dashboard

## Test 5: Edge Cases

### Test 5a: Invalid env values
```bash
MARVIN_EVIDENCE_CAPTURE=false npm run start  # Should show window (capture off)
MARVIN_EVIDENCE_VISIBLE=1 npm run start      # Should show window (capture off)
```

### Test 5b: Empty string values
```bash
MARVIN_EVIDENCE_CAPTURE= npm run start       # Should show window
MARVIN_EVIDENCE_VISIBLE= npm run start       # Should show window
```

## Code-Level Verification
The following should be true in the code:

1. **capture_mode.js**: Three pure functions with no side effects
   - `isEvidenceCapture(env)` - returns boolean
   - `isEvidenceVisible(env)` - returns boolean  
   - `hiddenCapture(env)` - returns boolean (capture && !visible)

2. **index.js line 187**: Dock is hidden when hidden capture is on
   ```javascript
   if (hiddenCapture(process.env)) app.dock?.hide()
   ```

3. **index.js createWindow()**: Window not shown when hidden
   ```javascript
   const hidden = hiddenCapture(process.env)
   // ...
   mainWindow.on('ready-to-show', () => {
     if (!hidden) mainWindow.show()
   })
   ```

4. **index.js createShowWindows**: focusApp is a no-op when hidden
   ```javascript
   focusApp: hiddenCapture(process.env) ? () => {} : () => app.focus({ steal: true })
   ```

## Expected Behavior Summary

| Scenario | CAPTURE | VISIBLE | Dock Hidden | Window Shown | App Focusable | Notes |
|----------|---------|---------|-------------|--------------|---------------|-------|
| Normal   | 0       | 0       | No          | Yes          | Yes           | Default user experience |
| Visible Capture | 1 | 1 | No | Yes | Yes | Evidence pipeline can see the UI |
| Hidden Capture | 1 | 0 | Yes | No | No | Screenshot pipeline runs unattended |
| Hidden Capture | 1 | (unset) | Yes | No | No | Same as above (unset = off) |

## Troubleshooting

If hidden capture is not working:

1. **Window is showing when it shouldn't**
   - Check that `MARVIN_EVIDENCE_CAPTURE=1` is set exactly (not "true", "yes", etc.)
   - Verify `MARVIN_EVIDENCE_VISIBLE` is not set or is not "1"
   - Check index.js line 416: `if (!hidden) mainWindow.show()` has correct logic

2. **Dock is not hiding**
   - Check that `MARVIN_EVIDENCE_CAPTURE=1` is set exactly
   - Verify index.js line 187: `if (hiddenCapture(process.env)) app.dock?.hide()` is running
   - Note: Dock hiding requires app restart to take effect

3. **focusApp is breaking show windows**
   - Check index.js line 1328 has the ternary operator
   - Verify hidden value is correctly computed from hiddenCapture()
   - Check that show_window tests still pass

## Success Criteria
✅ All the above tests pass
✅ Dashboard test suite still passes (225 files, 3885 tests)
✅ No new errors or warnings in console
✅ Feature is backward compatible (normal launch unaffected)
