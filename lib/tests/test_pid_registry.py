#!/usr/bin/env python3
"""Tests for pid_registry.py (marvin#1227)."""
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pid_registry  # noqa: E402


class TestPidRegistry:
    """Test PID registry CRUD operations."""

    def setup_method(self):
        """Create a temporary registry for each test."""
        self.temp_dir = tempfile.TemporaryDirectory()
        self.registry_dir = Path(self.temp_dir.name)
        self.registry_path = self.registry_dir / "registry.json"

        # Patch the registry paths
        self.patcher_dir = patch.object(pid_registry, 'REGISTRY_DIR', self.registry_dir)
        self.patcher_path = patch.object(pid_registry, 'REGISTRY_PATH', self.registry_path)
        self.patcher_dir.start()
        self.patcher_path.start()

    def teardown_method(self):
        """Clean up patches and temp directory."""
        self.patcher_dir.stop()
        self.patcher_path.stop()
        self.temp_dir.cleanup()

    def test_register_pid(self):
        """Register a PID with metadata."""
        pid_registry.register(1234, "my-job", "job", cwd="/home/user")
        pids = pid_registry.list_pids()
        assert len(pids) == 1
        assert pids[0]["pid"] == 1234
        assert pids[0]["label"] == "my-job"
        assert pids[0]["kind"] == "job"

    def test_unregister_pid(self):
        """Remove a PID from the registry."""
        pid_registry.register(1234, "my-job", "job")
        pid_registry.register(5678, "other-job", "job")

        pid_registry.unregister(1234)
        pids = pid_registry.list_pids()
        assert len(pids) == 1
        assert pids[0]["pid"] == 5678

    def test_list_pids(self):
        """List all registered PIDs."""
        pid_registry.register(100, "job-1", "job")
        pid_registry.register(200, "job-2", "job")
        pid_registry.register(300, "helper-1", "helper")

        pids = pid_registry.list_pids()
        assert len(pids) == 3
        assert all(p["pid"] in [100, 200, 300] for p in pids)

    def test_get_pids_by_kind(self):
        """Filter PIDs by kind."""
        pid_registry.register(100, "job-1", "job")
        pid_registry.register(200, "helper-1", "helper")
        pid_registry.register(300, "agent-1", "agent")

        jobs = pid_registry.get_pids_by_kind("job")
        assert len(jobs) == 1
        assert jobs[0]["pid"] == 100

        helpers = pid_registry.get_pids_by_kind("helper")
        assert len(helpers) == 1
        assert helpers[0]["pid"] == 200

    def test_prune_dead_pids(self):
        """Remove dead PIDs from registry."""
        pid_registry.register(1, "init", "job")  # init always exists
        pid_registry.register(999999, "ghost-job", "job")  # very unlikely to exist

        result = pid_registry.prune()
        assert result["removed"] > 0 or result["alive"] > 0
        assert result["alive"] + result["removed"] == 2

    def test_registry_persistence(self):
        """Registry persists across saves/loads."""
        pid_registry.register(100, "job-1", "job")
        pid_registry.register(200, "job-2", "job")

        # Reload from disk
        reloaded = pid_registry.list_pids()
        assert len(reloaded) == 2
        assert any(p["pid"] == 100 for p in reloaded)
        assert any(p["pid"] == 200 for p in reloaded)

    def test_empty_registry(self):
        """Empty registry returns empty list."""
        pids = pid_registry.list_pids()
        assert len(pids) == 0

    def test_register_overwrites_existing_pid(self):
        """Re-registering a PID updates its metadata."""
        pid_registry.register(100, "old-label", "job")
        pid_registry.register(100, "new-label", "helper")

        pids = pid_registry.list_pids()
        assert len(pids) == 1
        assert pids[0]["label"] == "new-label"
        assert pids[0]["kind"] == "helper"


class TestCommandLineInterface:
    """Test pid_registry.py as a CLI tool."""

    def setup_method(self):
        """Create a temporary registry for each test."""
        self.temp_dir = tempfile.TemporaryDirectory()
        self.registry_dir = Path(self.temp_dir.name)
        self.registry_path = self.registry_dir / "registry.json"

        # Patch the registry paths
        self.patcher_dir = patch.object(pid_registry, 'REGISTRY_DIR', self.registry_dir)
        self.patcher_path = patch.object(pid_registry, 'REGISTRY_PATH', self.registry_path)
        self.patcher_dir.start()
        self.patcher_path.start()

    def teardown_method(self):
        """Clean up patches and temp directory."""
        self.patcher_dir.stop()
        self.patcher_path.stop()
        self.temp_dir.cleanup()

    def test_register_command(self):
        """'register' subcommand adds a PID."""
        rc = pid_registry.main(["register", "--pid", "100", "--label", "my-job", "--kind", "job"])
        assert rc == 0
        pids = pid_registry.list_pids()
        assert len(pids) == 1

    def test_unregister_command(self):
        """'unregister' subcommand removes a PID."""
        pid_registry.register(100, "job", "job")
        rc = pid_registry.main(["unregister", "--pid", "100"])
        assert rc == 0
        pids = pid_registry.list_pids()
        assert len(pids) == 0

    def test_list_command(self):
        """'list' subcommand shows all PIDs."""
        pid_registry.register(100, "job-1", "job")
        pid_registry.register(200, "job-2", "job")
        rc = pid_registry.main(["list"])
        assert rc == 0

    def test_prune_command(self):
        """'prune' subcommand removes dead PIDs."""
        pid_registry.register(999999, "ghost", "job")
        rc = pid_registry.main(["prune"])
        assert rc == 0

    def test_prune_with_json_output(self, capsys):
        """'prune --json' outputs JSON."""
        pid_registry.register(999999, "ghost", "job")
        pid_registry.main(["prune", "--json"])
        captured = capsys.readouterr()
        result = json.loads(captured.out)
        assert "removed" in result
        assert "alive" in result


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
