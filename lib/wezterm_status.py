#!/usr/bin/env python3
"""WezTerm right-status line: Mac label, health severity, plan binding limit, waiting chats, session time.

The status line updates every ~15-20s via a background timer firing `wezterm_status.py refresh`, which writes a
stamped JSON file. WezTerm's update-right-status hook reads that file (self-throttled to avoid re-renders), looks up
the pane, picks a tier (full/compact/minimal) by window width, and renders accordingly.

    wezterm_status.py refresh [--write <path>]              self-throttling refresh, write cache; exit 0 on any error
    wezterm_status.py -h                                   this help

The bundle holds:
    label               this Mac's registry label (e.g. "MacBook")
    health              {overall, critical, warning, ...} or None when status not ok / file missing / stale (20-min)
    plan                {binding_limit, ...} or None when status not ok / file missing
    waiting.here        count of local chats with state="waiting" (not "unknown")
    waiting.remote      {device_id: {waiting, wezterm}} for each peer, errors skipped
    chats               [{id, ticket, started_at}, ...] for each live non-unknown chat; keyed by pane_id for lookup

Tier priority: session-time (least important, dropped first), plan, health/waiting/label (always shown).
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

try:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import machine_profile
    import plan_usage
    import session_work
    import stamped
finally:
    if str(Path(__file__).resolve().parent) in sys.path:
        sys.path.remove(str(Path(__file__).resolve().parent))

HOME = Path.home()
AGENTS = HOME / ".agents"
HEALTH_PATH = HOME / ".claude" / "logs" / "health-status.json"
PLAN_PATH = AGENTS / "config" / "plan-usage-summary.json"
STATUS_PATH = HOME / ".claude" / "logs" / "wezterm-status.json"
REFRESH_INTERVAL_S = 15
REFRESH_THROTTLE_S = 5  # Must be much smaller than REFRESH_INTERVAL_S (Lua timer) and TOLERANCE_S (Lua cache tolerance)
HEALTH_TOLERANCE_S = 20 * 60
PLAN_TOLERANCE_S = 20 * 60
REAL_HEALTH_SEVERITIES = {"critical", "warning", "ok"}


def build_bundle(
    now: float | None = None,
    list_chats: callable | None = None,
    fetch: callable | None = None,
    remote_macs: callable | None = None,
    label: str | None = None,
    health_path: Path | str | None = None,
    plan_path: Path | str | None = None,
    plan_log_path: Path | str | None = None,
) -> dict:
    """Pure function assembling the status: label, health, plan, waiting, chats. All fields optional.
    Dependencies are injectable; missing callables are no-ops. Any error is swallowed; missing data is None.
    plan_log_path: path to plan-usage.jsonl for testing (defaults to ~/.claude/logs/plan-usage.jsonl)."""
    now = now or time.time()
    health_path = Path(health_path or HEALTH_PATH)
    plan_path = Path(plan_path or PLAN_PATH)

    if label is None:
        try:
            label = machine_profile.machine_label()
        except Exception:  # noqa: BLE001
            label = None

    health = None
    try:
        hc = stamped.read(health_path, now=stamped.datetime.now(stamped.UTC), default_tolerance_s=HEALTH_TOLERANCE_S)
        if hc.value and not hc.stale:
            overall = hc.value.get("overall")
            if isinstance(overall, str) and overall in REAL_HEALTH_SEVERITIES:
                health = hc.value
    except Exception:  # noqa: BLE001
        pass

    plan = None
    try:
        log_path = Path(plan_log_path or (HOME / ".claude" / "logs" / "plan-usage.jsonl"))
        if log_path.exists():
            rows = plan_usage.tail_rows(log_path)
            summary = plan_usage.summarize(rows, now=now) if rows else None
            if summary and summary.get("status") == "ok":
                # Check staleness: if the most recent reading is too old, skip the plan
                week = summary.get("week", {})
                reading_age_min = week.get("reading_age_min", 0)
                if reading_age_min is not None and reading_age_min * 60 <= PLAN_TOLERANCE_S:
                    plan = summary
    except Exception:  # noqa: BLE001
        pass

    waiting_here = 0
    chats = {}
    try:
        if list_chats:
            chat_list = list_chats()
            if isinstance(chat_list, list):
                for c in chat_list:
                    if isinstance(c, dict):
                        is_unknown = c.get("unknown", False)
                        if c.get("state") == "waiting" and not is_unknown:
                            waiting_here += 1
                        if not is_unknown:
                            pane = c.get("pane")
                            if pane is not None:
                                chats[str(pane)] = {
                                    "ticket": c.get("ticket"),
                                    "started_at": c.get("started_at"),
                                }
    except Exception:  # noqa: BLE001
        pass

    waiting_remote = {}
    try:
        if remote_macs and fetch:
            peers = remote_macs()
            if isinstance(peers, dict):
                for device_id in peers.keys():
                    try:
                        result = fetch(peers[device_id].get("tailscale_hostname"))
                        if result:
                            waiting_remote[device_id] = result
                    except Exception:  # noqa: BLE001
                        pass
    except Exception:  # noqa: BLE001
        pass

    return {
        "label": label,
        "health": health,
        "plan": plan,
        "waiting": {"here": waiting_here, "remote": waiting_remote},
        "chats": chats,
    }


def format_status(bundle: dict, cols: int) -> str:
    """Pure formatter: full/compact/minimal tiers, dropping least-important fields as cols shrinks.
    Drops least-important fields first as space shrinks; session-time is not precomputed here (Lua shows current pane only).
    Thresholds match Lua: minimal < 40 cols, compact 40-80 cols, full >= 80 cols."""
    if cols < 40:
        # Minimal: just waiting count
        here = bundle.get("waiting", {}).get("here", 0)
        return f"🕐 {here}" if here else ""

    if cols < 80:
        # Compact: label + waiting + health, no plan
        label = bundle.get("label", "?")
        here = bundle.get("waiting", {}).get("here", 0)
        health = bundle.get("health")
        health_str = ""
        if health:
            status = health.get("overall", "")
            crit = health.get("critical", 0)
            if status == "critical":
                health_str = " 🔴"
            elif crit > 0:
                health_str = " ⚠️"
        return f"{label}{health_str} · {here}w" if here else label

    # Full: everything except session time (Lua handles session time for current pane)
    parts = []

    if bundle.get("label"):
        parts.append(bundle["label"])

    if bundle.get("health"):
        health = bundle["health"]
        status = health.get("overall", "")
        crit = health.get("critical", 0)
        if status == "critical":
            parts.append("🔴")
        elif crit > 0:
            parts.append("⚠️")
        else:
            parts.append("✓")

    if bundle.get("plan"):
        plan = bundle["plan"]
        binding = plan.get("binding_limit", "")
        if binding == "five_hour":
            parts.append("5h📊")
        elif binding == "seven_day":
            parts.append("7d📊")

    waiting = bundle.get("waiting", {})
    here = waiting.get("here", 0)
    if here:
        parts.append(f"{here}w")

    remote = waiting.get("remote", {})
    if remote:
        for device_id, info in remote.items():
            w = info.get("waiting", 0)
            if w:
                parts.append(f"{device_id[:4]}:{w}w")

    return " · ".join(str(p) for p in parts if p)


def refresh(cache_path: Path | str | None = None, tolerance_s: int = REFRESH_THROTTLE_S,
            build: callable | None = None) -> int:
    """Self-throttling refresh: build and cache the bundle if the cache is older than tolerance_s (5s).
    This is much smaller than the Lua timer interval (15s) and Lua's cache tolerance (20s), so rebuilds land every ~15-20s.
    Any exception is swallowed; always returns 0 (the status line never fails). Writes cache via stamped.write."""
    try:
        cache_path = Path(cache_path or STATUS_PATH)

        try:
            cached = stamped.read(cache_path, default_tolerance_s=tolerance_s * 2)
            if cached.value and cached.age_s is not None and cached.age_s < tolerance_s:
                return 0  # fresh, skip rebuild
        except Exception:  # noqa: BLE001
            pass

        if build is None:
            build = build_bundle

        bundle = build(
            now=time.time(),
            list_chats=session_work.list_chats if callable(getattr(session_work, "list_chats", None)) else None,
            fetch=session_work.fetch_remote_chats if callable(getattr(session_work, "fetch_remote_chats", None)) else None,
            remote_macs=session_work.remote_peers if callable(getattr(session_work, "remote_peers", None)) else None,
        )

        bundle["written_at"] = time.time()
        stamped.write(cache_path, bundle, tolerance_s=HEALTH_TOLERANCE_S)
    except Exception:  # noqa: BLE001 (never fail the status line)
        pass

    return 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if argv[0] == "refresh":
        path = None
        if "--write" in argv:
            idx = argv.index("--write")
            if idx + 1 < len(argv):
                path = argv[idx + 1]
        return refresh(cache_path=path)
    print(f"unknown command: {argv[0]}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
