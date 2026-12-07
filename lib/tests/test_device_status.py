"""device_status: one row per registered device -- idle / busy (task) / unreachable -- for the Activity tab."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
import device_status as ds  # noqa: E402

_real_default_box_tickets = ds._default_box_tickets


@pytest.fixture(autouse=True)
def isolate_box_tickets(monkeypatch):
    """Prevent tests from reading real ~/.claude/dispatch/box and settle queue."""
    monkeypatch.setattr(ds, "_default_box_tickets", lambda: [])

DEVICES = {
    "mac-mini-1": {"kind": "desktop", "tailscale_hostname": "gils-mac-mini"},
    "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "mbp"},
    "mac-mini-2012": {"kind": "desktop", "tailscale_hostname": "mac-mini-2012"},
    "node-3": {"kind": "desktop", "tailscale_hostname": "n3"},
}


def rows(local=None, online=("mbp",), remote=None):
    remote = remote or {}
    return {r["id"]: r for r in ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: local or {"busy": False},
        online=lambda: set(online),
        probe=lambda host: remote.get(host, {"busy": False}))}


def test_one_row_per_device_self_first_and_labelled():
    r = ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mbp", "n3", "mac-mini-2012"}, lambda h: {"busy": False})
    ids = [x["id"] for x in r]
    assert ids[0] == "mac-mini-1"  # self is first
    assert "macbook-pro-1" in ids and "node-3" in ids and "mac-mini-2012" in ids
    assert r[0]["self"] is True and r[0]["kind"] == "desktop"


def test_self_idle_and_busy_with_task_name():
    assert rows()["mac-mini-1"]["state"] == "idle"
    b = rows(local={"busy": True, "task": "ticket #5: x", "started_at": "2026-10-05T10:00:00Z"})["mac-mini-1"]
    assert (b["state"], b["task"], b["startedAt"]) == ("busy", "ticket #5: x", "2026-10-05T10:00:00Z")


def test_remote_offline_in_tailscale_is_unreachable():
    assert rows(online=())["macbook-pro-1"]["state"] == "unreachable"


def test_remote_online_idle_or_busy():
    assert rows()["macbook-pro-1"]["state"] == "idle"
    b = rows(remote={"mbp": {"busy": True, "task": "t"}})["macbook-pro-1"]
    assert b["state"] == "busy" and b["task"] == "t"


def test_remote_ssh_failure_is_unreachable_not_idle():
    r = rows(remote={"mbp": None})["macbook-pro-1"]  # probe returns None when ssh/read fails
    assert r["state"] == "unreachable" and "ssh" in r["why"].lower()


def test_slots_present_when_local_slots_reader_returns_records():
    slot_records = [
        {"task_id": "t1", "task": "ticket #5: foo", "started_at": "2026-10-07T10:00:00Z"},
        {"task_id": "t2", "task": "ticket #7: bar", "started_at": "2026-10-07T10:05:00Z"},
    ]

    def mock_load():
        return {"machine_slots": {"mac-mini-1": 2, "macbook-pro-1": 1}}

    # Test that slot data is included when readers return records
    import dispatch_concurrency as dc_module
    original_load = dc_module.load
    try:
        dc_module.load = mock_load
        rows_dict = {r["id"]: r for r in ds.device_statuses(
            DEVICES, self_id="mac-mini-1",
            local=lambda: {"busy": False},
            online=lambda: {"mbp"},
            probe=lambda h: {"busy": False},
            local_slots=lambda m: slot_records if m == "mac-mini-1" else [],
            remote_slots=lambda h, m: None,
        )}
        assert rows_dict["mac-mini-1"]["slotsUsed"] == 2
        assert rows_dict["mac-mini-1"]["slotsTotal"] == 2
        assert len(rows_dict["mac-mini-1"]["tickets"]) == 2
    finally:
        dc_module.load = original_load


def test_slots_absent_when_readers_return_none():
    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: {"mbp"},
        probe=lambda h: {"busy": False},
        local_slots=lambda m: None,
        remote_slots=lambda h, m: None,
    )
    assert all("slotsUsed" not in row for row in r)


def test_tailscale_that_cannot_be_checked_is_not_reported_as_offline():
    # marvin#889: a missing or failing tailscale CLI made every peer read "not online in Tailscale" for four days.
    r = ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: None, lambda h: {"busy": False})
    for row in r[1:]:
        assert row["state"] == "unreachable"
        assert "can't check" in row["why"] and "not online" not in row["why"]


def test_severity_field_attached_to_unreachable_devices():
    from datetime import datetime, timezone, timedelta
    now = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)

    def peer_lookup(host):
        if host == "mbp":
            return {"online": False, "last_seen": now - timedelta(hours=1)}
        return None

    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: set(),  # offline in Tailscale
        probe=lambda h: {"busy": False},
        peer_lookup=peer_lookup,
        now=now,
        grace_hours=0.0
    )
    rows_dict = {row["id"]: row for row in r}
    assert "severity" in rows_dict["macbook-pro-1"]
    assert rows_dict["macbook-pro-1"]["severity"] == "asleep"  # laptop offline recently


def test_last_seen_field_attached_when_peer_info_available():
    from datetime import datetime, timezone, timedelta
    now = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
    last_seen = now - timedelta(hours=2)

    def peer_lookup(host):
        if host == "n3":
            return {"online": False, "last_seen": last_seen}
        return None

    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: set(),
        probe=lambda h: {"busy": False},
        peer_lookup=peer_lookup,
        now=now,
        grace_hours=0.0
    )
    rows_dict = {row["id"]: row for row in r}
    assert "lastSeen" in rows_dict["node-3"]
    assert rows_dict["node-3"]["lastSeen"] == last_seen.isoformat()


def test_grace_period_yellow_for_always_on_within_grace():
    from datetime import datetime, timezone, timedelta
    now = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)

    def peer_lookup(host):
        if host == "n3":
            return {"online": False, "last_seen": now - timedelta(hours=1)}
        return None

    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: set(),
        probe=lambda h: {"busy": False},
        peer_lookup=peer_lookup,
        now=now,
        grace_hours=2.0  # device offline for 1h, within 2h grace
    )
    rows_dict = {row["id"]: row for row in r}
    assert rows_dict["node-3"]["severity"] == "yellow"


def test_clock_skew_clamping_in_last_seen():
    from datetime import datetime, timezone, timedelta
    now = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
    future_time = now + timedelta(hours=1)  # clock skew

    def peer_lookup(host):
        if host == "n3":
            return {"online": False, "last_seen": future_time}
        return None

    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: set(),
        probe=lambda h: {"busy": False},
        peer_lookup=peer_lookup,
        now=now,
        grace_hours=0.0
    )
    rows_dict = {row["id"]: row for row in r}
    # lastSeen should be clamped to now (or earlier)
    assert rows_dict["node-3"]["lastSeen"] <= now.isoformat()


# ── box tickets (ADR 0074) ──────────────────────────────────────────────────

def test_box_tickets_merged_into_mac_mini_2012_row(monkeypatch):
    box_tickets = [
        {"id": "G-Eskayo/marvin#7", "label": "marvin#7", "started_at": "2026-10-05T10:00:00Z"},
        {"id": "G-Eskayo/clarity#5", "label": "clarity#5", "started_at": "2026-10-05T10:05:00Z"},
    ]
    monkeypatch.setattr(ds, "_default_box_tickets", lambda: box_tickets)
    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: {"mac-mini-2012"},
        probe=lambda h: {"busy": False},
    )
    rows_dict = {row["id"]: row for row in r}
    assert rows_dict["mac-mini-2012"]["tickets"] == box_tickets


def test_box_tickets_appended_to_existing_slot_tickets():
    slot_records = [
        {"task_id": "t1", "task": "ticket #5: foo", "started_at": "2026-10-07T10:00:00Z"},
    ]
    box_tickets = [
        {"id": "G-Eskayo/marvin#7", "label": "marvin#7", "started_at": "2026-10-05T10:00:00Z"},
    ]

    def mock_load():
        return {"machine_slots": {"mac-mini-2012": 1}}

    import dispatch_concurrency as dc_module
    original_load = dc_module.load
    try:
        dc_module.load = mock_load
        r = ds.device_statuses(
            DEVICES, self_id="mac-mini-1",
            local=lambda: {"busy": False},
            online=lambda: {"mac-mini-2012"},
            probe=lambda h: {"busy": False},
            local_slots=lambda m: None,
            remote_slots=lambda h, m: slot_records if m == "mac-mini-2012" else None,
            box_tickets=box_tickets,
        )
        rows_dict = {row["id"]: row for row in r}
        # slot_records get transformed by add_slot_info into {"id", "label", "started_at"} format
        assert len(rows_dict["mac-mini-2012"]["tickets"]) == 2
        assert rows_dict["mac-mini-2012"]["tickets"][0]["id"] == "t1"
        assert rows_dict["mac-mini-2012"]["tickets"][1] == box_tickets[0]
    finally:
        dc_module.load = original_load


def test_box_tickets_callable_injected_for_tests(monkeypatch):
    def fake_box_tickets():
        return [{"id": "test#1", "label": "test#1", "started_at": "2026-10-05T10:00:00Z"}]

    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: {"mac-mini-2012"},
        probe=lambda h: {"busy": False},
        box_tickets=fake_box_tickets(),
    )
    rows_dict = {row["id"]: row for row in r}
    assert rows_dict["mac-mini-2012"]["tickets"] == fake_box_tickets()


def test_box_tickets_none_uses_default(monkeypatch):
    box_tickets_called = []
    def mock_default_box_tickets():
        box_tickets_called.append(True)
        return [{"id": "default#1", "label": "default#1", "started_at": "2026-10-05T10:00:00Z"}]

    monkeypatch.setattr(ds, "_default_box_tickets", mock_default_box_tickets)
    r = ds.device_statuses(
        DEVICES, self_id="mac-mini-1",
        local=lambda: {"busy": False},
        online=lambda: {"mac-mini-2012"},
        probe=lambda h: {"busy": False},
        box_tickets=None,
    )
    assert box_tickets_called  # _default_box_tickets was called
    rows_dict = {row["id"]: row for row in r}
    assert rows_dict["mac-mini-2012"]["tickets"][0]["id"] == "default#1"


def test_box_rows_label_vm_builds_and_pending_settles_from_the_real_reader(monkeypatch):
    import box_build
    active = {("G-Eskayo/marvin", 961): {"ticket": 961, "repo": "G-Eskayo/marvin", "pending_settle": True,
                                          "first_queued_at": "2026-12-02T06:31:00+00:00"},
              ("G-Eskayo/marvin", 677): {"ticket": 677, "repo": "G-Eskayo/marvin", "started": "2026-12-02T05:00:00+00:00"}}
    monkeypatch.setattr(box_build, "active_tickets", lambda: active)
    got = _real_default_box_tickets()
    assert got == [
        {"id": "box:G-Eskayo/marvin#677", "label": "marvin#677 (VM build)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": False},
        {"id": "box:G-Eskayo/marvin#961", "label": "marvin#961 (settle pending)", "started_at": "2026-12-02T06:31:00+00:00", "pending_settle": True},
    ]
    def boom():
        raise box_build.SettleQueueUnreadable("denied")
    monkeypatch.setattr(box_build, "active_tickets", boom)
    assert _real_default_box_tickets() == []


@pytest.mark.parametrize("online, probe", [({"mac-mini-2012"}, {"busy": True, "task": "health"}),   # busy with a host job
                                          (set(), {"busy": False})])                                 # off Tailscale
def test_a_building_box_shows_its_vm_build_whether_busy_or_unreachable(online, probe):
    t = [{"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (VM build)", "started_at": "2026-12-02T05:00:00+00:00"}]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: online,
                                                 lambda h: probe, box_tickets=t)}
    assert r["mac-mini-2012"]["tickets"] == t
    assert "tickets" not in r["mac-mini-1"]


def test_no_box_work_adds_no_tickets_key():
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mac-mini-2012"},
                                                 lambda h: {"busy": False}, box_tickets=[])}
    assert "tickets" not in r["mac-mini-2012"]


# ── box showing pending VM builds when idle (ADR 0074) ─────────────────────

def test_box_idle_with_vm_build_shows_busy():
    """When box is idle and has a VM build task, it shows as busy with that task."""
    t = [{"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (VM build)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": False}]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mac-mini-2012"},
                                                 lambda h: {"busy": False}, box_tickets=t)}
    assert r["mac-mini-2012"]["state"] == "busy"
    assert r["mac-mini-2012"]["task"] == "marvin#7 (VM build)"
    assert r["mac-mini-2012"]["startedAt"] == "2026-12-02T05:00:00+00:00"


def test_box_idle_with_only_pending_settles_stays_idle():
    """When box is idle and has only pending settle tasks, it stays idle."""
    t = [{"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (settle pending)", "started_at": "2026-12-02T06:31:00+00:00", "pending_settle": True}]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mac-mini-2012"},
                                                 lambda h: {"busy": False}, box_tickets=t)}
    assert r["mac-mini-2012"]["state"] == "idle"
    assert "task" not in r["mac-mini-2012"] or r["mac-mini-2012"]["task"] is None


def test_box_already_busy_stays_busy_with_vm_build_available():
    """When box is busy (host job), it stays busy even if there's a VM build task."""
    t = [{"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (VM build)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": False}]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mac-mini-2012"},
                                                 lambda h: {"busy": True, "task": "health check", "started_at": "2026-12-02T04:00:00+00:00"}, box_tickets=t)}
    assert r["mac-mini-2012"]["state"] == "busy"
    assert r["mac-mini-2012"]["task"] == "health check"  # shows the host job, not the VM build


