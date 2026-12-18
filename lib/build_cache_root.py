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
    mount: Path | None = None,
) -> Path:
    """Return a path for a temporary root (pytest_basetemp or build_tmpdir).

    If the name has already been created this session, return the cached path.
    Otherwise, check if the cold drive is healthy ("green" or "yellow");
    if so, use it and record the location in the catalog.
    If the drive is unhealthy ("red" or unreachable), fall back to a fresh
    SSD temp directory, log the reason to stderr, and still record it.

    When mount, drive, and catalog are all None, resolve real defaults:
    - drive health from cold_drive.check()
    - mount from cold_store.drive_root()
    - catalog from locations.Catalog(locations.default_path(...))
    Only log fallback reasons to stderr when a configured drive is actually unhealthy.

    Args:
        name: "pytest_basetemp" or "build_tmpdir"
        drive: cold_store.Drive instance (mocked in tests); None to use real
        catalog: locations.Catalog instance (mocked in tests); None to use real
        mount: Path to mount for the cold drive (mocked in tests); None to use real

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
        configured_drive_unhealthy = False

        # Resolve real defaults if not provided (when all three are None)
        if drive is None and mount is None and catalog is None:
            try:
                import cold_drive
                import cold_store
                import locations
                drive = cold_drive.check()
                status = drive
                if status not in ("green", "yellow"):
                    configured_drive_unhealthy = True
                try:
                    mount = cold_store.drive_root()
                except Exception:
                    mount = None
                try:
                    machine_id = None
                    import machine_profile
                    machine_id = machine_profile.registry_id()
                    catalog = locations.Catalog(locations.default_path(machine_id))
                except Exception:
                    catalog = None
            except Exception:
                pass
        elif drive is not None:
            status = drive.check()

        if status in ("green", "yellow") and mount is not None:
            # Use the cold drive: create a directory on it
            build_cache_dir = mount / "build-cache"
            build_cache_dir.mkdir(parents=True, exist_ok=True)
            path = Path(tempfile.mkdtemp(prefix=f"marvin-{name}-", dir=str(build_cache_dir)))
            tier = "hdd"
        else:
            # Fallback to local SSD temp
            path = Path(tempfile.mkdtemp(prefix=f"marvin-{name}-"))
            tier = "ssd"
            # Only log fallback reason when a configured drive is actually unhealthy
            if configured_drive_unhealthy:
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


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Get the temp root path for a given name")
    parser.add_argument("command", choices=["root"], help="Command to run")
    parser.add_argument("name", help="Temp root name (e.g., 'build_tmpdir')")
    args = parser.parse_args()

    if args.command == "root":
        try:
            path = temp_root(args.name)
            print(str(path))
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)
