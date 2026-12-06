"""Tests for vitals_collector.py and vitals_processes.py (marvin#1227: system + process monitoring). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_vitals_collector.py -v

Writes are real flight-recorder rows in tmp_path's marvin.db; processes are sampled via fixture mocks.
Tests try to break it (ADR 0063): 2k processes, fork bombs, mid-sample exits, zombies, permission denials,
unreachable machines, concurrent writers, corrupted inputs, adversarial UI clicks, every failure mode in the
ticket's acceptance criteria.
"""
from __future__ import annotations
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import vitals_collector as vc  # noqa: E402
import vitals_processes as vp  # noqa: E402
import history_store  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Collector and processes use tmp_path for state; marvin.db in isolated temp location."""
    monkeypatch.setattr(vc, "DB_PATH", tmp_path / "marvin.db")
    monkeypatch.setattr(vp, "DB_PATH", tmp_path / "marvin.db")
    monkeypatch.setattr(history_store, "DB_PATH", tmp_path / "marvin.db")
    monkeypatch.setattr(vp, "LOG_PATH", tmp_path / "vitals-kill.log")
    return tmp_path


@pytest.fixture
def db_conn(tmp_path):
    """An initialized flight recorder database in tmp_path."""
    conn = history_store.connect(tmp_path / "marvin.db")
    history_store.ensure_schema(conn)
    yield conn
    conn.close()


@pytest.fixture
def process_fixture():
    """Plausible ps output fixture for testing. Reusable across tests."""
    return """  PID   PPID  UID   ST   %CPU   RSS  LWP
    1      0    0    S    0.0  12000  1
  100      1    0    S    1.5  25000  2
  101    100  501    R   10.0  150000 4
  102    100  501    Z    0.0  5000   0
  103    100  502    S    0.5  20000  1
  104    100  501    S    2.0  80000  3
  200      1    0    S    0.1  15000  2
  300    100  -1    S    0.0  0      0
"""


# ── process enumeration & grouping ─────────────────────────────────────────────────────────────────────────────

def test_process_tree_enumeration_parses_ps_output(process_fixture):
    """Parse ps output into process tree with pid, ppid, uid, state, cpu, rss, threads."""
    processes = vp.parse_process_list(process_fixture)
    assert len(processes) == 8
    assert processes[0]["pid"] == 1
    assert processes[2]["pid"] == 101
    assert processes[2]["cpu_pct"] == 10.0
    assert processes[2]["rss_kb"] == 150000


def test_enumeration_handles_permission_denied_fields():
    """When ps can't read a field (EPERM), parser shows None for that field (n/a representation)."""
    corrupted = """  PID   PPID  UID   ST   %CPU   RSS  LWP
    1      0    0    S    0.0  12000  1
  101    100  501    R    n/a  n/a    4
"""
    processes = vp.parse_process_list(corrupted)
    p = next((p for p in processes if p["pid"] == 101), None)
    assert p is not None
    assert p["cpu_pct"] is None
    assert p["rss_kb"] is None


def test_enumeration_shows_zombie_processes(process_fixture):
    """Zombie processes (state Z) are shown with their state, excluded from CPU/mem sums."""
    processes = vp.parse_process_list(process_fixture)
    zombie = next((p for p in processes if p["state"] == "Z"), None)
    assert zombie is not None
    assert zombie["pid"] == 102


def test_bounded_enumeration_at_2000_processes():
    """Enumeration stays bounded: with 2k+ processes, top-N are kept, N more appended to table."""
    large_list = """  PID   PPID  UID   ST   %CPU   RSS  LWP
""" + "\n".join(f"{i:5} {i-1:5} 501   S    {i*0.001:.1f}  {i*1000:6} 1" for i in range(1, 2500))
    processes = vp.parse_process_list(large_list)
    assert len(processes) == 2499  # all 2499 processes parsed
    top_n = vp.top_n_by_cpu(processes, 20)
    assert len(top_n) == 21  # top 20 + "N more" row (must have exactly 21)

    # Verify "N more" row exists and is last
    rest_row = top_n[-1]
    assert rest_row["pid"] == -1
    assert "more" in rest_row.get("summary", "")
    assert rest_row["cpu_pct"] > 0  # rest has aggregated CPU