def test_box_unreachable_stays_unreachable_with_vm_build():
    """When box is unreachable, it stays unreachable even if there's a VM build task."""
    t = [{"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (VM build)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": False}]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: set(),
                                                 lambda h: {"busy": False}, box_tickets=t)}
    assert r["mac-mini-2012"]["state"] == "unreachable"
    # tickets are still present even when unreachable
    assert len(r["mac-mini-2012"]["tickets"]) == 1


def test_box_picks_first_vm_build_when_multiple_available():
    """When multiple VM builds are available, the box shows the first one."""
    t = [
        {"id": "box:G-Eskayo/marvin#5", "label": "marvin#5 (VM build)", "started_at": "2026-12-02T04:00:00+00:00", "pending_settle": False},
        {"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (VM build)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": False},
    ]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mac-mini-2012"},
                                                 lambda h: {"busy": False}, box_tickets=t)}
    assert r["mac-mini-2012"]["state"] == "busy"
    assert r["mac-mini-2012"]["task"] == "marvin#5 (VM build)"


def test_box_picks_first_vm_build_skipping_pending_settles():
    """When there are pending settles and VM builds mixed, the first VM build is picked."""
    t = [
        {"id": "box:G-Eskayo/marvin#1", "label": "marvin#1 (settle pending)", "started_at": "2026-12-02T03:00:00+00:00", "pending_settle": True},
        {"id": "box:G-Eskayo/marvin#5", "label": "marvin#5 (VM build)", "started_at": "2026-12-02T04:00:00+00:00", "pending_settle": False},
        {"id": "box:G-Eskayo/marvin#9", "label": "marvin#9 (settle pending)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": True},
    ]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mac-mini-2012"},
                                                 lambda h: {"busy": False}, box_tickets=t)}
    assert r["mac-mini-2012"]["state"] == "busy"
    assert r["mac-mini-2012"]["task"] == "marvin#5 (VM build)"


