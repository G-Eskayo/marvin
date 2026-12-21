#!/usr/bin/env python3
"""Migration runner (ADR #NNN): discover, execute, and track schema/setup migrations in lib/migrations/.

Each migration is a Python module with a 0NNN_* filename (lexicographically ordered). It must export:
  - ID: str = "0NNN_name"
  - OS: set[str] | None — {"macos"}, {"linux"}, or None for all
  - SAFE: bool — True when it can run auto (after a pull), False when it needs approval
  - execute(conn) -> None — applies the migration or raises MigrationError

The runner:
  - Discovers migrations by filename order (not a package import)
  - Uses fcntl.flock for single-run locking
  - Validates IDs: format "0NNN_*", no duplicates, no skipped numbers
  - Executes in order, recording each to migrations_applied
  - Stops on first failure, never continues to later ones
  - Respects OS constraints: skips on non-matching OS, records as 'skipped'
  - Respects SAFE: queues unsafe ones for approval, runs safe ones auto
  - CLI: run, run --allow <id>, status --json
  - read APIs: status() for Health, pending() for decision UI
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
DB_PATH = HOME / ".agents" / "var" / "marvin.db"
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


class MigrationError(Exception):
    """A migration failed to execute."""


class InvalidMigrationError(MigrationError):
    """A migration's metadata is malformed."""


def _ensure_migrations_dir():
    """Create the migrations directory if it doesn't exist."""
    MIGRATIONS_DIR.mkdir(parents=True, exist_ok=True)


def _discover_migrations() -> list[tuple[str, Path]]:
    """Discover migrations by filename, lexicographically ordered.

    Returns: list of (module_name, file_path) tuples, e.g. [("0001_install_gh_gate", Path(...)), ...]
    """
    _ensure_migrations_dir()
    files = sorted(MIGRATIONS_DIR.glob("0*.py"))
    migrations = []
    for f in files:
        name = f.stem
        if name.startswith("0") and "_" in name:
            migrations.append((name, f))
    return migrations


def _load_migration_module(path: Path):
    """Load a migration module by file path (not a package import)."""
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        raise InvalidMigrationError(f"couldn't load {path}: no loader")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _validate_migration(module, name: str) -> dict:
    """Validate that a migration has the required fields.

    Returns: {"id", "os", "safe", "execute"} as loaded.
    """
    required = {"ID", "OS", "SAFE", "execute"}
    missing = required - set(dir(module))
    if missing:
        raise InvalidMigrationError(f"{name}: missing {missing}")

    mig_id = getattr(module, "ID")
    os_constraint = getattr(module, "OS")
    safe = getattr(module, "SAFE")
    execute_fn = getattr(module, "execute")

    if not isinstance(mig_id, str) or not mig_id.startswith("0"):
        raise InvalidMigrationError(f"{name}: ID '{mig_id}' doesn't start with 0")

    if os_constraint is not None and not isinstance(os_constraint, set):
        raise InvalidMigrationError(f"{name}: OS must be None or a set, not {type(os_constraint)}")

    if not isinstance(safe, bool):
        raise InvalidMigrationError(f"{name}: SAFE must be bool, not {type(safe)}")

    if not callable(execute_fn):
        raise InvalidMigrationError(f"{name}: execute must be callable")

    return {
        "id": mig_id,
        "os": os_constraint,
        "safe": safe,
        "execute": execute_fn,
    }


def _validate_discovery(migrations: list[dict]) -> None:
    """Validate that migration IDs are unique and in ascending order.

    Orphaned/deleted migrations are tolerated (gaps are OK).
    Raises InvalidMigrationError on duplicates or non-ascending order.
    """
    ids = [m["id"] for m in migrations]
    if len(ids) != len(set(ids)):
        seen = set()
        for mid in ids:
            if mid in seen:
                raise InvalidMigrationError(f"duplicate migration ID: {mid}")
            seen.add(mid)

    if not ids:
        return

    numbers = []
    for mid in ids:
        try:
            num = int(mid[:4])
            numbers.append(num)
        except ValueError:
            raise InvalidMigrationError(f"migration ID '{mid}' doesn't start with 4-digit number")

    for i in range(len(numbers) - 1):
        if numbers[i] >= numbers[i + 1]:
            raise InvalidMigrationError(f"migration numbers not ascending: {ids[i]} (={numbers[i]}) before {ids[i+1]} (={numbers[i+1]})")