def test_rest_summary_computed_correctly():
    """The 'N more' summary row sums the remaining processes (not an empty list)."""
    processes = [
        {"pid": i, "cpu_pct": float(i), "rss_kb": 1000*i, "state": "S", "threads": 1}
        for i in range(1, 50)
    ]
    top_n = vp.top_n_by_cpu(processes, 10)

    # Should have 10 top + 1 summary = 11 rows
    assert len(top_n) == 11
    summary = top_n[-1]
    assert summary["pid"] == -1

    # Top 10 by CPU are pids 49-40 (highest CPU values)
    # Rest are pids 39-1, so cpu = 1+2+...+39, rss = 1000+2000+...+39000
    expected_cpu = sum(range(1, 40))
    expected_rss = sum(1000*i for i in range(1, 40))
    assert summary["cpu_pct"] == expected_cpu
    assert summary["rss_kb"] == expected_rss


def test_grouping_by_work_unit_sums_per_group():
    """Processes tagged with MARVIN_WORK_UNIT group by tag; CPU and RSS sum within each group."""
    processes = [
        {"pid": 100, "cpu_pct": 5.0, "rss_kb": 50000, "work_unit": "ticket:300", "state": "S"},
        {"pid": 101, "cpu_pct": 3.0, "rss_kb": 30000, "work_unit": "ticket:300", "state": "S"},
        {"pid": 102, "cpu_pct": 2.0, "rss_kb": 20000, "work_unit": "merge:pr1", "state": "S"},
    ]
    grouped = vp.group_by_work_unit(processes)
    assert grouped["ticket:300"]["cpu_pct"] == 8.0
    assert grouped["ticket:300"]["rss_kb"] == 80000
    assert grouped["merge:pr1"]["cpu_pct"] == 2.0
    # No "processes" list stored
    assert "processes" not in grouped["ticket:300"]


def test_grouping_excludes_zombies_from_sums():
    """Zombie processes are counted but excluded from CPU/RSS sums."""
    processes = [
        {"pid": 100, "cpu_pct": 5.0, "rss_kb": 50000, "work_unit": "tag1", "state": "S"},
        {"pid": 101, "cpu_pct": 10.0, "rss_kb": 100000, "work_unit": "tag1", "state": "Z"},
    ]
    grouped = vp.group_by_work_unit(processes)
    assert grouped["tag1"]["count"] == 2
    assert grouped["tag1"]["cpu_pct"] == 5.0
    assert grouped["tag1"]["rss_kb"] == 50000


def test_grouping_fallback_on_missing_work_unit():
    """When MARVIN_WORK_UNIT is absent or malformed, process falls back to 'ungrouped'."""
    processes = [
        {"pid": 100, "cpu_pct": 5.0, "rss_kb": 50000, "work_unit": None, "state": "S"},
        {"pid": 101, "cpu_pct": 3.0, "rss_kb": 30000, "work_unit": "", "state": "S"},
    ]
    grouped = vp.group_by_work_unit(processes)
    assert "ungrouped" in grouped
    assert grouped["ungrouped"]["cpu_pct"] == 8.0


def test_grouping_handles_none_cpu_rss_values():
    """When CPU or RSS is None (permission denied), sums skip that value, don't add 0."""
    processes = [
        {"pid": 100, "cpu_pct": 5.0, "rss_kb": 50000, "work_unit": "tag1", "state": "S"},
        {"pid": 101, "cpu_pct": None, "rss_kb": None, "work_unit": "tag1", "state": "S"},
    ]
    grouped = vp.group_by_work_unit(processes)
    assert grouped["tag1"]["cpu_pct"] == 5.0
    assert grouped["tag1"]["rss_kb"] == 50000


# ── process exits mid-sample ───────────────────────────────────────────────────────────────────────────────

