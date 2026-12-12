"""Exam mode: quiet this Mac for a proctored online test, then put back exactly what was stopped.

    marvin-exam on      record what is running, then stop it
    marvin-exam off     bring back only what `on` stopped
    marvin-exam status
    marvin-exam install-app   build "Exam Mode.app" (click it, one button flips it) into ~/Applications

What `on` stops, on this Mac only:
  - Tailscale (`tailscale down`: login and prefs are kept; the other Macs stay on the tailnet)
  - every loaded com.marvin.* LaunchAgent (pipeline, sync, digests, webhooks...)
  - MARVIN's own apps (bundle ids <reverse-domain>.marvin*: dashboard, voice)
It leaves WezTerm and running chats alone so no work is lost. Quit those yourself.

State lives in ~/.agents/var/exam-mode.json until `off` has restored everything, so a
second `on` never overwrites the record and a failed reload can be retried. Ticket 1620.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

AGENT_PREFIX = "com.marvin."
TAILSCALE_CANDIDATES = (
    "/opt/homebrew/bin/tailscale",
    "/usr/local/bin/tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
)


def _run(argv: list[str]) -> tuple[int, str]:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)
    return p.returncode, (p.stdout + p.stderr).strip()


def find_tailscale() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    return next((c for c in TAILSCALE_CANDIDATES if os.access(c, os.X_OK)), None)


class ExamMode:
    def __init__(self, state_path: Path, agents_dir: Path, uid: int,
                 run: Callable[[list[str]], tuple[int, str]] = _run,
                 tailscale: str | None = None):
        self.state_path = state_path
        self.agents_dir = agents_dir
        self.uid = uid
        self.run = run
        self.tailscale = tailscale

    # --- reading the machine ---
    def _launchctl_labels(self) -> list[str]:
        code, out = self.run(["launchctl", "list"])
        if code != 0:
            raise RuntimeError(f"launchctl list failed: {out}")
        return [line.split("\t")[-1] for line in out.splitlines()[1:] if line.strip()]

    def _loaded_agents(self, labels: list[str]) -> list[str]:
        return sorted(l for l in labels if l.startswith(AGENT_PREFIX)
                      and (self.agents_dir / f"{l}.plist").exists())

    @staticmethod
    def _running_apps(labels: list[str]) -> list[str]:
        # Login-item apps show up as application.<bundle id>.<n>.<n>
        apps = set()
        for l in labels:
            if l.startswith("application."):
                bundle = ".".join(l.split(".")[1:-2])
                parts = bundle.split(".")
                if len(parts) >= 3 and parts[2].startswith("marvin"):  # <tld>.<owner>.marvin*
                    apps.add(bundle)
        return sorted(apps)

    def _tailscale_running(self) -> bool:
        if not self.tailscale:
            return False
        code, out = self.run([self.tailscale, "debug", "prefs"])
        if code != 0:
            return False
        try:
            return bool(json.loads(out).get("WantRunning"))
        except ValueError:
            return False

    # --- state ---
    def _load(self) -> dict | None:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return None

    def _save(self, state: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2))
        tmp.replace(self.state_path)

    # --- commands ---
    def on(self) -> str:
        state = self._load()
        labels = self._launchctl_labels()
        if state is None:
            state = {"agents": self._loaded_agents(labels), "apps": self._running_apps(labels),
                     "tailscale": self._tailscale_running()}
            self._save(state)  # saved before stopping anything, so a crash midway can still be undone
        problems = []
        if state["tailscale"] and self.tailscale:
            code, out = self.run([self.tailscale, "down"])
            if code != 0:
                problems.append(f"tailscale down failed: {out}")
        for label in self._loaded_agents(labels):
            code, out = self.run(["launchctl", "bootout", f"gui/{self.uid}/{label}"])
            if code != 0:
                problems.append(f"{label}: {out}")
        for bundle in self._running_apps(labels):
            self.run(["osascript", "-e", f'quit app id "{bundle}"'])
        lines = ["Exam mode ON.",
                 f"  Tailscale: {'disconnected' if state['tailscale'] else 'was already off'}",
                 f"  Paused {len(state['agents'])} MARVIN background jobs, quit {len(state['apps'])} MARVIN apps.",
                 "  Still yours to do: quit WezTerm, turn on a Focus (Do Not Disturb), close other apps.",
                 "  Afterwards: marvin-exam off"]
        if problems:
            lines += ["  Problems:"] + [f"    {p}" for p in problems]
        return "\n".join(lines)

    def off(self) -> str:
        state = self._load()
        if state is None:
            return "Exam mode is not on: nothing to restore."
        failed = []
        for label in state["agents"]:
            plist = self.agents_dir / f"{label}.plist"
            code, out = self.run(["launchctl", "bootstrap", f"gui/{self.uid}", str(plist)])
            if code != 0 and "already" not in out.lower():
                failed.append((label, out))
        for bundle in state["apps"]:
            self.run(["open", "-b", bundle])
        ts_problem = None
        if state["tailscale"] and self.tailscale:
            code, out = self.run([self.tailscale, "up"])
            if code != 0:
                ts_problem = out
        if failed or ts_problem:
            self._save({"agents": [l for l, _ in failed], "apps": [],
                        "tailscale": bool(ts_problem)})
            lines = ["Exam mode partly restored. Run `marvin-exam off` again to retry:"]
            lines += [f"  {l}: {o}" for l, o in failed]
            if ts_problem:
                lines.append(f"  tailscale up: {ts_problem}")
            return "\n".join(lines)
        self.state_path.unlink(missing_ok=True)
        return (f"Exam mode OFF. Restored {len(state['agents'])} background jobs, "
                f"{len(state['apps'])} apps" + (", Tailscale reconnected." if state["tailscale"] else "."))

    def status(self) -> str:
        state = self._load()
        if state is None:
            return "Exam mode is off."
        return "\n".join(["Exam mode is ON. Stopped:",
                          f"  Tailscale: {'yes' if state['tailscale'] else 'no (was already off)'}",
                          *[f"  {l}" for l in state["agents"] + state["apps"]]])


APPLET_SOURCE = Path(__file__).resolve().parent / "exam_mode_app.applescript"
APP_NAME = "Exam Mode.app"


def install_app(dest_dir: Path, run: Callable[[list[str]], tuple[int, str]] = _run) -> str:
    """Compile the click-and-close applet into dest_dir, replacing any older copy."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    app = dest_dir / APP_NAME
    if app.exists():
        shutil.rmtree(app)
    code, out = run(["osacompile", "-o", str(app), str(APPLET_SOURCE)])
    if code != 0:
        raise RuntimeError(f"osacompile failed: {out}")
    return f"Installed {app}. Open it from Applications or Spotlight, or drag it to the Dock."


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in ("on", "off", "status", "install-app"):
        print(__doc__.strip().splitlines()[0])
        print("usage: marvin-exam on | off | status | install-app")
        return 2
    if argv[0] == "install-app":
        print(install_app(Path.home() / "Applications"))
        return 0
    em = ExamMode(state_path=Path.home() / ".agents" / "var" / "exam-mode.json",
                  agents_dir=Path.home() / "Library" / "LaunchAgents",
                  uid=os.getuid(), tailscale=find_tailscale())
    print(getattr(em, argv[0])())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
