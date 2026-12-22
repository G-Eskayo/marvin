#!/usr/bin/env python3
"""Swap growth: the Health card that fires when swap is filling the disk (marvin#1788).

2026-12-17 on the Mac mini (16 GB RAM): free disk fell 6.4 -> 1.2 GB in ~20 minutes and no folder grew. It was swap:
/System/Volumes/VM gained a 1 GB swapfile every few minutes (10.6 GB in all), because Docker Desktop's VM held 8 GB and
a helper's research script asked Ollama's qwen2.5:7b something every ~10 s (llama-server at 8.9 GB). Swap that stays
put is normal on macOS and harmless; swap that keeps growing takes the disk with it. So this card fires on growth, not
on size, and says what holds the memory and what is talking to Ollama, which is where the fix was.

It is one more part of the machine-state read in health_checks.py (SCRIPT below is appended to that script, so it runs
on every Mac, locally or over ssh, inside that check's budget). The history it needs is a file of the last
KEEP_SAMPLES readings, "epoch used_bytes total_bytes" per line, in ~/.claude/logs/swap-samples: the script prints the
previous ones, appends this one and trims the file, so a run costs O(1). It only reads: nothing is stopped or changed.

    yellow  swap (used, or the swapfiles' total) grew by FAST_BYTES or more per 10 minutes, against any reading 5 to 75
            minutes old, or a first reading sees 2+ swapfiles created in the last 10 minutes
    red     at the fastest of those rates, the disk's free space is gone within the hour
    green   otherwise ("steady"), with how much swap is in use
"""
from __future__ import annotations

import re
from datetime import datetime

GiB = 2**30
KEEP_SAMPLES = 12                 # 3 h at the sweep's 15 minutes; never fewer than the WINDOW_S needs at 5 minutes
FAST_BYTES = GiB                  # per FAST_PER_S: the incident made 1 GB every few minutes
FAST_PER_S = 600
MIN_INTERVAL_S = 300              # two readings a minute apart turn 100 MB of noise into "1 GB per 10 min"
WINDOW_S = 75 * 60                # readings older than this say how swap moved, not how fast it moves now
MIN_DELTA = 128 * 2**20           # swap jitters by tens of MB; smaller moves are not growth
FILL_HORIZON_S = 3600
NEW_SWAPFILES_FAST = 2
OLLAMA_SERVER_NAMES = {"ollama", "llama-server", "Ollama"}
CMD_MAX = 200

# Appended to health_checks._MACHINE_STATE_SCRIPT. Absolute paths (launchd and ssh PATHs omit Homebrew); every read
# fails quietly on a Mac without it, and on Linux the swap lines are simply empty (then there is no card).
SCRIPT = r'''
# marvin#1788: swap growth. The previous readings first, then this one appended and the file trimmed (O(1) a run).
SWAPF="$HOME/.claude/logs/swap-samples"
SU="$(/usr/sbin/sysctl -n vm.swapusage 2>/dev/null)"
echo "swapusage=$SU"
if [ -f "$SWAPF" ]; then echo "swap_samples=$(/usr/bin/tail -__KEEP__ "$SWAPF" | /usr/bin/tr '\n' '|')"; fi
if [ -n "$SU" ]; then
  /bin/mkdir -p "$HOME/.claude/logs"
  echo "$SU" | /usr/bin/awk -v t="$(/bin/date +%s)" 'function b(v,  m, n) {m = substr(v, length(v)); n = v + 0; if (m == "K") n *= 1024; else if (m == "M") n *= 1048576; else if (m == "G") n *= 1073741824; return int(n)} {for (i = 1; i < NF; i++) {if ($i == "total") T = $(i + 2); if ($i == "used") U = $(i + 2)}} END {if (T != "" && U != "") printf "%s %.0f %.0f\n", t, b(U), b(T)}' >> "$SWAPF"
  /usr/bin/tail -__KEEP__ "$SWAPF" > "$SWAPF.tmp" && /bin/mv "$SWAPF.tmp" "$SWAPF"
fi
echo "swapfiles=$(/usr/bin/stat -f '%N:%B:%z' /System/Volumes/VM/swapfile* 2>/dev/null | /usr/bin/sed 's#.*/##' | /usr/bin/tr '\n' ',')"
echo "top_rss=$(/bin/ps -axo rss=,pid=,comm= 2>/dev/null | /usr/bin/sort -rn | /usr/bin/head -5 | /usr/bin/tr '\n' '\037')"
OC=""
for P in $(/usr/sbin/lsof -nP -t -iTCP:11434 -sTCP:ESTABLISHED 2>/dev/null | /usr/bin/sort -u); do
  C="$(/bin/ps -o comm= -p "$P" 2>/dev/null)"
  A="$(/bin/ps -o command= -p "$P" 2>/dev/null | /usr/bin/cut -c1-240)"
  OC="$OC$(printf '%s\t%s\t%s\037' "$P" "${C##*/}" "$A")"
done
echo "ollama_clients=$OC"
'''.replace("__KEEP__", str(KEEP_SAMPLES))

