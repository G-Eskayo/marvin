"""Migration 0003: Rename ticket stage logs to project-keyed names.

Ticket stage logs were originally named by number alone (for MARVIN) or repo-number
(for other projects). This migration renames them to owner__repo-number format using
migrate_ticket_stages.plan() and applies the migration directly.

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
    import json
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
        try:
            old_data = mts._read(src)
            new_data = mts._read(dst)

            if not old_data and dst.exists():
                # Nothing to merge from src, just clean it up
                if src.exists():
                    src.unlink()
                continue

            # Merge and deduplicate by (timestamp, full json representation)
            # This makes retries idempotent: re-running the same merge produces the same result
            seen = {}
            for e in old_data + new_data:
                key = (e.get("timestamp"), json.dumps(e, sort_keys=True))
                if key not in seen:
                    seen[key] = e

            merged = sorted(seen.values(), key=lambda e: e.get("timestamp", ""))
            dst.write_text(json.dumps(merged, indent=2))

            if src.exists():
                src.unlink()
        except OSError as exc:
            raise MigrationError(f"failed to migrate {src} to {dst}: {exc}") from exc
