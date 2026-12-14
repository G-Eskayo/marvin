#!/usr/bin/env python3
"""History store (ADR 0066, marvin#449): one SQLite record of what MARVIN did on both Macs.

Jobs keep appending to their JSONL logs, which are now *outboxes*. This module moves new outbox lines into this Mac's
store, `~/.agents/var/marvin.db` (#621: one store per Mac, MARVIN-owned, never under ~/.claude), on the Mini, the
laptop's over ssh whenever it's reachable. The database is the record.

The store used to be `~/.claude/history.db`. The first no-argument connect() on each Mac copies it in once (migrate()):
under one flock, from one read snapshot, verified by row count and content hash, then renamed into place. The old file
is never deleted here; it stays in place as a backup.

Complexity (north star #1):
- load: O(new lines x log n). A cursor per outbox (device, path) remembers the byte offset and inode, so a run reads
  only what was appended since the last one. The cursor commits in the same transaction as the rows, so a crash
  redoes a load and never skips one.
- rotation: bin/gh rewrites gh-calls.jsonl in place with its newer half once it passes 5 MB, so an offset can end up
  pointing into the middle of different lines. A fingerprint of the bytes just before the offset catches that, and the
  file is read once from the start (at most 5 MB). Loading is idempotent, so the re-read adds only what's new.
- queries: O(log n + k) on the (stream, ts) index.

A line's identity is a hash of (device, stream, line): the same line twice from one Mac is one record, from two Macs
two. A line that isn't valid JSON is still stored (ts NULL): once outboxes are trimmed the database is the only copy.

Usage: history_store.py [stream ...]   (default: gh-calls gh-budget; run every 5 min on the Mini by launchd)
       history_store.py --replica-max | --apply < rows | --digest ID   (run over ssh against another Mac's copy)

The laptop's copy (G3): after each load the Mini ships the rows the copy doesn't have yet (id > the copy's max, at
most SHIP_LIMIT per run), so it costs O(new rows). Ids are kept, so the copy is identical. Once a week a digest of
every row's hash is compared on both sides (O(n), weekly). A row already in the copy with different content is a
divergence: the run fails loudly instead of skipping it.
"""
from __future__ import annotations
import hashlib
import json
import os
import shlex
import sqlite3
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
DB_PATH = HOME / ".agents" / "var" / "marvin.db"  # this Mac's one store (#621)
OLD_DB_PATH = HOME / ".claude" / "history.db"  # where it lived before #621: copied in once, then left as a backup
LOGS_REL = "~/.claude/logs"
FINGERPRINT_BYTES = 64
HOME_DEVICE = "mac-mini-1"  # the database's home: the only Mac that loads outboxes (ADR 0066)
SHIP_LIMIT = 50_000  # rows per run to the laptop's copy, so a long absence catches up in bounded steps
VERIFY_EVERY_S = 7 * 86400
DEFAULT_STREAMS = ["gh-calls", "gh-budget"]  # gh-budget: the allowance readings the GitHub usage chart draws (G4)
SSH_OPTS = ["-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]
COPY_PAGES = 4096  # pages per backup step (16 MB at 4 KB pages): bounded memory, and progress between steps

# Version 1 = #621. The old history.db is version 0 (same tables, no ticket column, no views). The schema is applied
# once per version inside one BEGIN IMMEDIATE, never on every connect: per-connect DROP/CREATE VIEW raced between two
# opens ("view already exists") and invalidated other connections' prepared statements.
SCHEMA_VERSION = 2   # 2: migrations_applied (#1195) and the vitals tables (#1227). Existing stores at 1 get both on
                     # their next open (the vitals tables came in without a version bump, so stores at 1 lacked them).
_SCHEMA = [
    """CREATE TABLE IF NOT EXISTS events(
        id INTEGER PRIMARY KEY,           -- rowid order: what the backup ships incrementally (G3)
        stream TEXT NOT NULL,
        device TEXT NOT NULL,
        ts REAL,                          -- epoch seconds; NULL when the line has no readable time
        hash BLOB NOT NULL UNIQUE,
        data TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS events_stream_ts ON events(stream, ts)",
    "CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)",
    """CREATE TABLE IF NOT EXISTS cursors(
        device TEXT NOT NULL,
        path TEXT NOT NULL,
        inode INTEGER NOT NULL,
        offset INTEGER NOT NULL,
        fingerprint BLOB NOT NULL,
        PRIMARY KEY(device, path))""",
    # Vitals flight recorder (#1227): 7-day raw, 90-day hourly, indefinite daily
    """CREATE TABLE IF NOT EXISTS vitals_samples(
        id INTEGER PRIMARY KEY,
        timestamp REAL NOT NULL,
        sample_data TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS vitals_samples_timestamp ON vitals_samples(timestamp)",
    """CREATE TABLE IF NOT EXISTS vitals_hourly(
        id INTEGER PRIMARY KEY,
        hour_timestamp REAL NOT NULL,
        sample_data TEXT NOT NULL)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS vitals_hourly_bucket ON vitals_hourly(hour_timestamp)",   # one bucket per hour
    """CREATE TABLE IF NOT EXISTS vitals_daily(
        id INTEGER PRIMARY KEY,
        day_timestamp REAL NOT NULL,
        sample_data TEXT NOT NULL)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS vitals_daily_bucket ON vitals_daily(day_timestamp)",      # one bucket per day
    """CREATE TABLE IF NOT EXISTS migrations_applied(
        migration_id TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        engine_commit TEXT,
        source_hash TEXT,
        detail TEXT,
        applied_at REAL NOT NULL)""",
]
# A virtual column (computed on read, no extra bytes per row, nothing to backfill or ship) so (ticket) can be indexed.
# json_valid first: a malformed line is still stored, and json_extract on it would raise.
_TICKET_COLUMN = ("ALTER TABLE events ADD COLUMN ticket GENERATED ALWAYS AS "
                  "(CASE WHEN json_valid(data) THEN json_extract(data, '$.ticket') END) VIRTUAL")
_SCHEMA_AFTER_COLUMNS = [
    "CREATE INDEX IF NOT EXISTS events_ticket ON events(ticket) WHERE ticket IS NOT NULL",  # most rows have none
    """CREATE VIEW IF NOT EXISTS gh_calls AS
        SELECT id, device, ts, json_extract(data, '$.caller') AS caller, json_extract(data, '$.cmd') AS cmd,
               json_extract(data, '$.rc') AS rc, json_extract(data, '$.ms') AS ms,
               json_extract(data, '$.priority') AS priority
        FROM events WHERE stream = 'gh-calls' AND json_valid(data)""",
]
MIGRATED_KEY = "migrated_from"


class Unreachable(Exception):
    """The other Mac couldn't be read (asleep, away, ssh refused). Its outbox waits; nothing is lost."""


class MigrationError(Exception):
    """The old history.db couldn't be copied in safely. Nothing was created and the old file is untouched."""


def _enable_wal(conn: sqlite3.Connection, wait_s: float = 30.0) -> None:
    """Switching a file to WAL needs an exclusive lock, and while another connection holds a write reservation SQLite
    refuses at once ("database is locked") without honouring the busy timeout: 13 of 60 four-thread opens of a new
    database failed that way (2026-10-15). Retry with backoff. Once set, WAL is stored in the file, so after the first
    open this returns at once."""
    import time
    delay, deadline = 0.01, time.monotonic() + wait_s
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as exc:
            if "locked" not in str(exc) or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.5)


def ensure_schema(conn: sqlite3.Connection) -> None:
    """O(1) when current: one PRAGMA read. Otherwise the upgrade runs once, in one transaction, re-checked under the
    write lock so a second opener that lost the race does nothing."""
    if conn.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        if conn.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            for stmt in _SCHEMA:
                conn.execute(stmt)
            if "ticket" not in {r[1] for r in conn.execute("PRAGMA table_xinfo(events)")}:
                conn.execute(_TICKET_COLUMN)
            for stmt in _SCHEMA_AFTER_COLUMNS:
                conn.execute(stmt)
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    """This Mac's store when path is None (migrating the old history.db in first, once); any other file otherwise."""
    if path is None:
        migrate()
        path = DB_PATH
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=30, isolation_level=None)  # transactions are explicit (BEGIN IMMEDIATE)
    conn.execute("PRAGMA busy_timeout=30000")
    _enable_wal(conn)
    ensure_schema(conn)
    return conn