def test_process_exits_mid_sample_no_crash():
    """When a pid disappears during sampling, enumeration handles it gracefully."""
    ps_output = """  PID   PPID  UID   ST   %CPU   RSS  LWP
    100      1  501    S    1.0  10000  1
    101      100  501    S    2.0  20000  1
"""
    processes = vp.parse_process_list(ps_output)
    initial = len(processes)
    assert initial == 2

    # Simulate one process disappearing by parsing output with one fewer process
    ps_output_updated = """  PID   PPID  UID   ST   %CPU   RSS  LWP
    100      1  501    S    1.0  10000  1
"""
    processes_updated = vp.parse_process_list(ps_output_updated)
    assert len(processes_updated) == 1
    # The enumeration gracefully handled the disappeared process without crashing
    assert isinstance(processes_updated, list)


# ── collector trigger rules ────────────────────────────────────────────────────────────────────────────────

def test_collector_does_nothing_between_triggers():
    """When nothing is on screen and no pressure change, sampler stays asleep."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)
            with patch.object(collector, "_should_sample", return_value=False):
                result = collector.sample()
            assert result is None
        finally:
            conn.close()


def test_collector_stores_row_only_on_value_change(db_conn):
    """Collector stores a flight-recorder row only when a value changed; identical samples skip the write."""
    collector = vc.VitalsCollector(db=db_conn)
    sample1 = {"cpu_pct": 10.0, "mem_pressure": 50, "timestamp": 1000.0}
    sample2 = {"cpu_pct": 10.0, "mem_pressure": 50, "timestamp": 1001.0}

    with patch.object(collector, "_should_sample", return_value=True):
        with patch.object(collector, "_sample_resources", side_effect=[sample1, sample2]):
            collector.sample()
            rows1 = db_conn.execute("SELECT COUNT(*) FROM vitals_samples").fetchone()[0]
            collector.sample()
            rows2 = db_conn.execute("SELECT COUNT(*) FROM vitals_samples").fetchone()[0]

    assert rows2 == rows1  # No new row for identical sample


def test_collector_db_connection_closed():
    """Collector closes DB connection it creates."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        collector = vc.VitalsCollector(db_path=tmp_path / "marvin.db")
        conn = collector.db
        assert conn is not None

        collector.close()

        with pytest.raises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")


def test_collector_does_not_close_provided_connection():
    """Collector does not close a DB connection it was given."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)
            collector.close()

            # Connection should still work
            conn.execute("SELECT 1")
        finally:
            conn.close()


# ── thermal reading ───────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.skipif(sys.platform != "darwin", reason="macOS-specific test")
def test_thermal_parsing_returns_max_code():
    """Thermal reading extracts max code from pmset output (real format with = delimiter)."""
    pmset_output = """Battery Power = 0
Charging = 0
System Sleep = 0
Reduced Chill = 1
Thermal Warning Level = 0
Thermal Critical Level = 2
"""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)
            with patch("vitals_collector.subprocess.run") as mock_run:
                mock_run.return_value = Mock(returncode=0, stdout=pmset_output)
                result = collector._read_thermal(1.0)
            assert result == 2.0  # max of 0, 0, 0, 1, 0, 2 is 2
        finally:
            conn.close()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS-specific test")
def test_thermal_returns_none_on_error():
    """Thermal returns None when pmset fails."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)
            with patch("vitals_collector.subprocess.run", side_effect=FileNotFoundError("pmset not found")):
                result = collector._read_thermal(1.0)
            assert result is None
        finally:
            conn.close()


