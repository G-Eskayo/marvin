"""Tests for disk_ledger.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_disk_ledger.py -v
"""
from __future__ import annotations
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import disk_ledger as dl  # noqa: E402


DU_SAMPLE = """\
100	/path/to/npm_cacache
200	/path/to/pnpm
150	/path/to/pip_cache
80	/path/to/brew_cache
"""


@pytest.fixture
def ledger_path(tmp_path):
    return tmp_path / "disk-ledger.jsonl"


@pytest.fixture
def mock_du():
    """Fake du callable that returns KB for known paths."""
    def _mock_du(path):
        known = {
            "/path/to/npm_cacache": 100,
            "/path/to/pnpm": 200,
            "/path/to/pip_cache": 150,
            "/path/to/brew_cache": 80,
        }
        return known.get(str(path), 0)
    return _mock_du


def test_measure_categories_basic(mock_du, monkeypatch):
    """Categorize disk usage from provided paths."""
    monkeypatch.setattr(dl, "_default_du_kb", mock_du)

    result = dl.measure_categories(du=mock_du)

    assert isinstance(result, dict)
    assert all(cat in result for cat in [
        "rebuildable_caches", "build_output", "worktrees", "models",
        "icloud_cache", "docker", "user_files", "other"
    ])
    assert all(isinstance(v, int) and v >= 0 for v in result.values())


def test_append_entry_creates_ledger(ledger_path, tmp_path, monkeypatch):
    """append_entry writes a JSON line with categories and free space."""
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "mac-mini")

    categories = {
        "rebuildable_caches": 1000,
        "build_output": 2000,
        "worktrees": 5000,
        "models": 3000,
        "icloud_cache": 500,
        "docker": 1500,
        "user_files": 10000,
        "other": 2000,
    }

    dl.append_entry(categories, free_kb=20000, total_kb=100000, device=None, now=None, path=ledger_path)

    assert ledger_path.exists()
    lines = ledger_path.read_text().strip().split("\n")
    assert len(lines) == 1

    entry = json.loads(lines[0])
    assert entry["free_kb"] == 20000
    assert entry["total_kb"] == 100000
    assert entry["categories"]["worktrees"] == 5000


def test_append_entry_idempotent_same_day(ledger_path, monkeypatch):
    """Same-day runs overwrite, never duplicate."""
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "mac-mini")

    now = datetime(2026, 10, 8, 10, 0, 0, tzinfo=timezone.utc)
    categories = {"rebuildable_caches": 1000, "build_output": 2000, "worktrees": 5000,
                  "models": 3000, "icloud_cache": 500, "docker": 1500, "user_files": 10000, "other": 2000}

    dl.append_entry(categories, free_kb=20000, total_kb=100000, device=None, now=now, path=ledger_path)
    dl.append_entry(categories, free_kb=21000, total_kb=100000, device=None, now=now, path=ledger_path)

    lines = ledger_path.read_text().strip().split("\n")
    assert len(lines) == 1, "Same-day entries should overwrite"
    assert json.loads(lines[0])["free_kb"] == 21000


def test_append_entry_different_days_appends(ledger_path, monkeypatch):
    """Different days append, creating multiple lines."""
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "mac-mini")

    now1 = datetime(2026, 10, 8, 10, 0, 0, tzinfo=timezone.utc)
    now2 = datetime(2026, 10, 9, 10, 0, 0, tzinfo=timezone.utc)
    categories = {"rebuildable_caches": 1000, "build_output": 2000, "worktrees": 5000,
                  "models": 3000, "icloud_cache": 500, "docker": 1500, "user_files": 10000, "other": 2000}

    dl.append_entry(categories, free_kb=20000, total_kb=100000, device=None, now=now1, path=ledger_path)
    dl.append_entry(categories, free_kb=19000, total_kb=100000, device=None, now=now2, path=ledger_path)

    lines = ledger_path.read_text().strip().split("\n")
    assert len(lines) == 2


def test_run_daily_ledger_returns_summary(tmp_path, monkeypatch):
    """run_daily_ledger returns a summary dict with expected keys."""
    ledger_path = tmp_path / "disk-ledger.jsonl"
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "mac-mini")
    # Never the real du: on the Mini, du on ~/Documents blocks forever under launchd (iCloud/TCC). This test ran it on
    # every category of the real home and was the hang behind the merge gate's 20-minute cuts (2026-10-21).
    measured = []
    monkeypatch.setattr(dl, "du_many", lambda paths: {str(p): measured.append(p) or 1 for p in paths})

    result = dl.run_daily_ledger()

    assert isinstance(result, dict)
    assert "timestamp" in result
    assert "categories" in result or "free_kb" in result
    assert ledger_path.exists()
    assert measured, "the ledger measured nothing: the stub was bypassed"


def test_xcode_and_app_data_are_measured(monkeypatch, tmp_path):
    """18 GB of simulators, wallpapers and app data grew on the Mini without showing anywhere (2026-10-14)."""
    monkeypatch.setattr(dl, "HOME", tmp_path)
    lib = tmp_path / "Library"
    sizes = {lib / "Developer": 33_000_000, lib / "Application Support": 15_000_000,
             lib / "Containers": 30_000_000, lib / "Group Containers": 3_000_000}
    result = dl.measure_categories(du=lambda p: sizes.get(Path(p), 0))
    assert result["xcode"] == 33_000_000
    assert result["app_support"] == 48_000_000


