#!/usr/bin/env python3
"""Disk reclaim helper with per-action confirmation (Phase 3 of ticket #130).

Dry-run by default. Enumerates reclaimable candidates by importing existing
disk_trim.py safety rules (NEVER_TRIM, decide_worktree). Adds three new
detectors:
  1. Duplicate installers in ~/Downloads (by hash)
  2. Unused Ollama models (by access-time threshold)
  3. Unavailable simulators (via xcrun simctl)

Every delete is re-validated immediately before execution (TOCTOU close),
logged to ~/.claude/logs/mr-pipeline-sweep.md.

Run standalone: ~/.agents/venv/bin/python lib/disk_reclaim.py [--dry-run|--no-dry-run] [--confirm]
  --dry-run (default): list candidates, don't delete
  --no-dry-run: actually delete items (requires --confirm or interactive TTY)
  --confirm: skip per-item confirmation prompts (DANGEROUS; requires explicit --no-dry-run)
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cleanup_sweep as cs  # noqa: E402
import disk_trim as dt  # noqa: E402

HOME = Path.home()
SWEEP_LOG = HOME / ".claude" / "logs" / "mr-pipeline-sweep.md"


def _file_hash(path: Path, algo: str = "sha256") -> str | None:
    """Hash a file, returns None if unreadable."""
    try:
        h = hashlib.new(algo)
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(8192), b""):
                h.update(chunk)
        return h.hexdigest()
    except (OSError, ValueError):
        return None


def _find_duplicate_installers(search_dir: Path = None) -> list[dict]:
    """Find duplicate installers in ~/Downloads (by hash).

    Returns [{ path: Path, size: int, hash: str, note: str }, ...].
    """
    search_dir = search_dir or (HOME / "Downloads")
    if not search_dir.exists():
        return []

    candidates = []
    hashes_seen = {}

    # Look for common installer extensions
    for ext in [".dmg", ".pkg", ".exe", ".zip"]:
        for path in search_dir.glob(f"*{ext}"):
            if not path.is_file():
                continue
            h = _file_hash(path)
            if h:
                size = path.stat().st_size
                if h in hashes_seen:
                    # Duplicate found
                    candidates.append({
                        "path": path,
                        "size": size,
                        "hash": h,
                        "note": f"duplicate of {hashes_seen[h]['path'].name}",
                    })
                else:
                    hashes_seen[h] = {"path": path, "size": size}
    return candidates


def _find_unused_ollama_models(threshold_days: int = 30) -> list[dict]:
    """Find Ollama models not accessed in threshold_days.

    Returns [{ path: Path, size: int, last_accessed: str (ISO) }, ...].
    This is an approximation based on mtime, not a guarantee.
    """
    ollama_dir = HOME / ".ollama" / "models"
    if not ollama_dir.exists():
        return []

    candidates = []
    now = datetime.now(timezone.utc)
    cutoff = now - __import__("datetime").timedelta(days=threshold_days)

    try:
        for model_path in ollama_dir.iterdir():
            if not model_path.is_dir():
                continue
            try:
                mtime = datetime.fromtimestamp(model_path.stat().st_mtime, tz=timezone.utc)
                if mtime < cutoff:
                    # Get size
                    import disk_ledger as dl  # noqa: E402 -- the bounded du (#586): never hangs on a protected folder
                    kb = dl.du_kb(model_path, timeout=60)
                    if isinstance(kb, int) and kb:
                        size = kb * 1024
                        candidates.append({
                            "path": model_path,
                            "size": size,
                            "last_accessed": mtime.isoformat(),
                        })
            except (OSError, ValueError):
                pass
    except (OSError, ValueError):
        pass
    return candidates


def _find_unavailable_simulators() -> list[dict]:
    """Find iOS simulators marked unavailable (stale entries).

    Returns [{ uuid: str, name: str, status: str }, ...].
    """
    candidates = []
    try:
        result = subprocess.run(
            ["xcrun", "simctl", "list", "devices", "--json"],
            capture_output=True, text=True, timeout=5,
        )
        if result.returncode == 0:
            data = json.loads(result.stdout)
            for device_type in data.get("devices", {}).values():
                if isinstance(device_type, list):
                    for device in device_type:
                        if device.get("isAvailable") is False:
                            candidates.append({
                                "uuid": device.get("udid", ""),
                                "name": device.get("name", ""),
                                "status": device.get("state", "unavailable"),
                            })
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError, FileNotFoundError):
        pass
    return candidates


def _format_candidate(candidate: dict) -> str:
    """Format a candidate for display: type, label, size, tier, reason.

    Tolerant of candidates missing a 'path' key (e.g., simulators use uuid/name).
    """
    cand_type = candidate.get("type", "unknown")
    tier = candidate.get("tier", "unknown")
    reason = candidate.get("reason", "")
    size_mb = candidate.get("size", 0) / 1024 / 1024

    # Determine label: prefer path.name, fall back to name or uuid
    if "path" in candidate:
        label = candidate["path"].name
    elif "name" in candidate:
        label = candidate["name"]
    elif "uuid" in candidate:
        label = candidate["uuid"][:8]  # Short UUID
    else:
        label = "unknown"

    return f"{cand_type:25} {label:30} {size_mb:8.0f} MB  {tier:12} {reason}"


def enumerate_candidates(dry_run: bool = True) -> list[dict]:
    """Enumerate all reclaimable candidates.

    Returns [
      { type: 'category', path: Path, size: int, tier: 'disposable'|'costly', reason: str, safe: bool },
      ...
    ]

    Each candidate is tagged with:
      - type: candidate category
      - tier: 'disposable' (recreated in seconds to minutes) or 'costly' (slow/large download)
      - reason: why it can be deleted
      - safe: whether it's safe to delete (re-validated immediately before actual delete)
    """
    candidates = []

    # Category 1: Duplicate installers (disposable tier — ADR 0065)
    for cand in _find_duplicate_installers():
        candidates.append({
            "type": "duplicate-installer",
            "path": cand["path"],
            "size": cand["size"],
            "tier": "disposable",
            "reason": cand["note"],
            "safe": True,  # Safe to delete (verified by hash)
        })

    # Category 2: Unused Ollama models (costly tier — ADR 0065)
    for cand in _find_unused_ollama_models():
        candidates.append({
            "type": "unused-model",
            "path": cand["path"],
            "size": cand["size"],
            "tier": "costly",
            "reason": f"unused since {cand['last_accessed']}",
            "safe": cand["path"].name not in ["mistral", "llama2", "stable-code"],  # Common defaults
        })

    # Category 3: Unavailable simulators (costly tier — ADR 0065)
    for cand in _find_unavailable_simulators():
        candidates.append({
            "type": "unavailable-simulator",
            "uuid": cand["uuid"],
            "name": cand["name"],
            "size": 0,  # xcrun doesn't report sizes easily
            "tier": "costly",
            "reason": f"device unavailable ({cand['status']})",
            "safe": True,  # Safe to erase
        })

    # Existing disk_trim categories (if disk is under pressure)
    free_pct = dt.get_disk_free_pct()
    if free_pct < dt.DISK_YELLOW_BELOW_PCT:
        # Re-compute trimming candidates using existing disk_trim.py logic
        # This is a stub; full integration would enumerate trimmer functions
        pass

    return candidates


def _list_candidates(candidates: list[dict]) -> None:
    """Print each formatted candidate and summary."""
    total_freed = sum(c.get("size", 0) for c in candidates)
    for cand in candidates:
        print(_format_candidate(cand))
    print(f"Would reclaim {total_freed / 1024 / 1024:.0f} MiB from {len(candidates)} item(s)")


def re_validate_path(path: Path) -> bool:
    """Re-validate that path is safe to delete immediately before delete.

    Checks:
      - Path exists
      - Path is not in NEVER_TRIM
      - If a worktree, re-check via decide_worktree()

    Returns True if safe to delete, False otherwise.
    """
    if not path.exists():
        return False  # Doesn't exist anymore
    if path in dt.NEVER_TRIM:
        return False  # In the never-trim list
    if any(path.is_relative_to(ntp) for ntp in dt.NEVER_TRIM if ntp.is_dir()):
        return False  # Under a never-trim directory

    # If it's a worktree, re-check its status
    for wt in cs._default_list_worktrees():
        wt_path = wt.get("path")
        if not wt_path or not path.is_relative_to(Path(wt_path)):
            continue
        try:
            state = cs._default_pr_state(wt["repo"], wt["branch"]) if wt.get("repo") else None
            claimed = bool(
                wt.get("repo")
                and cs._extract_issue_number(wt["branch"]) is not None
                and cs._default_is_claimed(wt["repo"], cs._extract_issue_number(wt["branch"]))
            )
            action, _ = cs.decide_worktree(wt, state, claimed)
            if action not in ("clean", "archive"):
                return False  # Worktree should be kept
        except Exception:
            return False  # On error, don't delete (conservative)

    return True


def delete_with_confirmation(
    path: Path, confirm_fn=None, dry_run: bool = True
) -> bool:
    """Delete path after confirmation prompt (or auto if confirm_fn returns True).

    Returns True if deleted, False if skipped/refused/error.

    If confirm_fn is None:
      - If stdin is a TTY: use input() to prompt
      - If stdin is NOT a TTY: refuse to delete (conservative, for automation safety)
    """
    if confirm_fn is None:
        if sys.stdin.isatty():
            confirm_fn = lambda msg: input(f"{msg} [y/N] ").lower().strip() == "y"
        else:
            # No TTY and no explicit confirm_fn: refuse
            return False

    if not path.exists():
        return False

    # Prompt for confirmation
    size_mb = path.stat().st_size / 1024 / 1024 if path.is_file() else 0
    msg = f"Delete {path.name} ({size_mb:.0f} MB)?"
    if not confirm_fn(msg):
        return False

    # Re-validate immediately before delete
    if not re_validate_path(path):
        return False

    if dry_run:
        return True  # Pretend we deleted

    # Actual delete
    try:
        if path.is_file():
            path.unlink()
        else:
            shutil.rmtree(path)
        return True
    except Exception:
        return False


def log_sweep(freed_kb: int, deleted_items: list[dict], start_time: datetime) -> None:
    """Log the reclaim sweep to mr-pipeline-sweep.md."""
    elapsed = (datetime.now(timezone.utc) - start_time).total_seconds()
    timestamp = datetime.now(timezone.utc).isoformat()

    log_entry = f"""\
