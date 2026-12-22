"""Start a helper in a labelled WezTerm tab on this machine (marvin#753).

    helper-tab --group "Seal Speak" --title "#60 split wiring" [--cwd DIR] [--on-exit CMD] [--keep-claude-env] -- command args...
    helper-tab --install-wezterm      # once per machine: colour helper tabs by group

The tab joins the WezTerm window that already holds helper tabs (else any open window, else a new one), is titled
"● <group> · <title>", and stays open when the command ends so it can be read. Everything after that is triggered by
the command's own exit, never by a watcher: the title flips to ✓ or ✗, the run lands in the dashboard's Activity log
(job_events), a macOS notification fires, and --on-exit runs (with HELPER_RC set) so whoever is waiting is told.
Over SSH (the Mini) `open -a WezTerm` starts the GUI in the login session, so the helper gets the keychain login
that a plain SSH process lacks. No LLM and no GitHub calls: plain Python, wezterm cli and the local logs.
Before a tab opens: the disk pre-flight (#765), then the memory guard (#845): at warn or critical memory pressure the
helper is refused and this same launch is queued until macOS reports pressure back at normal; nothing is stopped.
By default, CLAUDE_CODE_* and CLAUDECODE/CLAUDE_EFFORT env vars are stripped so child Claude sessions start fresh (#1209).
Pass --keep-claude-env to preserve them (rare: only when deliberately inheriting parent context).
"""
from __future__ import annotations
import argparse
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

SEP = " · "
MARKS = {"running": "●", "done": "✓", "failed": "✗"}
HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import host_os  # noqa: E402
import wezterm_cli  # noqa: E402  every wezterm cli call goes through it (marvin#1059)
PY = Path.home() / ".agents" / "venv" / "bin" / "python"
LUA = HERE.parents[1] / "config" / "wezterm" / "helper_tabs_marvin.lua"
WEZTERM_CONFIG = Path.home() / ".config" / "wezterm" / "wezterm.lua"
INSTALL_LINE = "require('helper_tabs_marvin')"


def tab_title(group: str, title: str, state: str) -> str:
    if state not in MARKS:
        raise ValueError(f"unknown state {state!r}")
    group = " ".join(group.replace(SEP.strip(), " ").split())
    title = " ".join(title.split())
    if not group or not title:
        raise ValueError("a helper tab needs both a group and a title")
    return f"{MARKS[state]} {group}{SEP}{title}"


def parse_title(raw: str) -> tuple[str, str, str] | None:
    """(state, group, title) for a helper tab's title, None for any other tab."""
    for state, mark in MARKS.items():
        if raw.startswith(mark + " ") and SEP in raw:
            group, title = raw[len(mark) + 1:].split(SEP, 1)
            return state, group, title
    return None


def pick_window(panes: list[dict]) -> int | None:
    """The window holding the most helper tabs; without helpers the lowest-id open window; None if nothing is open."""
    if not panes:
        return None
    helpers: dict[int, set[int]] = {}
    for p in panes:
        if parse_title(p.get("tab_title") or ""):
            helpers.setdefault(p["window_id"], set()).add(p["tab_id"])
    if helpers:
        return max(sorted(helpers), key=lambda w: len(helpers[w]))
    return min(p["window_id"] for p in panes)


def job_name(group: str, title: str) -> str:
    return "helper-" + re.sub(r"[^a-z0-9]+", "-", f"{group} {title}".lower()).strip("-")[:60]


def wrapper_script(command: list[str], group: str, title: str, on_exit: str | None = None, keep_claude_env: bool = False) -> str:
    """The shell the tab runs: the helper under `_run` (which does all the on-exit work), then an interactive shell
    so the tab stays readable."""
    run = [str(PY if PY.exists() else sys.executable), str(HERE), "_run", "--group", group, "--title", title]
    if on_exit:
        run += ["--on-exit", on_exit]
    if keep_claude_env:
        run += ["--keep-claude-env"]
    return f"{shlex.join(run + ['--', *command])}\nexec zsh -l\n"