def test_messages_and_photos_are_found_where_macos_keeps_them(monkeypatch, tmp_path):
    """The ledger looked for ~/Messages, which doesn't exist: 53 GB of ~/Library/Messages went uncounted."""
    monkeypatch.setattr(dl, "HOME", tmp_path)
    lib = tmp_path / "Library"
    sizes = {lib / "Messages": 53_000_000, lib / "Photos": 28_000_000, tmp_path / "Messages": 999}
    assert dl.measure_categories(du=lambda p: sizes.get(Path(p), 0))["user_files"] == 81_000_000


def test_all_of_library_caches_counts_as_rebuildable_once(monkeypatch, tmp_path):
    """Caches are rebuildable by definition. Counting the folder and its Homebrew/Electron/SwiftPM parts would double."""
    monkeypatch.setattr(dl, "HOME", tmp_path)
    caches = tmp_path / "Library" / "Caches"
    sizes = {caches: 10_000_000, caches / "Homebrew": 1_000, caches / "Electron": 1_000, caches / "SwiftPM": 1_000}
    assert dl.measure_categories(du=lambda p: sizes.get(Path(p), 0))["rebuildable_caches"] == 10_000_000


def test_other_is_whatever_the_named_categories_do_not_explain():
    """"other" was always 0, so space outside the named folders was invisible."""
    cats = {"models": 100, "worktrees": 50, "other": 0}
    assert dl.with_other(cats, used_kb=400)["other"] == 250


def test_other_never_goes_negative_when_categories_overlap_or_round():
    assert dl.with_other({"models": 500, "other": 0}, used_kb=400)["other"] == 0


def test_every_measured_category_is_known_to_the_dashboard():
    """category_details drops any category missing from CATEGORY_INFO, which would hide it again."""
    import disk_categories as dc
    assert set(dl.measure_categories(du=lambda p: 0)) <= set(dc.CATEGORY_INFO)


def _script(tmp_path, name, body):
    """A stand-in for du or the readability probe: a real executable, so the real spawn, alarm and kill paths run."""
    f = tmp_path / name
    f.write_text("#!/bin/sh\n" + body + "\n")
    f.chmod(0o755)
    return str(f)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_dead(pid: int, within: float) -> bool:
    end = time.monotonic() + within
    while time.monotonic() < end:
        if not _alive(pid):
            return True
        time.sleep(0.05)
    return not _alive(pid)


def test_du_keeps_the_total_when_some_folders_are_unreadable(monkeypatch, tmp_path):
    """du exits 1 when one subfolder is off-limits but still prints the total: ~/Library/Developer read as 0, not 33 GB."""
    du = _script(tmp_path, "du", 'echo "du: $2/x: Operation not permitted" >&2; printf "34603008\\t%s\\n" "$2"; exit 1')
    monkeypatch.setattr(dl, "DU_CMD", [du, "-sk"])
    assert dl._default_du_kb(tmp_path) == 34603008


def test_du_gets_long_enough_for_a_big_folder():
    """5 seconds wasn't enough for a 50 GB folder, and a timeout read as 0. The sweep runs at night: give it minutes."""
    assert dl.DU_TIMEOUT_S >= 300


def test_missing_folder_is_zero_without_spawning_anything(monkeypatch, tmp_path):
    marker = tmp_path / "ran"
    monkeypatch.setattr(dl, "DU_CMD", [_script(tmp_path, "du", f"touch {marker}"), "-sk"])
    assert dl._default_du_kb(tmp_path / "nope") == 0
    assert not marker.exists()


# --- #586: du hung for hours on TCC-protected folders, piled up and outlived its parent ---------------------------

