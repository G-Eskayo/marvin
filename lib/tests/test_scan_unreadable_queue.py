"""A ticket scan that can't read GitHub says so; it never reports an empty queue (marvin#1458).

2026-12-01: GitHub's secondary limit refused the dashboard webhook's calls every ~10 minutes, the gh gate paused
every caller for 60 s, the scan's `gh issue list` calls were deferred (exit 75) and the scan logged "no unclaimed
ready-for-agent tickets" with about 20 ready."""
from __future__ import annotations
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ticket_pipeline as tp  # noqa: E402
import gh_etag_cache  # noqa: E402


def test_a_deferred_list_waits_out_the_pause_and_reads(monkeypatch):
    attempts = []
    slept = []

    def mock_list(repo, *, state, limit):
        attempts.append(1)
        if len(attempts) < 2:
            raise RuntimeError("rate limit exceeded")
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
        raise RuntimeError("rate limit exceeded")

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
        raise RuntimeError("HTTP 502: Bad Gateway")

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", mock_list)
    monkeypatch.setattr(tp.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("slept on a non-rate failure")))
    tp._UNREADABLE.clear()
    assert tp._open_issues("G-Eskayo/marvin") is None and len(attempts) == 1
    assert "502" in tp._UNREADABLE["G-Eskayo/marvin"]


def test_the_wait_never_exceeds_its_cap(monkeypatch):
    slept = []

    def mock_list(repo, *, state, limit):
        raise RuntimeError("rate limit exceeded")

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
