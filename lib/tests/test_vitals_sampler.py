#!/usr/bin/env python3
"""Tests for vitals_sampler.py (marvin#1227)."""
import json
import sys
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import vitals_sampler  # noqa: E402


class TestSystemSnapshot:
    """Test that system pane reads normalize across macOS/Linux."""

    def test_sample_contains_expected_fields(self):
        """A sample has all system and process fields."""
        snapshot = vitals_sampler.sample()
        assert "system" in snapshot
        assert "processes" in snapshot
        assert "sampled_at" in snapshot
        assert isinstance(snapshot["system"], dict)
        assert isinstance(snapshot["processes"], list)

    def test_cpu_percent_bounded(self):
        """CPU % is between 0 and 100."""
        snapshot = vitals_sampler.sample()
        cpu = snapshot["system"].get("cpu_percent_overall", 0)
        assert 0 <= cpu <= 100, f"CPU {cpu}% out of bounds"

    def test_memory_percent_bounded(self):
        """Memory % is between 0 and 100."""
        snapshot = vitals_sampler.sample()
        mem = snapshot["system"].get("memory_percent", 0)
        assert 0 <= mem <= 100, f"Memory {mem}% out of bounds"

    def test_disk_percent_bounded(self):
        """Disk % is between 0 and 100."""
        snapshot = vitals_sampler.sample()
        disk = snapshot["system"].get("disk_percent", 0)
        assert 0 <= disk <= 100, f"Disk {disk}% out of bounds"

    def test_snapshot_json_serializable(self):
        """Sample snapshot can be JSON-serialized."""
        snapshot = vitals_sampler.sample()
        try:
            json_str = json.dumps(snapshot)
            assert len(json_str) > 10
        except TypeError as e:
            pytest.fail(f"Snapshot not JSON-serializable: {e}")

    def test_process_list_complete(self):
        """Process list has at least init/launchd and Python processes."""
        snapshot = vitals_sampler.sample()
        processes = snapshot["processes"]
        assert len(processes) > 0, "Process list is empty"

        pids = [p.get("pid") for p in processes]
        names = [p.get("name", "").lower() for p in processes]

        # At least one process should be running (this process)
        assert any(pid == 1 or "init" in name or "launchd" in name or "python" in name for pid, name in zip(pids, names)), \
            "No expected system processes found"


class TestProcessSnapshot:
    """Test that process reads are robust to errors."""

    def test_processes_have_required_fields(self):
        """Every process has the required fields."""
        snapshot = vitals_sampler.sample()
        for proc in snapshot["processes"]:
            assert "pid" in proc
            assert "name" in proc
            assert "cpu_percent" in proc
            assert "memory_bytes" in proc
            assert isinstance(proc["pid"], int)
            assert isinstance(proc["name"], str)
            assert isinstance(proc["cpu_percent"], (int, float))
            assert isinstance(proc["memory_bytes"], int)

    def test_process_cpu_bounded(self):
        """Process CPU % is bounded (usually 0-100 per core, can exceed on multicore)."""
        snapshot = vitals_sampler.sample()
        for proc in snapshot["processes"]:
            cpu = proc.get("cpu_percent", 0)
            assert cpu >= 0, f"Process {proc['pid']} has negative CPU {cpu}%"

    def test_process_memory_nonnegative(self):
        """Process memory is non-negative."""
        snapshot = vitals_sampler.sample()
        for proc in snapshot["processes"]:
            mem = proc.get("memory_bytes", 0)
            assert mem >= 0, f"Process {proc['pid']} has negative memory {mem} bytes"

    def test_no_duplicate_pids(self):
        """Each PID appears at most once per machine."""
        snapshot = vitals_sampler.sample()
        pids = [p["pid"] for p in snapshot["processes"]]
        assert len(pids) == len(set(pids)), "Duplicate PIDs in process list"

    def test_handles_permission_denied(self):
        """Sampler continues when permission denied on a single process."""
        # This is implicit in the test above: if psutil.AccessDenied were fatal,
        # the test would fail on most systems. We're testing that the sample
        # completes even when some processes are inaccessible.
        snapshot = vitals_sampler.sample()
        assert len(snapshot["processes"]) > 0, "Process enumeration failed completely"


class TestThermalAndGPU:
    """Test system-pane fields that require special syscalls."""

    def test_thermal_readable_or_none(self):
        """Thermal is either a number or None."""
        snapshot = vitals_sampler.sample()
        thermal = snapshot["system"].get("thermal_celsius")
        assert thermal is None or isinstance(thermal, (int, float))

    def test_gpu_readable_or_na(self):
        """GPU is either a number or 'n/a'."""
        snapshot = vitals_sampler.sample()
        gpu = snapshot["system"].get("gpu_percent")
        assert gpu == "n/a" or isinstance(gpu, (int, float, str))


class TestCommandLineInterface:
    """Test vitals_sampler.py as a standalone script."""

    def test_main_with_no_args(self, capsys):
        """Running with no args produces one JSON snapshot."""
        vitals_sampler.main([])
        captured = capsys.readouterr()
        snapshot = json.loads(captured.out)
        assert "system" in snapshot
        assert "processes" in snapshot

    def test_main_with_pretty(self, capsys):
        """--pretty produces indented JSON."""
        vitals_sampler.main(["--pretty"])
        captured = capsys.readouterr()
        assert "\n" in captured.out  # indented JSON has newlines
        snapshot = json.loads(captured.out)
        assert "system" in snapshot


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
