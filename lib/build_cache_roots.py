#!/usr/bin/env python3
"""Build cache root resolution for HDD/SSD placement (marvin#1455). Routes pytest temp, pip cache,
Hugging Face cache, and other build artifacts to a cold drive (USB volume) when safe, falling back to
SSD with a logged reason if the drive is unavailable, too slow, or below the free-space floor.

Reuses cold_store.drive_root() (checks mount + lock + config), locations.Catalog (generic records),
and cleanup_sweep's basetemp patterns. Speed measurements cached daily per drive UUID so repeated
builds don't re-probe. TCC restrictions (npm, Xcode don't have drive access) are respected and
recorded in the catalog as "tier=ssd" with a source_of_truth note.

Usage: resolve(name, kind, default_ssd_path, replacement_cost, source_of_truth, needs_tcc=False)
       returns (Path, dict-of-notes) — the path to use, and what fell back or why the drive was chosen.
       Never raises; always returns a usable path, with reasons logged to stderr.
"""
from __future__ import annotations
import hashlib
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
DRIVE_FLOOR_BYTES = 20 * 10**9  # min free space to use the drive (20 GB), matches the pipeline floor
SPEED_CHECK_CACHE = Path.home() / ".agents" / "var" / "build-cache" / "speed-check.json"
SPEED_CHECK_RECHECK_S = 86400  # 24 hours
SPEED_CHECK_PROBE_SIZE_MB = 100
SPEED_CHECK_SLOWER_THRESHOLD = 10.0  # 10% slower keeps caches on SSD

logger = logging.getLogger(__name__)


def _log(msg: str, level: str = "info") -> None:
    """Log to stderr in the same format as other MARVIN tools."""
    getattr(logger, level)(msg)
    print(f"[build_cache_roots] {msg}", file=sys.stderr, flush=True)


def _drive_root_safe() -> Path | None:
    """Call cold_store.drive_root() safely, catching any exception and returning None."""
    try:
        import cold_store
        return cold_store.drive_root()
    except Exception as e:  # noqa: BLE001
        _log(f"cold_store.drive_root() failed ({e}), using SSD defaults", "debug")
        return None


def _free_bytes(path: Path) -> int | None:
    """Free bytes at path, None if unreachable."""
    try:
        st = os.statvfs(str(path))
        return st.f_bavail * st.f_frsize
    except OSError:
        return None


