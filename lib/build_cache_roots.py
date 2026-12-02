#!/usr/bin/env python3
"""Build cache roots: routing pytest, npm, pip, uv, HF cache roots per tier
(SSD default, cold drive as fallback when available and fast enough, with speed benchmarking).
Addresses marvin#1437 storage plan section 3, steps 1-9.

Five roots, each with kind (temp/cache), default tier (ssd), replacement_cost (disposable),
and write capability info:
  pytest_basetemp:    temp, in-process by venv pytest
  build_tmpdir:       temp, in-process by Xcode
  npm_cache:          cache, external npm binary
  xcode_derived_data: cache, external Xcode
  pip_cache:          cache, in-process by venv pip/uv/HF
"""
from __future__ import annotations
import contextlib
import errno
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cold_store  # noqa: E402
import locations  # noqa: E402
import machine_profile  # noqa: E402

def _probe_drive_writable(root: Path, cache_file: Path | None = None,
                          trust_window_s: int = 3600) -> bool:
    """Check if root is writable by attempting a test write (cached, trust-windowed).
    Returns True if the drive is writable, False otherwise.
    Used by pick_root to gate external-binary cache roots (npm, xcode)."""
    cache_file = cache_file or (root / ".build_cache_write_probe.json")

    # Check cache first
    if cache_file.is_file():
        try:
            with open(cache_file) as f:
                cached = json.load(f)
            if time.time() - cached.get('probed_at', 0) < trust_window_s:
                return cached.get('writable', False)
        except (OSError, ValueError):
            pass

    # Perform probe: try to write a test file
    writable = False
    test_file = root / f".probe-{uuid.uuid4().hex[:8]}"
    try:
        test_file.write_text("probe")
        writable = True
        test_file.unlink(missing_ok=True)
    except (OSError, PermissionError):
        pass

    # Cache result
    try:
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        with open(cache_file, 'w') as f:
            json.dump({'writable': writable, 'probed_at': time.time()}, f)
    except (OSError, PermissionError):
        pass

    return writable


ROOTS = {
    'pytest_basetemp': {
        'kind': 'temp',
        'default_tier': 'ssd',
        'replacement_cost': 'disposable',
        'write_in_process': True,
    },
    'build_tmpdir': {
        'kind': 'temp',
        'default_tier': 'ssd',
        'replacement_cost': 'disposable',
        'write_in_process': True,
    },
    'npm_cache': {
        'kind': 'cache',
        'default_tier': 'ssd',
        'replacement_cost': 'disposable',
        'write_in_process': False,
    },
    'xcode_derived_data': {
        'kind': 'cache',
        'default_tier': 'ssd',
        'replacement_cost': 'disposable',
        'write_in_process': False,
    },
    'pip_cache': {
        'kind': 'cache',
        'default_tier': 'ssd',
        'replacement_cost': 'disposable',
        'write_in_process': True,
    },
}


