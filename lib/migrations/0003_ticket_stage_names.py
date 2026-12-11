"""Migration 0003: Rename ticket stage logs to project-keyed names.

Ticket stage logs were originally named by number alone (for MARVIN) or repo-number
(for other projects). This migration renames them to owner__repo-number format using
migrate_ticket_stages.plan() and migrate_ticket_stages.apply_move().

Idempotent: deduplicates events by (timestamp, data) pair so retries produce no duplicates.

See lib/migrate_ticket_stages.py for details.
"""
import sys
from pathlib import Path

ID = "0003_ticket_stage_names"
OS = None
SAFE = True


def execute(conn) -> None:
    """Rename ticket stage files to the new naming convention, with idempotent merge."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import ticket_stages as ts
    import migrate_ticket_stages as mts
    from migration_runner import MigrationError

    directory = ts.STAGES_DIR
    if not directory.exists():
        return

    moves = mts.plan(directory)
    if not moves:
        return

    for src, dst in moves:
        # The one move logic, shared with the CLI: atomic, idempotent, never deletes an unreadable log.
        try:
            mts.apply_move(src, dst)
        except (OSError, mts.UnreadableStageLog) as exc:
            raise MigrationError(f"failed to migrate {src} to {dst}: {exc}") from exc
