#!/usr/bin/env python3
"""marvin capture: capture a screenshot or window, write PNG to a file (marvin#??).

    marvin-capture --screen out.png                     capture the entire screen
    marvin-capture --window 'App Name' out.png          capture a specific window
    marvin-capture --app 'App Name' out.png             capture an application window
    marvin-capture --rect 0 0 800 600 out.png           capture a region (x y width height)
    marvin-capture --check                              check Screen Recording permission

Environment:
    MARVIN_DASHBOARD_PORT (default 7879): port the dashboard listens on

Exit codes: 0 captured; 1 permission denied; 2 refused (bad args); 3 dashboard unreachable

What it does:
1. Asks the running dashboard (via /capture HTTP endpoint) to capture the requested screen/window
   at native resolution (accounting for display scale factors).
2. If the dashboard isn't running, tries to start it and ask again.
3. If the dashboard can't be reached, falls back to system tools:
   - For screen/rect: /usr/sbin/screencapture
   - For window/app: osascript System Events window query + screencapture -R
4. --check only verifies permission without attempting capture.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
DEFAULT_PORT = 7879
DASHBOARD_PACKAGE = Path(__file__).resolve().parent.parent / "dashboard" / "package.json"


def parse_port(env_var: str = "MARVIN_DASHBOARD_PORT") -> int:
    """Parse dashboard port from environment, defaulting to 7879."""
    port_str = os.environ.get(env_var, "").strip()
    if not port_str:
        return DEFAULT_PORT
    try:
        port = int(port_str)
        if 0 <= port <= 65535:
            return port
    except ValueError:
        pass
    return DEFAULT_PORT


def dashboard_bundle_id(package: Path | None = None) -> str | None:
    """The dashboard app's bundle id from package.json."""
    try:
        import json as json_lib
        app_id = json_lib.loads(Path(package or DASHBOARD_PACKAGE).read_text()).get("build", {}).get("appId")
    except (OSError, ValueError, AttributeError):
        return None
    return app_id if isinstance(app_id, str) and app_id.strip() else None


def launch_dashboard() -> bool:
    """Launch the dashboard app."""
    bundle_id = dashboard_bundle_id()
    if not bundle_id:
        return False
    try:
        return subprocess.run(["open", "-b", bundle_id], capture_output=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def post_capture(body: dict, port: int, timeout: float = 30) -> tuple[int, dict] | None:
    """(status, answer) from the dashboard, or None when nothing answers on the port."""
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/capture",
        data=json.dumps(body).encode(),
        method="POST",
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}
    except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
        return None


def deliver_capture(body: dict, port: int, *, launch: bool = True, post=post_capture, start=launch_dashboard,
                    sleep=time.sleep, wait_s: float = 60) -> tuple[int, dict]:
    """Send the request; a dashboard that isn't running is started and asked again once it answers (bounded)."""
    got = post(body, port)
    if got is None and launch and start():
        waited = 0.0
        while got is None and waited < wait_s:
            sleep(1.0)
            waited += 1.0
            got = post(body, port)
    if got is None:
        return 3, {"ok": False, "reason": "The dashboard isn't running and couldn't be started" if launch else "The dashboard isn't running"}
    status, answer = got
    if status == 404:
        return 3, {"ok": False, "reason": "The running dashboard is older than marvin capture; it needs the update (rebuild) first"}
    return (0 if status == 200 and answer.get("ok") else 2), answer


