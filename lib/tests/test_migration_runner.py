"""Tests for migration_runner.py (ADR #NNN).

    ~/.agents/venv/bin/python -m pytest lib/tests/test_migration_runner.py -v
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import migration_runner as mr
import history_store as hs


@pytest.fixture
def db(tmp_path):
    """Create a fresh database for testing."""
    conn = hs.connect(tmp_path / "test.db")
    yield conn
    conn.close()


@pytest.fixture
def migrations_dir(tmp_path):
    """Create a temporary migrations directory and patch it."""
    mig_dir = tmp_path / "migrations"
    mig_dir.mkdir()
    with mock.patch.object(mr, "MIGRATIONS_DIR", mig_dir):
        yield mig_dir


def _create_safe_migration(directory: Path, name: str, should_fail: bool = False) -> Path:
    """Create a simple safe migration that marks itself as applied."""
    path = directory / f"000{len(list(directory.glob('*.py'))) + 1}_{name}.py"
    num = path.stem[0:4]
    code = f'''
ID = "{path.stem}"
OS = None
SAFE = True

def execute(conn):
    pass
'''
    if should_fail:
        code = code.replace("pass", 'raise __import__("migration_runner").MigrationError("test failure")')

    path.write_text(code)
    return path


def _create_unsafe_migration(directory: Path, name: str) -> Path:
    """Create a migration that requires approval."""
    path = directory / f"000{len(list(directory.glob('*.py'))) + 1}_{name}.py"
    code = f'''
ID = "{path.stem}"
OS = None
SAFE = False

def execute(conn):
    pass
'''
    path.write_text(code)
    return path


def _create_os_specific_migration(directory: Path, name: str, os_set: set[str]) -> Path:
    """Create a migration with OS constraints."""
    path = directory / f"000{len(list(directory.glob('*.py'))) + 1}_{name}.py"
    os_repr = repr(os_set)
    code = f'''
ID = "{path.stem}"
OS = {os_repr}
SAFE = True

def execute(conn):
    pass
'''
    path.write_text(code)
    return path


# ── discovery ────────────────────────────────────────────────────────────────

def test_discover_finds_migrations_in_order(migrations_dir):
    _create_safe_migration(migrations_dir, "first")
    _create_safe_migration(migrations_dir, "second")
    _create_safe_migration(migrations_dir, "third")

    migs = mr.discover()
    assert len(migs) == 3
    ids = [m["id"] for m in migs]
    assert ids[0] < ids[1] < ids[2]


def test_discovery_validates_ids(migrations_dir):
    """Duplicate IDs should raise InvalidMigrationError. Gaps are tolerated."""
    _create_safe_migration(migrations_dir, "first")
    _create_safe_migration(migrations_dir, "second")

    # Create a file with skipped number - this is OK now (gaps tolerated)
    (migrations_dir / "0004_fourth.py").write_text('''
ID = "0004_fourth"
OS = None
SAFE = True
def execute(conn):
    pass
''')

    # This should not raise since gaps are tolerated
    migs = mr.discover()
    assert len(migs) == 3

    # But duplicates should raise
    (migrations_dir / "0001_duplicate.py").write_text('''
ID = "0001_first"
OS = None
SAFE = True
def execute(conn):
    pass
''')

    with pytest.raises(mr.InvalidMigrationError, match="duplicate"):
        mr.discover()


def test_migration_must_have_required_fields(migrations_dir):
    """A migration missing ID, OS, SAFE, or execute should raise InvalidMigrationError."""
    (migrations_dir / "0001_bad.py").write_text('''
ID = "0001_bad"
OS = None
# missing SAFE and execute
''')

    with pytest.raises(mr.InvalidMigrationError):
        mr.discover()


# ── status and pending ────────────────────────────────────────────────────────

def test_status_shows_applied_migrations(tmp_path, migrations_dir):
    _create_safe_migration(migrations_dir, "first")
    _create_safe_migration(migrations_dir, "second")

    db_path = tmp_path / "test.db"
    db = hs.connect(db_path)
    try:
        hs.record_migration(db, "0001_first", "applied")
        hs.record_migration(db, "0002_second", "pending")

        with mock.patch.object(mr, "DB_PATH", db_path):
            status = mr.status(db)

        assert len(status["applied"]) == 1
        assert len(status["pending"]) == 1
        assert status["applied"][0]["id"] == "0001_first"
    finally:
        db.close()


def test_pending_returns_unsafe_migrations(tmp_path, migrations_dir):
    _create_safe_migration(migrations_dir, "safe_one")
    _create_unsafe_migration(migrations_dir, "unsafe_one")
    _create_unsafe_migration(migrations_dir, "unsafe_two")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        pending = mr.pending()

    assert len(pending) == 2
    ids = [p["id"] for p in pending]
    assert "0002_unsafe_one" in ids
    assert "0003_unsafe_two" in ids
    assert "0001_safe_one" not in ids


# ── execution ────────────────────────────────────────────────────────────────

def test_run_due_migrations_executes_safe_ones(tmp_path, migrations_dir):
    """run_due_migrations should execute all SAFE=True migrations."""
    _create_safe_migration(migrations_dir, "first")
    _create_safe_migration(migrations_dir, "second")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations()

    assert len(result["applied"]) == 2
    assert len(result["failed"]) == 0

    db = hs.connect(db_path)
    try:
        migs = hs.list_migrations(db)
        assert len(migs) == 2
        assert all(m["status"] == "applied" for m in migs)
    finally:
        db.close()


def test_run_due_migrations_stops_on_failure(tmp_path, migrations_dir):
    """Execution should stop at the first failure."""
    _create_safe_migration(migrations_dir, "first")
    _create_safe_migration(migrations_dir, "fails", should_fail=True)
    _create_safe_migration(migrations_dir, "third")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations()

    assert len(result["applied"]) == 1
    assert len(result["failed"]) == 1

    db = hs.connect(db_path)
    try:
        migs = hs.list_migrations(db)
        assert len(migs) == 2  # first applied, second failed
        assert migs[0]["status"] == "failed"
        assert migs[1]["status"] == "applied"
    finally:
        db.close()


def test_run_due_migrations_skips_applied_ones(tmp_path, migrations_dir):
    """Already-applied migrations should not run again."""
    _create_safe_migration(migrations_dir, "first")
    _create_safe_migration(migrations_dir, "second")

    db_path = tmp_path / "test.db"
    db = hs.connect(db_path)
    try:
        hs.record_migration(db, "0001_first", "applied")
    finally:
        db.close()

    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations()

    assert len(result["applied"]) == 1
    assert result["applied"][0] == "0002_second"


def test_run_due_migrations_handles_allow_ids(tmp_path, migrations_dir):
    """The --allow flag should enable SAFE=False migrations."""
    _create_safe_migration(migrations_dir, "safe")
    _create_unsafe_migration(migrations_dir, "unsafe")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations(allow_ids={"0002_unsafe"})

    assert len(result["applied"]) == 2

    db = hs.connect(db_path)
    try:
        migs = hs.list_migrations(db)
        assert len(migs) == 2
        assert all(m["status"] == "applied" for m in migs)
    finally:
        db.close()


def test_run_due_migrations_respects_os_constraints(tmp_path, migrations_dir):
    """Migrations with OS constraints should be skipped on other OS."""
    _create_os_specific_migration(migrations_dir, "macos_only", {"macos"})
    _create_safe_migration(migrations_dir, "universal")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        with mock.patch.object(mr, "_current_os", return_value="linux"):
            result = mr.run_due_migrations()

    assert len(result["applied"]) == 1
    assert len(result["skipped"]) == 1

    db = hs.connect(db_path)
    try:
        migs = hs.list_migrations(db)
        statuses = {m["migration_id"]: m["status"] for m in migs}
        assert statuses["0001_macos_only"] == "skipped"
        assert statuses["0002_universal"] == "applied"
    finally:
        db.close()


def test_skip_migration_exception_records_as_skipped(tmp_path, migrations_dir):
    """Raising SkipMigration should record the migration as 'skipped'."""
    code = '''
ID = "0001_skipme"
OS = None
SAFE = True

def execute(conn):
    raise __import__("migration_runner").SkipMigration("not applicable here")
'''
    (migrations_dir / "0001_skipme.py").write_text(code)

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations()

    assert len(result["skipped"]) == 1

    db = hs.connect(db_path)
    try:
        mig = hs.get_migration(db, "0001_skipme")
        assert mig["status"] == "skipped"
    finally:
        db.close()


def test_migrations_idempotent_across_runs(tmp_path, migrations_dir):
    """Running migrations twice should not re-execute them."""
    _create_safe_migration(migrations_dir, "once")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result1 = mr.run_due_migrations()
        result2 = mr.run_due_migrations()

    assert len(result1["applied"]) == 1
    assert len(result2["applied"]) == 0

    db = hs.connect(db_path)
    try:
        migs = hs.list_migrations(db)
        assert len(migs) == 1
    finally:
        db.close()


# ── history persistence ──────────────────────────────────────────────────────

def test_migration_records_persist_across_db_opens(tmp_path, migrations_dir):
    """Migration records should survive database close/open cycles."""
    _create_safe_migration(migrations_dir, "first")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        mr.run_due_migrations()

    db = hs.connect(db_path)
    try:
        migs = hs.list_migrations(db)
        assert len(migs) == 1
        assert migs[0]["status"] == "applied"
    finally:
        db.close()


# ── defect fixes ─────────────────────────────────────────────────────────────

def test_skip_migration_exception_consistency_when_imported(tmp_path, migrations_dir):
    """Defect fix: SkipMigration imported from migration should match the one in runner.

    When migration_runner runs as __main__, migrations import SkipMigration from it.
    Without sys.modules registration, this creates a second copy with different identity,
    so except SkipMigration never matches."""
    code = '''
ID = "0001_skiptest"
OS = None
SAFE = True

def execute(conn):
    from migration_runner import SkipMigration
    raise SkipMigration("test skip")
'''
    (migrations_dir / "0001_skiptest.py").write_text(code)

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations()

    assert len(result["skipped"]) == 1
    assert len(result["failed"]) == 0

    db = hs.connect(db_path)
    try:
        mig = hs.get_migration(db, "0001_skiptest")
        assert mig["status"] == "skipped"
    finally:
        db.close()


def test_non_blocking_lock_returns_early_if_already_running(tmp_path, migrations_dir):
    """Defect fix: flock should not block forever. Use LOCK_NB and return early.

    When one runner holds the lock, a second should return empty result, not block."""
    import fcntl

    _create_safe_migration(migrations_dir, "first")
    db_path = tmp_path / "test.db"
    lock_path = db_path.parent / "migration.lock"

    with mock.patch.object(mr, "DB_PATH", db_path):
        lock_fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            result = mr.run_due_migrations()
        finally:
            os.close(lock_fd)

    assert result["applied"] == []
    assert result["skipped"] == []
    assert result["failed"] == []


def test_lock_directory_created_if_missing(tmp_path, migrations_dir):
    """Defect fix: DB parent directory should be created before lock file is opened.

    On a fresh machine, ~/.agents/var may not exist yet."""
    _create_safe_migration(migrations_dir, "first")

    db_path = tmp_path / "fresh_machine" / "deeply" / "nested" / "test.db"
    assert not db_path.parent.exists()

    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations()

    assert db_path.parent.exists()
    assert len(result["applied"]) == 1


# ── defect fixes: unapproved migration stops run ──────────────────────────────

def test_unapproved_migration_stops_run_not_continues(tmp_path, migrations_dir):
    """Defect fix: An unapproved SAFE=False migration should STOP the entire run.

    Without --allow, encountering a SAFE=False migration should block further execution.
    Safe migrations after it should NOT run."""
    _create_safe_migration(migrations_dir, "safe_before")
    _create_unsafe_migration(migrations_dir, "unsafe_blocks")
    _create_safe_migration(migrations_dir, "safe_after")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations()

    # Only the first safe migration should run; the unsafe one blocks further execution
    assert len(result["applied"]) == 1, "Should run only 'safe_before'"
    assert result["applied"][0] == "0001_safe_before"
    assert len(result["failed"]) == 1
    assert result["failed"][0]["id"] == "0002_unsafe_blocks"
    assert "awaiting approval" in result["failed"][0]["error"]

    # Verify "safe_after" never got recorded as attempted
    db = hs.connect(db_path)
    try:
        migs = hs.list_migrations(db)
        ids = [m["migration_id"] for m in migs]
        assert "0003_safe_after" not in ids, "Safe migration after unsafe should not run"
    finally:
        db.close()


def test_allow_flag_unblocks_unsafe_migration(tmp_path, migrations_dir):
    """The --allow flag should enable SAFE=False migrations and let the run continue."""
    _create_safe_migration(migrations_dir, "safe_before")
    _create_unsafe_migration(migrations_dir, "unsafe_unblocked")
    _create_safe_migration(migrations_dir, "safe_after")

    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        result = mr.run_due_migrations(allow_ids={"0002_unsafe_unblocked"})

    # All three should run now
    assert len(result["applied"]) == 3
    ids = result["applied"]
    assert "0001_safe_before" in ids
    assert "0002_unsafe_unblocked" in ids
    assert "0003_safe_after" in ids


# ── defect fixes: gap tolerance ──────────────────────────────────────────────

def test_discovery_tolerates_deleted_migrations(tmp_path, migrations_dir):
    """Defect fix: Discovery should tolerate orphaned/deleted migrations (gaps are OK).

    If migration 0002 is deleted but 0001 and 0003 exist, discovery should succeed.
    Only duplicates and non-ascending order should be errors."""
    # Create 0001 and 0003 with a gap where 0002 would be
    (migrations_dir / "0001_first.py").write_text('''
ID = "0001_first"
OS = None
SAFE = True
def execute(conn):
    pass
''')
    (migrations_dir / "0003_third.py").write_text('''
ID = "0003_third"
OS = None
SAFE = True
def execute(conn):
    pass
''')

    # This should NOT raise; gaps are tolerated
    migs = mr.discover()
    assert len(migs) == 2
    ids = [m["id"] for m in migs]
    assert "0001_first" in ids
    assert "0003_third" in ids


def test_discovery_rejects_non_ascending_numbers(tmp_path, migrations_dir):
    """Discovery should reject migrations in non-ascending order."""
    _create_safe_migration(migrations_dir, "first")
    _create_safe_migration(migrations_dir, "second")

    # Manually create a file with lower number to break order
    (migrations_dir / "0001_bad.py").write_text('''
ID = "0001_bad"
OS = None
SAFE = True
def execute(conn):
    pass
''')

    with pytest.raises(mr.InvalidMigrationError, match="not ascending"):
        mr.discover()


# ── #1195 review ──

def test_an_existing_store_at_the_old_version_gets_the_ledger_table(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    hs.connect(p).close()                      # a full store, then made into one from before this change
    c = sqlite3.connect(p)
    c.execute("DROP TABLE migrations_applied")
    c.execute("PRAGMA user_version = 1")
    c.commit()
    c.close()
    db = hs.connect(p)
    try:
        assert hs.list_migrations(db) == []      # "no such table" before the version bump
        assert db.execute("PRAGMA user_version").fetchone()[0] == hs.SCHEMA_VERSION >= 2
    finally:
        db.close()


def test_an_applied_row_records_the_engine_commit_and_source_hash(tmp_path, migrations_dir, monkeypatch):
    _create_safe_migration(migrations_dir, "first")
    monkeypatch.setattr(mr, "_engine_commit", lambda: "abc123def")
    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        mr.run_due_migrations()
    db = hs.connect(db_path)
    try:
        row = hs.get_migration(db, "0001_first")
        assert row["engine_commit"] == "abc123def"
        assert row["source_hash"] == mr._source_hash(next(migrations_dir.glob("0001_*.py")))
    finally:
        db.close()


def test_a_migration_edited_after_it_was_applied_is_flagged(tmp_path, migrations_dir, monkeypatch):
    _create_safe_migration(migrations_dir, "first")
    db_path = tmp_path / "test.db"
    with mock.patch.object(mr, "DB_PATH", db_path):
        mr.run_due_migrations()
        f = next(migrations_dir.glob("0001_*.py"))
        f.write_text(f.read_text() + "\n# edited\n")
        st = mr.status()
    assert [m["id"] for m in st["changed"]] == ["0001_first"]


# ── 0003: the shared, atomic move ──

def _stage(path, events):
    path.write_text(json.dumps(events))


def test_apply_move_merges_once_and_removes_the_old_file(tmp_path):
    import migrate_ticket_stages as mts
    src, dst = tmp_path / "7.json", tmp_path / "G-Eskayo__marvin-7.json"
    a, b = {"timestamp": "1", "stage": "x"}, {"timestamp": "2", "stage": "y"}
    _stage(src, [a, b])
    _stage(dst, [b])
    mts.apply_move(src, dst)
    assert json.loads(dst.read_text()) == [a, b] and not src.exists()


def test_apply_move_never_deletes_an_unreadable_log(tmp_path):
    import migrate_ticket_stages as mts
    src, dst = tmp_path / "7.json", tmp_path / "G-Eskayo__marvin-7.json"
    src.write_text("{corrupt")
    with pytest.raises(mts.UnreadableStageLog):
        mts.apply_move(src, dst)
    assert src.read_text() == "{corrupt" and not dst.exists()


def test_apply_move_leaves_dst_whole_if_the_write_fails(tmp_path, monkeypatch):
    import migrate_ticket_stages as mts
    src, dst = tmp_path / "7.json", tmp_path / "G-Eskayo__marvin-7.json"
    _stage(src, [{"timestamp": "1"}])
    _stage(dst, [{"timestamp": "0"}])
    before = dst.read_text()
    monkeypatch.setattr(os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        mts.apply_move(src, dst)
    assert dst.read_text() == before and src.exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []


def test_apply_move_with_an_empty_old_file_and_no_new_one_writes_nothing(tmp_path):
    import migrate_ticket_stages as mts
    src, dst = tmp_path / "7.json", tmp_path / "G-Eskayo__marvin-7.json"
    _stage(src, [])
    mts.apply_move(src, dst)
    assert not dst.exists() and not src.exists()
