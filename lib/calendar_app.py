#!/usr/bin/env python3
"""MARVIN's way to the owner's calendar (marvin#1842): builds "MARVIN Calendar.app" and asks it things.

    calendar_app.py build      build it if its source changed (each rebuild makes macOS ask for permission again)
    calendar_app.py ask        show macOS's calendar prompt; the owner answers it
    calendar_app.py status     {"ok": true, "access": true}
    calendar_app.py call       a JSON request on stdin, the app's JSON answer on stdout

macOS gives calendar access to apps, not scripts, and to the app that was opened, so requests go through `open`.
Requests and answers travel in files only this user can read, deleted straight after.
"""
from __future__ import annotations

import hashlib
import json
import plistlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "config" / "calendar-app" / "main.swift"
APP = Path.home() / "Applications" / "MARVIN Calendar.app"
BUNDLE_ID = "com.marvin.calendar"
WHY = "MARVIN reads your calendar for your brief, and adds or moves events when you ask it to."
TIMEOUT_S = 8.0
ASK_TIMEOUT_S = 180.0


def _stamp(app: Path) -> Path:
    return app / "Contents" / "Resources" / "source.sha256"


def _digest(source: Path) -> str:
    return hashlib.sha256(source.read_bytes()).hexdigest()


def built(app: Path = APP, source: Path = SOURCE) -> bool:
    try:
        return _stamp(app).read_text() == _digest(source)
    except OSError:
        return False


def build(app: Path = APP, source: Path = SOURCE, run=subprocess.run) -> str:
    """Made beside the old one and swapped in whole, so a failed build leaves the working app alone."""
    if built(app, source):
        return "already built"
    app.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".marvin-calendar-", dir=app.parent))
    try:
        new = work / app.name
        (new / "Contents" / "MacOS").mkdir(parents=True)
        (new / "Contents" / "Resources").mkdir()
        (new / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": BUNDLE_ID, "CFBundleName": "MARVIN Calendar", "CFBundleExecutable": "marvin-calendar",
            "CFBundlePackageType": "APPL", "CFBundleShortVersionString": "1.0", "LSUIElement": True,
            "LSMinimumSystemVersion": "14.0", "NSCalendarsFullAccessUsageDescription": WHY}))
        _stamp(new).write_text(_digest(source))
        run(["swiftc", "-O", "-o", str(new / "Contents" / "MacOS" / "marvin-calendar"), str(source)],
            check=True, capture_output=True, text=True, timeout=300)
        run(["codesign", "--force", "--sign", "-", "--identifier", BUNDLE_ID, str(new)],
            check=True, capture_output=True, text=True, timeout=60)
        if app.exists():
            app.rename(work / "old.app")
        new.rename(app)
        return "built"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def call(request: dict, app: Path = APP, run=subprocess.run, timeout: float | None = None) -> dict:
    """The app's answer, or {"ok": False, "code": ...}. Never raises: a caller is about to say something aloud."""
    if not app.exists():
        return {"ok": False, "code": "not-built"}
    with tempfile.TemporaryDirectory(prefix="marvin-calendar-") as d:      # 0700
        ask, answer = Path(d) / "request.json", Path(d) / "answer.json"
        ask.write_text(json.dumps(request))
        try:
            run(["open", "-W", "-g", "-n", "-a", str(app), "--args", str(ask), str(answer)], check=True, capture_output=True,
                text=True, timeout=timeout or (ASK_TIMEOUT_S if request.get("op") == "ask" else TIMEOUT_S))
            got = json.loads(answer.read_text())
        except subprocess.TimeoutExpired:
            return {"ok": False, "code": "timeout"}
        except (OSError, ValueError, subprocess.SubprocessError):
            return {"ok": False, "code": "failed"}
    return got if isinstance(got, dict) and isinstance(got.get("ok"), bool) else {"ok": False, "code": "failed"}


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else ""
    if cmd == "build":
        try:
            print(build())
            return 0
        except subprocess.CalledProcessError as e:
            print((e.stderr or str(e))[-2000:], file=sys.stderr)
            return 1
    if cmd in ("ask", "status", "call"):
        try:
            request = json.load(sys.stdin) if cmd == "call" else {"op": cmd}
        except ValueError:
            request = None
        got = call(request) if isinstance(request, dict) else {"ok": False, "code": "bad-request"}
        print(json.dumps(got))
        return 0 if got["ok"] else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
