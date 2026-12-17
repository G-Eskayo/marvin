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

# Track fallback reasons logged: set of names already logged in this process
_FALLBACK_LOGGED: set[str] = set()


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
    SSD temp directory, log the reason to stderr once per name, and still record it.

    Args:
        name: "pytest_basetemp" or "build_tmpdir"
        drive: cold_store.Drive instance (mocked in tests); if None, calls real cold_drive.check()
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
        mount = None
        if drive:
            status = drive.check()
            mount = getattr(drive, "root", None)
        else:
            # Call real cold_drive.check() and cold_store.drive_root() when drive=None
            try:
                import cold_drive
                result = cold_drive.check()
                if result:
                    status = result.get("severity", "unknown")
            except Exception:
                status = "unknown"
            try:
                import cold_store
                mount = cold_store.drive_root()
            except Exception:
                mount = None

        if status in ("green", "yellow") and mount:
            # Use the cold drive: create a directory on it
            build_cache_dir = Path(mount) / "build-cache"
            build_cache_dir.mkdir(parents=True, exist_ok=True)
            path = Path(tempfile.mkdtemp(dir=str(build_cache_dir), prefix=f"{name}-"))
            tier = "hdd"
        else:
            # Fallback to local SSD temp
            path = Path(tempfile.mkdtemp(prefix=f"marvin-{name}-"))
            tier = "ssd"
            if name not in _FALLBACK_LOGGED:
                reason = f"cold drive {status}"
                if status in ("green", "yellow") and not mount:
                    reason = "no mount point available"
                print(
                    f"[build_cache_root] {name}: {reason}, falling back to local SSD at {path}",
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


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(prog="build_cache_root.py", description="Get or create a temporary root directory")
    parser.add_argument("name", choices=list(TEMP_ROOT_DEFS.keys()), help="Temporary root name")
    args = parser.parse_args()
    path = temp_root(args.name, drive=None, catalog=None)
    print(path)