def test_a_du_that_never_returns_is_killed_and_reported_not_measured(monkeypatch, tmp_path):
    """The simulated hang: du blocks forever (as on ~/Library/Containers under launchd). The walk must give up on time,
    say so, and leave no du behind."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(dl, "DU_CMD", [_script(tmp_path, "du", f"echo $$ > {pidfile}; exec sleep 3600"), "-sk"])
    monkeypatch.setattr(dl, "PROBE_CMD", [_script(tmp_path, "probe", "exit 0")])
    monkeypatch.setattr(dl, "DU_TIMEOUT_S", 1)
    t0 = time.monotonic()
    got = dl._default_du_kb(tmp_path)
    assert time.monotonic() - t0 < 10
    assert got == dl.NOT_MEASURED_TIMED_OUT
    assert _wait_dead(int(pidfile.read_text()), 2), "the hung du is still running"


def test_the_du_dies_on_its_own_even_when_its_parent_is_killed(tmp_path):
    """How the orphans happened: the Python that started du was killed (a test timeout cut the worker), so nothing was
    left to kill du, and it sat under launchd for 15 hours. The time limit must live in du itself."""
    pidfile = tmp_path / "pid"
    du = _script(tmp_path, "du", f"echo $$ > {pidfile}; exec sleep 3600")
    probe = _script(tmp_path, "probe", "exit 0")
    code = (f"import sys; sys.path.insert(0, {str(LIB)!r}); import disk_ledger as dl; dl.DU_CMD = [{du!r}, '-sk']; "
            f"dl.PROBE_CMD = [{probe!r}, '-f']; "
            f"dl.DU_TIMEOUT_S = 2; dl._default_du_kb(__import__('pathlib').Path({str(tmp_path)!r}))")
    parent = subprocess.Popen([sys.executable, "-c", code], env={**os.environ, "HOME": str(tmp_path)})
    end = time.monotonic() + 10
    while not (pidfile.exists() and pidfile.read_text().strip()) and time.monotonic() < end:
        time.sleep(0.05)
    du_pid = int(pidfile.read_text())
    parent.kill()  # SIGKILL: no cleanup code in the parent runs
    parent.wait()
    assert _alive(du_pid), "precondition: du outlived its parent"
    assert _wait_dead(du_pid, 8), "the orphaned du kept running after its time limit"


def test_a_folder_this_job_may_not_read_is_reported_protected_and_never_walked(monkeypatch, tmp_path):
    marker = tmp_path / "walked"
    monkeypatch.setattr(dl, "DU_CMD", [_script(tmp_path, "du", f"touch {marker}"), "-sk"])
    monkeypatch.setattr(dl, "PROBE_CMD", [_script(tmp_path, "ls", 'echo "ls: $1: Operation not permitted" >&2; exit 1')])
    assert dl._default_du_kb(tmp_path) == dl.NOT_MEASURED_PROTECTED
    assert not marker.exists()


def test_a_probe_that_blocks_on_a_privacy_prompt_counts_as_protected(monkeypatch, tmp_path):
    """TCC does not always refuse: under launchd the read can just block. The probe must give up in seconds."""
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(dl, "PROBE_CMD", [_script(tmp_path, "ls", f"echo $$ > {pidfile}; exec sleep 3600")])
    monkeypatch.setattr(dl, "PROBE_TIMEOUT_S", 1)
    t0 = time.monotonic()
    assert dl._default_du_kb(tmp_path) == dl.NOT_MEASURED_PROTECTED
    assert time.monotonic() - t0 < 8
    assert _wait_dead(int(pidfile.read_text()), 2)


NICE_CAP = 19  # the most a process can raise its own nice value on macOS and Linux (os.nice stops here)


def _du_nice_under(monkeypatch, tmp_path, parent_nice: int, du_cmd_script: str | None = None, probe_cmd_script: str | None = None) -> int:
    """The nice value du runs at when the caller itself already runs at parent_nice. Forks so the suite's own
    priority is untouched; main-health runs the whole suite niced (#457)."""
    out = tmp_path / "nice"
    result = tmp_path / "result"
    du_script = du_cmd_script or f'ps -o nice= -p $$ > {out}; printf "1\\t%s\\n" "$2"'
    probe_script = probe_cmd_script or "exit 0"
    monkeypatch.setattr(dl, "DU_CMD", [_script(tmp_path, "du", du_script), "-sk"])
    monkeypatch.setattr(dl, "PROBE_CMD", [_script(tmp_path, "probe", probe_script)])
    pid = os.fork()
    if pid == 0:
        try:
            os.nice(max(0, parent_nice - os.nice(0)))
            ret = dl._default_du_kb(tmp_path)
            result.write_text(str(ret))
            os._exit(0 if ret == 1 else 1)
        except BaseException:
            os._exit(2)
    _, status = os.waitpid(pid, 0)
    actual_result = result.read_text().strip() if result.exists() else "NO_RESULT"
    exitcode = os.waitstatus_to_exitcode(status)
    assert exitcode == 0, f"_du_nice_under exit code {exitcode}, _default_du_kb returned: {actual_result}"
    return int(out.read_text().strip())


@pytest.mark.parametrize("parent_nice", [0, 5, 9, 10, 15, 19])
def test_du_runs_at_low_priority(monkeypatch, tmp_path, parent_nice):
    # du goes 10 lower than its caller, or as low as the kernel allows. An already-niced caller (main-health) must
    # not make this look red: the cap made main falsely red on 2026-10-26 (assert 19 >= 20).
    start = max(parent_nice, os.nice(0))
    assert _du_nice_under(monkeypatch, tmp_path, parent_nice) == min(start + 10, NICE_CAP)


def test_du_nice_under_reports_cause_on_failure(monkeypatch, tmp_path):
    """When _default_du_kb returns a non-int, _du_nice_under's error message names the cause."""
    # Failing probe triggers NOT_MEASURED_PROTECTED, which is not an int (like 1), so assertion fails
    with pytest.raises(AssertionError) as exc_info:
        _du_nice_under(
            monkeypatch, tmp_path, parent_nice=0,
            probe_cmd_script='echo "Operation not permitted" >&2; exit 1'
        )

    # The assertion message should include the actual result returned by _default_du_kb
    assert dl.NOT_MEASURED_PROTECTED in str(exc_info.value), (
        f"Error message should name the cause, got: {exc_info.value}"
    )


def test_garbage_du_output_is_not_measured_not_a_crash(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "DU_CMD", [_script(tmp_path, "du", "echo lots of bytes"), "-sk"])
    monkeypatch.setattr(dl, "PROBE_CMD", [_script(tmp_path, "probe", "exit 0")])
    assert dl._default_du_kb(tmp_path) == 0


def test_a_du_that_cannot_start_is_not_measured(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "DU_CMD", [str(tmp_path / "no-such-du"), "-sk"])
    monkeypatch.setattr(dl, "PROBE_CMD", [_script(tmp_path, "probe", "exit 0")])
    assert isinstance(dl._default_du_kb(tmp_path), str)


def test_unmeasured_folders_are_listed_not_counted_as_zero_bytes(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "HOME", tmp_path)
    lib = tmp_path / "Library"
    sizes = {lib / "Developer": 5, lib / "Containers": dl.NOT_MEASURED_PROTECTED,
             tmp_path / "Documents": dl.NOT_MEASURED_TIMED_OUT}
    skipped = []
    result = dl.measure_categories(du=lambda p: sizes.get(Path(p), 0), not_measured=skipped)
    assert result["xcode"] == 5 and result["app_support"] == 0 and result["user_files"] == 0
    assert {"path": str(lib / "Containers"), "reason": dl.NOT_MEASURED_PROTECTED} in skipped
    assert {"path": str(tmp_path / "Documents"), "reason": dl.NOT_MEASURED_TIMED_OUT} in skipped


def test_the_ledger_entry_says_what_it_could_not_measure(monkeypatch, tmp_path):
    ledger = tmp_path / "disk-ledger.jsonl"
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger)
    monkeypatch.setattr(dl, "HOME", tmp_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "mac-mini")
    protected = tmp_path / "Library" / "Containers"
    monkeypatch.setattr(dl, "du_many", lambda paths: {str(p): dl.NOT_MEASURED_PROTECTED if Path(p) == protected else 1
                                                      for p in paths})
    summary = dl.run_daily_ledger()
    row = json.loads(ledger.read_text().splitlines()[-1])
    assert row["not_measured"] == [{"path": str(protected), "reason": dl.NOT_MEASURED_PROTECTED}]
    assert summary["not_measured"] == row["not_measured"]


