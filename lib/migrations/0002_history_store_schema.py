"""Migration 0002: Ensure history_store schema is initialized.

This migration calls history_store.migrate() to set up the marvin.db database with the
events, cursors, meta, and migrations_applied tables. It's idempotent: if the schema is
already there, it does nothing.
"""
import sys
from pathlib import Path

ID = "0002_history_store_schema"
OS = None
SAFE = True


def execute(conn) -> None:
    """Ensure the history store schema is set up."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import history_store as hs
    from migration_runner import MigrationError

    try:
        result = hs.migrate()
    except hs.MigrationError as exc:
        raise MigrationError(f"history_store migration failed: {exc}") from exc
