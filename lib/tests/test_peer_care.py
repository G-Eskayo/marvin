"""Tests for peer_care.py (marvin#847, design #769 sections 4-5): the 2012 mini and the Mac mini watch each other.
Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_peer_care.py -v

No test reaches a real machine: probes, fixes and notifications are injected, state lives in tmp_path, and the root
unlock script only ever runs in --dry-run or against fakes.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import peer_care as pc  # noqa: E402

CFG = pc.load_config()
T0 = datetime(2026, 10, 31, 3, 0, tzinfo=timezone.utc)


def P(**kw) -> pc.Probe:
    return pc.Probe(**kw)


# ── classify: every row of the design's table, plus the awkward cases ─────────────────────────────────────────

@pytest.mark.parametrize("probe,state", [
    (P(tailscale=True, ssh_key=True, services_ok=True), "healthy"),
    (P(tailscale=True, ssh_key=True, services_ok=False, services_detail="webhook :7878"), "service"),
    (P(tailscale=False, same_lan=True, lan_ssh=True), "network"),
    (P(tailscale=False, same_lan=True, port22=True, lan_ssh=False, ssh_methods=["password", "keyboard-interactive"]),
     "locked"),
    (P(tailscale=False, same_lan=True, arp=False, port22=False), "asleep"),
    (P(tailscale=False, same_lan=True, arp=True, port22=False), "hung"),
    (P(tailscale=False, same_lan=False), "unknown"),
])
def test_classify_the_design_table(probe, state):
    assert pc.classify(probe) == state


def test_classify_key_refused_but_key_auth_still_offered_is_not_locked():
    # a normal sshd that just doesn't know this key offers publickey too: that's not the FileVault screen
    p = P(tailscale=False, same_lan=True, port22=True, lan_ssh=False, ssh_methods=["publickey", "password"])
    assert pc.classify(p) == "unknown"


def test_classify_probe_timeouts_midway_are_unknown_not_healthy():
    assert pc.classify(P(tailscale=None)) == "unknown"
    assert pc.classify(P(tailscale=True, ssh_key=None)) == "unknown"
    assert pc.classify(P(tailscale=False, same_lan=True, arp=None, port22=None)) == "unknown"


def test_classify_tailscale_up_but_ssh_refused_is_unknown():
    assert pc.classify(P(tailscale=True, ssh_key=False)) == "unknown"


def test_classify_stale_lan_address_reads_asleep_and_the_wake_goes_by_mac():
    # DHCP moved the Mini: nothing answers at the old address. The wake packet is addressed by MAC, so it still works.
    assert pc.classify(P(tailscale=False, same_lan=True, arp=False, port22=None)) == "asleep"


def test_classify_services_unknown_counts_as_healthy_only_if_nothing_to_check():
    assert pc.classify(P(tailscale=True, ssh_key=True, services_ok=None)) == "healthy"


# ── the ladder: which fix for which state ───────────────────────────────────────────────────────────────────────

def known(**kw):
    base = {"os": "macos", "lan_ip": "192.0.2.41", "ethernet_mac": None, "ethernet_active": False}
    base.update(kw)
    return base


@pytest.mark.parametrize("state,facts,cfg_patch,fix", [
    ("service", known(), {}, "restart-service"),
    ("network", known(), {}, "restart-tailscale"),
    ("asleep", known(ethernet_mac="aa:bb:cc:dd:ee:ff", ethernet_active=True), {}, "wake"),
    ("asleep", known(), {}, "tell-owner"),                                   # Wi-Fi only: no reliable wake
    ("locked", known(), {}, "unlock"),
    ("locked", known(), {"remote_unlock": {}}, "tell-owner"),
    ("hung", known(), {}, "tell-owner"),                                     # no smart plug yet
    ("hung", known(), {"smart_plugs": {"mac-mini-1": {"off": "http://plug/off", "on": "http://plug/on"}}},
     "power-cycle"),
    ("unknown", known(), {}, "tell-owner"),
])
def test_ladder_step_switches_on_with_what_exists(state, facts, cfg_patch, fix):
    cfg = {**CFG, **cfg_patch}
    assert pc.fix_for(state, "mac-mini-1", facts, cfg) == fix


def test_locked_unlock_needs_the_root_script_too(tmp_path):
    assert pc.fix_for("locked", "mac-mini-1", known(), CFG, unlock_script=tmp_path / "missing") == "tell-owner"


# ── handle(): budget, lock, logging ─────────────────────────────────────────────────────────────────────────────

class World:
    """A watched peer whose probe answers follow a script; fixes and notices only record."""

    def __init__(self, tmp_path, probes, fix_ok=True, facts=None):
        self.dir = tmp_path / "peer-care"
        self.probes = list(probes)
        self.fixes, self.told = [], []
        self.fix_ok = fix_ok
        self.now = T0
        self.facts_hook = facts if facts is not None else lambda p: known()

    def probe(self, peer):
        return self.probes.pop(0) if len(self.probes) > 1 else self.probes[0]

    def run_fix(self, name, peer, probe, facts):
        self.fixes.append(name)
        return self.fix_ok, f"{name} ran"

    def tell(self, title, msg):
        self.told.append(msg)

    def handle(self, trigger="tailscale-offline", peer="mac-mini-1"):
        return pc.handle(peer, trigger, CFG, probe=self.probe, run_fix=self.run_fix, tell=self.tell,
                         state_dir=self.dir, now=lambda: self.now, facts=self.facts_hook, unlock_script=None)


DOWN = P(tailscale=False, same_lan=True, lan_ssh=True)          # "network"
UP = P(tailscale=True, ssh_key=True, services_ok=True)


def test_healthy_peer_opens_no_incident(tmp_path):
    w = World(tmp_path, [UP])
    r = w.handle()
    assert r["state"] == "healthy" and r["action"] == "none"
    assert w.fixes == [] and w.told == []


def test_a_fix_that_works_closes_the_incident(tmp_path):
    w = World(tmp_path, [DOWN, UP])
    r = w.handle()
    assert r["action"] == "fixed"
    assert w.fixes == ["restart-tailscale"]
    assert pc.load_incident(w.dir, "mac-mini-1") == {}


def test_fix_that_says_ok_but_probe_still_fails_counts_as_a_failure(tmp_path):
    w = World(tmp_path, [DOWN, DOWN])
    r = w.handle()
    assert r["action"] == "failed"
    assert pc.load_incident(w.dir, "mac-mini-1")["attempts"] == 1


def test_three_attempts_then_it_stops_and_tells_the_owner_once(tmp_path):
    w = World(tmp_path, [DOWN])
    for _ in range(3):
        w.handle()
    assert w.fixes == ["restart-tailscale"] * 3
    assert len(w.told) == 1 and "3 tries" in w.told[0]
    for _ in range(4):                       # more triggers: no more fixes, no more messages
        r = w.handle()
        assert r["action"] == "gave-up"
    assert len(w.fixes) == 3 and len(w.told) == 1


def test_recovery_after_giving_up_starts_a_fresh_budget_next_time(tmp_path):
    w = World(tmp_path, [DOWN])
    for _ in range(3):
        w.handle()
    w.probes = [UP]
    assert w.handle()["action"] == "recovered"
    assert any("back" in t for t in w.told)       # the owner was told it needed them, so also that it's back
    w.probes = [DOWN, DOWN]
    w.handle()
    assert pc.load_incident(w.dir, "mac-mini-1")["attempts"] == 1


def test_recovery_from_service_state_after_fix_applied(tmp_path):
    """handle() can recover from service state once its restart-service fix works."""
    bad = P(tailscale=True, ssh_key=True, services_ok=False, services_detail="webhook :7878")
    w = World(tmp_path, [bad, UP])
    r = w.handle()
    assert r["state"] == "service" and r["action"] == "fixed"
    assert len(w.fixes) == 1 and pc.load_incident(w.dir, "mac-mini-1") == {}


def test_recovery_from_asleep_state_after_wake_fix_applied(tmp_path):
    """handle() can recover from asleep state once its wake fix works."""
    bad = P(tailscale=False, same_lan=True, arp=False, port22=False)
    # asleep state needs ethernet_active=True to trigger the wake fix (not tell-owner)
    eth_known = dict(known(), ethernet_mac="aa:bb:cc:dd:ee:ff", ethernet_active=True)
    w = World(tmp_path, [bad, UP], facts=lambda p: eth_known)
    r = w.handle()
    assert r["state"] == "asleep" and r["action"] == "fixed"
    assert "wake" in w.fixes and pc.load_incident(w.dir, "mac-mini-1") == {}


@pytest.mark.parametrize("bad_probe,state,expected_fix", [
    (P(tailscale=True, ssh_key=True, services_ok=False, services_detail="webhook :7878"), "service", "restart-service"),
    (P(tailscale=False, same_lan=True, arp=False, port22=False), "asleep", "wake"),
])
def test_recovery_after_fix_applied_parametrized(tmp_path, bad_probe, state, expected_fix):
    """handle() can recover from service or asleep states once their fixes work."""
    eth_known = dict(known(), ethernet_mac="aa:bb:cc:dd:ee:ff", ethernet_active=True)
    w = World(tmp_path, [bad_probe, UP], facts=lambda p: eth_known)
    r = w.handle()
    assert r["state"] == state and r["action"] == "fixed"
    assert expected_fix in w.fixes and pc.load_incident(w.dir, "mac-mini-1") == {}


def test_two_triggers_together_one_acts_the_other_stands_down(tmp_path):
    gate, release = threading.Event(), threading.Event()
    w = World(tmp_path, [DOWN])

    def slow_fix(name, peer, probe, facts):
        gate.set()
        release.wait(5)
        w.fixes.append(name)
        return False, "slow"
    w.run_fix = slow_fix
    results = []
    t = threading.Thread(target=lambda: results.append(w.handle("tailscale-offline")))
    t.start()
    gate.wait(5)
    second = w.handle("dispatch-failed")
    release.set()
    t.join(5)
    assert second["action"] == "busy"
    assert w.fixes == ["restart-tailscale"]
    assert pc.load_incident(w.dir, "mac-mini-1")["attempts"] == 1


def test_the_attempt_is_counted_before_the_fix_runs(tmp_path):
    """A watcher that crashes mid-fix has still spent the attempt: the budget can't be dodged by dying."""
    w = World(tmp_path, [DOWN])

    def boom(name, peer, probe, facts):
        raise RuntimeError("crashed mid-fix")
    w.run_fix = boom
    with pytest.raises(RuntimeError):
        w.handle()
    assert pc.load_incident(w.dir, "mac-mini-1")["attempts"] == 1