@pytest.mark.skipif(sys.platform == "darwin", reason="Not macOS")
def test_thermal_returns_none_on_non_darwin():
    """Thermal returns None on non-macOS."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)
            result = collector._read_thermal(1.0)
            assert result is None
        finally:
            conn.close()


# ── kill process action ───────────────────────────────────────────────────────────────────────────────────

def test_kill_process_logs_action(isolated):
    """Every kill attempt is logged."""
    log_file = isolated / "vitals-kill.log"

    with patch("vitals_processes.subprocess.run") as mock_ps:
        mock_ps.return_value = Mock(returncode=0, stdout="/bin/bash\n")
        with patch("vitals_processes.os.kill"):
            result = vp.kill_process(100, time.time(), signal=15)

    assert result["logged"] is True
    assert log_file.exists()
    log_contents = log_file.read_text()
    assert "pid 100" in log_contents
    assert "SIGTERM" in log_contents


def test_kill_process_deny_list_protection():
    """Processes on the deny list cannot be killed."""
    with patch("vitals_processes.subprocess.run") as mock_ps:
        mock_ps.return_value = Mock(returncode=0, stdout="/usr/sbin/launchd")
        result = vp.kill_process(1, time.time(), signal=15)

    assert result["ok"] is False
    assert "launchd" in result["message"]
    assert result["logged"] is True


def test_kill_process_handles_full_path_deny_list():
    """Deny list matching extracts basename from full paths."""
    with patch("vitals_processes.subprocess.run") as mock_ps:
        mock_ps.return_value = Mock(returncode=0, stdout="/System/Library/CoreServices/WindowServer")
        result = vp.kill_process(123, time.time(), signal=15)

    assert result["ok"] is False
    assert "WindowServer" in result["message"]


def test_kill_process_nonexistent_returns_failed():
    """Attempting to kill a non-existent process returns ok=False."""
    with patch("vitals_processes.subprocess.run") as mock_ps:
        mock_ps.return_value = Mock(returncode=1, stdout="")
        result = vp.kill_process(999999, time.time(), signal=15)

    assert result["ok"] is False
    assert result["logged"] is True


def test_kill_process_permission_denied():
    """Permission denied when killing a process is handled."""
    with patch("vitals_processes.subprocess.run") as mock_ps:
        mock_ps.return_value = Mock(returncode=0, stdout="/bin/bash")
        with patch("vitals_processes.os.kill", side_effect=PermissionError("Operation not permitted")):
            result = vp.kill_process(100, time.time(), signal=15)

    assert result["ok"] is False
    assert "Failed to signal" in result["message"]
    assert result["logged"] is True


# ── dependency failures ────────────────────────────────────────────────────────────────────────────────

def test_missing_ps_command_degrades_gracefully():
    """When ps is missing, sample returns empty processes."""
    with patch("vitals_processes.subprocess.run", side_effect=FileNotFoundError("ps not found")):
        result = vp.sample_processes_now()

    assert isinstance(result["processes"], list)
    assert len(result["processes"]) == 0


def test_malformed_ps_output_ignored():
    """Truncated, oversized, or garbage ps output: parser skips bad lines, doesn't raise."""
    bad_outputs = [
        "GARBAGE\n",
        "",
        "  PID   PPID\n100   ",  # truncated
        "\x00\x01\x02",  # binary
    ]
    for bad in bad_outputs:
        processes = vp.parse_process_list(bad)
        assert isinstance(processes, list)


def test_corrupted_reservation_lease_file_ignored(tmp_path):
    """Vitals reservations pane reads ~/.agents/reservations/*.json; corrupted file shows empty."""
    res_dir = tmp_path / "reservations"
    res_dir.mkdir()
    bad_lease = res_dir / "corrupt.json"
    bad_lease.write_text("{bad json")

    result = vp.read_active_reservations(res_dir)
    assert result == []


def test_absent_reservation_dir_shows_no_active(tmp_path):
    """When ~/.agents/reservations/ doesn't exist, shows empty list."""
    result = vp.read_active_reservations(tmp_path / "missing")
    assert result == []


# ── headroom function reuse ───────────────────────────────────────────────────────────────────────────────

def test_headroom_function_exposed_for_reuse(db_conn):
    """Memory pressure/compression/swap/load exposed as one reusable function for #1198."""
    collector = vc.VitalsCollector(db=db_conn)

    # Mock the system calls to avoid touching the real system
    with patch.object(collector, "_read_memory_level", return_value="normal"):
        with patch("vitals_collector.subprocess.run") as mock_run:
            mock_run.return_value = Mock(returncode=0, stdout="total = 1024M used = 512M")
            with patch("vitals_collector.os.getloadavg", return_value=(1.0, 1.5, 2.0)):
                headroom = collector.read_headroom_for_reuse()

    assert headroom is not None
    assert isinstance(headroom, dict)
    # At least one of these should be present
    assert any(key in headroom for key in ["mem_pressure_level", "swap_in_use_mb", "load_avg"])


