"""Per-OS lookups in one place, so the rest of MARVIN never hard-codes a Mac path.

MARVIN runs on macOS (the Macs) and Linux (mac-mini-2012, ADR 0069). Anything that differs between them
-- where a binary lives, what the OS is called -- is answered here. Named host_os, not platform, so it
never shadows the standard library's platform module.
"""
from __future__ import annotations

import json
import os
import shutil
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


# Low-priority task wrapping: main_health (after-merge full suite), test runs under the merge gate, and ticket builds
# should not starve the merge gate or the owner's work. macOS: `nice -n 10`; Linux: taskset (the box only). Decisions
# row "min-n": never below min priority, Decisions "reserve": E-cores reserved for other work. #1479.
TASKPOLICY_BIN = "/usr/bin/taskpolicy" if os_name() == "linux" else None
NICE_CANDIDATES = ["/usr/bin/nice", "/bin/nice"]


def _nice_bin() -> str | None:
    """Absolute path to `nice`, or None."""
    for cand in NICE_CANDIDATES:
        if os.access(cand, os.X_OK):
            return cand
    return shutil.which("nice")


def low_priority_cmd(cmd: list[str]) -> list[str]:
    """Prepend a low-priority wrapper to cmd (list form for in-process `subprocess` callers).
    On macOS: `nice -n 10`; on Linux: `taskpolicy -b` (best-effort I/O + CPU). One log line when neither binary exists."""
    taskpolicy = "/usr/bin/taskpolicy" if os_name() == "linux" else None
    if taskpolicy and os.access(taskpolicy, os.X_OK):
        return [taskpolicy, "-b", *cmd]
    nice = _nice_bin()
    if nice:
        return [nice, "-n", "10", *cmd]
    import logging
    logging.warning(f"[host_os] low_priority_cmd: neither taskpolicy nor nice found; running at normal priority")
    return cmd


def low_priority_shell_wrapper(cmd: str) -> str:
    """Wrap a shell command string with the low-priority prefix. Same logic as low_priority_cmd but for shell strings."""
    taskpolicy = "/usr/bin/taskpolicy" if os_name() == "linux" else None
    if taskpolicy and os.access(taskpolicy, os.X_OK):
        return f"{taskpolicy} -b {cmd}"
    nice = _nice_bin()
    if nice:
        return f"{nice} -n 10 {cmd}"
    import logging
    logging.warning(f"[host_os] low_priority_shell_wrapper: neither taskpolicy nor nice found; running at normal priority")
    return cmd