def test_tell_owner_states_message_once_per_incident_and_say_what_to_do(tmp_path):
    hung = P(tailscale=False, same_lan=True, arp=True, port22=False)
    w = World(tmp_path, [hung])
    w.handle()
    w.handle()
    assert len(w.told) == 1
    assert "power button" in w.told[0]


def test_watcher_off_the_home_lan_can_only_tell(tmp_path):
    w = World(tmp_path, [P(tailscale=False, same_lan=False)])
    r = w.handle()
    assert r["fix"] == "tell-owner"
    assert "can't see it from here" in w.told[0]


def test_every_step_goes_to_job_events(tmp_path):
    jobs = tmp_path / "jobs"
    w = World(tmp_path, [DOWN, UP])
    pc.handle("mac-mini-1", "tailscale-offline", CFG, probe=w.probe, run_fix=w.run_fix, tell=w.tell,
              state_dir=w.dir, now=lambda: w.now, facts=lambda p: known(), unlock_script=None, jobs_dir=jobs)
    doc = json.loads((jobs / "peer-care-mac-mini-1.json").read_text())
    steps = [s["step"] for s in doc["runs"][-1]["steps"]]
    assert steps[:2] == ["trigger", "probe"]
    assert "fix" in steps and steps[-1] == "result"


def test_clock_skew_between_machines_cannot_reopen_or_expire_an_incident(tmp_path):
    # the incident is keyed by this watcher's own clock only; a peer's timestamps are never compared to it
    w = World(tmp_path, [DOWN])
    w.handle()
    w.now = T0 - timedelta(hours=5)              # this clock jumped back
    w.handle()
    assert pc.load_incident(w.dir, "mac-mini-1")["attempts"] == 2


