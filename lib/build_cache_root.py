#!/usr/bin/env python3
"""Manage temporary root directories for pytest and build processes (marvin#1437, storage plan step 3).

Two build caches live on the cold drive when available:
- pytest_basetemp: disposable basetemp for pytest runs
- build_tmpdir: disposable TMPDIR for build/sandbox processes

Both are recorded in the locations catalog with kind="temp", replacement_cost="disposable",
and fall back to local SSD when the cold drive is unreachable or unhealthy.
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


def temp_root(
    name: str,
    drive: object | None = None,
    catalog: object | None = None,
) -> Path:
    """Return a path for a temporary root (pytest_basetemp or build_tmpdir).

    If the name has already been created this session, return the cached path.
    Otherwise, check if the cold drive is healthy ("green" or "yellow");
    if so, use it and record the location in the catalog.
    If the drive is unhealthy ("red" or unreachable), fall back to a fresh
    SSD temp directory, log the reason to stderr, and still record it.

    Args:
        name: "pytest_basetemp" or "build_tmpdir"
        drive: cold_store.Drive instance (mocked in tests)
        catalog: locations.Catalog instance (mocked in tests)

    Returns:
        Path to the temp root directory (exists on return)
    """
    if name in TEMP_ROOTS:
        return TEMP_ROOTS[name]

    if name not in TEMP_ROOT_DEFS:
        raise ValueError(f"unknown temp root: {name!r}")

    root_def = TEMP_ROOT_DEFS[name]

    # Check if already in the catalog (e.g., from a prior session)
    if catalog and catalog.get(f"temp:{name}"):
        path = None  # We'd need to look up the path; for now, treat as not cached
    else:
        path = None

    # If not found in catalog, create a new one
    if path is None:
        status = "unknown"
        if drive:
            status = drive.check()

        if status in ("green", "yellow"):
            # Use the cold drive: create a directory under its build-cache
            try:
                import cold_store
                drive_root = cold_store.drive_root()
                if drive_root and (drive_root / "build-cache").exists():
                    build_cache = drive_root / "build-cache"
                    # Create a unique temp directory under build-cache
                    hex_suffix = tempfile.gettempprefix().split('-')[-1] if '-' in tempfile.gettempprefix() else 'tmp'
                    unique_name = f"marvin-{name}-{hex_suffix}"
                    path = build_cache / unique_name
                    path.mkdir(parents=True, exist_ok=True)
                    tier = "hdd"
                else:
                    # Fallback if drive_root is not available or build-cache doesn't exist
                    raise ValueError("drive_root not available or build-cache missing")
            except Exception as e:
                # Fallback to SSD if anything goes wrong with the drive
                print(
                    f"[build_cache_root] {name}: could not use cold drive ({e}), falling back to local SSD",
                    file=sys.stderr,
                )
                path = Path(tempfile.mkdtemp(prefix=f"marvin-{name}-"))
                tier = "ssd"
        else:
            # Fallback to local SSD temp
            path = Path(tempfile.mkdtemp(prefix=f"marvin-{name}-"))
            tier = "ssd"
            if status not in ("green", "yellow"):
                print(
                    f"[build_cache_root] {name}: cold drive {status}, falling back to local SSD at {path}",
                    file=sys.stderr,
                )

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