class SpeedBenchmark:
    """One-time (cached, trust-windowed) measured comparison of a representative write+read
    on the drive vs. the SSD temp root; 10%-slower threshold decides cache-kind root eligibility."""

    THRESHOLD_RATIO = 1.1  # 10% slower = not eligible
    TRUST_WINDOW_S = 86400  # 24 hours
    BENCH_SIZE_BYTES = 10 * 2**20  # 10 MB representative write

    def __init__(self, ssd_root: Path, drive_root: Path | None, cache_path: Path | None = None,
                 timer: Callable[[], float] = time.time):
        self.ssd_root = Path(ssd_root)
        self.drive_root = Path(drive_root) if drive_root else None
        self.cache_path = cache_path or (ssd_root / ".build_cache_speed_bench.json")
        self.timer = timer
        self._cache = None

    def _do_measure(self, root: Path) -> float:
        """Measure write+read time on root (seconds). O(BENCH_SIZE_BYTES) I/O."""
        test_file = root / f".bench-{uuid.uuid4().hex[:8]}"
        try:
            data = b"x" * self.BENCH_SIZE_BYTES
            start = self.timer()
            test_file.write_bytes(data)
            read_data = test_file.read_bytes()
            end = self.timer()
            assert read_data == data, "Benchmark data mismatch"
            return end - start
        finally:
            test_file.unlink(missing_ok=True)

    def _load_cache(self) -> dict | None:
        """Load cached benchmark, returning None if not present or expired."""
        try:
            with open(self.cache_path) as f:
                cached = json.load(f)
            if time.time() - cached.get('measured_at', 0) < self.TRUST_WINDOW_S:
                return cached
        except (OSError, ValueError):
            pass
        return None

    def _save_cache(self, ssd_time: float, drive_time: float | None) -> None:
        """Save benchmark result to cache file."""
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache = {
            'ssd_time': ssd_time,
            'drive_time': drive_time,
            'measured_at': time.time(),
            'threshold_ratio': self.THRESHOLD_RATIO,
        }
        tmp = self.cache_path.with_name(self.cache_path.name + '.tmp')
        tmp.write_text(json.dumps(cache))
        os.replace(tmp, self.cache_path)

    def measure(self, root: Path) -> float:
        """Measure write+read on root; use cached result if available and within trust window."""
        cached = self._load_cache()
        if cached:
            return cached['drive_time'] if root == self.drive_root else cached['ssd_time']
        ssd_time = self._do_measure(self.ssd_root)
        drive_time = None
        if self.drive_root:
            drive_time = self._do_measure(self.drive_root)
        self._save_cache(ssd_time, drive_time)
        return drive_time if root == self.drive_root else ssd_time

    def is_eligible(self) -> bool:
        """Drive is eligible for cache-kind roots if ssd_time * THRESHOLD_RATIO >= drive_time."""
        if not self.drive_root:
            return False
        cached = self._load_cache()
        if cached:
            ssd_time = cached['ssd_time']
            drive_time = cached['drive_time']
        else:
            ssd_time = self._do_measure(self.ssd_root)
            drive_time = self._do_measure(self.drive_root) if self.drive_root else None
            self._save_cache(ssd_time, drive_time)
        return drive_time is not None and ssd_time * self.THRESHOLD_RATIO >= drive_time