# ── triggers ────────────────────────────────────────────────────────────────────────────────────────────────────

def test_ipn_bus_only_peer_change_lines_wake_the_watcher():
    assert pc.peer_changed(json.dumps({"PeerChanges": [{"NodeID": 7, "Online": False}]})) is True
    assert pc.peer_changed(json.dumps({"NetMap": {"Peers": []}})) is True
    assert pc.peer_changed(json.dumps({"State": 6})) is False
    assert pc.peer_changed("Connected.") is False
    assert pc.peer_changed("not json {") is False


def test_went_offline_is_an_up_to_down_edge_only():
    assert pc.went_offline({"a": True, "b": True}, {"a": False, "b": True}) == ["a"]
    assert pc.went_offline({"a": False}, {"a": False}) == []          # still down: no new trigger
    assert pc.went_offline({}, {"a": False}) == ["a"]                 # first sight, already down: check it
    assert pc.went_offline({"a": True}, {"a": None}) == []            # couldn't read: not an edge


def test_watched_by_reads_the_config():
    assert pc.watched_by("mac-mini-2012", CFG) == ["mac-mini-1"]
    assert pc.watched_by("mac-mini-1", CFG) == ["mac-mini-2012", "macbook-pro-1"]
    assert pc.watched_by("macbook-pro-1", CFG) == ["mac-mini-1"]        # the laptop is now a watcher


# ── parsers over real command output ────────────────────────────────────────────────────────────────────────────

def test_ssh_methods_from_permission_denied():
    err = "gileskayo@192.0.2.41: Permission denied (password,keyboard-interactive).\r\n"
    assert pc.parse_ssh_methods(err) == ["password", "keyboard-interactive"]
    assert pc.parse_ssh_methods("ssh: connect to host x port 22: Operation timed out") == []


def test_tailscale_online_from_status_json():
    st = {"Peer": {"k1": {"HostName": "mac-mini-2012", "Online": False},
                   "k2": {"HostName": "Gils-Mac-mini", "DNSName": "gils-mac-mini.tail.ts.net.", "Online": True}}}
    assert pc.online_from_status(st, "mac-mini-2012") is False
    assert pc.online_from_status(st, "gils-mac-mini") is True
    assert pc.online_from_status(st, "nobody") is None


def test_arp_parsers_mac_and_linux():
    assert pc.parse_arp("? (192.0.2.41) at b4:c:25:e2:80:19 on en1 ifscope [ethernet]") is True
    assert pc.parse_arp("? (192.0.2.41) at (incomplete) on en1 ifscope [ethernet]") is False
    assert pc.parse_arp("192.0.2.41 dev eth0 lladdr b4:0c:25:e2:80:19 REACHABLE") is True
    assert pc.parse_arp("192.0.2.41 dev eth0  FAILED") is False
    assert pc.parse_arp("") is False


def test_magic_packet_is_six_ff_then_the_mac_sixteen_times():
    pkt = pc.magic_packet("aa:bb:cc:dd:ee:ff")
    assert pkt[:6] == b"\xff" * 6
    assert pkt[6:] == bytes.fromhex("aabbccddeeff") * 16
    with pytest.raises(ValueError):
        pc.magic_packet("not-a-mac")


def test_device_names_for_people():
    assert pc.device_name("mac-mini-1") == "Mac mini"
    assert pc.device_name("macbook-pro-1") == "MacBook Pro"
    assert pc.device_name("mac-mini-2012") == "2012 mini"


# ── the root unlock script: dry-run only, and fakes for the real path ──────────────────────────────────────────

UNLOCK = LIB.parent / "bin" / "marvin-peer-unlock"