def test_two_overlapping_runs_the_second_returns_at_once_and_writes_nothing(monkeypatch, tmp_path):
    """A stuck run must not have the next one pile up behind it (as #457 did for main-health)."""
    ledger = tmp_path / "disk-ledger.jsonl"
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger)
    monkeypatch.setattr(dl, "HOME", tmp_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "mac-mini")
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow_du(p):
        calls.append(p)
        entered.set()
        release.wait(10)
        return 1
    monkeypatch.setattr(dl, "du_many", lambda paths: {str(p): slow_du(p) for p in paths})
    first = {}
    t = threading.Thread(target=lambda: first.update(dl.run_daily_ledger()))
    t.start()
    assert entered.wait(5)
    t0 = time.monotonic()
    second = dl.run_daily_ledger()
    assert time.monotonic() - t0 < 2
    assert second.get("busy") is True
    assert not ledger.exists(), "the second run wrote while the first was still measuring"
    n = len(calls)
    release.set()
    t.join(10)
    assert first.get("categories") and len(ledger.read_text().splitlines()) == 1
    assert n == 1, "the second run started measuring"


def test_a_run_that_crashed_does_not_leave_the_lock_held(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "LEDGER_PATH", tmp_path / "disk-ledger.jsonl")
    monkeypatch.setattr(dl, "HOME", tmp_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "mac-mini")

    def boom(p):
        raise RuntimeError("disk vanished")
    monkeypatch.setattr(dl, "du_many", lambda paths: {str(p): boom(p) for p in paths})
    with pytest.raises(RuntimeError):
        dl.run_daily_ledger()
    monkeypatch.setattr(dl, "du_many", lambda paths: {str(p): 1 for p in paths})
    assert not dl.run_daily_ledger().get("busy")


