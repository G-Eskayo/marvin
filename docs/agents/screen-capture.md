# marvin-capture: Screen Capture Contract

`marvin-capture` captures screenshots or windows at native resolution (accounting for display scale factors) and writes a PNG file.

## Command Line

```bash
marvin-capture --screen out.png                      # capture entire screen
marvin-capture --window 'App Name' out.png           # capture window by name (case-insensitive substring)
marvin-capture --app 'App Name' out.png              # capture app window (case-insensitive substring)
marvin-capture --rect 0 0 800 600 out.png            # capture region (x y width height in logical pixels)
marvin-capture --check                               # check Screen Recording permission only
```

## How It Works

1. **Request the dashboard**: POSTs a JSON request to `127.0.0.1:<port>/capture` (same port as `marvin show`, default 7879).
2. **Dashboard captures**: The dashboard's `captureWindow` module picks the right source, reads the target display's scale factor, and captures at native resolution.
3. **Fallback if dashboard unavailable**:
   - For `--screen` and `--rect`: uses `/usr/sbin/screencapture`
   - For `--window` and `--app`: queries System Events for window bounds, then uses `/usr/sbin/screencapture -R`
4. **Write the PNG**: Output file is written with mode `0600` (user read/write only).

## Window/App Name Matching

When `--window 'Title'` or `--app 'Name'` is given:
- Match is case-insensitive substring (not exact or regex)
- The first matching window is used (from `desktopCapturer.getSources`)
- If multiple windows have the same app name, the first one found is captured
- **Decision required**: If the same app appears multiple times and the name is ambiguous, should we:
  - **A** Show all matching windows and ask which one (not implemented here; fallback to screencapture)
  - **B** Use the most-recently-active window (requires activation tracking)
  - **C** Capture the main window of the app (Electron: use `getAllWindows()`)

## HTTP Request/Response

### Request: POST `/capture`

```json
{
  "screen": true,
  "out": "/absolute/path/to/output.png"
}
```

Or:

```json
{
  "window": "Safari",
  "out": "/absolute/path/to/output.png"
}
```

Or:

```json
{
  "rect": {
    "x": 0,
    "y": 0,
    "width": 800,
    "height": 600
  },
  "out": "/absolute/path/to/output.png"
}
```

### Response: 200 OK

```json
{
  "ok": true,
  "path": "/absolute/path/to/output.png",
  "bytes": 123456,
  "width": 2560,
  "height": 1600,
  "used": "app"
}
```

Or on error (422):

```json
{
  "ok": false,
  "reason": "Window 'Missing App' not found"
}
```

## Permission

The dashboard checks `systemPreferences.getMediaAccessStatus('screen')` and returns a permission error if denied, without asking.

```
System Settings > Privacy & Security > Screen Recording
```

The `--check` flag only verifies permission status and returns:

```json
{
  "ok": true,
  "permission": "granted",
  "used": "app"
}
```

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Captured successfully |
| 1 | Permission denied |
| 2 | Invalid request (bad args, symlink at output path, etc.) |
| 3 | Dashboard unreachable and fallback failed |

## Environment Variables

- `MARVIN_DASHBOARD_PORT` (default 7879): port the dashboard listens on

## Implementation Details

### Native Resolution

The key insight: a window on a secondary monitor at 2x scale needs to be captured at 2x resolution. The capture logic:

1. Gets all displays with `screen.getAllDisplays()`
2. Maps each source to its display's `scaleFactor`
3. Calculates capture dimensions as `Math.round(logicalSize * scaleFactor)`
4. Captures at that native resolution

### Selector Priority (Multi-Match Rule)

If `--window` or `--app` matches multiple sources, **the first match is used**. This is deterministic (sources from `desktopCapturer` are ordered) but not user-friendly for ambiguous names. Applications should use the full app name when possible (e.g. "Safari" instead of "Safa").

### Fallback Mechanics

1. Dashboard request fails: immediately try fallback
2. For `--window` or `--app`: osascript queries System Events for bounds, then screencapture crops
3. If no System Events support, screencapture captures the full screen (less ideal)
4. Errors are reported with the tool name in `used` field (either "app" or "screencapture")

## Related Commands

- `marvin show` — show a file in MARVIN's window (similar contract, marvin#715)
- `marvin-show | xargs marvin-capture --screen` — capture and show

## See Also

- `dashboard/electron/main/capture_window.js` — pure capture logic
- `dashboard/electron/main/capture.js` — HTTP handler
- `dashboard/electron/main/refresh_server.js` — `/capture` route
- `lib/marvin_capture.py` — CLI implementation
- `lib/health_checks.py` — permission health check