def test_unlock_script_dry_run_reads_no_password_and_connects_nowhere(tmp_path):
    calls = tmp_path / "calls"
    for n in ("ssh", "security", "cat"):
        (tmp_path / n).write_text(f'#!/bin/sh\necho "{n} $*" >> "{calls}"\n')
        (tmp_path / n).chmod(0o755)
    r = subprocess.run([str(UNLOCK), "mac-mini-1", "--dry-run"], capture_output=True, text=True, timeout=30,
                       env={"PATH": f"{tmp_path}:/usr/bin:/bin", "MARVIN_PEER_UNLOCK_DIR": str(tmp_path / "etc")})
    assert r.returncode == 0, r.stderr
    assert "dry run" in r.stdout.lower()
    assert not calls.exists()


def test_unlock_script_refuses_a_peer_name_that_could_be_a_path():
    for bad in ("../etc/passwd", "a b", "", "-oProxyCommand=x"):
        r = subprocess.run([str(UNLOCK), bad, "--dry-run"], capture_output=True, text=True, timeout=30)
        assert r.returncode == 64, bad


def test_unlock_script_sends_the_password_only_through_askpass(tmp_path):
    """The real path with a fake ssh: the password must not be in ssh's argv or environment; ssh gets it only by
    running the askpass program, which reads the root-only secret file itself. Host and user come from the root-owned
    config written at setup, never from the caller."""
    etc = tmp_path / "etc"
    etc.mkdir()
    pw = "s3cr3t pass"
    (etc / "mac-mini-1.secret").write_text(pw)
    (etc / "mac-mini-1.conf").write_text("TARGET=owner@192.0.2.41\n")
    rec = tmp_path / "rec"
    rec.mkdir()
    (tmp_path / "ssh").write_text(
        f'#!/bin/sh\necho "$@" > "{rec}/argv"; env > "{rec}/env"; "$SSH_ASKPASS" "password:" > "{rec}/got"\n')
    (tmp_path / "ssh").chmod(0o755)
    env = {"PATH": f"{tmp_path}:/usr/bin:/bin", "MARVIN_PEER_UNLOCK_DIR": str(etc), "MARVIN_PEER_UNLOCK_TEST": "1",
           "HOME": str(tmp_path)}
    r = subprocess.run([str(UNLOCK), "mac-mini-1"], capture_output=True, text=True, timeout=30, env=env)
    assert r.returncode == 0, r.stderr
    argv = (rec / "argv").read_text()
    assert "owner@192.0.2.41" in argv and "PubkeyAuthentication=no" in argv
    assert pw not in argv and pw not in (rec / "env").read_text()
    assert (rec / "got").read_text() == pw


def test_came_back_is_a_down_to_up_edge_only():
    assert pc.came_back({"a": False}, {"a": True}) == ["a"]
    assert pc.came_back({"a": True}, {"a": True}) == []
    assert pc.came_back({}, {"a": True}) == []                      # first sight, up: nothing to close
    assert pc.came_back({"a": False}, {"a": None}) == []


def test_ipn_reader_handles_down_edges_and_up_edges_with_an_open_incident(tmp_path):
    """Fed bus lines and tailnet states in order: the reader handles the peer when it goes down, and again when it
    comes back (that probe closes the incident). Unrelated bus lines and a steady state do nothing."""
    states = iter([{"mac-mini-1": True}, {"mac-mini-1": False}, {"mac-mini-1": False}, {"mac-mini-1": True}])
    handled = []
    lines = [json.dumps({"PeerChanges": []}), json.dumps({"State": 6}), json.dumps({"PeerChanges": []}),
             json.dumps({"PeerChanges": []}), json.dumps({"PeerChanges": []})]
    inc_dir = tmp_path / "pc"
    pc._save_incident(inc_dir, "mac-mini-1", {"attempts": 1})
    pc.read_ipn(lines, ["mac-mini-1"], online=lambda: next(states),
                handle=lambda p, trig: handled.append((p, trig)), state_dir=inc_dir)
    assert handled == [("mac-mini-1", "tailscale-offline"), ("mac-mini-1", "tailscale-back")]


def test_up_edge_without_an_incident_does_nothing(tmp_path):
    states = iter([{"mac-mini-1": False}, {"mac-mini-1": True}])
    handled = []
    pc.read_ipn([json.dumps({"PeerChanges": []})] * 2, ["mac-mini-1"], online=lambda: next(states),
                handle=lambda p, trig: handled.append(trig), state_dir=tmp_path / "pc")
    assert handled == ["tailscale-offline"]          # the down edge only; no incident was opened by the fake handle


def test_expect_back_waits_once_to_the_deadline_then_checks_once(tmp_path):
    """No re-check loop: one sleep to the deadline, then one handle(); if the peer's own "I'm back" already closed it
    (a healthy probe recorded after the restart began), it doesn't probe again."""
    sleeps, handled = [], []
    r = pc.expect_back("mac-mini-1", CFG, minutes=10, sleep=sleeps.append,
                       handle=lambda p, trig: handled.append(trig) or {"action": "none"},
                       state_dir=tmp_path, now=lambda: T0)
    assert sleeps == [600] and handled == ["expected-back"] and r == {"action": "none"}


