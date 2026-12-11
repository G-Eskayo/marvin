"""Migration 0004: Apply legacy add-on grants to new feature-gate system.

When add-ons became feature-gated (marvin#647), all existing add-ons were already in use.
This migration grants them all, so nothing silently turns off. It's idempotent and respects
explicit prior choices (if portfolio was already set False, it stays False).

If instance.json doesn't exist yet, this is recorded as 'skipped' (not 'failed') — the
instance is still being set up and may not need this migration.
"""
import json
import sys
from pathlib import Path

ID = "0004_addon_legacy_grant"
OS = None
SAFE = True


def execute(conn) -> None:
    """Apply legacy add-on grants to instance.json."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import addon_migrate
    import instance as inst
    from migration_runner import MigrationError, SkipMigration

    instance_dir = inst.instance_dir()
    instance_json = instance_dir / "instance.json"

    if not instance_json.exists():
        raise SkipMigration(f"instance.json not found at {instance_json} (instance not yet set up)")

    try:
        config = json.loads(instance_json.read_text())
    except (ValueError, UnicodeDecodeError) as exc:
        raise MigrationError(f"instance.json is not valid JSON: {exc}") from exc

    original = json.dumps(config, sort_keys=True)
    config = addon_migrate.apply_legacy_grant(config)
    updated = json.dumps(config, sort_keys=True)

    if original != updated:
        try:
            instance_json.write_text(json.dumps(config, indent=2, sort_keys=True) + "\n")
        except OSError as exc:
            raise MigrationError(f"failed to write instance.json: {exc}") from exc