def run_helper(group: str, title: str, command: list[str], on_exit: str | None = None, keep_claude_env: bool = False) -> int:
    """Run the command in this tab, then fire everything its exit triggers. The recording steps are best-effort:
    none of them may change the helper's own exit code. The helper is told where downloads go
    ($MARVIN_DOWNLOAD_CACHE), and its exit puts that cache back under its cap (marvin#765)."""
    sys.path.insert(0, str(HERE.parent))
    import download_cache
    import job_events
    jobs_dir = Path(os.environ["HELPER_TAB_JOBS_DIR"]) if os.environ.get("HELPER_TAB_JOBS_DIR") else None
    rc = 1
    try:
        if keep_claude_env:
            env = {**os.environ, "MARVIN_DOWNLOAD_CACHE": str(download_cache.cache_dir()),
                   "MARVIN_HELPER_TAB": "1",
                   "MARVIN_WORK_UNIT": f"helper:{group}"}
        else:
            env = {k: v for k, v in os.environ.items()
                   if not (k.startswith("CLAUDE_CODE_") or k in ("CLAUDECODE", "CLAUDE_EFFORT"))}
            env.update({"MARVIN_DOWNLOAD_CACHE": str(download_cache.cache_dir()),
                        "MARVIN_HELPER_TAB": "1",
                        "MARVIN_WORK_UNIT": f"helper:{group}"})
        with job_events.job_run(job_name(group, title), f"{group}: {title}", jobs_dir) as run:
            rc = subprocess.run(command, env=env).returncode
            if rc:
                run.fail(f"exited with status {rc}")
    except Exception:  # noqa: BLE001 -- job_run re-raises nothing we need; the exit code is what matters
        pass
    try:
        download_cache.enforce_cap()
    except Exception:  # noqa: BLE001 -- tidying must never change the helper's result
        pass
    try:
        import memory_guard
        memory_guard.kick()   # marvin#845: a helper ending is a trigger to start the next one queued for memory
    except Exception:  # noqa: BLE001
        pass
    state = "done" if rc == 0 else "failed"
    pane = os.environ.get("WEZTERM_PANE")
    if pane and pane.isdigit():
        try:  # this pane's own WezTerm, named by the socket WezTerm gave the pane
            wezterm_cli.Wezterm(socket=os.environ.get("WEZTERM_UNIX_SOCKET")).set_tab_title(
                int(pane), tab_title(group, title, state))
        except (wezterm_cli.WeztermError, ValueError):
            pass  # a title is cosmetic: never let it change the helper's result
    if not os.environ.get("HELPER_TAB_QUIET"):
        import notify
        notify.notify(f"{group}: {'finished' if rc == 0 else 'failed'}", title)
    if on_exit:
        subprocess.run(["zsh", "-c", on_exit], env={**os.environ, "HELPER_RC": str(rc)})
    print(f"\n── {tab_title(group, title, state)}: exit {rc} ──")
    return rc


def _wezterm() -> "wezterm_cli.Wezterm":
    """The GUI helpers go to: this pane's own when launched from inside WezTerm, else the oldest running one."""
    return wezterm_cli.Wezterm.for_gui(wezterm_cli.main_gui())


def _list_panes() -> list[dict] | None:
    """Panes of the running WezTerm GUI, or None when no GUI is running."""
    return _wezterm().list()


DISK_REFUSED_RC = 2
NETWORK_REFUSED_RC = 4


def network_ok(group: str, title: str) -> bool:
    """Check network connectivity before a helper starts. If the network is not ready within a timeout, the helper
    is refused. HELPER_TAB_SKIP_NETWORK_CHECK=1 skips it on purpose."""
    if os.environ.get("HELPER_TAB_SKIP_NETWORK_CHECK") == "1":
        return True
    sys.path.insert(0, str(HERE.parent))
    try:
        import network_reachability
        if network_reachability.ready():
            return True
    except Exception:  # noqa: BLE001 -- network check failure should not block the helper
        return True
    print(f"helper-tab: network not ready ({network_reachability.unreachable_message()})", file=sys.stderr)
    if not os.environ.get("HELPER_TAB_QUIET"):
        import notify
        notify.notify(f"{group}: network not ready", title)
    return False


def disk_ok(group: str, title: str) -> bool:
    """marvin#765: check free space before a helper starts (lanes start each line through here too). Below the merge
    gate's floor the reclaim runs first; still too low, the helper is refused in plain words, on stderr and as a
    notification (a lane's next line starts from the previous helper's exit, with nobody watching).
    HELPER_TAB_SKIP_DISK_CHECK=1 skips it on purpose."""
    if os.environ.get("HELPER_TAB_SKIP_DISK_CHECK") == "1":
        return True
    sys.path.insert(0, str(HERE.parent))
    import disk_triggers
    r = disk_triggers.preflight(f"helper {group}: {title}")
    if r["ok"]:
        return True
    print(f"helper-tab: {r['message']}", file=sys.stderr)
    if not os.environ.get("HELPER_TAB_QUIET"):
        import notify
        notify.notify(f"{group}: not started, disk nearly full", title)
    return False


MEMORY_REFUSED_RC = 3
NO_GRAPHICAL_SESSION_RC = 4
HELPER_TAB_BIN = HERE.parents[1] / "bin" / "helper-tab"


def memory_ok(group: str, title: str, command: list[str], cwd: str, on_exit: str | None, keep_claude_env: bool = False) -> bool:
    """marvin#845: at warn or critical memory pressure the helper is refused, and this same launch (its --on-exit
    included, so a lane carries on) is queued to run when macOS reports pressure back at normal. Nothing running is
    stopped to make room."""
    sys.path.insert(0, str(HERE.parent))
    import memory_guard
    argv = [str(HELPER_TAB_BIN), "--group", group, "--title", title, "--cwd", cwd]
    if on_exit:
        argv += ["--on-exit", on_exit]
    if keep_claude_env:
        argv += ["--keep-claude-env"]
    r = memory_guard.guard(f"{group}: {title}", argv + ["--", *command], cwd)
    if r["ok"]:
        return True
    print(f"helper-tab: {r['message']}", file=sys.stderr)
    return False


