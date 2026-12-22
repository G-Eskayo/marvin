#!/usr/bin/env python3
"""Read-side mirror of disk_ledger.py's marvin breakdown tracking.

Mirrors disk_categories.py's role for the MARVIN-specific parts tracked in the
disk-ledger.jsonl under the "marvin" key (ADR 0065 integration).
Provides totals, trend, and drill-down API for the dashboard."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402

HOME = Path.home()
LEDGER_PATH = HOME / ".claude" / "logs" / "disk-ledger.jsonl"

# Part metadata: label, tier (disposable/costly/irreplaceable), and description
# Tiers from ADR 0065 (cost of storage/loss/reacquisition)
PART_INFO = {
    "venv": {
        "label": "Python venv",
        "tier": "disposable",
        "description": "Virtual environment (reinstall packages)"
    },
    "node_modules": {
        "label": "Node packages",
        "tier": "disposable",
        "description": "npm/pnpm dependencies across ~/.agents (npm install)"
    },
    "graphify_out": {
        "label": "Code graph cache",
        "tier": "costly",
        "description": "Knowledge graph (high rebuild time, frequent queries)"
    },
    "transcripts": {
        "label": "Agent transcripts",
        "tier": "irreplaceable",
        "description": "Chat histories in ~/.claude/projects"
    },
    "chroma": {
        "label": "Chroma embeddings",
        "tier": "costly",
        "description": "Vector DB (high recompute cost)"
    },
    "logs": {
        "label": "System logs",
        "tier": "disposable",
        "description": "Health, dispatch, and task logs (archivable)"
    },
    "sync_repo": {
        "label": "Code sync",
        "tier": "disposable",
        "description": "~/.claude-sync.git (can reclone)"
    },
    "worktrees_clones": {
        "label": "Agent worktrees",
        "tier": "costly",
        "description": "~/.claude/worktrees (high context loss)"
    },
    "worktrees_pipeline": {
        "label": "Pipeline worktrees",
        "tier": "costly",
        "description": "~/.agents-pipeline-worktrees (PRs in flight)"
    },
    "models_borrowed": {
        "label": "ML models (borrowed)",
        "tier": "costly",
        "description": "~/.ollama, ~/.cache/huggingface (embedded in internal disk measurements)"
    },
}


def read_ledger(path: Path | None = None) -> list[dict]:
    """Read all ledger entries (oldest first).
    Returns list of {device, date, timestamp, free_kb, total_kb, categories, marvin}.
    Skips malformed lines or entries without marvin data."""
    path = path or LEDGER_PATH
    entries = []
    if not path.exists():
        return entries
    try:
        for line in path.read_text().splitlines():
            if line.strip():
                try:
                    entry = json.loads(line)
                    # Only include entries with marvin data (and it must have parts)
                    if entry.get("marvin") and entry["marvin"].get("parts"):
                        entries.append(entry)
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


# Borrowed storage: shown apart (marvin.borrowed), never a MARVIN part. Older ledger entries filed it under parts.
BORROWED = {"models_borrowed"}


def _own_parts(parts: dict) -> dict:
    """MARVIN's own parts: each a KB number, or the "not measured (...)" reason the ledger wrote for it."""
    return {k: v for k, v in parts.items() if k not in BORROWED}


def totals(device_id: str | None = None, path: Path | None = None) -> dict[str, int]:
    """Latest MARVIN size breakdown by part for the device: {part: kb or "not measured (...)"}. Borrowed models are
    never in it. With no entry for the device, every part reads 0."""
    device_id = device_id or machine_profile.registry_id()
    path = path or LEDGER_PATH

    ledger = read_ledger(path)
    # Find the most recent entry for this device
    for entry in reversed(ledger):
        if entry.get("device") == device_id:
            return _own_parts(entry.get("marvin", {}).get("parts", {}))

    # No data for this device
    return {part: 0 for part in PART_INFO if part not in BORROWED}


def trend(device_id: str | None = None, days: int = 30, path: Path | None = None) -> list[dict]:
    """30-day trend data: gap-preserving per-day measurements.
    Returns [{"date": "2026-01-01", "parts": {part: kb}}, ...], gaps preserved for missing days."""
    device_id = device_id or machine_profile.registry_id()
    path = path or LEDGER_PATH

    ledger = read_ledger(path)
    mine = [r for r in ledger if r.get("device") == device_id]

    if not mine:
        return []

    # Build result with gap preservation
    result = []
    latest = mine[-1]
    start_date = _parse_date(latest.get("date") or "")
    if start_date is None:
        return []

    start_date = start_date - timedelta(days=days)
    for entry in mine:
        entry_date = _parse_date(entry.get("date") or "")
        if entry_date and entry_date >= start_date:
            parts = _own_parts(entry.get("marvin", {}).get("parts", {}))
            # A part that wasn't measured that day is a gap in its line (None), never a number; the reason rides along.
            result.append({
                "date": entry.get("date"),
                "parts": {k: (v if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
                          for k, v in parts.items()},
                "not_measured": {k: v for k, v in parts.items() if isinstance(v, str)},
            })

    return result


def part_folders(device_id: str | None = None, part: str = None, path: Path | None = None) -> dict[str, int]:
    """Drill-down: folders within a part for the latest entry (KB).
    Returns {folder_label: kb}."""
    device_id = device_id or machine_profile.registry_id()
    path = path or LEDGER_PATH

    ledger = read_ledger(path)
    # Find the most recent entry for this device
    for entry in reversed(ledger):
        if entry.get("device") == device_id:
            marvin = entry.get("marvin", {})
            folders = marvin.get("folders", {})
            if part:
                return folders.get(part, {})
            return folders

    return {}


def main(argv: list[str] | None = None) -> int:
    """CLI for the dashboard (electron/main/disk.js): prints JSON. `folders` with no --part gives every part's."""
    import argparse

    parser = argparse.ArgumentParser(description="MARVIN disk usage by part")
    parser.add_argument("--device", help="Device ID (default: registry_id())")
    parser.add_argument("--ledger", type=Path, help="Path to disk-ledger.jsonl")
    subparsers = parser.add_subparsers(dest="command", help="Sub-command")
    subparsers.add_parser("summary", help="Latest totals by part")
    trend_parser = subparsers.add_parser("trend", help="30-day trend (gap-preserving)")
    trend_parser.add_argument("--days", type=int, default=30)
    folders_parser = subparsers.add_parser("folders", help="Drill-down by part")
    folders_parser.add_argument("--part", help="Part name (default: every part)")

    args = parser.parse_args([] if argv is None else argv)
    ledger = args.ledger or LEDGER_PATH
    device = args.device or machine_profile.registry_id()

    if args.command == "trend":
        result = trend(device, args.days, ledger)
    elif args.command == "folders":
        result = part_folders(device, args.part, ledger)
    else:
        result = totals(device, ledger)
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
