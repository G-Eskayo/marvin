#!/usr/bin/env python3
"""Disk parking for headroom: merge already-parked items with candidates, park largest-first until target freed.

When a machine is running low on disk (between min_disk_gb and min_disk_gb + park_margin_gb),
park_for_headroom() parks folders to the cold store to free up space on this machine, tolerating
transient failures and stopping early if the target is reached or the cold host is unreachable.

This is called from dispatch_concurrency.can_start_another() as an optional action when starting
a new ticket, gated by is_self (self-dispatch only, not remote).
"""
from __future__ import annotations
import json
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
CONFIG_PATH = Path(__file__).resolve().parent.parent / "config" / "dispatch.json"


@dataclass
class ParkResult:
    """Result of one parking attempt."""
    freed_gb: float
    parked: list[str]  # paths that were parked
    detail: str  # human-readable summary
    unreachable: bool  # True if cold host is unreachable; caller should not retry


def _load_config() -> dict:
    """Load dispatch.json park_candidates and park_margin_gb."""
    try:
        cfg = json.loads(CONFIG_PATH.read_text())
        return cfg
    except (OSError, json.JSONDecodeError):
        return {}


def _get_disk_free() -> float:
    """Get free disk space in GB on this machine's home drive."""
    import shutil
    stat = shutil.disk_usage(HOME)
    return stat.free / (1024**3)


def park_for_headroom(machine: str, settings: dict) -> ParkResult:
    """Park folders to free up disk space for a new ticket.

    Reads config/dispatch.json park_candidates and merges with cold_store.listing(),
    sorts by size (largest first), parks until target_freed_gb is reached or cold host
    becomes unreachable. Returns the result with freed space and parked paths.

    Args:
        machine: machine id (for logging)
        settings: dispatch settings (guards, park_candidates, park_margin_gb)

    Returns:
        ParkResult with freed_gb, parked paths, detail string, and unreachable flag
    """
    import cold_store
    import subprocess

    # Get thresholds
    guards = settings.get("guards", {})
    min_disk_gb = guards.get("min_disk_gb", 15)
    margin_gb = guards.get("park_margin_gb", 5)

    # Target is to free enough to get above min_disk + margin (the actual deficit)
    current_free = _get_disk_free()
    target_freed_gb = max(0, min_disk_gb + margin_gb - current_free)

    # Collect parking candidates: already-parked items + config candidates
    candidates = []

    # Already parked but still local: get from cold_store via Store instance
    # (these have marker files that can be re-parked if needed)
    try:
        store = cold_store.Store()
        for entry in store.listing():
            local_path = entry.get("local_path")
            if local_path:
                local_path_obj = Path(local_path)
                if local_path_obj.exists():
                    # Get size from the entry
                    size = entry.get("local_bytes", 0) / (1024**3)
                    if size > 0:
                        candidates.append({
                            "path": local_path,
                            "size_gb": size,
                            "already_parked": True,
                        })
    except Exception:
        pass  # cold store listing failed; continue with candidates from config

    # Candidates from config/dispatch.json
    park_candidates = settings.get("park_candidates", [])
    for candidate in park_candidates:
        path = Path(candidate)
        if path.exists():
            # Get size using du -s -k to get kilobytes on all platforms
            try:
                result = subprocess.run(
                    ["du", "-s", "-k", str(path)],
                    capture_output=True,
                    text=True,
                    timeout=5  # Shorter timeout for du operations
                )
                if result.returncode == 0:
                    size_kb = int(result.stdout.split()[0])
                    size_gb = size_kb / (1024 * 1024)  # Convert KB to GB
                    candidates.append({
                        "path": str(path),
                        "size_gb": size_gb,
                        "already_parked": False,
                    })
            except subprocess.TimeoutExpired:
                # Timeout: skip this item, don't block parking of others
                continue
            except Exception:
                # skip items we can't size
                continue

    # Sort by size (largest first)
    candidates.sort(key=lambda c: c["size_gb"], reverse=True)

    # Park items until target is reached or cold host unreachable
    parked = []
    freed_gb = 0.0
    unreachable = False
    store = None

    for candidate in candidates:
        if freed_gb >= target_freed_gb:
            break

        path = candidate["path"]
        try:
            # Park via cold_store Store instance (or re-park if already parked)
            if store is None:
                store = cold_store.Store()
            store.park(Path(path))
            parked.append(path)
            freed_gb += candidate["size_gb"]
        except cold_store.ColdError as e:
            if e.code == cold_store.UNREACHABLE:
                unreachable = True
                break  # Don't retry; cold host is down
            else:
                # Other errors: continue to next item
                continue
        except Exception:
            # Unexpected error: continue to next item
            continue

    detail = f"Parked {len(parked)} item(s), freed {freed_gb:.1f} GB"
    if unreachable:
        detail += " (cold host unreachable; stopping)"

    return ParkResult(freed_gb=freed_gb, parked=parked, detail=detail, unreachable=unreachable)


if __name__ == "__main__":
    # CLI for testing
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("machine", help="machine id")
    ap.add_argument("--settings-json", help="dispatch settings as JSON (for testing)")
    args = ap.parse_args()

    settings = json.loads(args.settings_json) if args.settings_json else json.loads(CONFIG_PATH.read_text())
    result = park_for_headroom(args.machine, settings)
    print(json.dumps({
        "freed_gb": result.freed_gb,
        "parked": result.parked,
        "detail": result.detail,
        "unreachable": result.unreachable,
    }, indent=2))