_UNIT = {"K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}
_FIELD = re.compile(r"\b(total|used)\s*=\s*([0-9]+(?:\.[0-9]+)?)([KMGT])\b")


def parse_swapusage(text) -> tuple[int, int] | None:
    """(used_bytes, total_bytes) from `sysctl -n vm.swapusage`, or None when it isn't that line."""
    if not isinstance(text, str):
        return None
    got = {k: int(float(n) * _UNIT[u]) for k, n, u in _FIELD.findall(text)}
    return (got["used"], got["total"]) if "used" in got and "total" in got else None


def _ints(parts: list[str]) -> list[int] | None:
    return [int(p) for p in parts] if all(p.isdigit() for p in parts) else None


def parse(text: str) -> dict:
    """The swap part of the machine-state output. Bad lines are skipped, never raised on."""
    raw = dict(line.split("=", 1) for line in (text or "").splitlines() if "=" in line)
    samples = []
    for s in raw.get("swap_samples", "").split("|"):
        v = _ints(s.split())
        if v and len(v) == 3:
            samples.append(tuple(v))
    files = []
    for f in raw.get("swapfiles", "").split(","):
        parts = f.strip().rsplit(":", 2)
        v = _ints(parts[1:]) if len(parts) == 3 else None
        if v:
            files.append((parts[0], v[0], v[1]))
    top = []
    for line in raw.get("top_rss", "").split("\x1f"):
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            top.append((int(parts[0]) * 1024, int(parts[1]), parts[2].rstrip("/").rsplit("/", 1)[-1]))
    clients, seen = [], set()
    for entry in raw.get("ollama_clients", "").split("\x1f"):
        parts = entry.split("\t", 2)
        if len(parts) != 3 or not parts[0].strip().isdigit():
            continue
        pid, name, cmd = int(parts[0]), parts[1].strip(), parts[2].strip()
        if name in OLLAMA_SERVER_NAMES or pid in seen:
            continue
        seen.add(pid)
        clients.append((pid, cmd or name))
    return {"swap": parse_swapusage(raw.get("swapusage")), "swap_samples": samples, "swapfiles": files,
            "top_rss": top, "ollama_clients": clients}


def _gb(n: float) -> str:
    return f"{n / GiB:.1f} GB"


def evaluate(state: dict, now: datetime) -> tuple[str, str] | None:
    """(severity, detail) for one Mac's memory:swap-growth card, or None without a swap reading."""
    swap = state.get("swap")
    if not swap:
        return None
    used, total = swap
    t_now = now.timestamp()
    rate, net, oldest_age = 0.0, None, None      # bytes per second: the fastest growth against any usable reading
    for ts, s_used, s_total in state.get("swap_samples") or []:
        age = t_now - ts
        if age < MIN_INTERVAL_S or age > WINDOW_S:
            continue
        delta = max(used - s_used, total - s_total)
        if oldest_age is None or age > oldest_age:
            oldest_age, net = age, delta
        if delta >= MIN_DELTA:
            rate = max(rate, delta / age)
    new_files = sum(1 for _, born, _ in state.get("swapfiles") or [] if 0 <= t_now - born <= FAST_PER_S)
    files_fast = new_files >= NEW_SWAPFILES_FAST
    if files_fast:
        rate = max(rate, new_files * GiB / FAST_PER_S)

    head = f"{_gb(used)} of swap in use ({_gb(total)} of swapfiles)"
    free_kb = state.get("disk_free_kb")
    free = free_kb * 1024 if free_kb is not None else None
    fills_s = free / rate if rate > 0 and free is not None else None
    fast = rate * FAST_PER_S >= FAST_BYTES or files_fast
    if fills_s is not None and fills_s < FILL_HORIZON_S:
        sev = "red"
    elif fast:
        sev = "yellow"
    else:
        if oldest_age is None:
            return "green", f"{head}; first reading, growth shows from the next check"
        sign = "+" if net >= 0 else "-"
        return "green", f"{head}, steady ({sign}{_gb(abs(net))} over the last {oldest_age / 60:.0f} min)"

    parts = [f"{head}, growing {_gb(rate * FAST_PER_S)} per 10 min"]
    if files_fast:
        parts.append(f"{new_files} new swapfiles in the last 10 min")
    if fills_s is not None:
        parts.append(f"at this rate the {_gb(free)} free on the disk is gone in ~{max(1, round(fills_s / 60))} min")
    top = state.get("top_rss") or []
    if top:
        parts.append("biggest memory users: " + ", ".join(f"{name} {_gb(rss)} (pid {pid})" for rss, pid, name in top[:5]))
    clients = state.get("ollama_clients") or []
    if clients:
        parts.append("connected to Ollama (port 11434): " + "; ".join(
            f"pid {pid}: {cmd[:CMD_MAX]}" + ("..." if len(cmd) > CMD_MAX else "") for pid, cmd in clients[:3]))
    else:
        parts.append("nothing connected to Ollama (port 11434) right now")
    return sev, "; ".join(parts) + " -- stop or move the job behind the biggest user; nothing was stopped"