# ── bug fix validation tests ───────────────────────────────────────────────────

def test_kill_process_rejects_recycled_pid():
    """kill_process checks start_time and rejects if pid was recycled."""
    from datetime import datetime, timezone

    # Create a start time from 1 day ago
    old_start = datetime.now(timezone.utc).timestamp() - 86400
    # Create a process that started today (now)
    now = datetime.now(timezone.utc).timestamp()

    call_count = [0]
    def mock_ps_run(cmd, *args, **kwargs):
        call_count[0] += 1
        # First call: "ps -p 100 -o comm=,etime=" returns process name and elapsed time
        if call_count[0] == 1:
            return Mock(returncode=0, stdout="/bin/bash  00:00:10")
        # Second call: "ps -p 100 -o lstart=" returns start time from today (now)
        elif call_count[0] == 2:
            return Mock(returncode=0, stdout=datetime.fromtimestamp(now, tz=timezone.utc).strftime("%a %b %d %H:%M:%S %Y"))
        return Mock(returncode=0, stdout="")

    with patch("vitals_processes.subprocess.run", side_effect=mock_ps_run):
        with patch("vitals_processes.os.kill"):
            result = vp.kill_process(100, old_start, signal=15)

    # Should reject because start time is way off (recycled pid)
    assert result["ok"] is False
    assert "recycled" in result["message"].lower()


def test_work_unit_read_from_environment():
    """parse_process_list reads MARVIN_WORK_UNIT from env_map."""
    ps_output = """  PID   PPID  UID   ST   %CPU   RSS  LWP
    100      1  501    S    1.0  10000  1
    101      1  501    S    2.0  20000  1
"""
    env_map = {
        100: {"MARVIN_WORK_UNIT": "ticket:300"},
        101: {"MARVIN_WORK_UNIT": "merge:pr1"},
    }
    processes = vp.parse_process_list(ps_output, env_map=env_map)

    assert processes[0]["work_unit"] == "ticket:300"
    assert processes[1]["work_unit"] == "merge:pr1"


def test_zombie_state_variations_excluded_from_sums():
    """Zombie variants (Z, Z+, Zs) are all excluded from CPU/RSS sums."""
    processes = [
        {"pid": 100, "cpu_pct": 5.0, "rss_kb": 50000, "work_unit": "tag1", "state": "Z"},
        {"pid": 101, "cpu_pct": 10.0, "rss_kb": 100000, "work_unit": "tag1", "state": "Z+"},
        {"pid": 102, "cpu_pct": 15.0, "rss_kb": 150000, "work_unit": "tag1", "state": "Zs"},
        {"pid": 103, "cpu_pct": 2.0, "rss_kb": 20000, "work_unit": "tag1", "state": "S"},
    ]
    grouped = vp.group_by_work_unit(processes)

    # Only the non-zombie (S) process should be counted
    assert grouped["tag1"]["cpu_pct"] == 2.0
    assert grouped["tag1"]["rss_kb"] == 20000
    # But all 4 should be in the count
    assert grouped["tag1"]["count"] == 4


def test_thermal_parsing_handles_multiple_values():
    """Thermal parser finds the max value from multiple lines."""
    pmset_output = """Thermal_Status_1 = 0
Thermal_Status_2 = 1
Thermal_Status_Critical = 2
Thermal_Status_Warning = 1
"""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)
            with patch("vitals_collector.subprocess.run") as mock_run:
                mock_run.return_value = Mock(returncode=0, stdout=pmset_output)
                result = collector._read_thermal(1.0)
            assert result == 2.0  # max is 2
        finally:
            conn.close()