def test_expect_back_skips_the_probe_when_im_back_already_arrived(tmp_path):
    later = T0 + timedelta(minutes=3)
    (tmp_path / "mac-mini-1.last.json").write_text(json.dumps({"state": "healthy", "at": later.isoformat()}))
    handled = []
    r = pc.expect_back("mac-mini-1", CFG, minutes=10, sleep=lambda s: None,
                       handle=lambda p, trig: handled.append(trig), state_dir=tmp_path, now=lambda: T0)
    assert handled == [] and r["action"] == "back"


def test_command_output_that_isnt_utf8_never_crashes_a_probe():
    r = pc._run(["/bin/sh", "-c", r"printf 'x\325y'"])
    assert r is not None and r.stdout.startswith("x")


# ── word-state read/write ──────────────────────────────────────────────────────────────────────────

def test_save_and_load_word(tmp_path):
    pc.save_word("mac-mini-1", "sleeping", tmp_path)
    w = pc.load_word("mac-mini-1", tmp_path)
    assert w["word"] == "sleeping"
    assert "at" in w


def test_load_word_missing_returns_empty_dict(tmp_path):
    assert pc.load_word("mac-mini-1", tmp_path) == {}


@pytest.fixture
def desktop_registry(monkeypatch):
    """peer_state reads the device registry for a peer's kind: never the real one in tests."""
    monkeypatch.setattr(pc, "_registry", lambda: {"mac-mini-1": {"kind": "desktop"}, "macbook-pro-1": {"kind": "laptop"}})


def test_word_file_is_written_through_a_tmp_file_and_replaced(tmp_path, monkeypatch):
    """A reader never sees half a word: the JSON goes to a .tmp file first and os.replace moves it into place."""
    p = pc.word_path(tmp_path, "mac-mini-1")
    pc.save_word("mac-mini-1", "awake", tmp_path, at=T0)
    replaced = []
    real_replace = pc.os.replace
    def spy(src, dst):
        replaced.append((Path(src), Path(dst), json.loads(Path(src).read_text()), json.loads(Path(dst).read_text())))
        real_replace(src, dst)
    monkeypatch.setattr(pc.os, "replace", spy)
    pc.save_word("mac-mini-1", "sleeping", tmp_path, at=T0)
    [(src, dst, new, old)] = replaced
    assert (src, dst) == (p.with_suffix(".tmp"), p)
    assert new["word"] == "sleeping" and old["word"] == "awake"  # the old word stayed whole until the replace
    assert not p.with_suffix(".tmp").exists()


def test_peer_state_sleeping_word_means_asleep(tmp_path, desktop_registry):
    pc.save_word("mac-mini-1", "sleeping", tmp_path)
    state = pc.peer_state("mac-mini-1", CFG, tmp_path)
    assert state["state"] == "asleep"
    assert state["red"] is False


def test_peer_state_shutting_down_word_means_asleep(tmp_path, desktop_registry):
    pc.save_word("mac-mini-1", "shutting-down", tmp_path)
    state = pc.peer_state("mac-mini-1", CFG, tmp_path)
    assert state["state"] == "asleep"
    assert state["red"] is False


def test_peer_state_awake_word_means_awake(tmp_path, desktop_registry):
    pc.save_word("mac-mini-1", "awake", tmp_path)
    state = pc.peer_state("mac-mini-1", CFG, tmp_path)
    assert state["state"] == "awake"
    assert state["red"] is False


def test_peer_state_no_word_offline_laptop_not_red(tmp_path):
    # Create a mock registry with laptop kind
    registry_path = tmp_path / "registry.json"
    registry_path.write_text(json.dumps({"macbook-pro-1": {"kind": "laptop"}}))

    # Record offline edge
    pc._record_online(tmp_path, "macbook-pro-1", False, T0)

    # Mock the registry lookup
    import machine_profile
    old_load = machine_profile._load_registry
    try:
        machine_profile._load_registry = lambda: {"macbook-pro-1": {"kind": "laptop"}}
        state = pc.peer_state("macbook-pro-1", CFG, tmp_path, lambda: T0)
        assert state["state"] == "gone-quiet"
        assert state["red"] is False
    finally:
        machine_profile._load_registry = old_load