def _current_os() -> str:
    """Return the current OS identifier: 'macos' or 'linux'."""
    import platform
    system = platform.system()
    if system == "Darwin":
        return "macos"
    elif system == "Linux":
        return "linux"
    else:
        return system.lower()


def _should_run_on_this_os(os_constraint: set[str] | None) -> bool:
    """Check if a migration should run on this OS."""
    if os_constraint is None:
        return True
    return _current_os() in os_constraint


def _source_hash(path: Path) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _engine_commit() -> str | None:
    """The engine's HEAD commit, or None when git can't say."""
    import subprocess
    try:
        r = subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[1]), "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def discover() -> list[dict]:
    """Discover and validate all migrations in lib/migrations/.

    Returns: list of dicts: {"id", "os", "safe", "execute", "path"}
    Raises InvalidMigrationError on any validation failure.
    """
    discovered = _discover_migrations()
    migrations = []

    for module_name, file_path in discovered:
        module = _load_migration_module(file_path)
        mig = _validate_migration(module, module_name)
        mig["path"] = file_path
        mig["source_hash"] = _source_hash(file_path)
        migrations.append(mig)

    _validate_discovery(migrations)
    return migrations


def status(conn=None) -> dict:
    """Report the status of all migrations: which have been applied, which are pending, which failed.

    Returns: {"applied": [...], "pending": [...], "failed": [...]}
    """
    if conn is None:
        import history_store as hs
        conn = hs.connect(DB_PATH)
        close_conn = True
    else:
        close_conn = False

    try:
        import history_store as hs2
        applied = []
        pending = []
        failed = []
        changed = []

        all_migrations = discover()
        recorded_dict = {r["migration_id"]: r for r in hs2.list_migrations(conn)} if conn else {}

        for mig in all_migrations:
            mid = mig["id"]
            rec = recorded_dict.get(mid)

            if not rec:
                pending.append({"id": mid, "reason": "not yet run"})
            elif rec["status"] == "applied":
                applied.append({"id": mid, "engine_commit": rec.get("engine_commit")})
                if rec.get("source_hash") != mig.get("source_hash"):
                    # edited after it ran on this machine (or recorded before hashes were kept): never silently trusted
                    changed.append({"id": mid, "detail": "the migration file changed after it was applied here"})
            elif rec["status"] == "failed":
                failed.append({"id": mid, "detail": rec["detail"]})
            elif rec["status"] == "skipped":
                applied.append({"id": mid, "reason": "skipped (not on this OS)"})
            elif rec["status"] == "pending" or rec["status"] == "queued":
                pending.append({"id": mid, "reason": "queued for approval"})

        return {
            "applied": applied,
            "pending": pending,
            "failed": failed,
            "changed": changed,
        }
    finally:
        if close_conn:
            conn.close()


def pending() -> list[dict]:
    """Return migrations waiting for approval (SAFE=False and not yet run).

    Returns: list of {"id", "reason"} dicts.
    """
    all_migrations = discover()
    pending_migs = []

    import history_store as hs
    conn = hs.connect(DB_PATH)
    try:
        recorded = {r["migration_id"]: r for r in hs.list_migrations(conn)}
    finally:
        conn.close()

    for mig in all_migrations:
        if mig["safe"]:
            continue
        mid = mig["id"]
        rec = recorded.get(mid)
        if not rec or rec["status"] not in ("applied", "skipped", "failed"):
            pending_migs.append({
                "id": mid,
                "reason": "awaiting approval (SAFE=False)" if not rec else f"status: {rec['status']}"
            })

    return pending_migs


class SkipMigration(Exception):
    """Signal to skip a migration and record it as 'skipped' rather than 'applied' or 'failed'."""