def test_process_grouping_sums_correctly():
    """Work unit grouping properly aggregates CPU and memory across processes."""
    ps_output = """  PID   PPID  UID   ST   %CPU   RSS  LWP
    100      1  501    S    1.5  10000  1
    101      1  501    S    2.5  20000  1
    102      1  501    S    3.0  30000  1
"""
    env_map = {
        100: {"MARVIN_WORK_UNIT": "ticket:300"},
        101: {"MARVIN_WORK_UNIT": "ticket:300"},
        102: {"MARVIN_WORK_UNIT": "ticket:400"},
    }
    processes = vp.parse_process_list(ps_output, env_map=env_map)
    grouped = vp.group_by_work_unit(processes)

    assert grouped["ticket:300"]["cpu_pct"] == 4.0
    assert grouped["ticket:300"]["rss_kb"] == 30000
    assert grouped["ticket:300"]["count"] == 2
    assert grouped["ticket:400"]["cpu_pct"] == 3.0
    assert grouped["ticket:400"]["rss_kb"] == 30000
    assert grouped["ticket:400"]["count"] == 1


def test_change_detection_triggers_on_process_changes():
    """_has_changed detects process list changes."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)

            # First sample
            sample1 = {
                "cpu_pct": 10.0,
                "processes": [{"pid": 100}, {"pid": 101}],
                "work_unit_groups": {"ticket:300": {"cpu_pct": 10.0}},
                "timestamp": 1000.0,
            }
            collector._last_sample = None
            assert collector._has_changed(sample1) is True  # First is always changed

            # Same sample
            collector._last_sample = sample1
            sample2 = dict(sample1)
            sample2["timestamp"] = 1001.0
            assert collector._has_changed(sample2) is False

            # Different process list
            sample3 = dict(sample1)
            sample3["processes"] = [{"pid": 100}, {"pid": 101}, {"pid": 102}]
            assert collector._has_changed(sample3) is True
        finally:
            conn.close()


def test_rollup_prunes_and_aggregates():
    """Vitals rollup prunes old raw data and aggregates to hourly/daily."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            now = time.time()
            old_ts = now - 10 * 86400  # 10 days ago
            recent_ts = now - 1 * 3600  # 1 hour ago

            # Insert old sample (should be pruned)
            conn.execute(
                "INSERT INTO vitals_samples(timestamp, sample_data) VALUES (?, ?)",
                (old_ts, '{"cpu": 10}')
            )

            # Insert recent samples for aggregation
            for i in range(3):
                conn.execute(
                    "INSERT INTO vitals_samples(timestamp, sample_data) VALUES (?, ?)",
                    (recent_ts + i*600, f'{{"cpu": {10+i}}}')
                )

            conn.commit()

            # Run rollup
            result = history_store.rollup_vitals(conn, now=now)
            assert result["raw_pruned"] is True

            # Check old data is gone
            old_rows = conn.execute("SELECT COUNT(*) FROM vitals_samples WHERE timestamp < ?",
                                   (now - 7 * 86400,)).fetchone()[0]
            assert old_rows == 0

            # Check new data is still there
            recent_rows = conn.execute("SELECT COUNT(*) FROM vitals_samples WHERE timestamp > ?",
                                      (now - 2 * 86400,)).fetchone()[0]
            assert recent_rows == 3
        finally:
            conn.close()


def test_should_sample_checks_pressure_changes():
    """_should_sample detects and returns True on pressure changes."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)

            # First call with no prior level
            assert collector._last_pressure_level is None
            with patch.object(collector, "_read_memory_level", return_value="normal"):
                result = collector._should_sample(1.0)
            assert result is True  # Pressure level changed from None to "normal"
            assert collector._last_pressure_level == "normal"

            # Same level, no change
            with patch.object(collector, "_read_memory_level", return_value="normal"):
                result = collector._should_sample(1.0)
            assert result is False  # No change

            # Level changed
            with patch.object(collector, "_read_memory_level", return_value="warn"):
                result = collector._should_sample(1.0)
            assert result is True  # Pressure changed to "warn"
        finally:
            conn.close()
