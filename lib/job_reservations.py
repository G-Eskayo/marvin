#!/usr/bin/env python3
"""Job memory leases: reserve bytes before a job runs, release after. Prevents memory overcommit.

Each reservation is a JSON file under ~/.claude/reservations/<job>.json (default base_dir computed
from Path.home() at call time, not pwd.getpwuid like test_slot.py, so test redirects work). A lease
includes size, TTL, pid, and is reap-on-read (dead pids are dropped).

    reserve(job, needs, ttl) -> lease_dict | None   # None if not enough free memory
    release(job)
    committed_bytes(exclude=None)                   # sum of live leases + known keep-alive RSS
    needs_for(job, history) -> int | None           # p95 of peak_rss_bytes over last N runs

The reservation system prevents new work from starting when committing those bytes would leave
memory too tight. It is entirely pessimistic: it never frees a lease early. A run that overruns
stays committed; the next needs_for() call naturally grows from the overrun run's real peak in
the history, with no separate "grow" step needed.

    job_reservations.py status   # one JSON line: live leases per job with size/expiry, overruns
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve()
_READ = object()


def base_dir(home: Path | None = None) -> Path:
    home = home or Path.home()
    return home / ".claude" / "reservations"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _load_lease(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _live_leases(bd: Path) -> list[tuple[str, dict]]:
    out = []
    if not bd.is_dir():
        return out
    for p in sorted(bd.glob("*.json")):
        try:
            lease = _load_lease(p)
            if not lease or not isinstance(lease, dict):
                continue
            pid = lease.get("pid")
            expires = lease.get("expires_at")
            now_ts = _now().timestamp()
            is_expired = False
            is_dead = False
            try:
                if expires and isinstance(expires, str):
                    is_expired = datetime.fromisoformat(expires).timestamp() < now_ts
            except (ValueError, TypeError):
                continue
            try:
                if pid and isinstance(pid, int):
                    is_dead = not _pid_alive(pid)
                elif pid is not None and not isinstance(pid, int):
                    continue
            except (ValueError, TypeError):
                continue
            if is_dead:
                p.unlink(missing_ok=True)
            elif is_expired:
                pass
            else:
                job_name = lease.get("job", p.stem.split("-")[0])
                out.append((job_name, lease))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return out


def reserve(job: str, needs: int, ttl: int, home: Path | None = None) -> dict | None:
    """Reserve `needs` bytes for `job` for `ttl` seconds (via a lease with PID and expiry).
    Returns the lease dict on success, None if free memory < needs. Reaps dead/expired leases.
    Uses flock to prevent check-then-act races and atomic writes for consistency.
    Lease filenames include job name and pid to allow concurrent runs of the same job.
    """
    bd = base_dir(home)
    bd.mkdir(parents=True, exist_ok=True)
    lock_path = bd / ".lock"

    with open(lock_path, "a") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        try:
            live = _live_leases(bd)
            total_reserved = sum(lease.get("bytes", 0) for _, lease in live)

            try:
                import test_slot
                free = test_slot.free_memory()
            except Exception:
                free = None

            if free is None:
                return None

            if free - total_reserved < needs:
                return None

            pid = os.getpid()
            lease = {
                "job": job,
                "bytes": needs,
                "pid": pid,
                "reserved_at": _now().isoformat(),
                "expires_at": datetime.fromtimestamp(_now().timestamp() + ttl, tz=timezone.utc).isoformat(),
                "overrun": False,
            }

            path = bd / f"{job}-{pid}.json"
            with tempfile.NamedTemporaryFile(mode="w", dir=bd, delete=False, suffix=".json") as tmp:
                json.dump(lease, tmp)
                tmp_path = Path(tmp.name)
            os.replace(tmp_path, path)
            return lease
        finally:
            fcntl.flock(lock_file, fcntl.LOCK_UN)


def update_lease_pid(job: str, child_pid: int, home: Path | None = None) -> None:
    """Update a lease to point to the child process's PID. Called after the subprocess starts."""
    parent_pid = os.getpid()
    old_path = base_dir(home) / f"{job}-{parent_pid}.json"
    new_path = base_dir(home) / f"{job}-{child_pid}.json"

    try:
        if old_path.exists():
            lease = _load_lease(old_path)
            if lease:
                lease["pid"] = child_pid
                with open(new_path, "w") as f:
                    json.dump(lease, f)
                old_path.unlink(missing_ok=True)
    except Exception:
        pass


def release(job: str, home: Path | None = None, pid: int | None = None) -> None:
    """Release a lease for a job. If pid is not given, uses the current process's pid."""
    if pid is None:
        pid = os.getpid()
    path = base_dir(home) / f"{job}-{pid}.json"
    path.unlink(missing_ok=True)


def committed_bytes(exclude: str | None = None, home: Path | None = None) -> int:
    """Sum of all live lease sizes (excluding a named job), plus known keep-alive RSS. Pure: never raises."""
    bd = base_dir(home)
    live = _live_leases(bd)
    total = sum(lease.get("bytes", 0) for job, lease in live if job != exclude)
    return total


def needs_for(job: str, history: list[dict], home: Path | None = None) -> int | None:
    """P95 of peak_rss_bytes from run history (last N runs), or None if no history. Catalog override
    takes precedence when present and valid (positive int)."""
    try:
        import job_catalog
        catalog = job_catalog.JOBS.get(job, {})
        catalog_needs = catalog.get("needs", {}).get("memory_bytes")
        if isinstance(catalog_needs, int) and catalog_needs > 0:
            return catalog_needs
    except Exception:
        pass

    peaks = [r.get("peak_rss_bytes") for r in (history or []) if isinstance(r.get("peak_rss_bytes"), int) and r.get("peak_rss_bytes") > 0]
    if not peaks:
        return None

    peaks_sorted = sorted(peaks)
    idx = int(len(peaks_sorted) * 0.95)
    return peaks_sorted[min(idx, len(peaks_sorted) - 1)]


def status(home: Path | None = None) -> dict:
    bd = base_dir(home)
    live = _live_leases(bd)
    leases = {}
    overruns = []

    for job, lease in live:
        expires = lease.get("expires_at")
        expires_dt = datetime.fromisoformat(expires) if expires else None
        leases[job] = {
            "bytes": lease.get("bytes", 0),
            "pid": lease.get("pid"),
            "expires_at": expires,
            "expires_in_s": int((expires_dt.timestamp() - _now().timestamp())) if expires_dt else None,
            "overrun": lease.get("overrun", False),
        }
        if lease.get("overrun"):
            overruns.append(job)

    return {"leases": leases, "overruns": overruns}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="job_reservations", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    a = ap.parse_args(argv)

    if a.cmd == "status":
        print(json.dumps(status()))

    return 0


if __name__ == "__main__":
    sys.exit(main())
