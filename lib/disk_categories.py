#!/usr/bin/env python3
"""Disk-by-category breakdown with week-over-week growth tracking (Phase 2 of ticket #130).

Reuses existing disk_ledger.py's measurement primitives and 14-day history.
Adds richer shape: {kb, last_changed, regenerable} per category, plus
week-over-week growth derived from existing ledger tail (no new storage).
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import disk_ledger as dl  # noqa: E402
import machine_profile  # noqa: E402

HOME = Path.home()
LEDGER_PATH = HOME / ".claude" / "logs" / "disk-ledger.jsonl"

# Category metadata: which categories are regenerable (safe to trim).
CATEGORY_INFO = {
    "rebuildable_caches": {
        "label": "Rebuild-able caches",
        "regenerable": True,
        "description": "npm, pnpm, pip caches and all of ~/Library/Caches",
    },
    "build_output": {
        "label": "Build output",
        "regenerable": True,
        "description": ".build, .swiftpm, node_modules (not from worktrees)",
    },
    "worktrees": {
        "label": "Pipeline worktrees",
        "regenerable": False,
        "description": "Checked-out repos for ticket pipeline",
    },
    "models": {
        "label": "ML models",
        "regenerable": False,
        "description": ".ollama, .cache/huggingface",
    },
    "icloud_cache": {
        "label": "iCloud sync cache",
        "regenerable": False,
        "description": "~/Library/Mobile Documents",
    },
    "docker": {
        "label": "Docker",
        "regenerable": True,
        "description": "Docker images, containers, volumes",
    },
    "user_files": {
        "label": "User files",
        "regenerable": False,
        "description": "Documents, Desktop, Pictures, Downloads, Messages, Photos",
    },
    "xcode": {
        "label": "Xcode & simulators",
        "regenerable": True,
        "description": "~/Library/Developer: simulators, DerivedData, device support",
    },
    "app_support": {
        "label": "App data",
        "regenerable": False,
        "description": "~/Library/Application Support and Containers: app data, VM bundles, wallpapers",
    },
    "home_other": {
        "label": "Other home folders",
        "regenerable": False,
        "description": "Home folders no category above names (big ones listed by name in the entry's home_breakdown)",
    },
    "applications": {"label": "Applications", "regenerable": False, "description": "/Applications"},
    "homebrew": {"label": "Homebrew", "regenerable": True, "description": "/opt/homebrew"},
    "library_root": {"label": "System-wide Library", "regenerable": False, "description": "/Library"},
    "temp": {"label": "Temp folders", "regenerable": True, "description": "/private/var/folders (per-user temp and caches)"},
    "system_volumes": {"label": "macOS system", "regenerable": False,
                       "description": "The sealed system, Preboot and Update volumes"},
    "swap_vm": {"label": "Swap", "regenerable": False,
                "description": "Swap files and the sleep image (the VM volume); grows with memory pressure"},
    "other": {
        "label": "Unexplained",
        "regenerable": False,
        "description": "Used space no category explains: root-owned or unreadable folders outside home, unmounted "
                       "volumes, APFS metadata",
    },
}


def what_grew(rows: list[dict], device_id: str, days: int = 7, top: int = 3) -> list[tuple[str, int]]:
    """The categories that grew most against the newest entry at least `days` older than the latest (the oldest
    entry if there's less history): [(category, growth_kb)], growth only, biggest first."""
    mine = [r for r in rows if r.get("device") == device_id and isinstance(r.get("categories"), dict)
            and r["categories"] and _parse_date(r.get("date") or "") is not None]
    if len(mine) < 2:
        return []
    latest = mine[-1]
    cutoff = _parse_date(latest["date"]) - timedelta(days=days)
    older = [r for r in mine[:-1] if _parse_date(r["date"]) <= cutoff]
    base = older[-1] if older else mine[0]
    growth = [(k, v - base["categories"].get(k, 0)) for k, v in latest["categories"].items() if isinstance(v, int)]
    return sorted([g for g in growth if g[1] > 0], key=lambda g: -g[1])[:top]


def read_ledger(path: Path | None = None) -> list[dict]:
    """Read all ledger entries (oldest first).

    Returns list of {device, date, timestamp, free_kb, total_kb, categories}.
    Skips malformed lines.
    """
    path = path or LEDGER_PATH
    entries = []
    if not path.exists():
        return entries
    try:
        for line in path.read_text().splitlines():
            if line.strip():
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    except OSError:
        pass
    return entries


def _parse_date(date_str: str) -> datetime | None:
    """Parse ISO date string to datetime."""
    try:
        return datetime.fromisoformat(date_str)
    except (ValueError, TypeError):
        return None


def category_details(
    device_id: str | None = None, path: Path | None = None
) -> dict[str, dict]:
    """Per-category breakdown: {kb, last_changed, regenerable}.

    Returns {category_name: {kb: int, last_changed: str (ISO), regenerable: bool}}.
    Uses the most recent ledger entry for this device.
    """
    device_id = device_id or machine_profile.registry_id()
    path = path or LEDGER_PATH

    ledger = read_ledger(path)
    # Find the most recent entry for this device
    latest = None
    for entry in reversed(ledger):
        if entry.get("device") == device_id:
            latest = entry
            break

    if not latest:
        return {}

    result = {}
    categories = latest.get("categories", {})
    timestamp = latest.get("timestamp")

    for cat_name, cat_size_kb in categories.items():
        if cat_name in CATEGORY_INFO:
            result[cat_name] = {
                "kb": cat_size_kb,
                "last_changed": timestamp or latest.get("date", ""),
                "regenerable": CATEGORY_INFO[cat_name]["regenerable"],
            }
    return result


def week_over_week_growth(
    device_id: str | None = None, path: Path | None = None
) -> dict[str, dict]:
    """Week-over-week growth for each category (pure diff over existing ledger tail).

    Returns {category_name: {current_kb: int, last_week_kb: int, growth_kb: int, growth_pct: float}}.
    If less than 2 entries (not yet a week of data), returns empty dict.
    """
    device_id = device_id or machine_profile.registry_id()
    path = path or LEDGER_PATH

    ledger = read_ledger(path)
    # Find entries for this device, oldest first
    device_entries = [e for e in ledger if e.get("device") == device_id]

    if len(device_entries) < 2:
        return {}

    # Most recent and ~7 days ago (closest entry, may not be exactly 7d)
    current = device_entries[-1]
    last_week = device_entries[0]  # For now, use oldest available; ideally would be 7d ago

    current_cats = current.get("categories", {})
    last_week_cats = last_week.get("categories", {})

    result = {}
    for cat_name in current_cats.keys():
        current_kb = current_cats.get(cat_name, 0)
        last_kb = last_week_cats.get(cat_name, 0)
        growth_kb = current_kb - last_kb
        growth_pct = (
            100.0 * growth_kb / last_kb if last_kb > 0 else (100.0 if growth_kb > 0 else 0)
        )
        result[cat_name] = {
            "current_kb": current_kb,
            "last_week_kb": last_kb,
            "growth_kb": growth_kb,
            "growth_pct": growth_pct,
        }
    return result


def summary(
    device_id: str | None = None, path: Path | None = None
) -> dict:
    """Combined summary: details + growth for all categories.

    Returns {
      category_name: {
        kb: int,
        last_changed: str (ISO),
        regenerable: bool,
        growth_kb: int (or None if <1 week data),
        growth_pct: float (or None),
      }
    }
    """
    device_id = device_id or machine_profile.registry_id()
    path = path or LEDGER_PATH

    details = category_details(device_id, path)
    growth = week_over_week_growth(device_id, path)

    result = {}
    for cat_name, cat_detail in details.items():
        result[cat_name] = {
            **cat_detail,
            **CATEGORY_INFO.get(cat_name, {}),
        }
        if cat_name in growth:
            result[cat_name].update({
                "growth_kb": growth[cat_name]["growth_kb"],
                "growth_pct": growth[cat_name]["growth_pct"],
            })
        else:
            result[cat_name].update({
                "growth_kb": None,
                "growth_pct": None,
            })
    return result


def cold_drive_summary(device_id: str | None = None, path: Path | None = None, days: int = 7) -> dict | None:
    """MARVIN's cold drive from the ledger (marvin#1420), kept apart from the internal disk's categories.

    Returns {latest: <newest cold_drive record>, week_growth_kb: int | None}, or None when this device has never
    recorded one. Growth compares cold data used now with the newest connected entry at least `days` old (the oldest
    connected entry if there's less history); None when the drive is unplugged now or there's nothing to compare.
    """
    device_id = device_id or machine_profile.registry_id()
    rows = [e for e in read_ledger(path or LEDGER_PATH)
            if e.get("device") == device_id and isinstance(e.get("cold_drive"), dict)]
    if not rows:
        return None
    latest = rows[-1]
    rec = latest["cold_drive"]
    growth = None
    now_t = _parse_date(latest.get("timestamp") or latest.get("date") or "")
    if rec.get("connected") and isinstance(rec.get("cold_used_kb"), int) and now_t is not None:
        earlier = [e for e in rows[:-1] if e["cold_drive"].get("connected")
                   and isinstance(e["cold_drive"].get("cold_used_kb"), int)
                   and _parse_date(e.get("timestamp") or e.get("date") or "") is not None]
        cutoff = now_t - timedelta(days=days)
        old_enough = [e for e in earlier if _parse_date(e.get("timestamp") or e.get("date")) <= cutoff]
        base = old_enough[-1] if old_enough else (earlier[0] if earlier else None)
        if base is not None:
            growth = rec["cold_used_kb"] - base["cold_drive"]["cold_used_kb"]
    return {"latest": rec, "week_growth_kb": growth}