# ── the one-time move of ~/.claude/history.db into marvin.db (#621) ─────────

_FINGERPRINT_ORDER = {"events": "id", "cursors": "device, path", "meta": "key"}
_FINGERPRINT_COLUMNS = {"events": "id, stream, device, ts, hash, data", "cursors": "*", "meta": "key, value"}


def _fingerprint(conn: sqlite3.Connection) -> dict:
    """{table: (rows, sha256 of every row in key order)} for the tables that hold history. O(n), once per migration."""
    present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    out = {}
    for table, order in _FINGERPRINT_ORDER.items():
        h, n = hashlib.sha256(), 0
        if table in present:
            for row in conn.execute(f"SELECT {_FINGERPRINT_COLUMNS[table]} FROM {table} ORDER BY {order}"):
                h.update(repr(tuple(row)).encode())
                n += 1
        out[table] = (n, h.hexdigest())
    return out


def _db_files(path: Path) -> list[Path]:
    return [path, *(path.with_name(path.name + s) for s in ("-wal", "-shm", "-journal"))]


def _remove(paths: Iterable[Path]) -> None:
    for p in paths:
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def _fsync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _open_target(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path, isolation_level=None)


def _marker(dst: Path) -> str | None:
    conn = sqlite3.connect(f"file:{dst}?mode=ro", uri=True, timeout=30)
    try:
        has_meta = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone()
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (MIGRATED_KEY,)).fetchone() if has_meta else None
        return row[0] if row else None
    finally:
        conn.close()


