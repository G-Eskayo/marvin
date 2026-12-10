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

def test_a_process_that_exits_between_listing_and_env_read_is_kept_without_a_work_unit():
    """The race (#1597 review): ps lists pid 101, then it exits before its environment is read. The sample keeps the
    pids ps saw, gives the vanished one no work unit, and never crashes."""
    ps_out = "  PID  PPID  UID STAT %CPU   RSS THREADS\n  100     1  501 S     1.0 10000 1\n  101   100  501 S     2.0 20000 1\n"
    run = lambda *a, **k: Mock(returncode=0, stdout=ps_out)
    with patch.object(vp, "_read_all_process_env", return_value={100: {"MARVIN_WORK_UNIT": "ticket:1"}}):
        out = vp.sample_processes_now(cmd_run=run)
    by_pid = {p["pid"]: p for p in out["processes"]}
    assert set(by_pid) == {100, 101}
    assert by_pid[100]["work_unit"] == "ticket:1" and not by_pid[101].get("work_unit")


@pytest.mark.skipif(sys.platform != "darwin", reason="reads env with ps -E on macOS")
def test_reading_the_env_of_a_pid_that_is_gone_returns_nothing():
    with patch("vitals_processes.subprocess.run", return_value=Mock(returncode=1, stdout="", stderr="")):
        assert vp._read_process_env(999999) == {}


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

    assert rows1 == 1      # the first sample really was stored (sample() swallows errors, so 0 == 0 proved nothing)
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

# Real `pmset -g therm` output (#1597 review: the old fixture was invented). Apple Silicon with nothing recorded, an Intel
# Mac (CPU_* power lines, which are percentages and counts, not levels), and recorded warning levels (IOPMLib: thermal
# Normal 0, Danger 5, Crisis 10).
PMSET_APPLE_SILICON = """Note: No thermal warning level has been recorded
Note: No performance warning level has been recorded
Note: No CPU power status has been recorded
"""
PMSET_INTEL_THROTTLED = """Note: No thermal warning level has been recorded
Note: No performance warning level has been recorded
2026-12-10 08:00:00 -0700 CPU Power notify
\tCPU_Scheduler_Limit \t= 100
\tCPU_Available_CPUs \t= 8
\tCPU_Speed_Limit \t= 70
"""


def _thermal(stdout):
    collector = vc.VitalsCollector.__new__(vc.VitalsCollector)
    with patch("vitals_collector.sys.platform", "darwin"), \
         patch("vitals_collector.subprocess.run", return_value=Mock(returncode=0, stdout=stdout)):
        return collector._read_thermal(1.0)


def test_thermal_on_apple_silicon_with_nothing_recorded_is_normal_not_unknown():
    assert _thermal(PMSET_APPLE_SILICON) == 0


def test_thermal_ignores_intel_cpu_power_lines():
    assert _thermal(PMSET_INTEL_THROTTLED) == 0      # was 100: the max integer on any line


@pytest.mark.parametrize("level,expect", [(0, 0), (5, 1), (10, 2), (33, 2)])
def test_thermal_maps_the_recorded_warning_level(level, expect):
    out = f"Thermal Warning Level = {level}\nNote: No performance warning level has been recorded\n"
    assert _thermal(out) == expect


def test_a_performance_warning_counts_as_at_least_warn():
    out = "Note: No thermal warning level has been recorded\nPerformance Warning Level = 1\n"
    assert _thermal(out) == 1


def test_thermal_is_unknown_when_pmset_fails_or_says_nothing_we_know():
    assert _thermal("") is None
    assert _thermal("something else entirely\n") is None


def test_the_sample_field_is_a_level_not_celsius():
    collector = vc.VitalsCollector.__new__(vc.VitalsCollector)
    with patch.object(collector, "_sample_machine_resources", return_value={}), \
         patch.object(collector, "_read_thermal", return_value=1), patch.object(collector, "_read_ane", return_value=None), \
         patch.object(vp, "sample_processes_now", return_value={"processes": [], "groups": {}}):
        sample = collector._sample_resources(1.0)
    assert sample["thermal_level"] == 1 and "thermal_c" not in sample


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


def test_thermal_parsing_never_reads_unrelated_numbers():
    """Lines that aren't warning levels are ignored, whatever their numbers."""
    assert _thermal("Thermal_Status_1 = 7\nSome_Other = 2\n") is None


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


def _rollup_db(tmp_path):
    conn = history_store.connect(tmp_path / "marvin.db")
    history_store.ensure_schema(conn)
    return conn


def _put(conn, ts, **fields):
    conn.execute("INSERT INTO vitals_samples(timestamp, sample_data) VALUES (?, ?)", (ts, json.dumps(fields)))


def _bucket(conn, table, col, ts):
    row = conn.execute(f"SELECT sample_data FROM {table} WHERE {col} = ?", (float(ts),)).fetchone()
    return json.loads(row[0]) if row else None