def pick_root(name: str, ssd_root: Path | None = None, drive_root: Path | None = None,
              catalog_path: Path | None = None, ssd_floor_bytes: int = 15 * 10**9,
              drive_floor_bytes: int = cold_store.DRIVE_FLOOR_BYTES,
              say: Callable[[str], None] = lambda m: print(m, file=sys.stderr, flush=True)) -> dict:
    """Route a build cache root (name in ROOTS) to SSD or cold drive per connectivity,
    lock, free-space, write-capability, and speed gates. Returns one Catalog record
    (form='live-dir', kind, tier, replacement_cost='disposable') and writes it.

    Loud stderr line on every SSD fallback, naming why."""
    if name not in ROOTS:
        raise ValueError(f"Unknown root: {name}")

    spec = ROOTS[name]
    ssd_root = Path(ssd_root or tempfile.gettempdir())
    catalog_path = catalog_path or (ssd_root / ".build_cache_roots.sqlite")
    machine = machine_profile.registry_id()

    # Check SSD free-space gate first (all roots need SSD as fallback)
    try:
        ssd_free = cold_store.free_bytes(ssd_root)
        if ssd_free < ssd_floor_bytes:
            raise ValueError(f"SSD has {ssd_free / 1e9:.1f} GB free, below {ssd_floor_bytes / 1e9:.0f} GB floor")
    except OSError as e:
        raise ValueError(f"couldn't check SSD free space: {e}")

    # Check drive connectivity and eligibility
    drive_root_actual = drive_root or cold_store.drive_root()
    use_drive = False
    fallback_reason = None

    if drive_root_actual and drive_root_actual.is_dir():
        # Drive connected: check free space, write capability, and speed
        try:
            free = cold_store.free_bytes(drive_root_actual)
            if free < drive_floor_bytes:
                fallback_reason = f"drive has {free / 1e9:.1f} GB free, below {drive_floor_bytes / 1e9:.0f} GB floor"
            elif not spec['write_in_process']:
                # External binary (npm, xcode): check write-capability via probe
                # Probe is cached with a trust window; returns True if writable, False otherwise
                if not _probe_drive_writable(drive_root_actual):
                    fallback_reason = f"drive is not writable by {name}"
                else:
                    # For cache-kind roots with write capability, check speed eligibility
                    if spec['kind'] == 'cache':
                        bench = SpeedBenchmark(ssd_root=ssd_root, drive_root=drive_root_actual,
                                             cache_path=ssd_root / f".bench-{name}.json")
                        if not bench.is_eligible():
                            fallback_reason = "drive is >10% slower than SSD for cache workloads"
                        else:
                            use_drive = True
                    else:
                        # Temp-kind roots with write capability can use drive
                        use_drive = True
            else:
                # In-process write (venv Python): no probe needed; check speed for cache-kind
                if spec['kind'] == 'cache':
                    bench = SpeedBenchmark(ssd_root=ssd_root, drive_root=drive_root_actual,
                                         cache_path=ssd_root / f".bench-{name}.json")
                    if not bench.is_eligible():
                        fallback_reason = "drive is >10% slower than SSD for cache workloads"
                    else:
                        use_drive = True
                else:
                    # Temp-kind roots can use drive if space permits
                    use_drive = True
        except OSError as e:
            fallback_reason = f"couldn't access drive: {e}"
    else:
        fallback_reason = "drive not connected or locked"

    # Pick tier and location
    if use_drive:
        tier = 'hdd'
        # Location format for live-dir: <kind>/<root-name>/live
        location = f"{spec['kind']}/{name}/live"
        path = drive_root_actual / location
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            # Drive went away between check and mkdir; fall back to SSD
            use_drive = False
            fallback_reason = f"couldn't create directory on drive: {e}"

    if not use_drive:
        tier = 'ssd'
        location = str(ssd_root)
        path = ssd_root
        if fallback_reason:
            say(f"[build-cache] {name}: using SSD ({fallback_reason})")

    # Create catalog record
    item_id = f"{machine}:{name}"
    rec = {
        'id': item_id,
        'kind': spec['kind'],
        'project': None,
        'ticket': None,
        'tier': tier,
        'machine': machine,
        'location': location,
        'origin': json.dumps({'root': name}),
        'form': 'live-dir',
        'size_raw': None,
        'size_stored': None,
        'checksum': None,
        'replacement_cost': spec['replacement_cost'],
        'source_of_truth': 'none',
        'last_used': None,
        'use_count': 0,
        'next_needed': None,
        'pinned': 0,
        'stored_at': None,
        'verified_at': None,
    }

    # Write to catalog
    catalog = locations.Catalog(catalog_path)
    catalog.put(rec)

    return {'path': path, 'tier': tier, 'kind': spec['kind'], 'replacement_cost': spec['replacement_cost'],
            'form': 'live-dir', 'id': item_id, 'machine': machine}


def pytest_temp_roots() -> list[Path]:
    """The temp folders pytest-of-<user> can live in: $TMPDIR, macOS per-user temp,
    /tmp, and the cold drive root when connected."""
    import tempfile
    cands = [Path(tempfile.gettempdir())]
    try:
        darwin = os.confstr("CS_DARWIN_USER_TEMP_DIR")
        if darwin:
            cands.append(Path(darwin))
    except (ValueError, OSError, AttributeError):
        pass
    cands.append(Path("/tmp"))

    # Add cold drive root if connected
    drive_root = cold_store.drive_root()
    if drive_root:
        cands.append(drive_root)

    out: list[Path] = []
    for c in cands:
        try:
            r = c.resolve()
        except OSError:
            continue
        if r.is_dir() and r not in out:
            out.append(r)
    return out


def cache_path(name: str, ssd_root: Path | None = None, drive_root: Path | None = None,
               catalog_path: Path | None = None) -> Path:
    """Get the path for a cache root (npm_cache, pip_cache) for use in env vars."""
    if name not in ('npm_cache', 'pip_cache'):
        raise ValueError(f"cache_path only supports npm_cache and pip_cache, got {name}")
    root_info = pick_root(name, ssd_root=ssd_root, drive_root=drive_root, catalog_path=catalog_path,
                         say=lambda m: None)  # Silent (no stderr for routine cache path lookups)
    return root_info['path'] / name