def _build(tmp: Path, src: Path, pages: int, progress, on_snapshot) -> dict:
    """Build the complete store at tmp. With a source: copy it from one read snapshot and verify the copy against
    that same snapshot. A writer on the old file during the copy isn't blocked (WAL) and can't make the copy
    inconsistent; what it wrote after the snapshot is re-read from its outbox by the next load (the copied cursor is
    the snapshot's)."""
    target = _open_target(tmp)
    try:
        expected = None
        if src.exists():
            source = sqlite3.connect(src, timeout=30, isolation_level=None)
            try:
                source.execute("PRAGMA query_only=1")  # the old file is a backup: this never writes it
                source.execute("BEGIN")
                expected = _fingerprint(source)  # the read snapshot starts here and holds for the copy
                if on_snapshot:
                    on_snapshot()
                source.backup(target, pages=pages, progress=progress)
                source.execute("ROLLBACK")
            finally:
                source.close()
            actual = _fingerprint(target)
            if actual != expected:
                raise MigrationError(f"verify failed: the copy of {src} doesn't match it ({actual} vs {expected})")
        ensure_schema(target)
        rows = expected["events"][0] if expected else 0
        marker = {"path": str(src).replace(str(HOME), "~", 1), "rows": rows,
                  "digest": expected["events"][1] if expected else None, "at": datetime.now().astimezone().isoformat()}
        target.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (MIGRATED_KEY, json.dumps(marker)))
        check = target.execute("PRAGMA quick_check").fetchone()[0]
        if check != "ok":
            raise MigrationError(f"the copy of {src} failed its integrity check: {check}")
        target.execute("PRAGMA journal_mode=DELETE")  # one self-contained file to rename; connect() turns WAL back on
        return {"status": "migrated" if expected else "fresh", "rows": rows, "digest": marker["digest"]}
    finally:
        target.close()


