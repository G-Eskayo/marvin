"""running_tickets: which tickets are actually being worked on right now, from each machine's process table.

A claim label is not that: it stays on a ticket until its PR merges, so the tickets waiting in review looked "running"
(found 2026-10-07, when 7 claimed tickets made the scan believe parallel dispatch was already full)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import running_tickets as rt  # noqa: E402

PS = """/usr/bin/some other process
/opt/homebrew/Python.app/Contents/MacOS/Python /Users/g/.agents/lib/run_ticket.py 193
/opt/homebrew/Python.app/Contents/MacOS/Python /Users/g/.agents/lib/run_ticket.py G-Eskayo/clarity-captions#48
grep run_ticket.py
/Users/g/.agents/venv/bin/python /Users/g/.agents/lib/run_ticket.py 193
"""


def test_parses_marvin_and_other_project_tickets_and_ignores_the_rest():
    assert rt.parse(PS, "G-Eskayo/marvin") == [("G-Eskayo/marvin", 193), ("G-Eskayo/clarity-captions", 48)]   # one ticket, one row


def test_nothing_running_is_an_empty_list():
    assert rt.parse("", "o/m") == []


def test_all_running_tags_each_ticket_with_its_machine():
    got = rt.all_running(
        machines={"mac-mini-1": None, "macbook-pro-1": "mbp-host"},
        local_ps=lambda: "x run_ticket.py 193\n",
        remote_ps=lambda host: "x run_ticket.py o/r#7\n",
        marvin="G-Eskayo/marvin")
    assert got == [{"machine": "mac-mini-1", "repo": "G-Eskayo/marvin", "number": 193},
                   {"machine": "macbook-pro-1", "repo": "o/r", "number": 7}]


def test_an_unreachable_machine_is_skipped_not_guessed():
    def remote(host):
        raise OSError("timed out")
    got = rt.all_running({"mac-mini-1": None, "macbook-pro-1": "h"}, lambda: "x run_ticket.py 5\n", remote, "G-Eskayo/marvin")
    assert [r["machine"] for r in got] == ["mac-mini-1"]


def test_an_unreadable_machine_is_reported_to_a_caller_that_asks():
    """#453: releasing a claim needs to know "nothing running" from "couldn't look"."""
    def remote(host):
        raise OSError("ssh: connect timed out")
    unreadable = []
    out = rt.all_running({"mac-mini-1": None, "macbook-pro-1": "gils-macbook"}, lambda: "python run_ticket.py 5",
                         remote, "G-Eskayo/marvin", unreadable)
    assert out == [{"machine": "mac-mini-1", "repo": "G-Eskayo/marvin", "number": 5}]
    assert unreadable == ["macbook-pro-1"]
    assert rt.all_running({"mac-mini-1": None}, lambda: "", remote, "G-Eskayo/marvin") == []   # old callers unchanged


def test_box_builds_in_flight_count_as_running_on_the_box(monkeypatch, tmp_path):
    import box_build
    import running_tickets as rtk
    monkeypatch.setattr(box_build, "SETTLE_QUEUE_DIR", tmp_path / "queue")
    monkeypatch.setattr(box_build, "running", lambda *a: [{"repo": "G-Eskayo/marvin", "ticket": 7, "run_id": "x"}])
    assert rtk.box_running() == [{"machine": "mac-mini-2012", "repo": "G-Eskayo/marvin", "number": 7}]
    unreadable = []
    monkeypatch.setattr(box_build, "running", lambda *a: [{"repo": "x"}])   # a broken record: nothing, never a crash
    assert rtk.box_running(unreadable) == [] and unreadable == []


def test_a_queued_box_settle_counts_as_running_so_its_claim_is_not_released(monkeypatch, tmp_path):
    """#1486: a settle GitHub refused is still in hand; the dead-claim rule must not release its claim meanwhile."""
    import box_build
    import running_tickets as rtk
    monkeypatch.setattr(box_build, "SETTLE_QUEUE_DIR", tmp_path / "queue")
    monkeypatch.setattr(box_build, "running", lambda *a: [])
    assert box_build._queue_settle(961, {"raised": False}, [], repo="G-Eskayo/marvin", run_id="abc123",
                                   claim_label=box_build.CLAIM_LABEL)
    assert rtk.box_running() == [{"machine": "mac-mini-2012", "repo": "G-Eskayo/marvin", "number": 961}]


def test_an_unreadable_box_queue_is_couldnt_look_not_nothing_running(monkeypatch, tmp_path):
    """#1486 finding: an unreadable (or, before, a contended) queue read as "nothing pending" let the dead-claim rule
    release exactly the claims the queue protects."""
    import box_build
    import running_tickets as rtk
    def boom(*a, **k):
        raise box_build.SettleQueueUnreadable("permission denied")
    monkeypatch.setattr(box_build, "active_tickets", boom)
    unreadable = []
    assert rtk.box_running(unreadable) == [] and unreadable == ["mac-mini-2012"]
    assert rtk.box_running() == []   # old callers: still never a crash
