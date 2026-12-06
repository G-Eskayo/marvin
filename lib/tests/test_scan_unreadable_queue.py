"""A ticket scan that can't read GitHub says so; it never reports an empty queue (marvin#1458).

2026-12-01: GitHub's secondary limit refused the dashboard webhook's calls every ~10 minutes, the gh gate paused
every caller for 60 s, the scan's `gh issue list` calls were deferred (exit 75) and the scan logged "no unclaimed
ready-for-agent tickets" with about 20 ready."""
from __future__ import annotations
import sys
import time as time_module
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ticket_pipeline as tp  # noqa: E402
import gh_etag_cache  # noqa: E402

DEFERRED_SAID = "gh-gate: API rate limit: background call deferred, cooldown until 09:29 (burst)"


def test_a_deferred_list_waits_out_the_pause_and_reads(monkeypatch):
    attempts = []
    slept = []

    def mock_list(repo, *, state, limit):
        attempts.append(1)
        if len(attempts) < 2:
            raise gh_etag_cache.GhListError("deferred", 75, DEFERRED_SAID)
        return [{"number": 1, "title": "t", "labels": []}]

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)
    monkeypatch.setattr(tp.time, "sleep", slept.append)
    tp._UNREADABLE.clear()
    assert tp._open_issues("G-Eskayo/marvin") == [{"number": 1, "title": "t", "labels": []}]
    assert len(attempts) == 2 and slept and 60 <= slept[0] <= 180
    assert tp._UNREADABLE == {}


def test_still_deferred_after_the_retries_is_unreadable_not_empty(monkeypatch):
    attempts = []

    def mock_list(repo, *, state, limit):
        attempts.append(1)
        raise gh_etag_cache.GhListError("deferred", 75, DEFERRED_SAID)

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)
    monkeypatch.setattr(tp.time, "sleep", lambda s: None)
    tp._UNREADABLE.clear()
    assert tp._open_issues("G-Eskayo/marvin") is None
    assert len(attempts) == 1 + tp.LIST_RETRIES
    assert "rate limit" in tp._UNREADABLE["G-Eskayo/marvin"]


def test_a_non_rate_failure_is_not_retried_but_is_unreadable(monkeypatch):
    attempts = []

    def mock_list(repo, *, state, limit):
        attempts.append(1)
        raise gh_etag_cache.GhListError("failed", 1, "gh: HTTP 502")

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)
    monkeypatch.setattr(tp.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("slept on a non-rate failure")))
    tp._UNREADABLE.clear()
    assert tp._open_issues("G-Eskayo/marvin") is None and len(attempts) == 1
    assert "502" in tp._UNREADABLE["G-Eskayo/marvin"]


def test_the_wait_never_exceeds_its_cap(monkeypatch):
    slept = []

    def mock_list(repo, *, state, limit):
        raise gh_etag_cache.GhListError("deferred", 75, DEFERRED_SAID)

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)
    monkeypatch.setattr(tp.time, "sleep", slept.append)
    tp._open_issues("G-Eskayo/marvin")
    assert sum(slept) <= tp.LIST_WAIT_CAP_S


def test_the_scan_message_says_unknown_when_github_was_unreadable():
    assert tp.queue_summary({}, {"G-Eskayo/marvin": "rate limit (cooldown)"}).startswith("queue unknown")
    assert "marvin" in tp.queue_summary({}, {"G-Eskayo/marvin": "rate limit"})
    assert tp.queue_summary({}, {}) == "no unclaimed ready-for-agent tickets"


def test_the_scan_never_logs_none_ready_on_an_unreadable_queue():
    src = (Path(tp.__file__)).read_text()
    assert 'print(f"{LOG_PREFIX} no unclaimed ready-for-agent tickets"' not in src
    assert "queue_summary(pools, _UNREADABLE)" in src


# ── the production path: the real gh_etag_cache, a fake gh on PATH that answers like the gate and GitHub do ──────────

import json  # noqa: E402
import os  # noqa: E402
import stat  # noqa: E402

import pytest  # noqa: E402

_GH = r'''#!{python}
import json, sys
from pathlib import Path
here = Path(__file__).resolve().parent
n = len((here / "calls.log").read_text().splitlines()) if (here / "calls.log").exists() else 0
with open(here / "calls.log", "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\n")
answers = json.loads((here / "answers.json").read_text())
a = answers[min(n, len(answers) - 1)]
if a == "deferred":
    sys.stderr.write("gh-gate: API rate limit: background call deferred, cooldown until 09:29 (burst)\n"); sys.exit(75)
if a == "502":
    sys.stdout.write("HTTP/2.0 502 Bad Gateway\nContent-Type: text/html\n\n<html>bad</html>")
    sys.stderr.write("gh: HTTP 502\n"); sys.exit(1)
sys.stdout.write('HTTP/2.0 200 OK\nEtag: "x"\n\n[{"number": 1, "title": "t", "labels": [], "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z", "body": null}]')
'''
ONE = [{"number": 1, "title": "t", "labels": [], "createdAt": "2026-10-01T00:00:00Z",
        "updatedAt": "2026-10-01T00:00:00Z", "body": ""}]


