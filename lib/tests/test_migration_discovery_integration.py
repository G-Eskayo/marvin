"""Integration test: verify that the actual migrations in lib/migrations/ can be discovered.

    ~/.agents/venv/bin/python -m pytest lib/tests/test_migration_discovery_integration.py -v
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import migration_runner as mr


def test_discover_actual_migrations():
    """Verify that the actual migration files in lib/migrations/ can be discovered."""
    migrations = mr.discover()

    assert len(migrations) >= 4, "Should have at least 4 migrations"
    ids = [m["id"] for m in migrations]

    expected = ["0001_install_gh_gate", "0002_history_store_schema", "0003_ticket_stage_names", "0004_addon_legacy_grant"]
    for exp_id in expected:
        assert exp_id in ids, f"Migration {exp_id} not found in {ids}"


def test_actual_migrations_have_valid_attributes():
    """Verify that actual migrations have valid ID, OS, SAFE, and execute attributes."""
    migrations = mr.discover()

    for mig in migrations:
        assert "id" in mig and isinstance(mig["id"], str)
        assert "os" in mig and (mig["os"] is None or isinstance(mig["os"], set))
        assert "safe" in mig and isinstance(mig["safe"], bool)
        assert "execute" in mig and callable(mig["execute"])


def test_migration_ids_are_sequential():
    """Verify that migration IDs are sequential with no gaps."""
    migrations = mr.discover()
    ids = [m["id"] for m in migrations]

    for i, mid in enumerate(ids):
        expected_num = i + 1
        actual_num = int(mid[:4])
        assert actual_num == expected_num, f"Migration {mid} has number {actual_num}, expected {expected_num}"


def test_0003_ticket_stage_migration_is_idempotent():
    """Defect fix: 0003 migration must be idempotent; retries should not duplicate events.

    The migration:
    1. Deduplicates events by (timestamp, full JSON representation)
    2. Writes with indent=2
    3. Cleans up source file
    4. Can be safely retried without duplicating events
    """
    import tempfile
    import json as json_module

    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)

        # Create old-format stage file + pre-existing new-format file to trigger merge
        (tmpdir / "1.json").write_text(json_module.dumps([
            {"stage": "claimed", "timestamp": "2026-01-01T00:00:01Z"},
        ]))

        (tmpdir / "g-eskayo__marvin-1.json").write_text(json_module.dumps([
            {"stage": "executing", "timestamp": "2026-01-01T00:00:00Z"},
        ]))

        # Create a minimal database (not actually used by 0003)
        db_path = tmpdir / "test.db"
        import history_store as hs
        db = hs.connect(db_path)

        try:
            # Import 0003 migration and patch ticket_stages.STAGES_DIR
            import ticket_stages as ts
            with mock.patch.object(ts, "STAGES_DIR", tmpdir):
                from importlib import import_module
                mig_0003 = import_module("migrations.0003_ticket_stage_names",
                                       package=str(Path(__file__).resolve().parents[1]))

                # First run: 1.json merges into g-eskayo__marvin-1.json
                mig_0003.execute(db)

                # Verify content is merged correctly
                content = json_module.loads((tmpdir / "g-eskayo__marvin-1.json").read_text())
                assert len(content) == 2, f"Expected 2 merged events, got {len(content)}: {content}"
                # Verify sort order by timestamp
                assert content[0]["stage"] == "executing"
                assert content[1]["stage"] == "claimed"
                # Verify formatting (indented)
                text = (tmpdir / "g-eskayo__marvin-1.json").read_text()
                assert "\n" in text and text.count("\n") > 1

                # Second run (idempotency check)
                # Recreate the old file to simulate a retry scenario
                (tmpdir / "1.json").write_text(json_module.dumps([
                    {"stage": "claimed", "timestamp": "2026-01-01T00:00:01Z"},
                ]))

                # Re-run the migration
                mig_0003.execute(db)

                # Verify no duplicates were created
                content_after_retry = json_module.loads((tmpdir / "g-eskayo__marvin-1.json").read_text())
                assert len(content_after_retry) == 2, f"Expected 2 events after retry, got {len(content_after_retry)}: {content_after_retry}"
                # Verify the "claimed" event is not duplicated
                stages = [e.get("stage") for e in content_after_retry]
                assert stages.count("claimed") == 1, "Event 'claimed' should not be duplicated after retry"
        finally:
            db.close()