def _probe_write_speed(target_dir: Path, size_mb: int = SPEED_CHECK_PROBE_SIZE_MB) -> float | None:
    """Write time (seconds) for a ~size_mb file to target_dir, None if the write fails. Used to detect
    slow HDD vs fast SSD; a one-off per drive UUID, cached in SPEED_CHECK_CACHE."""
    try:
        target_dir.mkdir(parents=True, exist_ok=True)
    except (OSError, IOError):
        return None
    probe_file = target_dir / ".speed-check.tmp"
    try:
        data = b"x" * (size_mb * 2**20)
        start = time.time()
        with open(probe_file, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        elapsed = time.time() - start
        probe_file.unlink(missing_ok=True)
        return elapsed
    except (OSError, IOError):
        probe_file.unlink(missing_ok=True)
        return None


def _get_drive_uuid(drive_root: Path) -> str | None:
    """The cold drive's UUID for this machine, or None if config is missing/broken."""
    try:
        import cold_drive
        cfg = cold_drive.load_config() or {}
        return (cfg.get("cold") or {}).get("uuid")
    except Exception:  # noqa: BLE001
        return None


def measure_hdd_vs_ssd_write_speed(drive_root: Path, ssd_root: Path | None = None) -> dict:
    """Measure write throughput on the drive and SSD; cache the result by drive UUID. Returns:
    {"ssd_write_time_s": float, "hdd_write_time_s": float, "hdd_slower_pct": float, "measured_at": str}.
    If a measurement fails or is cached, returns the cached result or None values."""
    uuid = _get_drive_uuid(drive_root)
    if not uuid:
        return {"ssd_write_time_s": None, "hdd_write_time_s": None, "hdd_slower_pct": None, "measured_at": None}

    try:
        SPEED_CHECK_CACHE.parent.mkdir(parents=True, exist_ok=True)
    except (OSError, IOError):
        pass
    cached = None
    try:
        with open(SPEED_CHECK_CACHE) as f:
            cached = json.load(f)
        if cached.get("uuid") == uuid and cached.get("measured_at"):
            measured_at = datetime.fromisoformat(cached["measured_at"])
            age_s = (datetime.now(timezone.utc) - measured_at.replace(tzinfo=timezone.utc)).total_seconds()
            if age_s < SPEED_CHECK_RECHECK_S:
                _log(f"using cached speed check ({age_s:.0f}s old)", "debug")
                return {k: cached.get(k) for k in ("ssd_write_time_s", "hdd_write_time_s", "hdd_slower_pct", "measured_at")}
    except (FileNotFoundError, json.JSONDecodeError, ValueError, KeyError, AttributeError):
        pass

    ssd = ssd_root or Path.home() / ".cache"
    hdd_time = _probe_write_speed(drive_root)
    ssd_time = _probe_write_speed(ssd)

    result = {
        "uuid": uuid,
        "ssd_write_time_s": ssd_time,
        "hdd_write_time_s": hdd_time,
        "hdd_slower_pct": None,
        "measured_at": datetime.now(timezone.utc).isoformat() if hdd_time is not None and ssd_time is not None else None,
    }
    if hdd_time is not None and ssd_time is not None and ssd_time > 0:
        slower_pct = ((hdd_time - ssd_time) / ssd_time) * 100 if hdd_time > ssd_time else -abs((ssd_time - hdd_time) / ssd_time) * 100
        result["hdd_slower_pct"] = slower_pct

    try:
        with open(SPEED_CHECK_CACHE, "w") as f:
            json.dump(result, f)
    except (OSError, IOError):
        pass

    return {k: result.get(k) for k in ("ssd_write_time_s", "hdd_write_time_s", "hdd_slower_pct", "measured_at")}


@dataclass
class ResolvedRoot:
    path: Path
    tier: str  # "ssd" or "hdd"
    location: str  # human-readable: "cold drive" or "SSD (default)"
    reason: str  # why this tier was chosen
    source_of_truth: str  # why/where this came from
    needs_tcc: bool = False


def resolve(
    name: str,
    kind: str,  # "cache" or "temp"
    *,
    default_ssd_path: Path,
    replacement_cost: str,  # "disposable", "costly", etc.
    source_of_truth: str,
    needs_tcc: bool = False,
) -> tuple[Path, ResolvedRoot]:
    """Resolve the best root (HDD or SSD) for a named build cache/temp item. Returns (path, metadata).

    Args:
        name: identifier for logging ("pytest_temp", "pip_cache", etc.)
        kind: "cache" or "temp"
        default_ssd_path: fallback SSD path
        replacement_cost: "disposable" or "costly"
        source_of_truth: reason/origin note
        needs_tcc: if True, skip HDD (item requires TCC grants not yet given)

    Returns:
        (Path to use, ResolvedRoot metadata with tier, location, reason)

    Never raises; always returns a usable path.
    """
    default_ssd_path = Path(default_ssd_path).expanduser()

    if needs_tcc:
        reason = "needs TCC grant to access cold drive (not yet given)"
        root = ResolvedRoot(
            path=default_ssd_path,
            tier="ssd",
            location="SSD (default)",
            reason=reason,
            source_of_truth=f"{source_of_truth} (TCC blocked)",
            needs_tcc=True,
        )
        _log(f"{name}: {reason} → {root.path}", "debug")
        return root.path, root

    try:
        drive = _drive_root_safe()
    except Exception as e:  # noqa: BLE001
        _log(f"failed to get drive root: {e}", "debug")
        drive = None
    if drive is None:
        reason = "cold drive not available (not mounted/locked/configured)"
        root = ResolvedRoot(
            path=default_ssd_path,
            tier="ssd",
            location="SSD (default)",
            reason=reason,
            source_of_truth=source_of_truth,
        )
        _log(f"{name}: {reason} → {root.path}", "debug")
        return root.path, root

    free = _free_bytes(drive)
    if free is None or free < DRIVE_FLOOR_BYTES:
        reason = f"cold drive {f'has {free // 2**30} GB free' if free else 'is unreachable'}, below floor ({DRIVE_FLOOR_BYTES // 2**30} GB)"
        root = ResolvedRoot(
            path=default_ssd_path,
            tier="ssd",
            location="SSD (default)",
            reason=reason,
            source_of_truth=source_of_truth,
        )
        _log(f"{name}: {reason} → {root.path}", "debug")
        return root.path, root

    if kind == "cache":
        speeds = measure_hdd_vs_ssd_write_speed(drive)
        if speeds.get("hdd_slower_pct") is not None and speeds["hdd_slower_pct"] > SPEED_CHECK_SLOWER_THRESHOLD:
            reason = f"HDD is {speeds['hdd_slower_pct']:.1f}% slower than SSD"
            root = ResolvedRoot(
                path=default_ssd_path,
                tier="ssd",
                location="SSD (default)",
                reason=reason,
                source_of_truth=source_of_truth,
            )
            _log(f"{name}: {reason} → {root.path}", "debug")
            return root.path, root

    try:
        cache_root = drive / "build-cache"
        cache_root.mkdir(parents=True, exist_ok=True)
        cache_path = cache_root / name
        cache_path.mkdir(parents=True, exist_ok=True)
    except (OSError, IOError):
        reason = "failed to create cache directory on drive"
        root = ResolvedRoot(
            path=default_ssd_path,
            tier="ssd",
            location="SSD (default)",
            reason=reason,
            source_of_truth=source_of_truth,
        )
        _log(f"{name}: {reason} → {root.path}", "debug")
        return root.path, root

    root = ResolvedRoot(
        path=cache_path,
        tier="hdd",
        location=f"cold drive ({drive})",
        reason=f"mounted and has {free // 2**30} GB free, above floor ({DRIVE_FLOOR_BYTES // 2**30} GB)",
        source_of_truth=source_of_truth,
    )
    _log(f"{name}: using cold drive ({free // 2**30} GB free) → {root.path}", "debug")
    return root.path, root


def build_env_for_cache_roots(
    roots: dict[str, tuple[Path, ResolvedRoot]] | None = None,
) -> dict[str, str]:
    """Build an environment dict with TMPDIR, PIP_CACHE_DIR pointing to resolved roots.
    Returns only the three overrides, not a full environ copy, so callers can merge it last
    and preserve any customizations made before the merge.

    Args:
        roots: optional dict of {name: (resolved_path, metadata)} from resolve() calls.
               If None, calls resolve() internally for each standard root.

    Returns:
        dict with only TMPDIR and PIP_CACHE_DIR keys; suitable for merging after os.environ.
    """
    roots = roots or {}

    if "tmp" not in roots:
        tmp_path, _ = resolve(
            "tmp",
            "temp",
            default_ssd_path=Path.home() / ".cache" / "build-tmp",
            replacement_cost="disposable",
            source_of_truth="MARVIN build temporary directory",
        )
        roots["tmp"] = (tmp_path, None)

    if "pip" not in roots:
        pip_path, _ = resolve(
            "pip_cache",
            "cache",
            default_ssd_path=Path.home() / ".cache" / "pip",
            replacement_cost="disposable",
            source_of_truth="pip package cache",
        )
        roots["pip"] = (pip_path, None)

    return {
        "TMPDIR": str(roots["tmp"][0]),
        "PIP_CACHE_DIR": str(roots["pip"][0]),
    }


def collect_all_roots() -> list[dict]:
    """Collect all resolved build cache roots with their current sizes. Returns list of root dicts
    suitable for record_in_catalog(). Errors are logged but don't stop collection."""
    roots = []

    for name, kind, default_path, replacement_cost, source in [
        ("tmp", "temp", Path.home() / ".cache" / "build-tmp", "disposable", "MARVIN pytest temp (nightly collection)"),
        ("pip_cache", "cache", Path.home() / ".cache" / "pip", "disposable", "pip package cache (nightly collection)"),
        ("huggingface", "cache", Path.home() / ".cache" / "huggingface", "costly", "Hugging Face model cache (nightly collection)"),
    ]:
        try:
            resolved_path, metadata = resolve(
                name, kind,
                default_ssd_path=default_path,
                replacement_cost=replacement_cost,
                source_of_truth=source,
            )
            roots.append({
                "name": name,
                "kind": kind,
                "tier": metadata.tier,
                "location": metadata.location,
                "replacement_cost": replacement_cost,
                "source_of_truth": metadata.source_of_truth,
                "path": resolved_path,
                "size_raw": None,
            })
        except Exception as e:  # noqa: BLE001
            _log(f"failed to collect root {name}: {e}", "warning")

    for name, tier, location, replacement_cost, source in [
        ("npm_cache", "ssd", "~/.npm/_cacache (SSD)", "disposable", "npm cache (TCC blocked)"),
        ("xcode_derived_data", "ssd", "Xcode DerivedData (SSD)", "disposable", "Xcode build temp (TCC blocked)"),
    ]:
        try:
            if name == "npm_cache":
                resolved_path = Path.home() / ".npm" / "_cacache"
            else:
                resolved_path = Path.home() / ".cache" / "xcode-derived-data"
            roots.append({
                "name": name,
                "kind": "cache" if name == "npm_cache" else "temp",
                "tier": tier,
                "location": location,
                "replacement_cost": replacement_cost,
                "source_of_truth": source,
                "path": resolved_path,
                "size_raw": None,
            })
        except Exception as e:  # noqa: BLE001
            _log(f"failed to collect TCC-blocked root {name}: {e}", "warning")

    return roots


def record_in_catalog(root_records: list[dict] | None = None) -> int:
    """Write one catalog record per resolved root, returning count written.

    Args:
        root_records: optional list of dicts from collect_all_roots(). If None, collects all roots.

    Returns:
        number of records written to the catalog.
    """
    import locations
    import machine_profile
    root_records = root_records or collect_all_roots()
    machine_id = machine_profile.registry_id()
    catalog = locations.Catalog(locations.default_path(machine_id))
    written = 0

    for rec in root_records:
        path = Path(rec.get("path", ""))
        size_raw = rec.get("size_raw")
        if size_raw is None:
            try:
                import disk_ledger
                size_kb = disk_ledger.du_kb(path)
                size_raw = size_kb * 1024 if isinstance(size_kb, int) else None
            except Exception:  # noqa: BLE001
                size_raw = None

        # Use name as part of ID to ensure uniqueness per root (not just per kind)
        name = rec.get("name", rec.get("kind", "unknown"))

        # Compute location as relative path from drive root (for reconcile() comparison)
        location_str = str(path)
        try:
            drive = _drive_root_safe()
            if drive and path.is_relative_to(drive):
                location_str = str(path.relative_to(drive))
        except (ValueError, TypeError, OSError):
            pass

        item = {
            "id": f"build-cache/{name}",
            "kind": rec.get("kind", "cache"),
            "project": None,
            "ticket": None,
            "tier": rec.get("tier", "unknown"),
            "machine": machine_id,
            "location": location_str,
            "origin": None,
            "form": "live",
            "size_raw": size_raw,
            "size_stored": None,
            "checksum": None,
            "replacement_cost": rec.get("replacement_cost", "unknown"),
            "source_of_truth": rec.get("source_of_truth", ""),
            "last_used": datetime.now(timezone.utc).isoformat(),
            "use_count": None,
            "next_needed": None,
            "pinned": None,
            "stored_at": datetime.now(timezone.utc).isoformat(),
            "verified_at": None,
        }
        try:
            catalog.put(item)
            written += 1
        except Exception as e:  # noqa: BLE001
            _log(f"failed to write catalog record for {name}: {e}", "warning")

    return written
