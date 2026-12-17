#!/usr/bin/env python3
"""Manage temporary root directories for pytest and build processes (marvin#1437, storage plan step 3).

Two build caches live on the cold drive when available:
- pytest_basetemp: disposable basetemp for pytest runs
- build_tmpdir: disposable TMPDIR for build/sandbox processes

Both are recorded in the locations catalog with kind="temp", replacement_cost="disposable",
and fall back to a stable per-name SSD directory when the cold drive is unavailable or unhealthy.
"""
from __future__ import annotations
import os
import sys
import tempfile
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent

# Root definitions: each has kind, replacement_cost, and other metadata
TEMP_ROOT_DEFS = {
    "pytest_basetemp": {
        "kind": "temp",
        "replacement_cost": "disposable",
    },
    "build_tmpdir": {
        "kind": "temp",
        "replacement_cost": "disposable",
    },
}

# Cache for already-created temp roots: {name: Path}
TEMP_ROOTS: dict[str, Path] = {}

# Track fallback reasons to log each once per process
_FALLBACK_LOGGED: set[str] = set()


def temp_root(
    name: str,
    drive: object | None = None,
    catalog: object | None = None,
) -> Path:
    """Return a path for a temporary root (pytest_basetemp or build_tmpdir).

    If the name has already been created this session, return the cached path.
    Otherwise, check if the cold drive is healthy via cold_drive.check();
    if status is "green" or "yellow", use the cold drive at <mount>/build-cache/<name>/
    and record the location in the catalog.
    If the drive is unhealthy or unreachable, fall back to a stable per-name
    SSD directory, log the reason to stderr once per process, and record it.

    Args:
        name: "pytest_basetemp" or "build_tmpdir"
        drive: unused; kept for backward compatibility with tests
        catalog: locations.Catalog instance (mocked in tests)

    Returns:
        Path to the temp root directory (exists on return)
    """
    if name in TEMP_ROOTS:
        return TEMP_ROOTS[name]

    if name not in TEMP_ROOT_DEFS:
        raise ValueError(f"unknown temp root: {name!r}")

    root_def = TEMP_ROOT_DEFS[name]

    # Try to get the cold drive mount point and health status
    try:
        import cold_store
        import cold_drive

        drive_mount = cold_store.drive_root()
        health_result = cold_drive.check()
    except Exception:
        drive_mount = None
        health_result = None

    # Determine tier and path
    severity = None
    tier = "ssd"
    path = None

    if drive_mount and health_result:
        severity = health_result.get("severity")
        if severity in ("green", "yellow"):
            # Use the cold drive
            build_cache_dir = Path(drive_mount) / "build-cache"
            if build_cache_dir.is_dir():
                path = build_cache_dir / name
                path.mkdir(parents=True, exist_ok=True)
                tier = "hdd"

    # Fall back to stable per-name SSD directory if needed
    if path is None:
        ssd_root = Path(tempfile.gettempdir()) / f"marvin-{name}-stable"
        path = ssd_root
        path.mkdir(parents=True, exist_ok=True)
        tier = "ssd"

        # Log the fallback reason once per process
        if name not in _FALLBACK_LOGGED:
            reason = f"cold drive {severity}" if severity else "cold drive unavailable"
            print(
                f"[build_cache_root] {name}: {reason}, using stable SSD temp at {path}",
                file=sys.stderr,
            )
            _FALLBACK_LOGGED.add(name)

    # Record in the catalog if provided
    if catalog:
        rec = {
            "id": f"temp:{name}",
            "kind": root_def["kind"],
            "replacement_cost": root_def["replacement_cost"],
            "tier": tier,
            "size_raw": None,
            "pinned": False,
            "use_count": 0,
        }
        # Add other required fields with None/defaults
        for field in ["project", "ticket", "machine", "location", "origin", "form",
                     "size_stored", "checksum", "source_of_truth", "last_used",
                     "next_needed", "stored_at", "verified_at"]:
            if field not in rec:
                rec[field] = None
        catalog.put(rec)

    TEMP_ROOTS[name] = path
    return path