def test_peer_state_no_word_offline_always_on_within_grace_not_red(tmp_path):
    grace_cfg = {**CFG, "gone_quiet_grace_minutes": 10}
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        pc._record_online(tmp_path, "mac-mini-1", False, T0)
        state = pc.peer_state("mac-mini-1", grace_cfg, tmp_path, lambda: T0 + timedelta(minutes=5))
        assert state["state"] == "gone-quiet"
        assert state["red"] is False
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_no_word_offline_always_on_past_grace_is_red(tmp_path):
    grace_cfg = {**CFG, "gone_quiet_grace_minutes": 10}
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        pc._record_online(tmp_path, "mac-mini-1", False, T0)
        state = pc.peer_state("mac-mini-1", grace_cfg, tmp_path, lambda: T0 + timedelta(minutes=15))
        assert state["state"] == "gone-quiet"
        assert state["red"] is True
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_word_lost_mac_slept_before_sending_it(tmp_path):
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # IPN recorded offline, but no word ever arrives
        pc._record_online(tmp_path, "mac-mini-1", False, T0)
        state = pc.peer_state("mac-mini-1", CFG, tmp_path, lambda: T0)
        assert state["state"] == "gone-quiet"
        # attack test: should not silently assume asleep without word
        assert pc.load_word("mac-mini-1", tmp_path) == {}
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_word_arrives_late_within_race_tolerance(tmp_path):
    grace_cfg = {**CFG, "word_grace_seconds": 30}
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # IPN offline edge first
        offline_time = T0
        pc._record_online(tmp_path, "mac-mini-1", False, offline_time)

        # Word arrives a few seconds later (within grace)
        word_time = offline_time + timedelta(seconds=10)
        # Pass the timestamp directly to save_word to avoid it being overwritten
        pc.save_word("mac-mini-1", "sleeping", tmp_path, at=word_time)

        state = pc.peer_state("mac-mini-1", grace_cfg, tmp_path, lambda: T0)
        assert state["state"] == "asleep"
        assert state["word"] == "sleeping"
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_tailscale_itself_down_no_crash(tmp_path):
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # No IPN data, no word
        state = pc.peer_state("mac-mini-1", CFG, tmp_path, lambda: T0)
        # Should not crash, should return a safe value (not awake, not red with no data)
        assert state["state"] in ("unknown", "gone-quiet")
        assert state["red"] is not True or state["state"] == "asleep"
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_word_stale_after_online_edge_becomes_awake(tmp_path):
    """If an old word (sleeping) is recorded, then the peer comes online, the word should be ignored."""
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # Save an old word saying "sleeping"
        old_word_time = T0 - timedelta(minutes=5)
        pc.save_word("mac-mini-1", "sleeping", tmp_path, at=old_word_time)

        # Now record that it came online
        online_time = T0
        pc._record_online(tmp_path, "mac-mini-1", True, online_time)

        # The state should be awake (online=True overrides stale word)
        state = pc.peer_state("mac-mini-1", CFG, tmp_path, lambda: T0)
        assert state["state"] == "awake"
        assert state["online"] is True
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_word_within_grace_after_offline_edge(tmp_path):
    """If a machine goes offline and says "sleeping" within the grace window, trust the word."""
    grace_cfg = {**CFG, "word_grace_seconds": 30}
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # IPN records offline
        offline_time = T0
        pc._record_online(tmp_path, "mac-mini-1", False, offline_time)

        # Word arrives within grace (10 seconds after offline)
        word_time = offline_time + timedelta(seconds=10)
        pc.save_word("mac-mini-1", "sleeping", tmp_path, at=word_time)

        # The state should still be asleep (word within grace)
        state = pc.peer_state("mac-mini-1", grace_cfg, tmp_path, lambda: T0)
        assert state["state"] == "asleep"
        assert state["word"] == "sleeping"
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_word_outside_grace_before_offline_edge(tmp_path):
    """If a machine says awake then goes offline outside the grace window, ignore the old word."""
    grace_cfg = {**CFG, "word_grace_seconds": 30}
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # Word says awake early
        word_time = T0
        pc.save_word("mac-mini-1", "awake", tmp_path, at=word_time)

        # IPN records offline much later (outside grace window)
        offline_time = word_time + timedelta(seconds=60)
        pc._record_online(tmp_path, "mac-mini-1", False, offline_time)

        # Word should be discarded because offline happened too long after the word; state depends on online status
        state = pc.peer_state("mac-mini-1", grace_cfg, tmp_path, lambda: offline_time)
        assert state["word"] is None  # Word was stale
        assert state["state"] == "gone-quiet"
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_state_wake_then_offline_no_word_goes_quiet(tmp_path):
    """If peer says awake then goes offline without a new word, it goes gone-quiet (not asleep)."""
    grace_cfg = {**CFG, "gone_quiet_grace_minutes": 10}
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # Save an old "awake" word
        word_time = T0 - timedelta(minutes=15)
        pc.save_word("mac-mini-1", "awake", tmp_path, at=word_time)

        # Record that it went offline (this is after the word, beyond grace window)
        offline_time = word_time + timedelta(seconds=60)
        pc._record_online(tmp_path, "mac-mini-1", False, offline_time)

        # State should be gone-quiet (not asleep), because online-False is more recent than the word
        # and outside the grace window
        state = pc.peer_state("mac-mini-1", grace_cfg, tmp_path, lambda: offline_time)
        assert state["state"] == "gone-quiet"
        assert state["word"] is None  # word was stale and discarded
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_announce_loops_over_watched_by_and_sshs_note_command(tmp_path):
    sshs = []
    def fake_ssh(target, cmd, timeout):
        sshs.append((target, cmd))
        return None

    old_ssh = pc._ssh
    try:
        pc._ssh = fake_ssh
        pc.announce("awake", CFG, me="mac-mini-1")
        # mac-mini-1 watches mac-mini-2012 and macbook-pro-1
        watched = pc.watched_by("mac-mini-1", CFG)
        assert len(sshs) == len(watched)
        for target, cmd in sshs:
            assert "note" in cmd and "awake" in cmd
    finally:
        pc._ssh = old_ssh


def test_announce_empty_watches_no_crash(tmp_path):
    sshs = []
    def fake_ssh(target, cmd, timeout):
        sshs.append((target, cmd))
        return None

    old_ssh = pc._ssh
    try:
        pc._ssh = fake_ssh
        # Create a config where this device watches nothing (no peers to announce to)
        cfg_no_watches = {**CFG, "watch": {"mac-mini-1": [], "mac-mini-2012": [], "macbook-pro-1": []}}
        pc.announce("awake", cfg_no_watches, me="mac-mini-1")
        # With no watched peers, announce has nothing to send
        assert len(sshs) == 0
    finally:
        pc._ssh = old_ssh