def run_due_migrations(allow_ids: set[str] | None = None) -> dict:
    """Execute migrations that are due: all SAFE=True, plus any in allow_ids.

    Returns: {"applied": [...], "skipped": [...], "failed": [...]} with details.
    """
    import fcntl
    import history_store as hs

    _ensure_migrations_dir()
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    lock_path = DB_PATH.parent / "migration.lock"
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)

    allow_ids = allow_ids or set()

    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return {"applied": [], "skipped": [], "failed": []}

        sys.modules["migration_runner"] = sys.modules[__name__]

        all_migrations = discover()
        commit = _engine_commit()
        conn = hs.connect(DB_PATH)
        try:
            recorded = {r["migration_id"]: r for r in hs.list_migrations(conn)}

            applied = []
            skipped = []
            failed = []

            for mig in all_migrations:
                mid = mig["id"]
                rec = recorded.get(mid)

                if rec and rec["status"] in ("applied", "skipped"):
                    continue

                should_run = mig["safe"] or mid in allow_ids
                if not should_run:
                    # An unapproved migration blocks further execution.
                    # Only OS skips and SkipMigration exceptions allow the run to continue.
                    if not rec:
                        hs.record_migration(conn, mid, "queued", detail="awaiting approval", engine_commit=commit, source_hash=mig["source_hash"])
                    failed.append({"id": mid, "error": "awaiting approval (SAFE=False)"})
                    break

                if not _should_run_on_this_os(mig["os"]):
                    hs.record_migration(conn, mid, "skipped", detail=f"not on {_current_os()}", engine_commit=commit, source_hash=mig["source_hash"])
                    skipped.append(mid)
                    continue

                try:
                    mig["execute"](conn)
                    hs.record_migration(conn, mid, "applied", engine_commit=commit, source_hash=mig["source_hash"])
                    applied.append(mid)
                except SkipMigration as exc:
                    hs.record_migration(conn, mid, "skipped", detail=str(exc), engine_commit=commit, source_hash=mig["source_hash"])
                    skipped.append(mid)
                except MigrationError as exc:
                    hs.record_migration(conn, mid, "failed", detail=str(exc), engine_commit=commit, source_hash=mig["source_hash"])
                    failed.append({"id": mid, "error": str(exc)})
                    break
                except Exception as exc:
                    hs.record_migration(conn, mid, "failed", detail=f"unexpected: {exc}", engine_commit=commit, source_hash=mig["source_hash"])
                    failed.append({"id": mid, "error": f"unexpected: {exc}"})
                    break
        finally:
            conn.close()

        return {
            "applied": applied,
            "skipped": skipped,
            "failed": failed,
        }
    finally:
        os.close(lock_fd)


def main() -> None:
    """CLI entry point: migration_runner.py {run|status} [--allow <id>] [--json]"""
    if len(sys.argv) < 2:
        print("usage: migration_runner.py {run|status} [--allow <id>] [--json]", file=sys.stderr)
        sys.exit(1)

    cmd = sys.argv[1]
    allow_ids = set()
    json_out = False

    i = 2
    while i < len(sys.argv):
        if sys.argv[i] == "--allow":
            if i + 1 >= len(sys.argv):
                print("--allow requires an ID", file=sys.stderr)
                sys.exit(1)
            allow_ids.add(sys.argv[i + 1])
            i += 2
        elif sys.argv[i] == "--json":
            json_out = True
            i += 1
        else:
            print(f"unknown flag: {sys.argv[i]}", file=sys.stderr)
            sys.exit(1)

    try:
        if cmd == "run":
            result = run_due_migrations(allow_ids if allow_ids else None)
        elif cmd == "status":
            result = status()
        else:
            print(f"unknown command: {cmd}", file=sys.stderr)
            sys.exit(1)

        if json_out:
            print(json.dumps(result, indent=2))
        else:
            if cmd == "run":
                print(f"Applied: {result['applied']}")
                print(f"Skipped: {result['skipped']}")
                if result["failed"]:
                    print(f"Failed: {result['failed']}")
                    sys.exit(1)
            else:
                print(json.dumps(result, indent=2))
    except Exception as exc:  # noqa: BLE001
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