def migrate(dst: Path | None = None, src: Path | None = None, *, pages: int = COPY_PAGES,
            progress: Callable | None = None, on_snapshot: Callable[[], None] | None = None) -> dict:
    """Copy the old history.db into marvin.db once. Every check (does the store exist, does it carry the marker)
    happens under one flock, so a rerun or a second concurrent caller sees either nothing or the finished store and
    does nothing. The store appears only by an atomic rename of a fully built, verified file, so it's never half
    there. O(rows) once; after that O(1): a lock and one key lookup.

    {"status": "done"} when already migrated, "migrated" or "fresh" (no old file) when this call built it."""
    import fcntl
    dst, src = Path(dst or DB_PATH), Path(src or OLD_DB_PATH)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".migrating")
    lock_fd = os.open(dst.with_name(dst.name + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        if dst.exists():
            try:
                marker = _marker(dst)
            except sqlite3.DatabaseError as exc:
                raise MigrationError(f"{dst} exists but can't be read ({exc}); it is left as it is") from exc
            if marker is None and src.exists():
                raise MigrationError(f"{dst} exists without a migration marker while {src} is still there: "
                                     "refusing to merge or overwrite either; move one aside")
            return {"status": "done"}
        _remove(_db_files(tmp) + _db_files(dst)[1:])  # a crashed earlier attempt, or a stale -wal that'd replay
        try:
            out = _build(tmp, src, pages, progress, on_snapshot)
            _fsync(tmp)
            os.replace(tmp, dst)
            _fsync(dst.parent)
        except sqlite3.Error as exc:
            _remove(_db_files(tmp))
            raise MigrationError(f"couldn't copy {src} into {dst}: {exc}") from exc
        except BaseException:
            _remove(_db_files(tmp))
            raise
        return out
    finally:
        os.close(lock_fd)  # closing releases the flock


def _ts(record: dict) -> float | None:
    for key in ("t", "at", "timestamp", "ts"):
        value = record.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if isinstance(value, str):
            try:
                return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
    return None


def _hash(device: str, stream: str, line: str) -> bytes:
    return hashlib.sha256(f"{device}\0{stream}\0{line}".encode()).digest()[:16]


def load(conn: sqlite3.Connection, stream: str, device: str, lines: Iterable[str]) -> dict:
    """Insert lines; blank lines are skipped. Runs inside the caller's transaction when there is one."""
    out = {"added": 0, "duplicate": 0, "malformed": 0}
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            ts = _ts(record) if isinstance(record, dict) else None
        except ValueError:
            ts = None
            out["malformed"] += 1
        cur = conn.execute("INSERT OR IGNORE INTO events(stream, device, ts, hash, data) VALUES (?, ?, ?, ?, ?)",
                           (stream, device, ts, _hash(device, stream, line), line))
        out["added" if cur.rowcount else "duplicate"] += 1
    return out


# ── reading an outbox from a byte offset ────────────────────────────────────

def read_local(path: Path | str, from_byte: int) -> tuple[int, int, bytes] | None:
    """(inode, size, bytes from from_byte) or None when the file doesn't exist."""
    path = Path(path).expanduser()
    try:
        with open(path, "rb") as f:
            st = os.fstat(f.fileno())
            f.seek(from_byte)
            return st.st_ino, st.st_size, f.read()
    except FileNotFoundError:
        return None


def remote_read_command(path: str, from_byte: int) -> str:
    """A shell command for `ssh host <cmd>` that prints "<inode> <size>" then the bytes from from_byte.
    `~/` becomes "$HOME"/ so the rest of the path is quoted and can never run as a command."""
    path_expr = f'"$HOME"/{shlex.quote(path[2:])}' if path.startswith("~/") else shlex.quote(path)
    return (f"f={path_expr}; if [ ! -f \"$f\" ]; then echo MISSING; exit 0; fi; "
            # GNU stat (Linux, mac-mini-2012) first; BSD stat (macOS) rejects -c and falls through to -f.
            f"{{ stat -c '%i %s' \"$f\" 2>/dev/null || stat -f '%i %z' \"$f\"; }} && tail -c +{int(from_byte) + 1} \"$f\"")


def parse_remote_reply(reply: bytes) -> tuple[int, int, bytes] | None:
    head, _, payload = reply.partition(b"\n")
    if head.strip() == b"MISSING":
        return None
    inode, size = head.split()
    return int(inode), int(size), payload


def ssh_reader(host: str, path: str) -> Callable[[int], tuple[int, int, bytes] | None]:
    def read(from_byte: int):
        try:
            result = subprocess.run(["ssh", *SSH_OPTS, host, remote_read_command(path, from_byte)],
                                    capture_output=True, timeout=120)
        except subprocess.TimeoutExpired as exc:
            raise Unreachable(f"ssh to {host} timed out") from exc
        if result.returncode != 0:
            raise Unreachable(result.stderr.decode(errors="replace").strip()[:200] or f"ssh exit {result.returncode}")
        return parse_remote_reply(result.stdout)
    return read


def load_source(conn: sqlite3.Connection, stream: str, device: str, path: str,
                read: Callable[[int], tuple[int, int, bytes] | None]) -> dict:
    """Load what one outbox gained since the last run. Rows and cursor commit together."""
    row = conn.execute("SELECT inode, offset, fingerprint FROM cursors WHERE device = ? AND path = ?",
                       (device, path)).fetchone()
    got, buf_start, start = None, 0, 0
    if row:
        inode, offset, fingerprint = row
        back = min(offset, FINGERPRINT_BYTES)
        got = read(offset - back)  # re-read the bytes just before the offset to check they're the same ones
        if got and got[0] == inode and got[1] >= offset and hashlib.sha256(got[2][:back]).digest() == fingerprint:
            buf_start, start = offset - back, offset
        else:  # replaced, truncated or rewritten in place: read it all once; loading is idempotent
            got = None
    if got is None:
        got = read(0)
        if got is None:
            return {"skipped": "missing"}
    inode, buf = got[0], got[2]

    end = buf.rfind(b"\n") + 1  # a half-written last line waits for its newline
    new_offset = buf_start + end if end > start - buf_start else start
    lines = buf[start - buf_start:new_offset - buf_start].decode("utf-8", errors="replace").splitlines()
    fingerprint = hashlib.sha256(buf[max(0, new_offset - FINGERPRINT_BYTES - buf_start):new_offset - buf_start]).digest()

    conn.execute("BEGIN IMMEDIATE")
    try:
        out = load(conn, stream, device, lines)
        conn.execute("INSERT OR REPLACE INTO cursors(device, path, inode, offset, fingerprint) VALUES (?, ?, ?, ?, ?)",
                     (device, path, inode, new_offset, fingerprint))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return out


def load_sources(conn: sqlite3.Connection, stream: str,
                 sources: list[tuple[str, str, Callable[[int], tuple[int, int, bytes] | None]]]) -> dict:
    """{device: result}; one unreachable Mac never stops the others."""
    results = {}
    for device, path, read in sources:
        try:
            results[device] = load_source(conn, stream, device, path, read)
        except Unreachable as exc:
            results[device] = {"skipped": f"unreachable: {exc}"}
    return results


def tail_since(path: Path | str, since_ts: float, chunk: int = 65536) -> list[dict]:
    """The records in a JSONL log newer than since_ts, oldest first, reading backwards from the end only as far as
    it needs: O(k + chunk), not O(file). A half-written last line is skipped; lines with no readable time are kept
    only if they sit among newer lines."""
    try:
        f = open(path, "rb")
    except (FileNotFoundError, IsADirectoryError):
        return []
    with f:
        f.seek(0, 2)
        pos = f.tell()
        data = b""
        while pos > 0:
            n = min(chunk, pos)
            pos -= n
            f.seek(pos)
            data = f.read(n) + data
            nl = data.find(b"\n")
            if pos > 0 and nl == -1:
                continue
            first = (data[nl + 1:] if pos > 0 else data).split(b"\n", 1)[0]
            try:
                ts = _ts(json.loads(first))
            except (ValueError, AttributeError):
                ts = None
            if ts is not None and ts <= since_ts:
                break
    if pos > 0:
        data = data[data.find(b"\n") + 1:]
    data = data[:data.rfind(b"\n") + 1]
    out = []
    for line in data.splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and (_ts(record) or 0) > since_ts:
            out.append(record)
    return out


# ── the laptop's copy (G3, marvin#456): same ids, shipped incrementally ─────

def max_id(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COALESCE(MAX(id), 0) FROM events").fetchone()[0]


def tip(conn: sqlite3.Connection) -> tuple[int, bytes | None]:
    """(highest id, its hash): what a copy reports so the Mini can check the copy still matches, in O(log n)."""
    row = conn.execute("SELECT id, hash FROM events ORDER BY id DESC LIMIT 1").fetchone()
    return (row[0], row[1]) if row else (0, None)


def rows_after(conn: sqlite3.Connection, after_id: int, limit: int) -> list[tuple]:
    return conn.execute("SELECT id, stream, device, ts, hash, data FROM events WHERE id > ? ORDER BY id LIMIT ?",
                        (after_id, limit)).fetchall()


def encode_rows(rows: Iterable[tuple]) -> bytes:
    """One JSON array per line: json escapes newlines, so a record can never split a line."""
    return b"".join(json.dumps([r[0], r[1], r[2], r[3], r[4].hex(), r[5]]).encode() + b"\n" for r in rows)


def decode_rows(wire: bytes) -> list[tuple]:
    rows = []
    for line in wire.splitlines():
        try:
            i, stream, device, ts, h, data = json.loads(line)
            rows.append((i, stream, device, ts, bytes.fromhex(h), data))
        except (ValueError, TypeError):
            continue  # a line cut off by a dropped connection: the next run sends it again
    return rows


def apply_rows(conn: sqlite3.Connection, rows: Iterable[tuple]) -> dict:
    """Idempotent. A row whose id (or hash) is already there with different content is a divergence: counted."""
    out = {"applied": 0, "already": 0, "conflict": 0}
    conn.execute("BEGIN IMMEDIATE")
    try:
        for row in rows:
            cur = conn.execute("INSERT OR IGNORE INTO events(id, stream, device, ts, hash, data) VALUES (?, ?, ?, ?, ?, ?)", row)
            if cur.rowcount:
                out["applied"] += 1
                continue
            same = conn.execute("SELECT 1 FROM events WHERE id = ? AND hash = ?", (row[0], row[4])).fetchone()
            out["already" if same else "conflict"] += 1
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return out


def ship(conn: sqlite3.Connection, remote_tip: Callable[[], tuple[int, bytes | None]],
         apply: Callable[[list[tuple]], dict], limit: int = SHIP_LIMIT) -> dict:
    """Send the rows the copy doesn't have yet: O(new rows). First check the copy's last row is ours (O(log n)):
    if something wrote into the copy, its ids run ahead and a plain "id > max" would skip the divergence."""
    try:
        top, top_hash = remote_tip()
    except Unreachable as exc:
        return {"skipped": f"unreachable: {exc}"}
    if top:
        ours = conn.execute("SELECT hash FROM events WHERE id = ?", (top,)).fetchone()
        if not ours or ours[0] != top_hash:
            return {"sent": 0, "applied": 0, "already": 0, "conflict": 1}
    rows = rows_after(conn, top, limit)
    if not rows:
        return {"sent": 0, "applied": 0, "already": 0, "conflict": 0}
    try:
        return {"sent": len(rows), **apply(rows)}
    except Unreachable as exc:
        return {"skipped": f"unreachable: {exc}"}


def digest(conn: sqlite3.Connection, upto_id: int) -> str:
    """Fingerprint of every row up to upto_id. O(n): run weekly, not every 5 minutes."""
    h = hashlib.sha256()
    for (row_hash,) in conn.execute("SELECT hash FROM events WHERE id <= ? ORDER BY id", (upto_id,)):
        h.update(row_hash)
    return h.hexdigest()


def _remote(host: str, args: str, stdin: bytes | None = None) -> bytes:
    cmd = f"cd ~/.agents && venv/bin/python lib/history_store.py {args}"
    try:
        result = subprocess.run(["ssh", *SSH_OPTS, host, cmd], input=stdin, capture_output=True, timeout=600)
    except subprocess.TimeoutExpired as exc:
        raise Unreachable(f"ssh to {host} timed out") from exc
    if result.returncode != 0:
        raise Unreachable(result.stderr.decode(errors="replace").strip()[-200:] or f"ssh exit {result.returncode}")
    return result.stdout


def ship_to(conn: sqlite3.Connection, host: str, now: float | None = None) -> dict:
    """Ship to one Mac's copy over ssh, and once a week compare digests."""
    import time
    def remote_tip():
        top, _, h = _remote(host, "--replica-max").decode().strip().partition(" ")
        return int(top or 0), (bytes.fromhex(h) if h else None)
    out = ship(conn, remote_tip, lambda rows: json.loads(_remote(host, "--apply", encode_rows(rows))))
    if out.get("skipped"):
        return out
    now = now or time.time()
    key = f"verified:{host}"
    last = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if not last or now - float(last[0]) >= VERIFY_EVERY_S:
        try:
            top = remote_tip()[0]
            same = _remote(host, f"--digest {top}").strip().decode() == digest(conn, top)
        except Unreachable as exc:
            return {**out, "verify": f"skipped: {exc}"}
        out["verify"] = "match" if same else f"MISMATCH up to row {top}"
        if same:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, str(now)))
    return out


def require_home() -> None:
    import machine_profile
    me = machine_profile.registry_id()
    if me != HOME_DEVICE:
        raise SystemExit(f"history_store loads outboxes only on {HOME_DEVICE} (this is {me}): the other Macs hold copies")


def default_sources(stream: str) -> list[tuple[str, str, Callable]]:
    """This Mac's outbox plus every other registered Mac's, read over Tailscale ssh."""
    import machine_profile
    path = f"{LOGS_REL}/{stream}.jsonl"
    local = Path(path).expanduser()
    sources = [(machine_profile.registry_id(), path, lambda b: read_local(local, b))]
    for device, info in machine_profile.remote_devices().items():
        host = info.get("tailscale_hostname")
        if host:
            sources.append((device, path, ssh_reader(host, path)))
    return sources


def _vitals_fields(sample: dict) -> dict[str, float]:
    """The numeric top-level fields of one sample (bools and nested lists like processes don't aggregate)."""
    return {k: float(v) for k, v in sample.items()
            if k != "timestamp" and isinstance(v, (int, float)) and not isinstance(v, bool) and v == v}


def _merge_bucket(parts: list[dict]) -> dict:
    """Combine buckets ({count, fields: {name: {min, max, mean}}}) into one; means are weighted by sample count."""
    count = sum(p["count"] for p in parts)
    fields: dict[str, dict] = {}
    weight: dict[str, int] = {}
    for p in parts:
        for name, f in p["fields"].items():
            n = f.get("n", p["count"])
            cur = fields.get(name)
            if cur is None:
                fields[name] = {"min": f["min"], "max": f["max"], "sum": f["mean"] * n}
                weight[name] = n
            else:
                cur["min"], cur["max"] = min(cur["min"], f["min"]), max(cur["max"], f["max"])
                cur["sum"] += f["mean"] * n
                weight[name] += n
    out = {name: {"min": f["min"], "max": f["max"], "mean": round(f["sum"] / weight[name], 6)} for name, f in fields.items()}
    for name, f in out.items():
        if weight[name] != count:
            f["n"] = weight[name]           # the field was missing from some samples: keep its own count for re-merging
    return {"count": count, "fields": out}


def rollup_vitals(conn: sqlite3.Connection, now: float | None = None) -> dict:
    """Roll raw vitals samples up into hourly and daily buckets, then prune (#1227; rewritten for #1597's review).

    Retention: raw 7 days, hourly 90 days, daily for good. Each bucket is {count, fields: {name: {min, max, mean}}} over
    every sample in it, recomputed whenever its period has raw (or hourly) rows, so a sample arriving later in an hour
    already rolled up updates that hour. Order matters: aggregate first, prune after, and prune only whole hours (raw)
    and whole days (hourly), so a Mac that was off for more than 7 days rolls its old samples up before they go and a
    bucket is never recomputed from a partly pruned period. Cost: one read of the raw table (7 days) and one of the
    touched days' hourly rows; writes are one upsert per touched bucket. Returns counts of what it did."""
    import time
    import json as _json
    now = time.time() if now is None else now
    raw_cutoff = (now - 7 * 86400) // 3600 * 3600              # whole hours
    hourly_cutoff = (now - 90 * 86400) // 86400 * 86400        # whole days

    conn.execute("BEGIN IMMEDIATE")
    try:
        hours: dict[float, list[dict]] = {}
        for ts, data in conn.execute("SELECT timestamp, sample_data FROM vitals_samples"):
            try:
                sample = _json.loads(data)
            except (TypeError, ValueError):
                continue
            if not isinstance(sample, dict):
                continue
            fields = _vitals_fields(sample)
            hours.setdefault(float(ts // 3600 * 3600), []).append(
                {"count": 1, "fields": {k: {"min": v, "max": v, "mean": v} for k, v in fields.items()}})
        for hour_ts, parts in hours.items():
            conn.execute("INSERT INTO vitals_hourly(hour_timestamp, sample_data) VALUES (?, ?) "
                         "ON CONFLICT(hour_timestamp) DO UPDATE SET sample_data = excluded.sample_data",
                         (hour_ts, _json.dumps(_merge_bucket(parts))))

        days = sorted({h // 86400 * 86400 for h in hours})
        for day_ts in days:
            parts = []
            for (data,) in conn.execute("SELECT sample_data FROM vitals_hourly WHERE hour_timestamp >= ? AND hour_timestamp < ?",
                                        (day_ts, day_ts + 86400)):
                try:
                    b = _json.loads(data)
                except (TypeError, ValueError):
                    continue
                if isinstance(b, dict) and isinstance(b.get("count"), int) and isinstance(b.get("fields"), dict):
                    parts.append(b)
            if parts:
                conn.execute("INSERT INTO vitals_daily(day_timestamp, sample_data) VALUES (?, ?) "
                             "ON CONFLICT(day_timestamp) DO UPDATE SET sample_data = excluded.sample_data",
                             (float(day_ts), _json.dumps(_merge_bucket(parts))))

        raw_pruned = conn.execute("DELETE FROM vitals_samples WHERE timestamp < ?", (raw_cutoff,)).rowcount
        hourly_pruned = conn.execute("DELETE FROM vitals_hourly WHERE hour_timestamp < ?", (hourly_cutoff,)).rowcount
        conn.execute("COMMIT")
        return {"raw_pruned": raw_pruned, "hourly_buckets": len(hours), "daily_buckets": len(days),
                "hourly_pruned": hourly_pruned}
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def run(streams: list[str] | None = None, db_path: Path | None = None) -> dict:
    conn = connect(db_path)
    try:
        result = {stream: load_sources(conn, stream, default_sources(stream)) for stream in (streams or DEFAULT_STREAMS)}
        # Rollup vitals after loading
        try:
            result["vitals_rollup"] = rollup_vitals(conn)
        except Exception as e:
            result["vitals_rollup"] = {"error": str(e)}
        return result
    finally:
        conn.close()


def main(streams: list[str] | None = None) -> dict:
    import job_events
    import machine_profile

    @job_events.reported("history-load", "History store load")
    def _run():
        require_home()
        results = run(streams)
        for stream, devices in results.items():
            job_events.step(stream, "; ".join(f"{d}: {r.get('skipped') or str(r.get('added', 0)) + ' new'}"
                                              for d, r in devices.items()))
        conn = connect()
        try:
            # Copies go to the Macs only: mac-mini-2012 holds untrusted code and must never hold MARVIN's history.
            for device, info in machine_profile.remote_macs().items():
                host = info.get("tailscale_hostname")
                if not host:
                    continue
                shipped = ship_to(conn, host)
                results.setdefault("copies", {})[device] = shipped
                job_events.step(f"copy to {device}", shipped.get("skipped") or
                                f"{shipped['applied']} sent" + (f", verify {shipped['verify']}" if "verify" in shipped else ""))
                if shipped.get("conflict") or "MISMATCH" in str(shipped.get("verify", "")):
                    raise RuntimeError(f"{device}'s copy has diverged from the record: {shipped}")
        finally:
            conn.close()
        return results
    return _run()


def _replica_cli(args: list[str]) -> None:
    """What the Mini runs on another Mac over ssh, against that Mac's copy."""
    conn = connect()
    try:
        if args[0] == "--replica-max":
            top, h = tip(conn)
            print(f"{top} {h.hex() if h else ''}".strip())
        elif args[0] == "--apply":
            print(json.dumps(apply_rows(conn, decode_rows(sys.stdin.buffer.read()))))
        elif args[0] == "--digest":
            print(digest(conn, int(args[1])))
    finally:
        conn.close()


# ── migration ledger accessors ──────────────────────────────────────────────────

def record_migration(conn: sqlite3.Connection, migration_id: str, status: str,
                    engine_commit: str | None = None, source_hash: str | None = None,
                    detail: str | None = None) -> None:
    """Record a migration attempt: status one of 'pending', 'applied', 'skipped', 'failed'."""
    conn.execute(
        "INSERT OR REPLACE INTO migrations_applied(migration_id, status, engine_commit, source_hash, detail, applied_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (migration_id, status, engine_commit, source_hash, detail, datetime.now().timestamp())
    )


def get_migration(conn: sqlite3.Connection, migration_id: str) -> dict | None:
    """Fetch a migration's last recorded state."""
    row = conn.execute(
        "SELECT migration_id, status, engine_commit, source_hash, detail, applied_at FROM migrations_applied WHERE migration_id = ?",
        (migration_id,)
    ).fetchone()
    if row:
        return {
            "migration_id": row[0],
            "status": row[1],
            "engine_commit": row[2],
            "source_hash": row[3],
            "detail": row[4],
            "applied_at": row[5]
        }
    return None


def list_migrations(conn: sqlite3.Connection) -> list[dict]:
    """List all recorded migrations, newest first."""
    rows = conn.execute(
        "SELECT migration_id, status, engine_commit, source_hash, detail, applied_at FROM migrations_applied ORDER BY applied_at DESC"
    ).fetchall()
    return [
        {
            "migration_id": row[0],
            "status": row[1],
            "engine_commit": row[2],
            "source_hash": row[3],
            "detail": row[4],
            "applied_at": row[5]
        }
        for row in rows
    ]


if __name__ == "__main__":
    if sys.argv[1:2] and sys.argv[1].startswith("--"):
        _replica_cli(sys.argv[1:])
    else:
        result = main(sys.argv[1:] or None)
        if sys.stdout.isatty():  # launchd runs every 5 min: a log line each time would grow forever
            print(json.dumps(result, indent=2))