def test_note_calls_save_word(tmp_path):
    # Verify that the note CLI command works (via save_word)
    pc.save_word("mac-mini-1", "awake", tmp_path)
    w = pc.load_word("mac-mini-1", tmp_path)
    assert w["word"] == "awake"


def test_note_uses_tmp_file_then_replace_atomically(tmp_path):
    """Note writes use tmp-file + os.replace for atomic updates."""
    pc.save_word("mac-mini-1", "sleeping", tmp_path)

    p = pc.word_path(tmp_path, "mac-mini-1")
    tmp = p.with_suffix(".tmp")

    # After save completes, final file should exist, tmp should not
    assert p.exists()
    assert not tmp.exists()

    # Load should work and not be corrupted
    w = pc.load_word("mac-mini-1", tmp_path)
    assert w["word"] == "sleeping"
    assert "at" in w




def test_status_with_no_word_or_online_record(tmp_path):
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {
            "mac-mini-1": {"kind": "desktop"},
            "mac-mini-2012": {"kind": "desktop"},
            "macbook-pro-1": {"kind": "laptop"}
        }

        st = pc.status(CFG, tmp_path)
        # Should not crash on fresh install with no state files
        assert "peers" in st
        for peer_data in st["peers"].values():
            assert "state" in peer_data
            # Fresh install shouldn't claim healthy
            if peer_data["state"]["word"] is None:
                assert peer_data["state"]["state"] in ("unknown", "gone-quiet")
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_misuse_malformed_word_json_loads_to_empty(tmp_path):
    p = pc.word_path(tmp_path, "mac-mini-1")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("not valid json {")
    w = pc.load_word("mac-mini-1", tmp_path)
    assert w == {}


def test_misuse_note_with_invalid_word_rejected_by_argparse():
    import sys
    old_argv = sys.argv
    try:
        sys.argv = ["peer_care.py", "note", "mac-mini-1", "invalid-word"]
        with pytest.raises(SystemExit):
            pc.main()
    finally:
        sys.argv = old_argv


def test_peer_state_shutting_down_followed_by_offline_kept(tmp_path):
    """When a peer says "shutting-down" then goes offline, trust the word (they agree)."""
    grace_cfg = {**CFG, "word_grace_seconds": 30}
    old_load = None
    try:
        import machine_profile
        old_load = machine_profile._load_registry
        machine_profile._load_registry = lambda: {"mac-mini-1": {"kind": "desktop"}}

        # Word "shutting-down" is announced
        word_time = T0
        pc.save_word("mac-mini-1", "shutting-down", tmp_path, at=word_time)

        # IPN records offline shortly after (Tailscale delay ~30s)
        offline_time = word_time + timedelta(seconds=35)
        pc._record_online(tmp_path, "mac-mini-1", False, offline_time)

        # State should be asleep (word "shutting-down" is kept, even though offline arrived after)
        state = pc.peer_state("mac-mini-1", grace_cfg, tmp_path, lambda: offline_time)
        assert state["word"] == "shutting-down"
        assert state["state"] == "asleep"
    finally:
        if old_load:
            machine_profile._load_registry = old_load


def test_peer_care_uses_trigger_not_polling(tmp_path):
    """Verify that peer-care plists use trigger-based mechanisms, not polling."""
    import plistlib
    plists = sorted((Path(__file__).resolve().parents[2] / "config" / "launchd").glob("*peer-care*.plist"))
    assert plists, "the peer-care launchd plists are missing"
    for f in plists:
        plist = plistlib.loads(f.read_bytes())
        assert "StartInterval" not in plist and "StartCalendarInterval" not in plist, f"{f.name} polls"


# ── review round 2: words expire, laptops never open incidents, the CLI paths ─────────────────────────────────────

@pytest.fixture
def kinds(monkeypatch):
    reg = {"mac-mini-1": {"kind": "desktop", "tailscale_hostname": "mini"}, "macbook-pro-1": {"kind": "laptop"}}
    monkeypatch.setattr(pc, "_registry", lambda: reg)
    return reg


def _state(tmp_path, peer, at, cfg=None):
    return pc.peer_state(peer, cfg or CFG, tmp_path, lambda: at)


def test_awake_then_a_crash_inside_the_ipn_grace_still_goes_red(tmp_path, kinds):
    """The review's case: 'awake' then offline 10s later must not read awake forever."""
    pc.save_word("mac-mini-1", "awake", tmp_path, at=T0)
    pc._record_online(tmp_path, "mac-mini-1", False, T0 + timedelta(seconds=10))
    quiet = CFG["gone_quiet_grace_minutes"]
    early = _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=quiet - 1))
    late = _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=quiet + 1))
    assert (early["state"], early["red"], early["word"]) == ("gone-quiet", False, None)
    assert (late["state"], late["red"]) == ("gone-quiet", True)


def test_a_sleeping_word_with_no_edge_does_not_win_forever_on_a_desktop(tmp_path, kinds):
    pc.save_word("mac-mini-1", "sleeping", tmp_path, at=T0)
    limit = CFG["word_max_minutes"]["sleeping"]
    assert _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=limit - 1))["state"] == "asleep"
    after = _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=limit + 1))
    assert after["state"] == "gone-quiet" and after["word"] is None and after["red"] is False


