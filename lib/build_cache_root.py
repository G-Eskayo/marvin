#!/usr/bin/env python3
"""Disposable temp folders for test and build runs, on the cold drive when it's usable (marvin#1437 step 3, #1801).

Two roots:
- build_tmpdir: the TMPDIR a build or ticket executor runs with (compiled Core ML models, xcodebuild output, test
  homes). Lives on the cold drive at <cold volume>/build-cache/build_tmpdir/ when the drive is usable.
- pytest_basetemp: the basetemp of a suite run. Kept on the internal SSD even with the drive connected: the drive
  is a USB hard disk, and test_cold_store + test_cleanup_sweep (423 tests, serial) took 57.5-65.6 s with their
  basetemp on it against 48.8-49.9 s on the SSD (15-35% slower, 2026-12-19, Mac mini). The merge gate runs the
  suite on every PR, so that cost lands on every merge; the folder is removed after the run instead.

"Usable" is cold_drive.check(): the volume found by UUID from the instance's config/cold-drive.json (never by mount
path), unlocked, mounted, writable, and a write probe from this process that passed in the last hour. macOS grants
removable-volume access per program (cold_drive.py), so a folder meant for child programs is also probed with
/bin/sh, the first thing a build spawns; if the shell is refused, the run goes to the SSD instead.

Anything that can't use the drive (unplugged, locked, probe red, no drive on this machine, e.g. the Linux box)
falls back to the SSD with one log line on stderr. scratch() removes its folder when the run ends, even when the
drive vanished mid-run; folders left by a killed run are removed by the next scratch() once a day old.
"""
from __future__ import annotations

import atexit
import contextlib
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Iterator

HERE = Path(__file__).resolve().parent
CACHE_DIR = "build-cache"
STALE_AFTER_S = 24 * 3600   # a leftover older than this is from a killed run: no build or suite runs a day

TEMP_ROOT_DEFS = {
    "pytest_basetemp": {"kind": "temp", "replacement_cost": "disposable", "cold": False, "prefix": "marvin-pytest-"},
    "build_tmpdir": {"kind": "temp", "replacement_cost": "disposable", "cold": True, "prefix": "marvin-build-"},
}

# Roots temp_root() made this process, removed at exit: {name: Path}
TEMP_ROOTS: dict[str, Path] = {}


def log(msg: str) -> None:
    print(f"[build_cache_root] {msg}", file=sys.stderr, flush=True)


class ColdVolume:
    """The real cold drive: cold_drive's health check says whether it's usable, cold_store.drive_root() where."""

    def check(self) -> str:
        sys.path.insert(0, str(HERE))
        import cold_drive
        try:
            r = cold_drive.check()
        except Exception as e:  # noqa: BLE001 (a broken check means "don't use the drive", never a failed build)
            return f"unknown ({e})"
        return "absent" if r is None else str(r.get("severity") or "unknown")

    @property
    def root(self) -> Path | None:
        sys.path.insert(0, str(HERE))
        import cold_store
        try:
            return cold_store.drive_root()
        except Exception:  # noqa: BLE001
            return None


def default_drive():
    return ColdVolume()


