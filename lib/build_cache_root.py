#!/usr/bin/env python3
"""Route build/cache directories from SSD to cold drive to free up space on the Mini.

Decides whether caches (npm, pip, Xcode, etc.) and build temps should live on the SSD
(default) or on the cold drive (when eligible and fast enough). Part of storage plan
marvin#1485: routing by role (ADR 0071 / plan M1–M5).

Each `root_for()` call returns a usable directory path, creates it if needed, writes a
catalog row, and logs any fallback. The decision factors are:
- Drive connected, unlocked, and owned by this machine (via cold_store.drive_root()).
- Enough free space on the drive (100 GB floor, same as the mover's).
- For "cache" kind: a 10%-slower gate (HDD caches go to SSD to avoid slowdown).
- For "temp" kind: no gate (always prefer drive when eligible, since temps are transient).

Benchmark result is cached in ~/.claude/storage/build-cache-benchmark.json, keyed by
drive UUID and an age; a changed UUID or entry older than 7 days forces a re-measure.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cold_store
import disk_ledger
import locations


BENCHMARK_CACHE_PATH = Path.home() / ".claude" / "storage" / "build-cache-benchmark.json"
BENCHMARK_SIZE_MB = 32
BENCHMARK_SAMPLE_S = 10  # write for up to 10 seconds to measure throughput
BENCHMARK_CACHE_AGE_DAYS = 7
BENCHMARK_SLOWNESS_THRESHOLD = 0.10  # HDD >10% slower than SSD = use SSD for caches


def _benchmark_write(root: Path, size_mb: int) -> tuple[float, int]:
    """Write up to size_mb of data to root, return (seconds elapsed, bytes written).

    Calls flush() and fsync() to measure actual drive throughput, not page-cache speed.
    Returns early if the 10s sample window is exhausted; the caller should use the
    actual bytes written to compute throughput, not the size_mb target.
    """
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".build-cache-benchmark"
    sample = os.urandom(1024 * 1024)  # 1 MiB chunks
    written_bytes = 0
    start = time.time()

    try:
        with open(path, "wb") as f:
            while written_bytes < size_mb * 1024 * 1024:
                f.write(sample)
                written_bytes += len(sample)
                f.flush()
                os.fsync(f.fileno())
                if time.time() - start > BENCHMARK_SAMPLE_S:
                    break
    finally:
        path.unlink(missing_ok=True)

    return time.time() - start, written_bytes


def _benchmark_ok(hdd_root: Path, ssd_root: Path, say: Callable[[str], None] | None = None) -> bool:
    """Is the HDD fast enough for hot caches? Returns True if within 10% of SSD speed, False otherwise.

    Result is cached in BENCHMARK_CACHE_PATH, keyed by drive UUID and age. Returns the cached
    verdict if the drive UUID hasn't changed and the entry is fresh (< 7 days old).
    """
    say = say or (lambda m: print(m, file=sys.stderr, flush=True))

    # Retrieve current drive UUID (consistent across cache check and storage)
    try:
        import cold_drive
        cfg = cold_drive.load_config() or {}
        uuid_now = ((cfg.get("cold") or {}).get("uuid") or "").strip()
    except Exception:
        uuid_now = ""

    # Try to load and validate cache
    if BENCHMARK_CACHE_PATH.exists():
        try:
            cache = json.loads(BENCHMARK_CACHE_PATH.read_text())
            if isinstance(cache, dict):
                # Check age
                stored_at = cache.get("timestamp", 0)
                age_days = (time.time() - stored_at) / 86400
                if age_days < BENCHMARK_CACHE_AGE_DAYS:
                    # Check UUID matches (handle both "unknown" and "")
                    cached_uuid = cache.get("uuid", "").strip()
                    if uuid_now == cached_uuid:
                        return cache.get("verdict", True)
        except (ValueError, OSError, KeyError):
            pass

    # Measure: 32 MiB write to each, compare throughput
    say("benchmarking drive throughput for cache routing...")
    try:
        hdd_time, hdd_bytes = _benchmark_write(hdd_root, BENCHMARK_SIZE_MB)
        ssd_time, ssd_bytes = _benchmark_write(ssd_root, BENCHMARK_SIZE_MB)

        if ssd_time <= 0 or hdd_time <= 0 or hdd_bytes <= 0 or ssd_bytes <= 0:
            say("benchmark inconclusive (zero time/bytes); keeping caches on SSD")
            return False

        hdd_throughput = hdd_bytes / (1024 * 1024) / hdd_time  # MiB/s
        ssd_throughput = ssd_bytes / (1024 * 1024) / ssd_time  # MiB/s
        slowness = 1.0 - (hdd_throughput / ssd_throughput if ssd_throughput > 0 else 0)

        say(
            f"drive: {hdd_throughput:.1f} MiB/s, ssd: {ssd_throughput:.1f} MiB/s "
            f"(drive {slowness*100:.0f}% slower)"
        )
        verdict = slowness <= BENCHMARK_SLOWNESS_THRESHOLD
    except (OSError, IOError) as e:
        say(f"benchmark failed ({e}); using SSD for caches")
        verdict = False

    # Cache the result (use the same UUID we checked against)
    try:
        BENCHMARK_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        BENCHMARK_CACHE_PATH.write_text(
            json.dumps({"uuid": uuid_now, "timestamp": time.time(), "verdict": verdict})
        )
    except (OSError, ValueError):
        pass  # cache write failure is not critical

    return verdict


def root_for(
    name: str,
    kind: str,
    ssd_default: Path,
    *,
    replacement_cost: str = "disposable",
    say: Callable[[str], None] | None = None,
    drive: cold_store.Drive | None = None,
) -> Path:
    """Route a cache or temp directory to the drive (if eligible) or SSD (default).

    Args:
        name: identifier for this cache (e.g., "npm-cache", "pytest-basetemp")
        kind: "temp" (always prefer drive) or "cache" (gated by benchmark)
        ssd_default: fallback path on SSD when drive isn't eligible
        replacement_cost: how hard to get this back if deleted (ADR 0065: "disposable", "costly", etc.)
        say: callback for status messages (default: print to stderr)
        drive: Drive instance for catalog write (optional; default_drive() used if None and eligible)

    Returns:
        A usable directory path (created with mkdir(parents=True, exist_ok=True)).
        Writes a catalog row (routed kind) and logs any fallback via say().

    Raises:
        ValueError: if kind not in ("temp", "cache") or name is empty.
    """
    if kind not in ("temp", "cache"):
        raise ValueError(f"kind must be 'temp' or 'cache', not {kind!r}")
    if not name or not name.strip():
        raise ValueError("name cannot be empty")

    say = say or (lambda m: print(m, file=sys.stderr, flush=True))
    ssd_default = Path(ssd_default)

    # Check if drive is eligible
    if drive is None:
        drive_root = cold_store.drive_root()
    else:
        drive_root = drive.root

    if drive_root is None:
        # Drive not available; use SSD default
        ssd_default.mkdir(parents=True, exist_ok=True)
        say(f"[build-cache] drive unavailable; using SSD for {name}")
        return ssd_default

    # Check free space
    free_func = drive.free if drive is not None else cold_store.free_bytes
    if free_func(drive_root) < cold_store.DRIVE_FLOOR_BYTES:
        ssd_default.mkdir(parents=True, exist_ok=True)
        say(f"[build-cache] drive too full; using SSD for {name}")
        return ssd_default

    # For cache kind, check benchmark gate
    if kind == "cache":
        try:
            if not _benchmark_ok(drive_root, ssd_default, say=say):
                ssd_default.mkdir(parents=True, exist_ok=True)
                say(f"[build-cache] drive too slow for hot cache; using SSD for {name}")
                return ssd_default
        except Exception as e:
            say(f"[build-cache] benchmark failed ({e}); falling back to SSD for {name}")
            ssd_default.mkdir(parents=True, exist_ok=True)
            return ssd_default

    # Drive is eligible; use it
    catalog_id = f"build-{kind}-{name}"
    routed_path = drive_root / "build-cache" / name

    # Only add UUID suffix for temp kind (which are transient).
    # Cache kinds need a stable path so caching actually works.
    if kind == "temp":
        suffix = uuid.uuid4().hex[:8]
        routed_path = routed_path.parent / f"{routed_path.name}-{suffix}"

    try:
        routed_path.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError) as e:
        say(f"[build-cache] couldn't create routed path ({e}); using SSD for {name}")
        ssd_default.mkdir(parents=True, exist_ok=True)
        return ssd_default

    # Write catalog row
    catalog_written = False
    try:
        if drive is None:
            try:
                drive = cold_store.default_drive()
            except cold_store.ColdError:
                # Drive not fully available for catalog; still use the path
                pass

        if drive is not None:
            size_kb = disk_ledger.du_kb(routed_path)
            size_raw = size_kb * 1024 if isinstance(size_kb, int) else 0

            rec = {
                "id": catalog_id,
                "kind": f"build-{kind}",
                "project": None,
                "ticket": None,
                "tier": "hdd",
                "machine": drive.machine,
                "location": str(routed_path),
                "origin": f"build-cache-root ({kind})",
                "form": "live",
                "size_raw": size_raw,
                "size_stored": size_raw,
                "checksum": None,
                "replacement_cost": replacement_cost,
                "source_of_truth": "this-machine",
                "last_used": datetime.now(timezone.utc).isoformat(),
                "use_count": 1,
                "next_needed": None,
                "pinned": False,
                "stored_at": datetime.now(timezone.utc).isoformat(),
                "verified_at": None,
            }

            try:
                drive.catalog.put(rec)
                catalog_written = True
                # Also mirror to the drive's own copy, if it's writable
                try:
                    drive.drive_catalog.put(rec)
                except Exception:
                    pass  # drive's own copy not writable, that's OK
            except Exception as e:
                say(f"[build-cache] couldn't write catalog ({e}); continuing with routed path")
    except Exception as e:
        say(f"[build-cache] catalog error ({e}); using routed path anyway")

    return routed_path


def current_path(name: str) -> Path | None:
    """Look up where a cache currently lives (from the catalog).

    Used by disk_trim so the low-disk trim looks at wherever the cache actually is,
    not a hardcoded SSD path.

    Args:
        name: identifier for this cache (e.g., "npm-cache", "pytest-basetemp")

    Returns:
        Path to the cache's current location, or None if no catalog row exists.
    """
    # Try multiple patterns for the catalog ID (cache, temp, etc.)
    for kind in ("cache", "temp"):
        catalog_id = f"build-{kind}-{name}"
        try:
            # Try the local machine's catalog first
            sys.path.insert(0, str(HERE))
            import machine_profile

            cat_path = locations.default_path(machine_profile.registry_id())
            cat = locations.Catalog(cat_path)
            rec = cat.get(catalog_id)
            if rec:
                location = rec.get("location")
                if location:
                    return Path(location)
        except Exception:
            pass

    return None