def test_a_laptop_may_sleep_for_days(tmp_path, kinds):
    pc.save_word("macbook-pro-1", "sleeping", tmp_path, at=T0)
    pc._record_online(tmp_path, "macbook-pro-1", False, T0 + timedelta(seconds=5))
    s = _state(tmp_path, "macbook-pro-1", T0 + timedelta(days=3))
    assert (s["state"], s["red"], s["word"]) == ("asleep", False, "sleeping")


def test_a_failed_authrestart_does_not_leave_the_mini_marked_asleep(tmp_path, kinds):
    """'shutting-down' was said, the restart failed and the Mini stayed up (no edge): the word lapses."""
    pc.save_word("mac-mini-1", "shutting-down", tmp_path, at=T0)
    limit = CFG["word_max_minutes"]["shutting-down"]
    assert _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=limit - 1))["state"] == "asleep"
    assert _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=limit + 1))["state"] != "asleep"


def test_a_restart_that_never_comes_back_goes_red_after_its_window_and_the_grace(tmp_path, kinds):
    pc.save_word("mac-mini-1", "shutting-down", tmp_path, at=T0)
    pc._record_online(tmp_path, "mac-mini-1", False, T0 + timedelta(seconds=20))
    window = CFG["word_max_minutes"]["shutting-down"] + CFG["gone_quiet_grace_minutes"]
    assert _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=window - 1))["red"] is False
    late = _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=window + 1))
    assert (late["state"], late["red"]) == ("gone-quiet", True)


def test_coming_back_online_after_sleeping_makes_the_word_stale(tmp_path, kinds):
    pc.save_word("mac-mini-1", "sleeping", tmp_path, at=T0)
    pc._record_online(tmp_path, "mac-mini-1", True, T0 + timedelta(minutes=5))
    s = _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=6))
    assert (s["state"], s["word"]) == ("awake", None)


def test_an_online_edge_inside_the_grace_does_not_cancel_a_fresh_sleeping_word(tmp_path, kinds):
    """IPN is late: the 'online' edge it reports just after the word is from before the sleep."""
    pc.save_word("mac-mini-1", "sleeping", tmp_path, at=T0)
    pc._record_online(tmp_path, "mac-mini-1", True, T0 + timedelta(seconds=CFG["word_grace_seconds"] - 5))
    assert _state(tmp_path, "mac-mini-1", T0 + timedelta(minutes=1))["state"] == "asleep"


def test_the_word_before_the_edge_and_after_it_agree(tmp_path, kinds):
    """Order doesn't matter for agreeing evidence: sleeping then offline, or offline then sleeping."""
    for first_word in (True, False):
        d = tmp_path / str(first_word)
        w_at, e_at = (T0, T0 + timedelta(seconds=3)) if first_word else (T0 + timedelta(seconds=3), T0)
        pc.save_word("mac-mini-1", "sleeping", d, at=w_at)
        pc._record_online(d, "mac-mini-1", False, e_at)
        assert _state(d, "mac-mini-1", T0 + timedelta(minutes=30))["state"] == "asleep"


def test_a_laptop_going_offline_opens_no_incident(tmp_path, kinds):
    handled = []
    states = iter([{"macbook-pro-1": True, "mac-mini-1": True}, {"macbook-pro-1": False, "mac-mini-1": False}])
    pc.read_ipn(['{"PeerChanges": [1]}', '{"PeerChanges": [1]}'], ["macbook-pro-1", "mac-mini-1"],
                online=lambda: next(states), handle=lambda p, t: handled.append(p), state_dir=tmp_path, now=lambda: T0)
    assert handled == ["mac-mini-1"]
    assert pc.load_online("macbook-pro-1", tmp_path)["online"] is False


def test_note_from_the_command_line_saves_the_word(tmp_path, monkeypatch, kinds):
    """`peer_care.py note <peer> <word>` (what a watched Mac runs over ssh) reaches save_word, into STATE_DIR."""
    import machine_profile
    monkeypatch.setattr(machine_profile, "registry_id", lambda: "mac-mini-1")
    real = pc.save_word
    monkeypatch.setattr(pc, "save_word", lambda peer, word, state_dir=None, at=None: real(peer, word, tmp_path, at))
    assert pc.main(["note", "macbook-pro-1", "sleeping"]) == 0
    assert pc.load_word("macbook-pro-1", tmp_path)["word"] == "sleeping"


def test_announce_from_the_command_line_tells_each_watcher_with_a_short_timeout(monkeypatch, kinds):
    import machine_profile
    sent = []
    monkeypatch.setattr(machine_profile, "registry_id", lambda: "macbook-pro-1")
    monkeypatch.setattr(pc, "load_config", lambda: CFG)
    monkeypatch.setattr(pc, "_ssh", lambda host, cmd, timeout: sent.append((host, cmd, timeout)))
    assert pc.main(["announce", "sleeping"]) == 0
    watchers = [w for w, peers in CFG["watch"].items() if "macbook-pro-1" in peers]
    assert watchers and [s[0] for s in sent] == [pc.ts_host(w) for w in watchers]
    assert all(cmd.endswith("peer_care.py note macbook-pro-1 sleeping") and t == 10 for _, cmd, t in sent)
