"""Nightly thin of local Time Machine snapshots (marvin#1439).

Thins only when a Time Machine backup to a real drive finished recently, so the local snapshots are redundant copies.
Every test injects its own tmutil stand-in; conftest makes the real one unreachable."""
from __future__ import annotations
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import cleanup_sweep as cs  # noqa: E402

NOW = datetime(2026, 12, 1, 4, 15, 0)  # local, naive: tmutil's backup names are local time
TM_LIST = ("Snapshots for volume group containing disk /:\n"
           "com.apple.TimeMachine.2026-11-30-163941.local\n"
           "com.apple.TimeMachine.2026-11-30-181849.local\n"
           "com.apple.TimeMachine.2026-11-30-200038.local\n"
           "com.apple.os.update-67B2A03EF71E9508A67F9DB3442CC4C006CC\n"
           "com.apple.os.update-MSUPrepareUpdate\n")
OS_ONLY = ("Snapshots for volume group containing disk /:\n"
           "com.apple.os.update-67B2A03EF71E9508A67F9DB3442CC4C006CC\n"
           "com.apple.os.update-MSUPrepareUpdate\n")
EMPTY_LIST = "Snapshots for volume group containing disk /:\n"


def _backup_path(when: datetime) -> str:
    stamp = when.strftime("%Y-%m-%d-%H%M%S")
    return f"/Volumes/.timemachine/0CC6C879-3F64-4618-B9F7-CB6979F0455A/{stamp}.backup/{stamp}.backup\n"


class FakeTmutil:
    """Answers tmutil subcommands from a script; records every call."""

    def __init__(self, latest=(0, None), before=TM_LIST, after=EMPTY_LIST, thin=(0, "Thinned local snapshots:\n")):
        self.latest = latest
        self.lists = [before, after]
        self.thin = thin
        self.calls: list[tuple[str, ...]] = []

    def __call__(self, *args: str):
        self.calls.append(args)
        if args[0] == "latestbackup":
            if isinstance(self.latest, BaseException):
                raise self.latest
            return self.latest
        if args[0] == "listlocalsnapshots":
            return 0, self.lists.pop(0) if self.lists else EMPTY_LIST
        if args[0] == "thinlocalsnapshots":
            if isinstance(self.thin, BaseException):
                raise self.thin
            return self.thin
        raise AssertionError(f"unexpected tmutil call {args}")

    @property
    def thinned(self) -> bool:
        return any(c[0] == "thinlocalsnapshots" for c in self.calls)


def _recent(hours=6):
    return 0, _backup_path(NOW - timedelta(hours=hours))


def test_thins_when_a_recent_drive_backup_exists():
    fake = FakeTmutil(latest=_recent())
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert ("thinlocalsnapshots", "/", str(cs.TM_THIN_BYTES), "4") in fake.calls
    assert r["ok"] and r["before"] == 3 and r["after"] == 0 and r["thinned"] == 3
    assert "3" in r["detail"]


def test_no_backup_destination_never_thins():
    # The laptop today: "tmutil: No destinations configured." Its local snapshots may be the only copy.
    fake = FakeTmutil(latest=(1, "tmutil: No destinations configured.\n"))
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert not fake.thinned
    assert r["ok"] and r["thinned"] == 0 and "no completed" in r["detail"].lower()


def test_drive_unmounted_error_never_thins():
    fake = FakeTmutil(latest=(1, "Failed to mount backup destination, error: ... Code=17\n"))
    assert cs.thin_local_snapshots(run=fake, now=NOW)["thinned"] == 0
    assert not fake.thinned


@pytest.mark.parametrize("hours", [cs.TM_THIN_MAX_BACKUP_AGE_HOURS + 0.1, 24 * 30])
def test_stale_backup_never_thins(hours):
    fake = FakeTmutil(latest=_recent(hours))
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert not fake.thinned and "old" in r["detail"].lower()


def test_backup_dated_in_the_future_never_thins():
    # A clock jump must not read as "fresh".
    fake = FakeTmutil(latest=(0, _backup_path(NOW + timedelta(hours=3))))
    assert not cs.thin_local_snapshots(run=fake, now=NOW)["thinned"]
    assert not fake.thinned


@pytest.mark.parametrize("out", ["", "\n", "/Volumes/x/garbage\n", "/Volumes/x/2026-13-45-999999.backup\n",
                                 "rm -rf / 2026-11-30-220601\n", "x" * 100_000])
