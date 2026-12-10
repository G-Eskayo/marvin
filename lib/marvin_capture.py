#!/usr/bin/env python3
"""marvin capture: capture a screen or window and save as PNG (marvin capture feature).

    marvin-capture <out>                 capture the primary screen to a PNG file
    marvin-capture <out> --app Finder    capture Finder's window
    marvin-capture <out> --screen 0 --rect 0,0,640,480
    options: --app <name>  --title <window>  --screen <n>  --rect x,y,w,h  --check  --json

Exit codes: 0 captured; 2 invalid request; 3 dashboard/permission issue.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
DEFAULT_PORT = 7879


def post_capture(body: dict, port: int, timeout: float = 30) -> tuple[int, dict] | None:
  """(status, answer) from the dashboard, or None when nothing answers on the port."""
  req = urllib.request.Request(f"http://127.0.0.1:{port}/capture", data=json.dumps(body).encode(), method="POST",
                               headers={"Content-Type": "application/json"})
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


def dashboard_bundle_id(package: Path | None = None) -> str | None:
  """The dashboard app's bundle id (build.appId in its package.json); None when it can't be read."""
  try:
    dashboard_package = Path(__file__).resolve().parent.parent / "dashboard" / "package.json"
    app_id = json.loads((package or dashboard_package).read_text()).get("build", {}).get("appId")
  except (OSError, ValueError, AttributeError):
    return None
  return app_id if isinstance(app_id, str) and app_id.strip() else None


def launch_dashboard() -> bool:
  """Start the dashboard application."""
  bundle_id = dashboard_bundle_id()
  if not bundle_id:
    return False
  try:
    return subprocess.run(["open", "-b", bundle_id], capture_output=True, timeout=20).returncode == 0
  except (OSError, subprocess.SubprocessError):
    return False


def deliver(body: dict, port: int, *, launch: bool = True, post=post_capture, start=launch_dashboard,
            sleep=time.sleep, wait_s: float = 60) -> tuple[int, dict]:
  """Send the capture request; a dashboard that isn't running is started and asked again once it answers."""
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


def build_capture_request(out: str, app: str | None, title: str | None, screen: int | None, rect: str | None) -> dict:
  """Build the /capture request body from CLI arguments."""
  body = {"out": os.path.abspath(out)}
  if app:
    body["app"] = app
  if title:
    body["title"] = title
  if screen is not None:
    body["screen"] = screen
  if rect:
    try:
      parts = [int(x.strip()) for x in rect.split(",")]
      if len(parts) == 2:
        body["rect"] = {"width": parts[0], "height": parts[1]}
      elif len(parts) == 4:
        body["rect"] = {"x": parts[0], "y": parts[1], "width": parts[2], "height": parts[3]}
      else:
        raise ValueError("rect must have 2 or 4 values")
    except ValueError as e:
      raise ValueError(f"Invalid rect format: {e}") from None
  return body


def check_permission(port: int = DEFAULT_PORT, timeout: float = 10) -> int:
  """Check if screen capture permission is granted. Returns 0 if ok, 2 if denied, 3 if dashboard unavailable."""
  try:
    port_env = os.environ.get("MARVIN_DASHBOARD_REFRESH_PORT", "")
    if port_env.isdigit() and 0 < int(port_env) < 65536:
      port = int(port_env)

    got = post_capture({"check": True}, port, timeout=timeout)
    if got is None:
      print("marvin capture: dashboard isn't running", file=sys.stderr)
      return 3
    status, answer = got
    if status == 200 and answer.get("ok"):
      print("Screen capture permission: granted")
      return 0
    if answer.get("reason") and "permission" in answer["reason"].lower():
      print(f"Screen capture permission: denied — {answer['reason']}", file=sys.stderr)
      return 2
    print(f"marvin capture: {answer.get('reason') or 'unknown error'}", file=sys.stderr)
    return 2
  except Exception as e:
    print(f"marvin capture: {e}", file=sys.stderr)
    return 3


def main(argv: list[str] | None = None) -> int:
  ap = argparse.ArgumentParser(prog="marvin-capture", description="Capture a screen or window as PNG.")
  ap.add_argument("out", nargs="?", help="output file path")
  ap.add_argument("--app", help="capture this app's window (by name, e.g. Finder)")
  ap.add_argument("--title", help="capture this window (by title)")
  ap.add_argument("--screen", type=int, help="capture this screen (0-based index)")
  ap.add_argument("--rect", help="crop to this rect: x,y,w,h or w,h")
  ap.add_argument("--check", action="store_true", help="check permission and exit")
  ap.add_argument("--no-launch", action="store_true", help="don't start the dashboard if it isn't running")
  ap.add_argument("--json", action="store_true", help="print the answer as JSON")
  a = ap.parse_args(argv)

  if a.check:
    return check_permission()

  if not a.out:
    ap.print_help(file=sys.stderr)
    return 2

  port_env = os.environ.get("MARVIN_DASHBOARD_REFRESH_PORT", "")
  port = int(port_env) if port_env.isdigit() and 0 < int(port_env) < 65536 else DEFAULT_PORT

  try:
    body = build_capture_request(a.out, a.app, a.title, a.screen, a.rect)
  except ValueError as e:
    print(f"marvin capture: {e}", file=sys.stderr)
    return 2

  code, answer = deliver(body, port, launch=not a.no_launch)

  if a.json:
    print(json.dumps({**answer, "request": body}))
  elif code == 0:
    print(f"Captured: {answer.get('out')} ({answer.get('size', '?')}) — {answer.get('note', 'screen')}")
  else:
    print(f"marvin capture: {answer.get('reason') or 'not captured'}", file=sys.stderr)

  return code


if __name__ == "__main__":
  sys.exit(main())