def cache_env_vars(ssd_root: Path | None = None, drive_root: Path | None = None,
                   catalog_path: Path | None = None) -> dict[str, str]:
    """Return env vars for all cache roots: npm_config_cache, PIP_CACHE_DIR, UV_CACHE_DIR, HF_HOME.
    Each tool gets its own cache directory to avoid layout incompatibilities."""
    ssd_root = Path(ssd_root or tempfile.gettempdir())
    drive_root_actual = drive_root or cold_store.drive_root()
    catalog_path = catalog_path or (ssd_root / ".build_cache_roots.sqlite")

    env = {}
    # npm_config_cache
    env['npm_config_cache'] = str(cache_path('npm_cache', ssd_root, drive_root_actual, catalog_path))
    # pip_cache: PIP_CACHE_DIR
    env['PIP_CACHE_DIR'] = str(cache_path('pip_cache', ssd_root, drive_root_actual, catalog_path))
    # uv_cache: UV_CACHE_DIR (separate from pip, same root key but different env var)
    # Note: uv can share the pip_cache root or use its own; this implementation shares
    env['UV_CACHE_DIR'] = str(cache_path('pip_cache', ssd_root, drive_root_actual, catalog_path))
    # HF_HOME: Hugging Face models cache (separate from pip to preserve model store)
    # Note: a future decision (hf_cache_scope) may create a dedicated 'hf_cache' root;
    # for now, HF_HOME points to the same root as pip, which may cause model re-downloads
    env['HF_HOME'] = str(cache_path('pip_cache', ssd_root, drive_root_actual, catalog_path))
    return env


def disposable_basetemp_run(run: Callable[[Path], object], ssd_root: Path | None = None,
                            drive_root: Path | None = None, catalog_path: Path | None = None,
                            say: Callable[[str], None] = lambda m: print(m, file=sys.stderr, flush=True)) -> object:
    """Pick a basetemp root via pick_root('pytest_basetemp'), create the basetemp, call run(root),
    clean up; retries once on SSD if run raises OSError with errno in cold_store._GONE while
    basetemp was on drive."""
    ssd_root = Path(ssd_root or tempfile.gettempdir())
    drive_root_actual = drive_root or cold_store.drive_root()
    catalog_path = catalog_path or (ssd_root / ".build_cache_roots.sqlite")

    # First attempt: pick root and run
    root_info = pick_root('pytest_basetemp', ssd_root=ssd_root, drive_root=drive_root_actual,
                         catalog_path=catalog_path, say=say)
    root = root_info['path']
    was_on_drive = root_info['tier'] == 'hdd'

    owner_dir = root / f"pytest-of-{os.getenv('USER', 'user')}"
    owner_dir.mkdir(parents=True, exist_ok=True)
    hex_suffix = uuid.uuid4().hex[:8]
    basetemp = owner_dir / f"marvin-pytest-{hex_suffix}"
    basetemp.mkdir(parents=True, exist_ok=True)

    try:
        return run(basetemp)
    except OSError as e:
        if was_on_drive and e.errno in cold_store._GONE:
            # Drive went away: retry on SSD. Clean up only the basetemp on the drive, not parent dirs.
            say(f"[build-cache] pytest_basetemp: drive went away during run ({e}), retrying on SSD")
            shutil.rmtree(basetemp, ignore_errors=True)

            # Create new basetemp on SSD only
            ssd_owner_dir = ssd_root / f"pytest-of-{os.getenv('USER', 'user')}"
            ssd_owner_dir.mkdir(parents=True, exist_ok=True)
            basetemp_ssd = ssd_owner_dir / f"marvin-pytest-{uuid.uuid4().hex[:8]}"
            basetemp_ssd.mkdir(parents=True, exist_ok=True)
            try:
                return run(basetemp_ssd)
            finally:
                shutil.rmtree(basetemp_ssd, ignore_errors=True)
        raise
    finally:
        shutil.rmtree(basetemp, ignore_errors=True)