def fallback_screen_capture(out_path: str, x: int = 0, y: int = 0, w: int = 0, h: int = 0) -> bool:
    """Fallback to /usr/sbin/screencapture for screen/rect capture."""
    try:
        cmd = ["/usr/sbin/screencapture", "-x"]  # -x = no sound
        if w > 0 and h > 0:
            # Crop region: screencapture -R x,y,width,height
            cmd.extend(["-R", f"{x},{y},{w},{h}"])
        cmd.append(out_path)
        return subprocess.run(cmd, capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def fallback_window_capture(window_name: str, out_path: str) -> bool:
    """Fallback to osascript + screencapture for window capture."""
    # Use osascript to get the window bounds via System Events
    script = f"""
on run
  set appName to "{window_name}"
  try
    set windowBounds to bounds of window 1 of application appName
    set x to item 1 of windowBounds
    set y to item 2 of windowBounds
    set w to (item 3 of windowBounds) - x
    set h to (item 4 of windowBounds) - y
    return x & "," & y & "," & w & "," & h
  on error
    return "0,0,0,0"
  end try
end run
"""
    try:
        result = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            return False
        bounds = result.stdout.strip().split(",")
        if len(bounds) != 4:
            return False
        x, y, w, h = [int(b.strip()) for b in bounds]
        if w <= 0 or h <= 0:
            return False
        return subprocess.run(["/usr/sbin/screencapture", "-x", "-R", f"{x},{y},{w},{h}", out_path],
                              capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError, ValueError):
        return False


def check_screen_recording_permission() -> tuple[bool, str]:
    """Check Screen Recording permission status."""
    # Try using tccutil to check status
    try:
        result = subprocess.run(["/usr/bin/tccutil", "status", "ScreenRecording"],
                                capture_output=True, text=True, timeout=5)
        if "allow" in result.stdout.lower():
            return True, "granted"
        elif "deny" in result.stdout.lower():
            return False, "denied"
        else:
            return False, "unknown"
    except (OSError, subprocess.SubprocessError):
        # Fallback: try to do a 1px capture; if it works, permission is granted
        try:
            result = subprocess.run(["/usr/sbin/screencapture", "-x", "-R", "0,0,1,1", "/tmp/.perm-check.png"],
                                    capture_output=True, timeout=5)
            Path("/tmp/.perm-check.png").unlink(missing_ok=True)
            return result.returncode == 0, "checked" if result.returncode == 0 else "denied"
        except (OSError, subprocess.SubprocessError):
            return False, "unknown"


def main():
    parser = argparse.ArgumentParser(
        description="Capture a screenshot or window, write PNG to a file"
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--screen", action="store_true", help="Capture entire screen")
    group.add_argument("--window", metavar="TITLE", help="Capture window by name")
    group.add_argument("--app", metavar="NAME", help="Capture application window")
    group.add_argument("--rect", nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"), type=int,
                       help="Capture region (x y width height)")
    group.add_argument("--check", action="store_true", help="Check Screen Recording permission")

    parser.add_argument("out", nargs="?", help="Output file path (not required for --check)")

    args = parser.parse_args()

    if args.check:
        granted, status = check_screen_recording_permission()
        print(json.dumps({"ok": granted, "permission": status, "used": "app"}))
        sys.exit(0 if granted else 1)

    if not args.out:
        parser.error("out path is required unless using --check")

    out_path = args.out.strip()
    if not out_path:
        parser.error("out path cannot be empty")

    # Build the request body
    body = {"out": out_path}
    fallback_kind = None

    if args.screen:
        body["screen"] = True
        fallback_kind = "screen"
    elif args.rect:
        body["rect"] = {"x": args.rect[0], "y": args.rect[1], "width": args.rect[2], "height": args.rect[3]}
        fallback_kind = "rect"
    elif args.window:
        body["window"] = args.window
        fallback_kind = "window"
    elif args.app:
        body["app"] = args.app
        fallback_kind = "app"

    port = parse_port()

    # Try the dashboard first
    status, answer = deliver_capture(body, port, launch=True)

    if answer.get("ok"):
        # Success via dashboard
        result = {
            "ok": True,
            "path": answer.get("path", out_path),
            "bytes": answer.get("bytes", 0),
            "used": "app"
        }
        print(json.dumps(result))
        sys.exit(0)

    # Dashboard failed; try fallback
    if fallback_kind == "screen":
        if fallback_screen_capture(out_path):
            print(json.dumps({"ok": True, "path": out_path, "bytes": Path(out_path).stat().st_size, "used": "screencapture"}))
            sys.exit(0)
    elif fallback_kind == "rect":
        x, y, w, h = args.rect if hasattr(args, 'rect') else [0, 0, 0, 0]
        if fallback_screen_capture(out_path, x, y, w, h):
            print(json.dumps({"ok": True, "path": out_path, "bytes": Path(out_path).stat().st_size, "used": "screencapture"}))
            sys.exit(0)
    elif fallback_kind == "window":
        if fallback_window_capture(args.window, out_path):
            print(json.dumps({"ok": True, "path": out_path, "bytes": Path(out_path).stat().st_size, "used": "screencapture"}))
            sys.exit(0)
    elif fallback_kind == "app":
        if fallback_window_capture(args.app, out_path):
            print(json.dumps({"ok": True, "path": out_path, "bytes": Path(out_path).stat().st_size, "used": "screencapture"}))
            sys.exit(0)

    # All attempts failed
    reason = answer.get("reason", "Unknown error")
    print(json.dumps({"ok": False, "reason": reason}))
    sys.exit(2 if "refused" in reason.lower() or "not found" in reason.lower() else 3)


if __name__ == "__main__":
    main()