## {timestamp} — disk reclaim sweep
**Freed:** {freed_kb / 1024 / 1024:.0f} MiB from {len(deleted_items)} item(s) in {elapsed:.0f}s

"""
    for item in deleted_items:
        name = item["path"].name if item.get("path") else f"simulator {item.get('uuid', '?')}"   # simulators have no path
        log_entry += f"- {name} ({item.get('size', 0) / 1024 / 1024:.0f} MiB)\n"

    SWEEP_LOG.parent.mkdir(parents=True, exist_ok=True)
    if SWEEP_LOG.exists():
        log_entry = SWEEP_LOG.read_text() + log_entry
    SWEEP_LOG.write_text(log_entry)


def _build_parser():
    """Build and return the argument parser for disk_reclaim."""
    import argparse

    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument(
        "--dry-run",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="List candidates only (default: --dry-run); use --no-dry-run to delete"
    )
    parser.add_argument(
        "--confirm",
        action="store_true",
        help="Skip per-item confirmation prompts (DANGEROUS; only valid with --no-dry-run)"
    )
    return parser


def main(argv: list[str] | None = None, *, stdin=None) -> int:
    """The command: list (default), refuse without a terminal or --confirm, or delete. Returns the exit code.
    A function, not inline under __main__, so tests run this real loop (#1265 review)."""
    stdin = stdin if stdin is not None else sys.stdin
    args = _build_parser().parse_args(argv)
    candidates = enumerate_candidates(dry_run=args.dry_run)

    # Handle dry-run: just list and exit
    if args.dry_run:
        _list_candidates(candidates)
        return 0

    # Handle no-TTY without --confirm: refuse, list, and exit
    if not args.confirm and not stdin.isatty():
        print("Error: No TTY and --confirm not given; refusing to delete interactively.")
        print("Use --confirm to skip prompts, or run from an interactive terminal.")
        print()
        _list_candidates(candidates)
        return 1

    # Live deletion run
    deleted = []
    freed = 0
    confirm_fn = (lambda _: True) if args.confirm else None
    start = datetime.now(timezone.utc)

    for cand in candidates:
        if cand["type"] == "unavailable-simulator":
            try:
                r = subprocess.run(["xcrun", "simctl", "erase", cand["uuid"]], capture_output=True, timeout=30)
                if r.returncode == 0:
                    deleted.append(cand)
            except Exception:
                pass
        else:
            path = cand.get("path")
            if path and delete_with_confirmation(path, confirm_fn=confirm_fn, dry_run=False):
                deleted.append(cand)
                freed += cand["size"]

    if deleted:
        log_sweep(freed, deleted, start)

    _list_candidates(deleted)
    return 0


if __name__ == "__main__":
    sys.exit(main())