def launch(group: str, title: str, command: list[str], cwd: str, on_exit: str | None = None, keep_claude_env: bool = False) -> int:
    running = tab_title(group, title, "running")  # validates before anything opens
    if not disk_ok(group, title):
        return DISK_REFUSED_RC
    if not memory_ok(group, title, command, cwd, on_exit, keep_claude_env):
        return MEMORY_REFUSED_RC
    if not network_ok(group, title):
        return NETWORK_REFUSED_RC
    argv = ["zsh", "-lc", wrapper_script(command, group, title, on_exit, keep_claude_env)]
    panes = _list_panes()
    window = pick_window(panes or [])
    if window is None:
        before = {p["pane_id"] for p in panes or []}
        if host_os.os_name() == "macos":
            subprocess.run(["open", "-a", "WezTerm", "--args", "start", "--cwd", cwd, "--", *argv], check=True)
        else:
            env = host_os.graphical_session_env()
            if not env.get("DISPLAY"):
                print("helper-tab: no graphical session found (need DISPLAY)", file=sys.stderr)
                return NO_GRAPHICAL_SESSION_RC
            _wezterm().start(Path(cwd), argv, env={**os.environ, **env})
        pane_id = None
        for _ in range(60):  # bounded wait for the GUI we just started to come up, not a standing watcher
            time.sleep(0.5)
            new = [p for p in (_list_panes() or []) if p["pane_id"] not in before]
            if new:
                pane_id = new[0]["pane_id"]
                break
        if pane_id is None:
            print("helper-tab: WezTerm started but no new pane appeared within 30 s", file=sys.stderr)
            return 1
    else:
        pane_id = _wezterm().spawn(Path(cwd), argv, window_id=window)
    _wezterm().set_tab_title(pane_id, running)
    print(pane_id)
    return 0


def install_wezterm(config: Path = WEZTERM_CONFIG, lua: Path = LUA) -> str:
    """Load the group colouring from wezterm.lua. Idempotent; the lua itself stays in ~/.agents so it syncs."""
    text = config.read_text() if config.exists() else "local wezterm = require 'wezterm'\nlocal config = wezterm.config_builder()\nreturn config\n"
    if INSTALL_LINE in text:
        return "already installed"
    block = (f"\n-- Helper tabs: colour each group's tabs (marvin#753). Lives in ~/.agents so it syncs.\n"
             f"package.path = package.path .. ';{lua.parent}/?.lua'\n"
             f"{INSTALL_LINE}\n")
    idx = text.rfind("return config")
    if idx < 0:
        raise ValueError(f"{config} has no 'return config'; add `{INSTALL_LINE}` by hand")
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(text[:idx] + block.lstrip("\n") + "\n" + text[idx:])
    return "installed"


def group_name(group: str) -> str:
    """A project's group is its one name from the catalog (marvin#848): `--group clarity-captions` and `--group Seal
    Speak` make the same tab. Anything that isn't a project (Disk, Research) stays as given; so does every group when
    the catalog can't be read, because a helper must never fail over a name."""
    try:
        sys.path.insert(0, str(HERE.parent))
        import project_catalog
        return project_catalog.display_name(group) or group
    except Exception:  # noqa: BLE001
        return group


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--install-wezterm"]:
        print(install_wezterm())
        return 0
    internal = argv[:1] == ["_run"]
    ap = argparse.ArgumentParser(prog="helper-tab", description=__doc__.split("\n\n")[0])
    ap.add_argument("--group", required=True, help="project or area, e.g. 'Seal Speak', 'MARVIN'")
    ap.add_argument("--title", required=True, help="what it's working on, e.g. '#60 split wiring'")
    ap.add_argument("--cwd", default=".", help="directory the command runs in")
    ap.add_argument("--on-exit", help="shell command run when the helper ends, with HELPER_RC set")
    ap.add_argument("--keep-claude-env", action="store_true", help="preserve CLAUDE_CODE_* env vars (rarely needed)")
    ap.add_argument("command", nargs=argparse.REMAINDER, help="-- command args...")
    a = ap.parse_args(argv[1:] if internal else argv)
    command = a.command[1:] if a.command[:1] == ["--"] else a.command
    if not command:
        ap.error("give the command after --")
    try:
        if internal:
            return run_helper(a.group, a.title, command, a.on_exit, a.keep_claude_env)
        a.group = group_name(a.group)
        return launch(a.group, a.title, command, str(Path(a.cwd).expanduser().resolve()), a.on_exit, a.keep_claude_env)
    except ValueError as e:
        ap.error(str(e))


if __name__ == "__main__":
    sys.exit(main())
