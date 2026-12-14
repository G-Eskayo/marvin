"""Quick sanity check for health_checks migrations functions.

    ~/.agents/venv/bin/python -m pytest lib/tests/test_health_checks_migrations.py -v
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_health_checks_imports():
    """Verify that health_checks module can be imported."""
    import health_checks  # noqa: F401


def test_migration_check_functions_exist():
    """Verify that migration check functions are defined."""
    import health_checks

    assert hasattr(health_checks, "check_migrations")
    assert hasattr(health_checks, "check_migrations_everywhere")
    assert callable(health_checks.check_migrations)
    assert callable(health_checks.check_migrations_everywhere)


def test_check_migrations_everywhere_emits_unknown_on_remote_failure():
    """Defect fix: When remote probe fails, emit _unknown() instead of silently dropping row.

    When SSH fails, timeout, or JSON is unparseable, the result should include an
    'unknown' severity result for that device, not silently omit it."""
    import health_checks
    import machine_profile

    with mock.patch.object(machine_profile, "remote_devices", return_value={
        "mac-mini-1": {"tailscale_hostname": "mini.internal"},
        "macbook-pro-1": {"tailscale_hostname": "laptop.internal"},
    }):
        with mock.patch.object(machine_profile, "registry_id", return_value="some-other-device"):
            with mock.patch("subprocess.run") as mock_run:
                mock_run.return_value = mock.Mock(returncode=1, stdout=b"")

                results = health_checks.check_migrations_everywhere({})

    assert len(results) == 2
    ids = [r["id"] for r in results]
    assert "migrations:mini" in ids
    assert "migrations:laptop" in ids

    for result in results:
        assert result["severity"] == "unknown"
        assert "couldn't connect" in result["detail"]
