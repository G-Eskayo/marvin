"""Per-OS lookups in one place, so the rest of MARVIN never hard-codes a Mac path.

MARVIN runs on macOS (the Macs) and Linux (mac-mini-2012, ADR 0069). Anything that differs between them
-- where a binary lives, what the OS is called -- is answered here. Named host_os, not platform, so it
never shadows the standard library's platform module.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

MAC_TAILSCALE = "/Applications/Tailscale.app/Contents/MacOS/Tailscale"
LINUX_TAILSCALE = "/usr/bin/tailscale"   # where the Debian/Kali package installs it
# Every place a Tailscale CLI may live, in the order to try: the app (the MacBook), Homebrew on Apple silicon (the Mac
# mini since 2026-10-26, no app) and on Intel, then the Linux package. The ONE list (marvin#889: peer_care had its own
# and host_os was app-only, so the Mini read every peer as offline for four days). peer_care's remote restart uses it too.
TAILSCALE_CANDIDATES = [MAC_TAILSCALE, "/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale", LINUX_TAILSCALE]


def os_name() -> str:
    """"macos", "linux", or "unknown"."""
    if sys.platform == "darwin":
        return "macos"
    if sys.platform.startswith("linux"):
        return "linux"
    return "unknown"


def tailscale_bin() -> str | None:
    """Absolute path to this machine's Tailscale CLI, or None when there isn't one. Absolute because launchd and
    systemd both run jobs with a bare PATH: the first executable candidate wins, then PATH."""
    return next((t for t in TAILSCALE_CANDIDATES if os.access(t, os.X_OK)), None) or shutil.which("tailscale")


def tailscale_bin_or_default() -> str:
    """tailscale_bin(), or the usual path for this OS when none is installed, so a caller's error names a real place."""
    return tailscale_bin() or (MAC_TAILSCALE if os_name() == "macos" else LINUX_TAILSCALE)


# lsof: /usr/sbin on macOS, /usr/bin on Debian/Kali (mac-mini-2012). Absolute, for the same bare-PATH reason as tailscale.
LSOF_CANDIDATES = ["/usr/sbin/lsof", "/usr/bin/lsof"]


def lsof_bin() -> str | None:
    """Absolute path to lsof, or None. The cleanup sweep asks it what live processes use before removing anything;
    a Mac-only path made every folder on the Linux box read as unused (marvin#911)."""
    return next((p for p in LSOF_CANDIDATES if os.access(p, os.X_OK)), None) or shutil.which("lsof")


def memory_dir(home: Path | None = None) -> Path:
    """MARVIN's memory folder on this machine.

    The synced ~/.claude/settings.json names it in `autoMemoryDirectory` as the Macs' absolute path. Re-root the part
    after `.claude/` under THIS machine's ~/.claude, so mac-mini-2012 (home /home/marvin) reads the same synced memory
    the Macs write. A missing, malformed or out-of-tree setting falls back to Claude Code's own default for this home."""
    home = Path.home() if home is None else Path(home)
    claude = home / ".claude"
    default = claude / "projects" / str(home).replace("/", "-") / "memory"
    try:
        value = json.loads((claude / "settings.json").read_text()).get("autoMemoryDirectory")
    except (OSError, ValueError, AttributeError):
        return default
    if not isinstance(value, str) or "/.claude/" not in value:
        return default
    rel = Path(value.split("/.claude/", 1)[1])
    if rel.is_absolute() or ".." in rel.parts:
        return default
    return claude / rel


def graphical_session_env(pattern: str = "xfce4-session") -> dict:
    """Linux-only: session environment variables from the running graphical desktop. Uses pgrep to find a process
    matching pattern (5s timeout, same style as job_hooks.display_pids), then reads /proc/<pid>/environ to extract
    the display variables. Returns {} on non-Linux, no match, or unreadable."""
    if os_name() != "linux":
        return {}
    try:
        out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return {}
    pids = [int(p) for p in out.split() if p.isdigit()]
    if not pids:
        return {}
    for pid in pids:
        try:
            raw = Path(f"/proc/{pid}/environ").read_bytes()
        except OSError:
            continue
        env = dict(kv.split("=", 1) for kv in raw.decode(errors="replace").split("\0") if "=" in kv)
        if env.get("DISPLAY"):
            return {k: v for k, v in env.items() if k in (
                "DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
                "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP", "HOME", "PATH", "LANG", "USER"
            )}
    return {}


# Low-priority task wrapping (#1479): main_health (the after-merge full suite), gated test runs and ticket builds must
# not starve the merge gate or the owner's own work. macOS: `taskpolicy -b` (background QoS: CPU, I/O and the efficiency
# cores), the decided policy; else `nice -n 10`. Linux has no taskpolicy, so it always uses nice. One set of constants.
TASKPOLICY_BIN = "/usr/sbin/taskpolicy"   # where macOS ships it (both Macs, 2026-12-10); /usr/bin has none
NICE_CANDIDATES = ("/usr/bin/nice", "/bin/nice")
NICE_LEVEL = "10"


def _nice_bin() -> str | None:
    """Absolute path to `nice`, or None."""
    for cand in NICE_CANDIDATES:
        if os.access(cand, os.X_OK):
            return cand
    return shutil.which("nice")


def low_priority_prefix() -> list[str]:
    """The argv prefix that lowers a command's priority on THIS machine, or [] when neither tool exists."""
    if os_name() == "macos" and os.access(TASKPOLICY_BIN, os.X_OK):
        return [TASKPOLICY_BIN, "-b"]
    nice = _nice_bin()
    if nice:
        return [nice, "-n", NICE_LEVEL]
    print("[host_os] neither taskpolicy nor nice found; running at normal priority", file=sys.stderr)
    return []


def low_priority_cmd(cmd: list[str]) -> list[str]:
    """cmd (list form, for in-process `subprocess` callers) run at low priority on this machine."""
    return [*low_priority_prefix(), *cmd]


# Resolved on the machine that RUNS the command (a dispatched ticket may run on another Mac or the Linux box), not on
# the dispatcher: the design's run-time `[ -x ]` check.
_SHELL_PREFIX = ('_mlp=; if [ -x {tp} ]; then _mlp="{tp} -b"; '
                 'elif command -v nice >/dev/null 2>&1; then _mlp="nice -n {n}"; fi; ').format(tp=TASKPOLICY_BIN, n=NICE_LEVEL)


def low_priority_shell_wrapper(cmd: str) -> str:
    """A shell command string run at low priority. The whole string runs in its own `/bin/sh -c`, so env assignments
    (`X=1 prog`), builtins (`cd`), compound lists (`a && b`) and redirections are lowered as one, never broken or only
    partly niced (nice can't exec `X=1` or `cd`). The tool is chosen at run time on the target machine."""
    import shlex
    return f"{_SHELL_PREFIX}$_mlp /bin/sh -c {shlex.quote(cmd)}"
