"""Auto-merge's mode and report have one source: the primary Mac's state (marvin#1724).

On 2026-12-12 the laptop's session report said "Say 'switch on auto-merge'" although the Mini had been on since
2026-11-10: the laptop kept its own shadow state (its own scans wrote it) and the report preferred it. Now only the
primary records shadow verdicts, and every other Mac reads the primary's report, never its own copy.
Written to break it: a stale local file in "shadow" while the primary is "on"; the primary unreachable or answering
garbage; no primary registered (a one-Mac install); a registry that can't be read.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auto_merge_shadow as sh  # noqa: E402
import machine_profile  # noqa: E402


def _registry(tmp_path, monkeypatch, devices, me):
    f = tmp_path / "marvin-network.json"
    f.write_text(json.dumps({"devices": devices}))
    monkeypatch.setattr(machine_profile, "NETWORK_PATH", f)
    monkeypatch.setattr(machine_profile, "registry_id", lambda: me)


MINI = {"kind": "desktop", "os": "macos", "tailscale_hostname": "the-mini"}
BOX = {"kind": "desktop", "os": "macos", "tailscale_hostname": "the-box"}
LAPTOP = {"kind": "laptop", "os": "macos", "tailscale_hostname": "the-laptop"}


def test_the_primary_is_the_first_macos_desktop(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, {"laptop-1": LAPTOP, "mini-1": MINI, "box-1": BOX}, "laptop-1")
    assert machine_profile.primary() == ("mini-1", "the-mini")
    assert machine_profile.is_primary() is False


def test_the_mini_is_primary_and_the_box_is_not(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, {"mini-1": MINI, "box-1": BOX}, "mini-1")
    assert machine_profile.is_primary() is True
    monkeypatch.setattr(machine_profile, "registry_id", lambda: "box-1")
    assert machine_profile.is_primary() is False


def test_a_linux_desktop_or_one_without_a_hostname_is_never_the_primary(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, {"linux-1": {**MINI, "os": "linux"}, "bare": {"kind": "desktop"}, "mini-1": MINI},
              "mini-1")
    assert machine_profile.primary() == ("mini-1", "the-mini")


def test_a_one_mac_install_with_no_desktop_is_its_own_primary(tmp_path, monkeypatch):
    _registry(tmp_path, monkeypatch, {"laptop-1": LAPTOP}, "laptop-1")
    assert machine_profile.primary() is None
    assert machine_profile.is_primary() is True


def test_an_unreadable_registry_counts_as_a_one_mac_install(tmp_path, monkeypatch):
    f = tmp_path / "marvin-network.json"
    f.write_text("{oops")
    monkeypatch.setattr(machine_profile, "NETWORK_PATH", f)
    assert machine_profile.primary() is None


# ── the report line ──────────────────────────────────────────────────────────

READY_ON = {"ready": True, "mode": "on", "line": "Auto-merge shadow report ready: ... Say 'switch on auto-merge'"}
READY_SHADOW = {**READY_ON, "mode": "shadow"}


def test_a_standby_mac_ignores_its_stale_local_file_and_asks_the_primary(tmp_path, monkeypatch):
    stale = tmp_path / "shadow.json"
    stale.write_text(json.dumps({"mode": "shadow", "started_at": 1.0, "prs": {}}))
    monkeypatch.setattr(sh, "STATE_PATH", stale)
    asked = []
    line = sh.report_line_anywhere(primary=("mini-1", "the-mini"), me_primary=False,
                                   remote=lambda host: asked.append(host) or json.dumps(READY_ON))
    assert line is None and asked == ["the-mini"]          # the primary is on: no nag, whatever the laptop's copy says


def test_a_standby_mac_shows_the_primarys_line_while_it_is_in_shadow(monkeypatch):
    line = sh.report_line_anywhere(primary=("mini-1", "the-mini"), me_primary=False,
                                   remote=lambda host: json.dumps(READY_SHADOW))
    assert line == READY_SHADOW["line"]


@pytest.mark.parametrize("answer", [RuntimeError("ssh: timed out"), "not json", json.dumps([1]), json.dumps({"ready": True})])
def test_an_unreachable_or_garbled_primary_means_no_line_never_a_stale_one(answer):
    def remote(host):
        if isinstance(answer, Exception):
            raise answer
        return answer
    assert sh.report_line_anywhere(primary=("mini-1", "the-mini"), me_primary=False, remote=remote) is None


def test_the_primary_reads_its_own_state(tmp_path, monkeypatch):
    monkeypatch.setattr(sh, "report", lambda path=None, now=None: READY_SHADOW)
    monkeypatch.setattr(sh, "mode", lambda path=None: "shadow")
    never = lambda host: (_ for _ in ()).throw(AssertionError("the primary never asks another Mac"))
    assert sh.report_line_anywhere(primary=("mini-1", "the-mini"), me_primary=True, remote=never) == READY_SHADOW["line"]
    monkeypatch.setattr(sh, "mode", lambda path=None: "on")
    assert sh.report_line_anywhere(primary=("mini-1", "the-mini"), me_primary=True, remote=never) is None


def test_a_one_mac_install_reads_its_own_state(monkeypatch):
    monkeypatch.setattr(sh, "report", lambda path=None, now=None: READY_SHADOW)
    monkeypatch.setattr(sh, "mode", lambda path=None: "shadow")
    assert sh.report_line_anywhere(primary=None, me_primary=True, remote=None) == READY_SHADOW["line"]


# ── only the primary records shadow verdicts ─────────────────────────────────

def test_the_scan_on_a_standby_mac_records_nothing(monkeypatch):
    import ticket_pipeline
    monkeypatch.setattr(machine_profile, "is_primary", lambda: False)
    ran = []
    monkeypatch.setattr(sh, "run", lambda *a, **k: ran.append(1) or [])
    steps = []
    REAL_SHADOW(lambda name, detail: steps.append((name, detail)))
    assert ran == []
    assert steps and "primary" in steps[0][1]


def test_the_scan_on_the_primary_records_as_before(monkeypatch):
    import auto_merge_regression
    monkeypatch.setattr(machine_profile, "is_primary", lambda: True)
    ran = []
    monkeypatch.setattr(sh, "run", lambda *a, **k: ran.append(1) or [])
    monkeypatch.setattr(sh, "report", lambda *a, **k: {"line": "x"})
    monkeypatch.setattr(auto_merge_regression, "run", lambda *a, **k: None)
    REAL_SHADOW(lambda *a: None)
    assert ran == [1]


import ticket_pipeline as _tp  # noqa: E402
REAL_SHADOW = _tp._auto_merge_shadow    # captured before conftest's autouse fixture swaps it out