def test_the_lock_is_held_across_processes(monkeypatch, tmp_path):
    """The real overlap is two launchd runs, two processes: a lock held by another process means busy."""
    ledger = tmp_path / "disk-ledger.jsonl"
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger)
    lock = ledger.with_suffix(".lock")
    holder = subprocess.Popen([sys.executable, "-c",
                               f"import fcntl,time; f=open({str(lock)!r},'a'); fcntl.flock(f, fcntl.LOCK_EX); "
                               f"print('held', flush=True); time.sleep(30)"], stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout.readline().strip() == "held"
        monkeypatch.setattr(dl, "du_many", lambda paths: pytest.fail("measured while another run held the lock"))
        assert dl.run_daily_ledger().get("busy") is True
    finally:
        holder.kill()
        holder.wait()


# ── ticket 1574: explain the whole disk ("other" was 140–173 GB of 239) ──────────────────────────────────────

DF = """Filesystem     1024-blocks      Used  Available Capacity  Mounted on
/dev/disk3s1s1   239362496  16761308   15980432    52%    /
/dev/disk3s6     239362496   4195164   15980432    21%    /System/Volumes/VM
/dev/disk3s2     239362496  15959920   15980432    50%    /System/Volumes/Preboot
/dev/disk3s4     239362496    952052   15980432     6%    /System/Volumes/Update
/dev/disk1s2        512000      6164     494200     2%    /System/Volumes/xarts
/dev/disk3s5     239362496 182821532   15980432    92%    /System/Volumes/Data
/dev/disk3s1     239362496  16761308   15980432    52%    /System/Volumes/Update/mnt1
/dev/disk5s1    5000000000 100000000 4900000000     2%    /Volumes/MARVIN-Cold
"""


def test_system_volumes_and_swap_come_from_the_data_volumes_container_counted_once():
    v = dl.system_volumes(DF)
    assert v["swap_vm"] == 4195164
    assert v["system_volumes"] == 16761308 + 15959920 + 952052      # / once (not again as Update/mnt1); no disk1
    assert v["data_volume"] == 182821532


def test_system_volumes_of_unreadable_df_is_empty():
    assert dl.system_volumes("garbage") == {}


def _tree(root, paths):
    for p in paths:
        f = root / p
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")


def test_complement_lists_what_no_named_path_covers_without_overlap(tmp_path):
    _tree(tmp_path, ["Library/Caches/a", "Library/Mail/m", "Library/Logs/l", ".cache/pip/p", ".cache/uv/u",
                     "Documents/d", "code/c", "big.iso"])
    covered = {tmp_path / "Library" / "Caches", tmp_path / ".cache" / "pip", tmp_path / "Documents"}
    got = {p.relative_to(tmp_path).as_posix() for p in dl.complement(tmp_path, covered)}
    assert got == {"Library/Mail", "Library/Logs", ".cache/uv", "code", "big.iso"}


def test_complement_skips_symlinks(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert [p.name for p in dl.complement(tmp_path, set())] == ["real"]


def test_one_du_run_counts_a_hard_linked_file_once(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "f").write_bytes(b"\0" * 3 * 1024 * 1024)
    for n in ("f", "g", "h"):
        os.link(a / "f", b / n)
    sizes = dl.du_many([a, b])
    assert sizes[str(a)] >= 3000 and sizes[str(b)] < 100      # three links, counted once, under the first path


def test_du_many_reports_protected_paths_and_zero_for_missing(monkeypatch, tmp_path):
    ok = tmp_path / "ok"
    ok.mkdir()
    sizes = dl.du_many([ok, tmp_path / "missing"])
    assert sizes[str(tmp_path / "missing")] == 0 and isinstance(sizes[str(ok)], int)


def test_every_kb_of_used_space_lands_in_a_category_within_two_percent(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "HOME", tmp_path)
    _tree(tmp_path, ["Documents/d", "projects/p", "Library/Caches/c", "Library/Mail/m"])
    sizes = {tmp_path / "Documents": 10_000, tmp_path / "projects": 50_000, tmp_path / "Library" / "Caches": 7_000,
             tmp_path / "Library" / "Mail": 3_000, Path("/Applications"): 20_000}
    cats = dl.measure_categories(du=lambda p: sizes.get(Path(p), 0), df_text=DF)
    used = 239362496 - 15980432
    full = dl.with_other(cats, used)
    named = sum(v for k, v in full.items() if k != "other")
    assert abs(named + full["other"] - used) <= 0.02 * used
    assert full["home_other"] == 53_000 and full["applications"] == 20_000
    assert full["system_volumes"] == 16761308 + 15959920 + 952052 and full["swap_vm"] == 4195164


def test_big_uncategorised_home_folders_are_named_in_the_breakdown(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "HOME", tmp_path)
    _tree(tmp_path, ["projects/p", "tiny/t"])
    sizes = {tmp_path / "projects": 5 * 1048576, tmp_path / "tiny": 100}
    breakdown = {}
    dl.measure_categories(du=lambda p: sizes.get(Path(p), 0), df_text="", breakdown=breakdown)
    assert breakdown == {"projects": 5 * 1048576}


def test_unexplained_remainder_is_labelled_not_dropped():
    import disk_categories as dc
    assert "unreadable" in dc.CATEGORY_INFO["other"]["description"].lower()


def test_what_grew_names_the_top_three_over_a_week():
    import disk_categories as dc
    rows = [{"device": "m", "date": "2026-11-20", "categories": {"a": 10, "b": 10, "c": 10, "d": 10, "e": 10}},
            {"device": "m", "date": "2026-11-27", "categories": {"a": 20, "b": 10, "c": 10, "d": 10, "e": 10}},
            {"device": "m", "date": "2026-12-04", "categories": {"a": 15, "b": 90, "c": 40, "d": 5, "e": 11}}]
    assert dc.what_grew(rows, "m") == [("b", 80), ("c", 30), ("e", 1)]   # against the entry a week back; growth only


def test_what_grew_needs_two_entries():
    import disk_categories as dc
    assert dc.what_grew([{"device": "m", "date": "2026-12-04", "categories": {"a": 1}}], "m") == []


# ── 2026-12-04 finding: merge-gate copies are APFS clones. du counted 55 of them as 36 GB; deleting 19 freed 0 MB. ─

def test_clone_copies_are_left_out_of_temp_and_counted(monkeypatch, tmp_path):
    monkeypatch.setattr(dl, "HOME", tmp_path / "home")
    (tmp_path / "home").mkdir()
    folders = tmp_path / "folders"
    utmp = folders / "vv" / "x" / "T"
    _tree(utmp, ["mr-merge-gate-1-aaa/f", "mr-merge-gate-2-bbb/f", "real-temp/f"])
    _tree(folders, ["vv/x/C/cache/f", "zz/other/f"])
    monkeypatch.setattr(dl, "SYSTEM_PATHS", {"applications": tmp_path / "Applications"})
    monkeypatch.setattr(dl, "TEMP_ROOT", folders)
    monkeypatch.setattr(dl, "USER_TEMP", utmp)
    seen = []
    extra = {}
    cats = dl.measure_categories(du=lambda p: seen.append(Path(p)) or 100, df_text="", extra=extra)
    assert not any("mr-merge-gate" in str(p) for p in seen)
    assert cats["temp"] == 300                        # real-temp, C/cache, zz/other
    assert extra["clone_copies"] == 2


def test_the_test_guard_refuses_any_path_under_the_machine_wide_folders():
    import disk_ledger
    with pytest.raises(AssertionError):
        disk_ledger.du_many([Path("/private/var/folders/xx")])


def test_the_headroom_card_names_what_grew_this_week():
    import health_checks as hc
    ledger = [{"device": "m", "date": "2026-11-27", "free_kb": 30 * 1048576, "total_kb": 228 * 1048576,
               "categories": {"temp": 1048576, "swap_vm": 1048576}},
              {"device": "m", "date": "2026-12-04", "free_kb": 20 * 1048576, "total_kb": 228 * 1048576,
               "categories": {"temp": 9 * 1048576, "swap_vm": 3 * 1048576}}]
    detail = hc.headroom_detail_with_growth("forecast text", ledger)
    assert "Temp folders +8.0 GB" in detail and "Swap +2.0 GB" in detail and detail.startswith("forecast text")


# --- MARVIN size tracking (ADR 0065 integration) ---

def test_find_dirs_named_locates_node_modules_without_descending(tmp_path):
    """_find_dirs_named finds directories by name and doesn't descend into matches."""
    (tmp_path / "agents").mkdir()
    (tmp_path / "agents" / "node_modules").mkdir()
    (tmp_path / "agents" / "lib").mkdir()
    (tmp_path / "agents" / "lib" / "node_modules").mkdir()
    (tmp_path / "agents" / "lib" / "node_modules" / "node_modules").mkdir()  # nested, should not appear

    found = dl._find_dirs_named(tmp_path, "node_modules")
    assert len(found) == 2
    assert tmp_path / "agents" / "node_modules" in found
    assert tmp_path / "agents" / "lib" / "node_modules" in found
    assert tmp_path / "agents" / "lib" / "node_modules" / "node_modules" not in found


def test_code_tracked_kb_sums_git_ls_files_byte_sizes(tmp_path, monkeypatch):
    """code_tracked_kb returns sum of tracked file sizes in KB."""
    repo = tmp_path / "test_repo"
    repo.mkdir()
    # Use larger files so they don't floor to 0 KB
    (repo / "file1.txt").write_bytes(b"x" * 2000)  # 2 KB
    (repo / "subdir").mkdir()
    (repo / "subdir" / "file2.txt").write_bytes(b"y" * 3000)  # ~3 KB

    # Initialize a git repo
    subprocess.run(["git", "init"], cwd=repo, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@test.com"], cwd=repo, capture_output=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, capture_output=True)
    subprocess.run(["git", "add", "."], cwd=repo, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, capture_output=True)

    kb = dl.code_tracked_kb(repo)
    # Should be ~5 KB (2000 + 3000 bytes, plus git metadata)
    assert 4 <= kb <= 10, f"Expected ~5 KB, got {kb} KB"


def test_code_tracked_kb_returns_zero_for_missing_repo():
    """code_tracked_kb returns 0 when repo doesn't exist."""
    assert dl.code_tracked_kb(Path("/nonexistent/repo")) == 0


def test_measure_marvin_breakdown_returns_parts_and_folders(tmp_path, monkeypatch):
    """measure_marvin_breakdown returns (parts dict, folders dict) with expected structure."""
    monkeypatch.setattr(dl, "HOME", tmp_path)

    # Create some test directories
    (tmp_path / ".agents").mkdir()
    (tmp_path / ".agents" / "venv").mkdir()
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "projects").mkdir()

    mock_sizes = {
        str(tmp_path / ".agents" / "venv"): 1000,
        str(tmp_path / ".claude" / "projects"): 2000,
    }

    def mock_du_batch(paths):
        return {str(p): mock_sizes.get(str(p), 0) for p in paths}

    categories = {"worktrees": 5000, "models": 3000}
    parts, folders = dl.measure_marvin_breakdown(categories, du_batch=mock_du_batch)

    assert isinstance(parts, dict)
    assert isinstance(folders, dict)
    assert "venv" in parts
    assert "transcripts" in parts
    assert parts.get("venv") == 1000
    assert parts.get("transcripts") == 2000
    assert parts.get("worktrees_pipeline") == 5000
    assert "models_borrowed" not in parts  # design test 5: only under marvin.borrowed

    # Check folders structure
    assert "venv" in folders
    assert "transcripts" in folders


def test_measure_marvin_breakdown_with_nested_node_modules(tmp_path, monkeypatch):
    """measure_marvin_breakdown includes nested node_modules directories."""
    monkeypatch.setattr(dl, "HOME", tmp_path)

    (tmp_path / ".agents").mkdir()
    (tmp_path / ".agents" / "app" / "node_modules").mkdir(parents=True)
    (tmp_path / ".agents" / "lib" / "sub" / "node_modules").mkdir(parents=True)

    mock_sizes = {
        str(tmp_path / ".agents" / "app" / "node_modules"): 500,
        str(tmp_path / ".agents" / "lib" / "sub" / "node_modules"): 300,
    }

    def mock_du_batch(paths):
        return {str(p): mock_sizes.get(str(p), 0) for p in paths}

    categories = {}
    parts, folders = dl.measure_marvin_breakdown(categories, du_batch=mock_du_batch)

    assert parts.get("node_modules") == 800


def test_run_daily_ledger_includes_marvin_breakdown(tmp_path, monkeypatch):
    """run_daily_ledger stores marvin breakdown in entry's marvin field."""
    ledger = tmp_path / "disk-ledger.jsonl"
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger)
    monkeypatch.setattr(dl, "HOME", tmp_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "test-device")

    # Mock all system calls to make test hermetic
    class FakeStat:
        f_blocks = 1000000
        f_bavail = 500000
        f_frsize = 1024

    monkeypatch.setattr("os.statvfs", lambda path: FakeStat())
    monkeypatch.setattr(dl, "swap_used_kb", lambda: 1000)
    monkeypatch.setattr(dl, "cold_drive_or_none", lambda: None)
    monkeypatch.setattr(dl, "du_many", lambda paths: {str(p): 100 for p in paths})

    # Mock measure_categories to return predictable values
    def mock_measure_categories(not_measured=None, breakdown=None, extra=None):
        if not_measured is not None:
            not_measured.clear()
        if breakdown is not None:
            breakdown.clear()
            breakdown["home"] = 50000
        if extra is not None:
            extra.clear()
        return {"home": 50000, "cache": 10000, "worktrees": 20000, "models": 5000}

    monkeypatch.setattr(dl, "measure_categories", mock_measure_categories)

    summary = dl.run_daily_ledger()

    assert ledger.exists()
    entry = json.loads(ledger.read_text().strip().split("\n")[-1])
    assert "marvin" in entry
    assert "parts" in entry["marvin"]
    assert "folders" in entry["marvin"]
    assert "borrowed" in entry["marvin"]
    assert entry["marvin"]["borrowed"]["models"] == 5000
    assert summary.get("marvin") is not None


def test_marvin_breakdown_handles_missing_directories(tmp_path, monkeypatch):
    """measure_marvin_breakdown gracefully handles missing directories."""
    monkeypatch.setattr(dl, "HOME", tmp_path)

    # Don't create any directories - they're all missing
    categories = {"worktrees": 1000, "models": 500}
    parts, folders = dl.measure_marvin_breakdown(categories)

    # Should still return all parts with 0 or reused values; models only ever under marvin.borrowed (design test 5)
    assert parts.get("venv") == 0
    assert parts.get("worktrees_pipeline") == 1000
    assert "models_borrowed" not in parts


def test_measure_marvin_breakdown_failed_measurements_not_recorded_as_zero(tmp_path, monkeypatch):
    """A part whose du failed says why ("not measured (...)", design tests 12/16), never 0: a 0 would draw a fake drop
    to nothing on the trend. The failed path is listed in not_measured too, as measure_categories does."""
    monkeypatch.setattr(dl, "HOME", tmp_path)
    (tmp_path / ".agents" / "venv").mkdir(parents=True)
    sizes = {str(tmp_path / ".agents" / "venv"): 1000,
             str(tmp_path / ".agents" / "graphify-out"): dl.NOT_MEASURED_PROTECTED}
    skipped = []
    parts, folders = dl.measure_marvin_breakdown({"worktrees": 5000, "models": 3000},
                                                 du_batch=lambda ps: {str(p): sizes.get(str(p), 0) for p in ps},
                                                 not_measured=skipped)
    assert parts["venv"] == 1000
    assert parts["graphify_out"] == dl.NOT_MEASURED_PROTECTED
    assert folders["graphify_out"] == {"graphify-out": dl.NOT_MEASURED_PROTECTED}
    assert skipped == [{"path": str(tmp_path / ".agents" / "graphify-out"), "reason": dl.NOT_MEASURED_PROTECTED}]


def test_one_failed_folder_makes_its_whole_part_not_measured_not_a_smaller_number(tmp_path, monkeypatch):
    """node_modules is the sum of many folders: with one unmeasured, the sum would understate the part."""
    monkeypatch.setattr(dl, "HOME", tmp_path)
    a = tmp_path / ".agents" / "dashboard" / "node_modules"
    b = tmp_path / ".agents" / "site" / "node_modules"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    sizes = {str(a): 700, str(b): dl.NOT_MEASURED_TIMED_OUT}
    parts, folders = dl.measure_marvin_breakdown({}, du_batch=lambda ps: {str(p): sizes.get(str(p), 0) for p in ps})
    assert parts["node_modules"] == dl.NOT_MEASURED_TIMED_OUT
    assert folders["node_modules"] == {".agents/dashboard/node_modules": 700,
                                       ".agents/site/node_modules": dl.NOT_MEASURED_TIMED_OUT}


def test_absent_folders_are_an_honest_zero_and_unmeasured_categories_are_not(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "HOME", tmp_path)
    parts, _ = dl.measure_marvin_breakdown({}, du_batch=lambda ps: {str(p): 0 for p in ps})
    for part in ("venv", "node_modules", "graphify_out", "transcripts", "chroma", "logs", "sync_repo",
                 "worktrees_clones"):
        assert parts[part] == 0, part
    # the pipeline worktrees come from the caller's categories: absent there means not measured, not empty
    assert parts["worktrees_pipeline"] == dl.NOT_MEASURED_FAILED


def test_borrowed_models_never_count_as_a_marvin_part(tmp_path, monkeypatch):
    """Design test 5: models live only under marvin.borrowed, never in parts (or the total, or the trend)."""
    monkeypatch.setattr(dl, "HOME", tmp_path)
    parts, folders = dl.measure_marvin_breakdown({"worktrees": 10, "models": 3000},
                                                 du_batch=lambda ps: {str(p): 0 for p in ps})
    assert "models_borrowed" not in parts and "models" not in parts and "models_borrowed" not in folders
    assert parts["worktrees_pipeline"] == 10


def test_existing_claude_folders_are_measured_and_missing_ones_are_not_walked(tmp_path, monkeypatch):
    monkeypatch.setattr(dl, "HOME", tmp_path)
    for d in (".claude/projects", ".claude/logs", ".claude-sync.git"):
        (tmp_path / d).mkdir(parents=True)
    asked = []

    def du(ps):
        asked.extend(str(p) for p in ps)
        return {str(p): 5 for p in ps}
    parts, _ = dl.measure_marvin_breakdown({"worktrees": 1}, du_batch=du)
    assert parts["transcripts"] == 5 and parts["logs"] == 5 and parts["sync_repo"] == 5
    assert parts["chroma"] == 0 and parts["worktrees_clones"] == 0
    assert str(tmp_path / ".claude" / "chroma") not in asked and str(tmp_path / ".claude" / "worktrees") not in asked


def test_run_daily_ledger_records_an_unmeasured_part_and_no_models_as_zero_borrowed(tmp_path, monkeypatch):
    """End to end: a part whose du failed is written with its reason and listed under not_measured; a day with no
    models category files borrowed models as 0, and they are never a part."""
    ledger = tmp_path / "disk-ledger.jsonl"
    monkeypatch.setattr(dl, "LEDGER_PATH", ledger)
    monkeypatch.setattr(dl, "HOME", tmp_path)
    monkeypatch.setattr("machine_profile.registry_id", lambda: "test-device")

    class FakeStat:
        f_blocks = 1000000
        f_bavail = 500000
        f_frsize = 1024

    monkeypatch.setattr("os.statvfs", lambda path: FakeStat())
    monkeypatch.setattr(dl, "swap_used_kb", lambda: 1000)
    monkeypatch.setattr(dl, "cold_drive_or_none", lambda: None)
    venv = tmp_path / ".agents" / "venv"
    monkeypatch.setattr(dl, "du_many", lambda paths: {str(p): (dl.NOT_MEASURED_TIMED_OUT if p == venv else 100)
                                                      for p in paths})
    monkeypatch.setattr(dl, "measure_categories", lambda not_measured=None, breakdown=None, extra=None: {"worktrees": 7})

    dl.run_daily_ledger()
    entry = json.loads(ledger.read_text().strip().split("\n")[-1])
    assert entry["marvin"]["parts"]["venv"] == dl.NOT_MEASURED_TIMED_OUT
    assert {"path": str(venv), "reason": dl.NOT_MEASURED_TIMED_OUT} in entry["not_measured"]
    assert entry["marvin"]["borrowed"] == {"models": 0}
    assert "models_borrowed" not in entry["marvin"]["parts"]


def test_code_tracked_kb_counts_tracked_bytes_exactly_and_nothing_else(tmp_path, monkeypatch):
    repo = tmp_path / ".agents"
    repo.mkdir()
    (repo / "big.bin").write_bytes(b"x" * (1024 * 1023))  # 1023 KB exactly: off-by-one on the divisor shows
    (repo / "untracked.bin").write_bytes(b"y" * 50_000)
    for args in (["init", "-q"], ["add", "big.bin"]):
        subprocess.run(["git", *args], cwd=repo, capture_output=True)
    assert dl.code_tracked_kb(repo) == 1023
    monkeypatch.setattr(dl, "HOME", tmp_path)
    assert dl.code_tracked_kb() == 1023  # the default is ~/.agents


def test_code_tracked_kb_is_zero_for_a_folder_that_is_not_a_repo(tmp_path):
    (tmp_path / "plain").mkdir()
    (tmp_path / "plain" / "f").write_bytes(b"z" * 4096)
    assert dl.code_tracked_kb(tmp_path / "plain") == 0