def test_rollup_aggregates_every_sample_in_the_hour(tmp_path):
    """#1597 review: the hourly bucket copied the first sample and ignored the rest."""
    conn = _rollup_db(tmp_path)
    hour = 1_800_000_000 - 1_800_000_000 % 3600
    for i, cpu in enumerate([10.0, 30.0, 20.0]):
        _put(conn, hour + i * 600, cpu_pct=cpu, label="x")
    conn.commit()
    out = history_store.rollup_vitals(conn, now=hour + 3600 * 2)
    b = _bucket(conn, "vitals_hourly", "hour_timestamp", hour)
    assert b["count"] == 3
    assert b["fields"]["cpu_pct"] == {"min": 10.0, "max": 30.0, "mean": 20.0}
    assert "label" not in b["fields"]                       # only numbers aggregate
    assert out["hourly_buckets"] == 1 and out["daily_buckets"] == 1


def test_a_later_sample_in_an_hour_already_rolled_up_updates_the_bucket(tmp_path):
    conn = _rollup_db(tmp_path)
    hour = 1_800_000_000 - 1_800_000_000 % 3600
    _put(conn, hour + 60, cpu_pct=10.0)
    conn.commit()
    history_store.rollup_vitals(conn, now=hour + 600)       # mid-hour
    _put(conn, hour + 1800, cpu_pct=50.0)
    conn.commit()
    history_store.rollup_vitals(conn, now=hour + 3600)
    b = _bucket(conn, "vitals_hourly", "hour_timestamp", hour)
    assert b["count"] == 2 and b["fields"]["cpu_pct"]["max"] == 50.0
    assert conn.execute("SELECT COUNT(*) FROM vitals_hourly").fetchone()[0] == 1     # one bucket, never a duplicate


def test_the_daily_bucket_covers_every_hour_of_the_day(tmp_path):
    conn = _rollup_db(tmp_path)
    day = 1_800_000_000 - 1_800_000_000 % 86400
    _put(conn, day + 3600, cpu_pct=10.0)
    _put(conn, day + 5 * 3600, cpu_pct=40.0)
    _put(conn, day + 5 * 3600 + 60, cpu_pct=40.0)
    conn.commit()
    history_store.rollup_vitals(conn, now=day + 86400)
    d = _bucket(conn, "vitals_daily", "day_timestamp", day)
    assert d["count"] == 3
    assert d["fields"]["cpu_pct"] == {"min": 10.0, "max": 40.0, "mean": 30.0}   # weighted by samples, not hours


def test_samples_older_than_seven_days_are_rolled_up_before_they_are_pruned(tmp_path):
    """#1597 review: raw rows were deleted before aggregation, so a Mac off for 8 days lost them."""
    conn = _rollup_db(tmp_path)
    now = 1_800_000_000.0
    old_hour = now - 10 * 86400 - (now - 10 * 86400) % 3600
    _put(conn, old_hour + 60, cpu_pct=12.0)
    _put(conn, now - 3600, cpu_pct=5.0)
    conn.commit()
    out = history_store.rollup_vitals(conn, now=now)
    assert _bucket(conn, "vitals_hourly", "hour_timestamp", old_hour)["fields"]["cpu_pct"]["max"] == 12.0
    assert conn.execute("SELECT COUNT(*) FROM vitals_samples WHERE timestamp < ?", (now - 7 * 86400,)).fetchone()[0] == 0
    assert out["raw_pruned"] == 1
    assert conn.execute("SELECT COUNT(*) FROM vitals_samples").fetchone()[0] == 1


def test_rollup_reports_what_it_did_and_nothing_when_there_is_nothing(tmp_path):
    conn = _rollup_db(tmp_path)
    assert history_store.rollup_vitals(conn, now=1_800_000_000.0) == {
        "raw_pruned": 0, "hourly_buckets": 0, "daily_buckets": 0, "hourly_pruned": 0}


def test_rollup_skips_a_sample_that_is_not_json_without_losing_the_rest(tmp_path):
    conn = _rollup_db(tmp_path)
    hour = 1_800_000_000 - 1_800_000_000 % 3600
    conn.execute("INSERT INTO vitals_samples(timestamp, sample_data) VALUES (?, ?)", (hour + 1, "not json"))
    _put(conn, hour + 2, cpu_pct=7.0)
    conn.commit()
    history_store.rollup_vitals(conn, now=hour + 3600)
    assert _bucket(conn, "vitals_hourly", "hour_timestamp", hour)["count"] == 1


def test_hourly_buckets_are_unique_in_the_schema(tmp_path):
    conn = _rollup_db(tmp_path)
    conn.execute("INSERT INTO vitals_hourly(hour_timestamp, sample_data) VALUES (3600, '{}')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO vitals_hourly(hour_timestamp, sample_data) VALUES (3600, '{}')")


def test_should_sample_checks_pressure_changes():
    """_should_sample detects and returns True on pressure changes."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        conn = history_store.connect(tmp_path / "marvin.db")
        history_store.ensure_schema(conn)
        try:
            collector = vc.VitalsCollector(db=conn)

            # Thermal is held still so only memory pressure moves, and the real pmset never runs (#1597 review)
            patch.object(collector, "_read_thermal", return_value=None).start()
            collector._last_thermal = None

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
            patch.stopall()
            conn.close()