@pytest.fixture
def real_gh(tmp_path, monkeypatch):
    d = tmp_path / "fakegh"
    d.mkdir()
    f = d / "gh"
    f.write_text(_GH.replace("{python}", sys.executable))
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{d}:{os.environ['PATH']}")
    tp._UNREADABLE.clear()

    def answers(*seq):
        (d / "answers.json").write_text(json.dumps(list(seq)))
        return lambda: (d / "calls.log").read_text().splitlines() if (d / "calls.log").exists() else []
    return answers


def test_real_path_a_gate_deferral_waits_and_then_reads(real_gh, monkeypatch):
    calls = real_gh("deferred", "ok")
    slept = []
    real_sleep = time_module.sleep

    def mock_sleep(duration):
        if duration < 1.0:
            # Pass through sub-second sleeps to avoid capturing subprocess's internal polling
            real_sleep(duration)
        else:
            slept.append(duration)

    monkeypatch.setattr(tp.time, "sleep", mock_sleep)
    assert tp._open_issues("G-Eskayo/marvin") == ONE
    assert len(calls()) == 2 and tp.LIST_WAIT_S in slept and tp._UNREADABLE == {}


def test_real_path_still_deferred_is_unreadable_never_empty(real_gh, monkeypatch, capsys):
    calls = real_gh("deferred")
    real_sleep = time_module.sleep

    def mock_sleep(duration):
        if duration < 1.0:
            # Pass through sub-second sleeps to avoid capturing subprocess's internal polling
            real_sleep(duration)
        # else: intentional waits are skipped to test timeout behavior

    monkeypatch.setattr(tp.time, "sleep", mock_sleep)
    assert tp._open_issues("G-Eskayo/marvin") is None
    assert len(calls()) == 1 + tp.LIST_RETRIES
    why = tp._UNREADABLE["G-Eskayo/marvin"]
    assert "rate limit" in why and "still paused" in why
    assert "G-Eskayo/marvin" in capsys.readouterr().err
    assert tp._unclaimed_ready_tickets("G-Eskayo/marvin") == []  # and the queue is "unknown", not "none ready"
    assert tp.queue_summary({}, tp._UNREADABLE).startswith("queue unknown")


def test_real_path_a_502_is_unreadable_and_not_retried(real_gh, monkeypatch):
    calls = real_gh("502")
    real_sleep = time_module.sleep

    def mock_sleep(duration):
        if duration < 1.0:
            # Pass through sub-second sleeps to avoid capturing subprocess's internal polling
            real_sleep(duration)
        else:
            raise AssertionError("slept on a 502")

    monkeypatch.setattr(tp.time, "sleep", mock_sleep)
    assert tp._open_issues("G-Eskayo/marvin") is None and len(calls()) == 1
    assert "502" in tp._UNREADABLE["G-Eskayo/marvin"]


def test_running_out_of_wait_budget_still_records_why(real_gh, monkeypatch, capsys):
    # pause <= 0: the wait cap is spent before the retries are. That path must say why too, never a silent None.
    calls = real_gh("deferred")
    slept = []
    real_sleep = time_module.sleep

    def mock_sleep(duration):
        if duration < 1.0:
            # Pass through sub-second sleeps to avoid capturing subprocess's internal polling
            real_sleep(duration)
        else:
            slept.append(duration)

    monkeypatch.setattr(tp, "LIST_WAIT_CAP_S", 0)
    monkeypatch.setattr(tp.time, "sleep", mock_sleep)
    assert tp._open_issues("G-Eskayo/marvin") is None and len(calls()) == 1
    why = tp._UNREADABLE["G-Eskayo/marvin"]
    assert "rate limit" in why and "still paused" in why
    assert "rate limit" in capsys.readouterr().err


def test_an_unexpected_error_is_recorded_not_raised(monkeypatch):
    def boom(repo, *, state, limit):
        raise OSError("disk full")
    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", boom)
    tp._UNREADABLE.clear()
    assert tp._open_issues("G-Eskayo/marvin") is None
    assert "disk full" in tp._UNREADABLE["G-Eskayo/marvin"]
