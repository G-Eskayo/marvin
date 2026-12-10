# Screen capture: `marvin-capture`

Capture a screen or application window and save as PNG. This is the low-level capture API; for showing captures to Gil, use `marvin show` instead.

```bash
marvin-capture <out>                    capture the primary screen
marvin-capture <out> --app Finder       capture Finder's window
marvin-capture <out> --screen 0         capture a specific screen by index
marvin-capture <out> --rect 100,100,640,480  crop to bounds (x,y,w,h) or size (w,h)
marvin-capture --check                  check whether screen capture permission is granted
  --title <window>  capture by window title (instead of app name)
  --json            print the result as JSON
```

## Permission

Screen capture requires explicit permission on macOS. The first time `marvin-capture` runs:
- If permission is already granted, capture proceeds silently.
- If permission is denied or unknown, the system asks the user to grant it in System Preferences > Security & Privacy > Screen Recording.
- Subsequent captures use the granted (or denied) state.

Check permission without capturing:
```bash
marvin-capture --check
# Exit: 0 (granted), 2 (denied), 3 (dashboard/permission check unavailable)
```

## How it works

1. `marvin-capture` posts a JSON request to the dashboard's local HTTP server (`http://127.0.0.1:7879/capture`).
2. The request specifies the output path, optional app/window/screen/rect to capture.
3. The dashboard calls Electron's `desktopCapturer` to list screens and windows.
4. It picks the requested source (or the primary screen, by default) and captures it as PNG.
5. The PNG is written to the output path; the command prints the result.
6. If the dashboard isn't running, `marvin-capture` starts it and retries (unless `--no-launch`).

## Request body

```json
{
  "out": "/absolute/path/to/output.png",
  "app": "Finder",
  "screen": 0,
  "rect": { "x": 100, "y": 100, "width": 640, "height": 480 },
  "title": "Terminal"
}
```

- `out` (required, string): absolute path where the PNG will be saved.
- `app` (optional, string): capture the first window of this app by name (e.g., "Finder", "Terminal").
- `title` (optional, string): capture a window by its exact title.
- `screen` (optional, integer): capture this screen by 0-based index (0 = primary).
- `rect` (optional, object): crop to these bounds. If only `width`/`height`, starts at (0,0). Bounds validated against source size.

Pick priority: `screen` > `app` > `title` > primary screen (default).

## Response

Success (HTTP 200):
```json
{
  "ok": true,
  "out": "/path/to/output.png",
  "size": "1920x1080",
  "note": "picked screen 0 (screen 0 of 2)"
}
```

Error:
```json
{
  "ok": false,
  "reason": "screen capture permission denied"
}
```

Exit codes: 0 (captured), 2 (invalid request or capture failed), 3 (dashboard unavailable or permission denied).

## Health check

The Health tab monitors screen capture permission via `check_capture_permission()` in `lib/health_checks.py`:
- Green: permission granted.
- Yellow: permission denied, dashboard unavailable, or check timed out.
- Red: unexpected error (rarely seen; indicates a system issue).

If permission is denied, `marvin-capture` will fail until the user grants it in System Preferences.
