"""The "Cold drive" health card (part of marvin#1420). It must say plainly whether MARVIN's external drive is usable
right now, and never call it fine when the job that will move data onto it couldn't actually use it. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_cold_drive_health.py -v
"""
from __future__ import annotations

import sys
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import cold_drive  # noqa: E402

TB = 10**12
GB = 10**9
COLD = "F60F06DC-71A7-41C6-8CDA-8E5024B9C24B"
TM = "0CC6C879-3F64-4618-B9F7-CB6979F0455A"
CONFIG = {"host": "mac-mini-1",
          "cold": {"name": "MARVIN-Cold", "uuid": COLD},
          "time_machine": {"name": "MARVIN-TM", "uuid": TM, "quota_bytes": 400 * GB}}


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_real_state(tmp_path, monkeypatch):
    """No test may read or write the real ~/.claude/logs probe file."""
    monkeypatch.setattr(cold_drive, "state_path", lambda: tmp_path / "default-probe.json")


def vol(mount="/Volumes/MARVIN-Cold", locked=False, writable=True, container_free=5_900 * GB, in_use=None):
    d = {"MountPoint": mount, "Locked": locked, "Writable": writable, "APFSContainerFree": container_free,
         "APFSContainerSize": 6 * TB, "FileVault": True}
    if in_use is not None:
        d["CapacityInUse"] = in_use
    return d


def run(info=None, probe=lambda mount: None, config=CONFIG, here="mac-mini-1", state=None, now=None):
    info = info if info is not None else {COLD: vol(), TM: vol("/Volumes/MARVIN-TM 1", in_use=100 * GB)}
    return cold_drive.check(config=config, here=here, info=lambda uuid: info.get(uuid), probe=probe,
                            state_file=state, now=now)


def test_connected_and_usable_is_green_and_says_how_much_is_free():
    r = run()
    assert r["severity"] == "green"
    assert r["id"] == "drive:cold"
    assert "connected" in r["detail"]
    # 5,900 GB free in the shared container, minus the 300 GB Time Machine may still grow into
    assert "5.6 TB free" in r["detail"]
    assert r["value"] == 5_600 * GB


def test_no_config_or_another_machine_reports_nothing():
    assert run(config=None) is None
    assert run(here="macbook-pro-1") is None


def test_unplugged_is_red_and_says_the_internal_disk_still_works():
    r = run(info={})
    assert r["severity"] == "red"
    assert "not connected" in r["detail"]
    assert "internal disk" in r["detail"]


def test_plugged_in_but_locked_is_red_and_says_how_to_unlock():
    r = run(info={COLD: vol(mount="", locked=True)})
    assert r["severity"] == "red"
    assert "locked" in r["detail"]
    assert "keychain" in r["detail"]


def test_attached_but_not_mounted_is_red():
    r = run(info={COLD: vol(mount="")})
    assert r["severity"] == "red"
    assert "not mounted" in r["detail"]


def test_read_only_is_red():
    r = run(info={COLD: vol(writable=False)})
    assert r["severity"] == "red"
    assert "read-only" in r["detail"]


def test_permission_refused_is_red_even_though_the_drive_is_mounted():
    # macOS gives removable-volume access per program; a mounted drive the mover can't open is not "fine"
    def probe(mount):
        raise PermissionError(1, "Operation not permitted", mount)
    r = run(probe=probe)
    assert r["severity"] == "red"
    assert "permission" in r["detail"].lower()


def test_any_other_probe_failure_is_red_not_green():
    def probe(mount):
        raise OSError(5, "Input/output error", mount)
    r = run(probe=probe)
    assert r["severity"] == "red"
    assert "Input/output error" in r["detail"]


def test_low_space_is_yellow_then_red():
    yellow = run(info={COLD: vol(container_free=700 * GB), TM: vol(in_use=400 * GB)})
    assert yellow["severity"] == "yellow"  # 700 GB is under 15% of 6 TB
    red = run(info={COLD: vol(container_free=40 * GB), TM: vol(in_use=400 * GB)})
    assert red["severity"] == "red"


def test_time_machine_volume_missing_counts_its_whole_quota_as_spoken_for():
    r = run(info={COLD: vol(container_free=5_900 * GB)})
    assert r["value"] == 5_500 * GB


def test_time_machine_over_its_quota_never_adds_space():
    r = run(info={COLD: vol(container_free=5_900 * GB), TM: vol(in_use=450 * GB)})
    assert r["value"] == 5_900 * GB


def test_nonsense_from_diskutil_is_unknown_not_green():
    r = run(info={COLD: {"MountPoint": "/Volumes/MARVIN-Cold", "Writable": True}})  # no free-space figure
    assert r["severity"] == "unknown"


def test_real_probe_lists_and_writes_then_cleans_up(tmp_path):
    cold_drive.probe(str(tmp_path))
    assert list(tmp_path.iterdir()) == []


def test_the_health_sweep_runs_it():
    import health_checks as hc
    assert "drive:cold" in [c[0] for c in hc.default_checks()]


# ── the read/write probe spins the disk up, so it runs at most once an hour (the sweep runs every 15 min) ──

from datetime import datetime, timedelta, timezone  # noqa: E402

T0 = datetime(2026, 11, 30, 12, 0, tzinfo=timezone.utc)


def counting_probe(error=None):
    calls = []

    def p(mount):
        calls.append(mount)
        if error:
            raise error
    return p, calls


def test_probe_result_is_reused_within_the_hour(tmp_path):
    st = tmp_path / "probe.json"
    p, calls = counting_probe()
    assert run(probe=p, state=st, now=T0)["severity"] == "green"
    assert run(probe=p, state=st, now=T0 + timedelta(minutes=45))["severity"] == "green"
    assert len(calls) == 1
    run(probe=p, state=st, now=T0 + timedelta(minutes=61))
    assert len(calls) == 2


def test_a_failed_probe_stays_red_until_a_new_probe_passes(tmp_path):
    st = tmp_path / "probe.json"
    bad, _ = counting_probe(PermissionError(1, "Operation not permitted"))
    assert run(probe=bad, state=st, now=T0)["severity"] == "red"
    good, calls = counting_probe()
    # a failure is retried every sweep, not cached for an hour: the owner fixing it should show at once
    assert run(probe=good, state=st, now=T0 + timedelta(minutes=15))["severity"] == "green"
    assert len(calls) == 1


def test_a_cached_pass_is_dropped_when_the_drive_was_remounted(tmp_path):
    st = tmp_path / "probe.json"
    p, calls = counting_probe()
    run(probe=p, state=st, now=T0)
    run(info={COLD: vol(mount="/Volumes/MARVIN-Cold 1")}, probe=p, state=st, now=T0 + timedelta(minutes=15))
    assert len(calls) == 2


def test_an_unreadable_state_file_just_probes_again(tmp_path):
    st = tmp_path / "probe.json"
    st.write_text("{not json")
    p, calls = counting_probe()
    assert run(probe=p, state=st, now=T0)["severity"] == "green"
    assert len(calls) == 1