def test_box_vm_build_task_still_appears_in_tickets_list():
    """The task shown in the main task field also appears in the tickets list."""
    t = [{"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (VM build)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": False}]
    r = {x["id"]: x for x in ds.device_statuses(DEVICES, "mac-mini-1", lambda: {"busy": False}, lambda: {"mac-mini-2012"},
                                                 lambda h: {"busy": False}, box_tickets=t)}
    assert r["mac-mini-2012"]["state"] == "busy"
    assert r["mac-mini-2012"]["tickets"] == t


def test_box_mixed_slot_tickets_and_vm_builds_picks_vm_build():
    """When box has slot tickets (host jobs) but is idle, and VM builds available, it picks the VM build."""
    slot_records = [
        {"task_id": "t1", "task": "ticket #5: foo", "started_at": "2026-10-07T10:00:00Z"},
    ]
    box_tickets = [
        {"id": "box:G-Eskayo/marvin#7", "label": "marvin#7 (VM build)", "started_at": "2026-12-02T05:00:00+00:00", "pending_settle": False},
    ]

    def mock_load():
        return {"machine_slots": {"mac-mini-2012": 1}}

    import dispatch_concurrency as dc_module
    original_load = dc_module.load
    try:
        dc_module.load = mock_load
        r = ds.device_statuses(
            DEVICES, self_id="mac-mini-1",
            local=lambda: {"busy": False},
            online=lambda: {"mac-mini-2012"},
            probe=lambda h: {"busy": False},
            local_slots=lambda m: None,
            remote_slots=lambda h, m: slot_records if m == "mac-mini-2012" else None,
            box_tickets=box_tickets,
        )
        rows_dict = {row["id"]: row for row in r}
        # The box should show as busy with the VM build task
        assert rows_dict["mac-mini-2012"]["state"] == "busy"
        assert rows_dict["mac-mini-2012"]["task"] == "marvin#7 (VM build)"
        # Both slot tickets and box tickets should be in the list
        assert len(rows_dict["mac-mini-2012"]["tickets"]) == 2
    finally:
        dc_module.load = original_load