def test_unparseable_latest_backup_never_thins(out):
    fake = FakeTmutil(latest=(0, out))
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert not fake.thinned and r["thinned"] == 0


def test_only_os_update_snapshots_does_not_call_thin():
    fake = FakeTmutil(latest=_recent(), before=OS_ONLY)
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert not fake.thinned
    assert r["ok"] and r["before"] == 0 and r["thinned"] == 0


def test_zero_snapshots_does_not_call_thin():
    fake = FakeTmutil(latest=_recent(), before=EMPTY_LIST)
    cs.thin_local_snapshots(run=fake, now=NOW)
    assert not fake.thinned


def test_tmutil_missing_is_a_quiet_skip():
    # The Linux box (mac-mini-2012) has no tmutil.
    fake = FakeTmutil(latest=FileNotFoundError("tmutil"))
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert r["ok"] and r["thinned"] == 0 and not fake.thinned


def test_thin_failing_reports_not_ok():
    fake = FakeTmutil(latest=_recent(), thin=(1, "tmutil: thinlocalsnapshots requires root\n"))
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert not r["ok"] and "fail" in r["detail"].lower()


def test_thin_hanging_reports_not_ok():
    fake = FakeTmutil(latest=_recent(), thin=subprocess.TimeoutExpired("tmutil", 600))
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert not r["ok"]


def test_thin_that_frees_nothing_says_so():
    # macOS can refuse quietly: exit 0, the same snapshots afterwards. The log must not claim success.
    fake = FakeTmutil(latest=_recent(), after=TM_LIST)
    r = cs.thin_local_snapshots(run=fake, now=NOW)
    assert r["thinned"] == 0 and "still" in r["detail"].lower()


def test_default_runner_has_a_timeout(monkeypatch):
    seen = {}

    def fake_run(cmd, **kw):
        seen.update(kw, cmd=cmd)
        return subprocess.CompletedProcess(cmd, 0, "out", "err")
    monkeypatch.setattr(cs.subprocess, "run", fake_run)
    rc, out = cs._real_tmutil("listlocalsnapshots", "/")
    assert seen["cmd"] == ["tmutil", "listlocalsnapshots", "/"] and seen.get("timeout")
    assert rc == 0 and "out" in out and "err" in out


def test_daily_sweep_logs_the_thin(tmp_path, monkeypatch):
    log = tmp_path / "sweep.md"
    monkeypatch.setattr(cs, "OUTPUT_PATH", log)
    monkeypatch.setattr(cs, "_default_list_simulators", lambda: [])
    monkeypatch.setattr(cs, "_default_stock_names", lambda: set())
    monkeypatch.setattr(cs, "thin_local_snapshots",
                        lambda: {"ok": True, "before": 4, "after": 0, "thinned": 4, "detail": "thinned 4 of 4"})
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [], pull_only=True)
    assert "Time Machine local snapshots: thinned 4 of 4" in log.read_text()


def test_daily_sweep_survives_a_crashing_thin(tmp_path, monkeypatch):
    log = tmp_path / "sweep.md"
    monkeypatch.setattr(cs, "OUTPUT_PATH", log)
    monkeypatch.setattr(cs, "_default_list_simulators", lambda: [])
    monkeypatch.setattr(cs, "_default_stock_names", lambda: set())
    monkeypatch.setattr(cs, "thin_local_snapshots", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [], pull_only=True)
    assert "Time Machine local snapshots: failed (RuntimeError)" in log.read_text()


def test_tests_cannot_reach_real_tmutil():
    # conftest's guard: any test that forgets to inject gets the stand-in, never the Mac's real snapshots.
    assert cs._tmutil is not cs._real_tmutil
    rc, _ = cs._tmutil("thinlocalsnapshots", "/", "1", "4")
    assert rc != 0


def test_daily_sweep_quiet_night_writes_no_snapshot_line(tmp_path, monkeypatch):
    log = tmp_path / "sweep.md"
    monkeypatch.setattr(cs, "OUTPUT_PATH", log)
    monkeypatch.setattr(cs, "_default_list_simulators", lambda: [])
    monkeypatch.setattr(cs, "_default_stock_names", lambda: set())
    cs.run_daily_sweep(list_claimed_open_issues=lambda: [], list_worktrees=lambda: [], pull_only=True)
    assert "Time Machine" not in log.read_text()