def shell_can_write(folder: Path) -> bool:
    """Can /bin/sh, standing in for every program a build spawns, write and remove a file in folder?"""
    try:
        p = subprocess.run(["/bin/sh", "-c", ': > "$1/.marvin-sh-probe" && rm -f "$1/.marvin-sh-probe"', "sh",
                            str(folder)], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return p.returncode == 0


def _ssd_base(name: str) -> Path:
    return Path(tempfile.gettempdir())


def _cold_base(name: str, drive, child_probe) -> tuple[Path | None, str]:
    """(<cold volume>/build-cache/<name>, "") when the drive can take this root, else (None, why not)."""
    if drive is None:
        drive = default_drive()
    status = drive.check()
    if status not in ("green", "yellow"):
        return None, f"cold drive {status}"
    root = getattr(drive, "root", None)
    if not root:
        return None, f"cold drive {status} but not mounted"
    base = Path(root) / CACHE_DIR / name
    try:
        base.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return None, f"couldn't make {base} ({e.strerror or e})"
    if child_probe is not None and not child_probe(base):
        return None, f"macOS lets this Python write {base} but not /bin/sh (removable-volume permission)"
    return base, ""


def _sweep_stale(base: Path, prefix: str, now: float) -> None:
    try:
        olds = [p for p in base.iterdir() if p.name.startswith(prefix) and now - p.stat().st_mtime > STALE_AFTER_S]
    except OSError:
        return
    for p in olds:
        shutil.rmtree(p, ignore_errors=True)


def _new_dir(base: Path, prefix: str) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    path = base / f"{prefix}{uuid.uuid4().hex[:8]}"
    path.mkdir()
    return path


def _record(catalog, name: str, tier: str, path: Path) -> None:
    if not catalog:
        return
    rec = {"id": f"temp:{name}", "kind": TEMP_ROOT_DEFS[name]["kind"],
           "replacement_cost": TEMP_ROOT_DEFS[name]["replacement_cost"], "tier": tier, "location": str(path),
           "size_raw": None, "pinned": False, "use_count": 0}
    for field in ("project", "ticket", "machine", "origin", "form", "size_stored", "checksum", "source_of_truth",
                  "last_used", "next_needed", "stored_at", "verified_at"):
        rec.setdefault(field, None)
    catalog.put(rec)


def place(name: str, drive=None, catalog=None, ssd_base: Path | None = None, child_probe=shell_can_write,
          now: float | None = None) -> tuple[Path, str]:
    """Make a fresh, empty folder for one run of `name` and return (path, tier). tier is "hdd" on the cold drive,
    "ssd" otherwise. The caller removes it (scratch() does)."""
    if name not in TEMP_ROOT_DEFS:
        raise ValueError(f"unknown temp root: {name!r}")
    d = TEMP_ROOT_DEFS[name]
    now = time.time() if now is None else now
    path = None
    if d["cold"]:
        base, why = _cold_base(name, drive, child_probe)
        if base is not None:
            _sweep_stale(base, d["prefix"], now)
            try:
                path, tier = _new_dir(base, d["prefix"]), "hdd"
            except OSError as e:
                why = f"couldn't make a folder in {base} ({e.strerror or e})"
        if path is None:
            ssd = Path(ssd_base) if ssd_base else _ssd_base(name)
            _sweep_stale(ssd, d["prefix"], now)
            path, tier = _new_dir(ssd, d["prefix"]), "ssd"
            log(f"{name}: {why}, using the internal disk at {path}")
    else:
        ssd = Path(ssd_base) if ssd_base else _ssd_base(name)
        _sweep_stale(ssd, d["prefix"], now)
        path, tier = _new_dir(ssd, d["prefix"]), "ssd"
    _record(catalog, name, tier, path)
    return path, tier


def remove(path: Path | None) -> None:
    """Remove a run's folder. Never raises: a drive unplugged mid-run leaves nothing to remove here."""
    if path is None:
        return
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass


@contextlib.contextmanager
def scratch(name: str, drive=None, catalog=None, ssd_base: Path | None = None, child_probe=shell_can_write
            ) -> Iterator[Path]:
    """A fresh folder for one run, removed when the with-block ends (also on an exception)."""
    path, _ = place(name, drive=drive, catalog=catalog, ssd_base=ssd_base, child_probe=child_probe)
    try:
        yield path
    finally:
        remove(path)


def temp_root(name: str, drive=None, catalog=None, child_probe=shell_can_write) -> Path:
    """One folder for `name` for the life of this process (made on first call), removed at exit. Prefer scratch()."""
    if name in TEMP_ROOTS and TEMP_ROOTS[name].is_dir():
        return TEMP_ROOTS[name]
    path, _ = place(name, drive=drive, catalog=catalog, child_probe=child_probe)
    TEMP_ROOTS[name] = path
    return path


@atexit.register
def _remove_roots() -> None:
    for p in list(TEMP_ROOTS.values()):
        remove(p)
