#!/usr/bin/env python3
"""PID registry: a small live map of {pid: {label, kind, started_at}} per machine (marvin#1227).

Tracks PIDs associated with MARVIN work (timed jobs, helper tabs, pipeline builders, spawned agents).
Pruned of dead PIDs on each sampler run. Used by vitals_sampler.py for MARVIN-aware process grouping.

Usage:
    pid_registry.py register --pid PID --label TEXT --kind KIND [--cwd DIR]
    pid_registry.py unregister --pid PID
    pid_registry.py list [--json]
    pid_registry.py prune [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

try:
    import psutil
except ImportError:
    psutil = None


HOME = Path.home()
REGISTRY_DIR = HOME / ".claude" / "pid-registry"
REGISTRY_PATH = REGISTRY_DIR / "registry.json"


def _ensure_dir() -> None:
    REGISTRY_DIR.mkdir(parents=True, exist_ok=True)


def _load_registry() -> dict[int, dict]:
    """Load the PID registry, or return empty dict if missing/corrupted."""
    _ensure_dir()
    if not REGISTRY_PATH.exists():
        return {}
    try:
        return json.loads(REGISTRY_PATH.read_text())
    except Exception:
        return {}


def _save_registry(registry: dict[int, dict]) -> None:
    """Save the registry, never raising."""
    _ensure_dir()
    try:
        REGISTRY_PATH.write_text(json.dumps(registry, indent=2))
    except Exception:
        pass


def register(pid: int, label: str, kind: str, cwd: str | None = None) -> None:
    """Register a PID with metadata for MARVIN-aware grouping."""
    registry = _load_registry()
    registry[str(pid)] = {
        "pid": pid,
        "label": label,
        "kind": kind,
        "cwd": cwd,
        "started_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_registry(registry)


def unregister(pid: int) -> None:
    """Remove a PID from the registry."""
    registry = _load_registry()
    registry.pop(str(pid), None)
    _save_registry(registry)


def list_pids() -> list[dict]:
    """Return all registered PIDs."""
    return list(_load_registry().values())


def prune() -> dict:
    """Remove dead PIDs from the registry. Returns {removed: N, alive: N}."""
    registry = _load_registry()
    alive = {}
    removed_count = 0

    for pid_str, entry in registry.items():
        try:
            pid = int(pid_str)
            if psutil and psutil.pid_exists(pid):
                alive[pid_str] = entry
            elif not psutil:
                # psutil not available; keep all PIDs to avoid false positives
                alive[pid_str] = entry
            else:
                removed_count += 1
        except (ValueError, TypeError):
            removed_count += 1

    _save_registry(alive)
    return {"removed": removed_count, "alive": len(alive), "timestamp": datetime.now(timezone.utc).isoformat()}


def get_pids_by_kind(kind: str) -> list[dict]:
    """Get all PIDs of a given kind."""
    return [e for e in list_pids() if e.get("kind") == kind]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PID registry for MARVIN work")
    subparsers = parser.add_subparsers(dest="command", help="subcommand")

    register_parser = subparsers.add_parser("register", help="Register a PID")
    register_parser.add_argument("--pid", type=int, required=True, help="Process ID")
    register_parser.add_argument("--label", required=True, help="Human-readable label")
    register_parser.add_argument("--kind", required=True, help="Kind: job, helper, builder, agent")
    register_parser.add_argument("--cwd", help="Current working directory")

    unregister_parser = subparsers.add_parser("unregister", help="Unregister a PID")
    unregister_parser.add_argument("--pid", type=int, required=True, help="Process ID")

    list_parser = subparsers.add_parser("list", help="List registered PIDs")
    list_parser.add_argument("--json", action="store_true", help="Output JSON")

    prune_parser = subparsers.add_parser("prune", help="Remove dead PIDs")
    prune_parser.add_argument("--json", action="store_true", help="Output JSON")

    args = parser.parse_args(argv)

    if args.command == "register":
        register(args.pid, args.label, args.kind, args.cwd)
        print(f"Registered PID {args.pid}")
        return 0
    elif args.command == "unregister":
        unregister(args.pid)
        print(f"Unregistered PID {args.pid}")
        return 0
    elif args.command == "list":
        pids = list_pids()
        if args.json:
            print(json.dumps(pids, indent=2))
        else:
            for entry in pids:
                print(f"  {entry['pid']:6d}  {entry['label']:40s}  {entry['kind']}")
        return 0
    elif args.command == "prune":
        result = prune()
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Pruned {result['removed']} dead PIDs, {result['alive']} alive remain")
        return 0
    else:
        parser.print_help()
        return 2


if __name__ == "__main__":
    sys.exit(main())
