#!/usr/bin/env python3
"""Would Ollama's models load slower from the cold drive? (marvin#1789, part 4: measure before switching.)

Ollama reads a model's weights blob from OLLAMA_MODELS into memory once per load, so a load's disk cost is about
blob size / sequential read speed (plus the drive's spin-up when it has gone idle). This measures that read speed,
read-only, on both disks: the largest blob in ~/.ollama/models/blobs on the internal disk, and the largest archive
already on the cold drive. Reads bypass the page cache (F_NOCACHE) so a recently used file doesn't read as instant.
It moves and writes nothing; switching OLLAMA_MODELS stays the owner's decision.

    ~/.agents/venv/bin/python lib/ollama_cold_bench.py [--max-gb 1] [--drive-file PATH] [--json]
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

F_NOCACHE = getattr(fcntl, "F_NOCACHE", 48)   # macOS: read around the unified buffer cache
CHUNK = 8 * 2**20


def timed_read(path: Path, max_bytes: int) -> dict:
    """Read up to max_bytes from the start of path, uncached. Returns bytes, seconds, first-MB seconds (spin-up and
    seek show here) and bytes/s."""
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            fcntl.fcntl(fd, F_NOCACHE, 1)
        except OSError:
            pass   # not macOS: the number may include cached reads
        start = time.perf_counter()
        first = None
        n = 0
        while n < max_bytes:
            buf = os.read(fd, min(CHUNK, max_bytes - n))
            if not buf:
                break
            n += len(buf)
            if first is None:
                first = time.perf_counter() - start
        secs = time.perf_counter() - start
    finally:
        os.close(fd)
    return {"path": str(path), "bytes": n, "seconds": secs, "first_read_seconds": first or 0.0,
            "bytes_per_s": n / secs if secs > 0 else 0.0}


def largest_file(folder: Path, suffix: str = "") -> Path | None:
    best, size = None, -1
    for dirpath, _dirs, files in os.walk(folder):
        for f in files:
            if suffix and not f.endswith(suffix):
                continue
            p = Path(dirpath) / f
            try:
                s = p.lstat().st_size
            except OSError:
                continue
            if s > size and p.is_file() and not p.is_symlink():
                best, size = p, s
    return best


def models_dir() -> Path:
    return Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")


def model_blobs(folder: Path, min_bytes: int = 100 * 10**6) -> list[tuple[str, int]]:
    """(blob name, bytes) for the blobs big enough to be weights, biggest first."""
    blobs = folder / "blobs"
    out = []
    for p in blobs.iterdir() if blobs.is_dir() else []:
        try:
            s = p.lstat().st_size
        except OSError:
            continue
        if s >= min_bytes:
            out.append((p.name, s))
    return sorted(out, key=lambda x: -x[1])


def estimate(blobs: list[tuple[str, int]], internal_bps: float, drive_bps: float, spinup_s: float) -> list[dict]:
    """Seconds to read each blob from each disk; the drive's adds the measured first-read (spin-up) time."""
    return [{"blob": name[:19], "gb": size / 1e9,
             "internal_s": size / internal_bps if internal_bps else None,
             "drive_s": (size / drive_bps + spinup_s) if drive_bps else None} for name, size in blobs]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--max-gb", type=float, default=1.0, help="read at most this much from each file (default 1)")
    ap.add_argument("--drive-file", help="a large file on the cold drive to read (default: its largest archive)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    max_bytes = int(a.max_gb * 1e9)
    mdir = models_dir()
    internal_file = largest_file(mdir / "blobs")
    drive_file = Path(a.drive_file) if a.drive_file else None
    if drive_file is None:
        import cold_store
        root = cold_store.drive_root()
        drive_file = largest_file(root, ".tar.zst") if root else None
    if internal_file is None or drive_file is None:
        print(f"nothing to measure: model blob {internal_file}, cold drive file {drive_file}", file=sys.stderr)
        return 2
    internal = timed_read(internal_file, max_bytes)
    drive = timed_read(drive_file, max_bytes)
    rows = estimate(model_blobs(mdir), internal["bytes_per_s"], drive["bytes_per_s"], drive["first_read_seconds"])
    if a.json:
        print(json.dumps({"internal": internal, "drive": drive, "models": rows}, indent=1))
        return 0
    for label, r in (("internal", internal), ("cold drive", drive)):
        print(f"{label}: {r['bytes'] / 1e9:.2f} GB in {r['seconds']:.2f} s = {r['bytes_per_s'] / 1e6:.0f} MB/s "
              f"(first read {r['first_read_seconds'] * 1000:.0f} ms) from {r['path']}")
    print("estimated read time per model blob (internal -> cold drive):")
    for r in rows:
        print(f"  {r['blob']}  {r['gb']:.2f} GB: {r['internal_s']:.1f} s -> {r['drive_s']:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
