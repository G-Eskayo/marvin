"""shared_github_state (marvin#1499): the ticket queue and the rework checker read the shared GitHub state, not GitHub.

The ticket's "How we'll try to break it":
  - shared state older than its freshness limit -> one direct read, logged; ten callers in that window make one read
  - the producing Mac offline -> the standby's state is used; callers don't each start polling
  - the queue order and the rework list are the same from shared state as from a direct read (fixture comparison)
  - a measurement of the calls drop (gh-calls.jsonl caller counts)
Plus: an unreadable state is never "no tickets" (it raises, the queue says unknown), and malformed or hostile input
anywhere (a torn feed, a garbage peer reply, a far-future clock, an unwritable cache) never crashes and never lies.
"""
import json
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gh_etag_cache  # noqa: E402
import shared_github_state as sgs  # noqa: E402

REPO = "o/app"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


# --- fixtures: one canonical set of tickets, shaped the way each source gives it ---

def _gh_issue(n, title, labels=(), body="", state="OPEN", created="2026-10-01T00:00:00Z"):
    """What `gh issue list --json number,title,state,stateReason,labels,body,url,createdAt,updatedAt,closedAt` gives
    (the board's own fields, github_feed_writer.js): labels carry id/color/description, which no caller reads."""
    return {"number": n, "title": title, "state": state, "stateReason": None if state == "OPEN" else "COMPLETED",
            "labels": [{"id": f"L{l}", "name": l, "description": "", "color": "ededed"} for l in labels],
            "body": body, "url": f"https://github.com/{REPO}/issues/{n}", "createdAt": created,
            "updatedAt": "2026-10-02T00:00:00Z", "closedAt": None if state == "OPEN" else "2026-10-03T00:00:00Z"}


def _gh_pr(n, body="", head="feature"):
    """A PR as the feed's full list carries it (mr_repos.prListArgs: many more fields than the evidence check reads)."""
    return {"number": n, "title": f"PR {n}", "url": f"https://github.com/{REPO}/pull/{n}", "isDraft": False, "body": body,
            "files": [], "baseRefName": "main", "headRefName": head, "headRefOid": "abc", "mergeable": "MERGEABLE",
            "statusCheckRollup": [], "labels": [], "createdAt": "2026-10-01T00:00:00Z"}


def _merged_pr(n, body="", head="feature"):
    """A merged PR from mergedPrListArgs: number, body, headRefName."""
    return {"number": n, "body": body, "headRefName": head}


def feed(repos: dict, alive_at: datetime = NOW, host="mac-mini-1") -> dict:
    """github-feed.json as the primary's webhook server writes it (times in ms since the epoch)."""
    ms = int(alive_at.timestamp() * 1000)
    out = {"version": 1, "host": host, "alive_at": ms, "repos": {}}
    for repo, r in repos.items():
        out["repos"][repo] = {"prs": {"at": ms, "value": r.get("prs", [])},
                              "merged": {"at": ms, "value": r.get("merged", [])},
                              "board": {"at": ms, "value": {"issues": r.get("issues", []), "prs": [], "holdComments": {}}}}
    return out


def write_feed(data, path=None):
    p = Path(path or sgs.FEED_PATH)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data) if not isinstance(data, str) else data)
    return p


@pytest.fixture
def clock(monkeypatch):
    t = {"now": NOW}
    monkeypatch.setattr(sgs, "_now", lambda: t["now"])
    return t


@pytest.fixture
def direct(monkeypatch):
    """Counts every direct GitHub read; answers from `answers`, or raises what `fail` holds."""
    state = {"issues": [], "prs": {"open": [], "merged": []}, "calls": [], "fail": None, "delay": 0.0}
    lock = threading.Lock()

    def _issues(repo):
        with lock:
            state["calls"].append(("issues", repo))
        time.sleep(state["delay"])
        if state["fail"]:
            raise state["fail"]
        return list(state["issues"])

    def _prs(repo, st):
        with lock:
            state["calls"].append((f"prs:{st}", repo))
        time.sleep(state["delay"])
        if state["fail"]:
            raise state["fail"]
        return list(state["prs"][st])

    monkeypatch.setattr(sgs, "_direct_open_issues", _issues)
    monkeypatch.setattr(sgs, "_direct_prs", _prs)
    return state


def log_lines():
    p = Path(sgs.LOG_PATH)
    return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


def burst(fn, n=10):
    """n callers at once; returns (results, errors) in no particular order."""
    results, errors = [], []
    gate = threading.Barrier(n)

    def run():
        gate.wait()
        try:
            results.append(fn())
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=run) for _ in range(n)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(30)
    return results, errors


# --- the shared state answers: no GitHub call at all ---

def test_a_fresh_feed_answers_open_issues_with_no_github_call(clock, direct):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a", ["ready-for-agent"]), _gh_issue(2, "closed", state="CLOSED")]}}))
    got = sgs.open_issues(REPO)
    assert direct["calls"] == []
    assert [i["number"] for i in got] == [1]  # the board's closed tickets are not open tickets
    assert got[0] == {"number": 1, "title": "a", "labels": [{"name": "ready-for-agent"}],
                      "createdAt": "2026-10-01T00:00:00Z", "updatedAt": "2026-10-02T00:00:00Z", "body": ""}


def test_a_fresh_feed_answers_open_prs_with_the_fields_the_evidence_check_reads(clock, direct):
    write_feed(feed({REPO: {"prs": [_gh_pr(9, "Closes #1", "pipeline/x#1")]}}))
    assert sgs.prs(REPO, "open") == [{"number": 9, "body": "Closes #1", "headRefName": "pipeline/x#1"}]
    assert direct["calls"] == []


def test_1_a_fresh_feed_answers_merged_prs_with_the_same_fields_as_open_prs(clock, direct):
    write_feed(feed({REPO: {"merged": [_merged_pr(5, "Closes #2", "release/v2")]}}))
    assert sgs.prs(REPO, "merged") == [{"number": 5, "body": "Closes #2", "headRefName": "release/v2"}]
    assert direct["calls"] == []


def test_2_merged_prs_are_read_from_the_feed_field_not_called_directly(clock, direct):
    write_feed(feed({REPO: {"merged": [_merged_pr(1), _merged_pr(2)]}}))
    sgs.prs(REPO, "merged")
    assert direct["calls"] == []


def test_3_ten_callers_on_a_fresh_merged_prs_feed_make_no_call(clock, direct):
    write_feed(feed({REPO: {"merged": [_merged_pr(5)]}}))
    results, errors = burst(lambda: sgs.prs(REPO, "merged"))
    assert not errors and len(results) == 10 and all(r == results[0] for r in results)
    assert direct["calls"] == [] and log_lines() == []


def test_4_the_merged_prs_field_is_independent_from_open_prs(clock, direct):
    open_list = [_gh_pr(1)]
    merged_list = [_merged_pr(10)]
    write_feed(feed({REPO: {"prs": open_list, "merged": merged_list}}))
    opens = sgs.prs(REPO, "open")
    merged = sgs.prs(REPO, "merged")
    assert [p["number"] for p in opens] == [1]
    assert [p["number"] for p in merged] == [10]
    assert direct["calls"] == []


def test_5_a_malformed_merged_prs_field_is_a_direct_read(clock, direct):
    data = feed({REPO: {"merged": "not a list"}})
    write_feed(data)
    result = sgs.prs(REPO, "merged")
    assert direct["calls"] == [("prs:merged", REPO)]


def test_6_an_empty_merged_prs_list_on_the_feed_answers_empty_with_no_call(clock, direct):
    write_feed(feed({REPO: {"merged": []}}))
    assert sgs.prs(REPO, "merged") == []
    assert direct["calls"] == []


def test_ten_callers_on_a_fresh_feed_make_no_call(clock, direct):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a")]}}))
    results, errors = burst(lambda: sgs.open_issues(REPO))
    assert not errors and len(results) == 10 and all(r == results[0] for r in results)
    assert direct["calls"] == [] and log_lines() == []


def test_the_feed_exactly_at_its_limit_is_still_fresh_and_one_second_past_is_not(clock, direct):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a")]}}, alive_at=NOW - timedelta(seconds=sgs.FEED_TOLERANCE_S)))
    sgs.open_issues(REPO)
    assert direct["calls"] == []
    clock["now"] = NOW + timedelta(seconds=1)
    sgs.open_issues(REPO)
    assert direct["calls"] == [("issues", REPO)]


# --- stale or missing: ONE direct read, logged, however many callers ---

def test_a_stale_feed_with_ten_callers_makes_one_logged_direct_read(clock, direct):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "old")]}}, alive_at=NOW - timedelta(minutes=30)))
    direct["issues"] = [{"number": 5, "title": "new", "labels": [], "createdAt": "x", "updatedAt": "y", "body": ""}]
    direct["delay"] = 0.2  # long enough that every caller arrives while the first read is still running
    results, errors = burst(lambda: sgs.open_issues(REPO))
    assert not errors
    assert direct["calls"] == [("issues", REPO)]
    assert all([i["number"] for i in r] == [5] for r in results)  # the fresh read, never the stale feed
    lines = log_lines()
    assert len(lines) == 1
    assert lines[0]["repo"] == REPO and lines[0]["list"] == "open issues" and "stale" in lines[0]["why"]


def test_after_the_one_read_later_callers_in_the_window_reuse_it(clock, direct):
    direct["issues"] = [{"number": 5, "title": "x", "labels": [], "createdAt": "x", "updatedAt": "y", "body": ""}]
    for _ in range(5):
        sgs.open_issues(REPO)
        clock["now"] += timedelta(seconds=10)
    assert direct["calls"] == [("issues", REPO)]
    clock["now"] = NOW + timedelta(seconds=sgs.FALLBACK_TOLERANCE_S["open issues"] + 1)
    sgs.open_issues(REPO)
    assert len(direct["calls"]) == 2  # the write-back expires: a new window, one new read


def test_a_failed_direct_read_is_shared_too_ten_callers_one_attempt_all_unknown(clock, direct):
    direct["fail"] = gh_etag_cache.GhListError("API rate limit exceeded", 75, "API rate limit exceeded")
    direct["delay"] = 0.2
    results, errors = burst(lambda: sgs.open_issues(REPO))
    assert results == []  # nobody got an empty list
    assert len(errors) == 10 and all(isinstance(e, sgs.SharedStateError) for e in errors)
    assert all(isinstance(e, gh_etag_cache.GhListError) for e in errors)  # existing handlers keep working
    assert all("rate limit" in str(e) for e in errors)
    assert direct["calls"] == [("issues", REPO)]


def test_a_remembered_failure_expires_and_then_reads_again(clock, direct):
    direct["fail"] = gh_etag_cache.GhListError("HTTP 502", 1, "HTTP 502")
    with pytest.raises(sgs.SharedStateError):
        sgs.open_issues(REPO)
    with pytest.raises(sgs.SharedStateError):
        sgs.open_issues(REPO)
    assert len(direct["calls"]) == 1
    direct["fail"] = None
    clock["now"] = NOW + timedelta(seconds=sgs.FAIL_RETRY_S + 1)
    assert sgs.open_issues(REPO) == []
    assert len(direct["calls"]) == 2


def test_the_rate_limit_deferral_keeps_its_returncode_for_the_scans_wait_logic(clock, direct):
    direct["fail"] = gh_etag_cache.GhListError("deferred", 75, "gh gate: rate limit, deferred")
    with pytest.raises(sgs.SharedStateError) as e:
        sgs.open_issues(REPO)
    assert e.value.returncode == 75 and "rate limit" in e.value.stderr
    with pytest.raises(sgs.SharedStateError) as again:  # the remembered failure says the same, not a vaguer message
        sgs.open_issues(REPO)
    assert again.value.returncode == 75


def test_an_unexpected_error_in_the_read_is_unknown_not_a_crash_and_not_empty(clock, direct):
    direct["fail"] = ValueError("boom")
    with pytest.raises(sgs.SharedStateError, match="boom"):
        sgs.open_issues(REPO)


def test_merged_prs_are_read_from_the_feed_when_fresh(clock, direct):
    write_feed(feed({REPO: {"merged": [_merged_pr(3, "Closes #1")]}}))
    results, errors = burst(lambda: sgs.prs(REPO, "merged"))
    assert not errors and all(r == [{"number": 3, "body": "Closes #1", "headRefName": "feature"}] for r in results)
    assert direct["calls"] == []


def test_open_and_merged_and_issues_are_separate_facts_with_separate_reads(clock, direct):
    sgs.open_issues(REPO)
    sgs.prs(REPO, "open")
    sgs.prs(REPO, "merged")
    sgs.open_issues("o/other")
    assert sorted(direct["calls"]) == sorted([("issues", REPO), ("prs:open", REPO), ("prs:merged", REPO), ("issues", "o/other")])


def test_an_unknown_pr_state_is_refused_not_read(clock, direct):
    with pytest.raises(ValueError):
        sgs.prs(REPO, "closed; rm -rf /")
    assert direct["calls"] == []


def test_a_repo_missing_from_the_feed_reads_that_repo_only(clock, direct):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a")]}}))
    sgs.open_issues(REPO)
    sgs.open_issues("o/unregistered")
    assert direct["calls"] == [("issues", "o/unregistered")]
    assert "not in the shared state" in log_lines()[0]["why"]


def test_17_a_stale_merged_prs_feed_with_callers_makes_one_direct_read(clock, direct):
    write_feed(feed({REPO: {"merged": [_merged_pr(1)]}}, alive_at=NOW - timedelta(minutes=20)))
    direct["prs"]["merged"] = [_merged_pr(5), _merged_pr(6)]
    direct["delay"] = 0.2
    results, errors = burst(lambda: sgs.prs(REPO, "merged"))
    assert not errors
    assert direct["calls"] == [("prs:merged", REPO)]
    assert all([p["number"] for p in r] == [5, 6] for r in results)
    lines = log_lines()
    assert lines[0]["list"] == "merged PRs" and "stale" in lines[0]["why"]


# --- hostile or broken shared state: a direct read, never a crash, never a wrong answer ---

@pytest.mark.parametrize("text", [
    '{"version": 1, "alive_at": 1, "repos": {',                      # torn mid-write
    "[]",                                                            # not an object
    json.dumps({"version": 1, "alive_at": None, "repos": {}}),       # never alive
    "",                                                              # empty file
])
def test_a_broken_feed_file_is_a_direct_read(clock, direct, text):
    write_feed(text)
    assert sgs.open_issues(REPO) == []
    assert direct["calls"] == [("issues", REPO)]


@pytest.mark.parametrize("entry", [
    {"board": {"at": 1, "value": {"issues": "nope"}}},
    {"board": {"at": 1, "value": None}},
    {"board": {"at": 1, "value": {"issues": [{"title": "no number", "state": "OPEN"}]}}},
    {"board": {"at": 1, "value": {"issues": [{"number": "7", "title": "string number", "state": "OPEN"}]}}},
    {"board": {"at": 1, "value": {"issues": [{"number": True, "title": "bool number", "state": "OPEN"}]}}},
    {"board": {"at": 1, "value": {"issues": ["not a dict"]}}},
    "not even a dict",
])
def test_a_malformed_repo_entry_is_a_direct_read_not_a_partial_list(clock, direct, entry):
    data = feed({})
    data["repos"][REPO] = entry
    write_feed(data)
    sgs.open_issues(REPO)
    assert direct["calls"] == [("issues", REPO)]


def test_repos_named_like_object_internals_are_not_found_by_accident(clock, direct):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a")]}}))
    for name in ("__proto__", "constructor", "__class__"):
        sgs.open_issues(name)
    assert len(direct["calls"]) == 3


def test_a_feed_dated_far_in_the_future_is_not_trusted_forever(clock, direct):
    # A producer whose clock ran days ahead would otherwise look fresh until that date.
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a")]}}, alive_at=NOW + timedelta(days=3)))
    sgs.open_issues(REPO)
    assert direct["calls"] == [("issues", REPO)]


def test_a_little_clock_skew_ahead_is_still_fresh(clock, direct):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a")]}}, alive_at=NOW + timedelta(seconds=20)))
    sgs.open_issues(REPO)
    assert direct["calls"] == []


def test_an_unwritable_cache_folder_still_returns_the_read(clock, direct, monkeypatch, tmp_path):
    blocker = tmp_path / "a-file"
    blocker.write_text("x")
    monkeypatch.setattr(sgs, "STATE_DIR", blocker / "state")      # mkdir under a file fails
    monkeypatch.setattr(sgs, "LOG_PATH", blocker / "log.jsonl")
    direct["issues"] = [{"number": 4, "title": "x", "labels": [], "createdAt": "x", "updatedAt": "y", "body": ""}]
    assert [i["number"] for i in sgs.open_issues(REPO)] == [4]


def test_a_corrupt_write_back_record_is_a_new_read_not_a_crash(clock, direct):
    sgs.open_issues(REPO)
    for p in Path(sgs.STATE_DIR).glob("*.json"):
        p.write_text('{"items": [1, 2')
    sgs.open_issues(REPO)
    assert len(direct["calls"]) == 2


def test_a_write_back_record_for_another_repo_is_never_used(clock, direct):
    # Two repos whose names differ only in characters a file name can't hold must not share a record.
    direct["issues"] = [{"number": 1, "title": "x", "labels": [], "createdAt": "x", "updatedAt": "y", "body": ""}]
    sgs.open_issues("o/a-b")
    sgs.open_issues("o-a/b")
    assert len(direct["calls"]) == 2


def test_the_log_stays_bounded(clock, direct, monkeypatch):
    monkeypatch.setattr(sgs, "LOG_MAX_BYTES", 2000)
    for i in range(200):
        sgs.open_issues(f"o/r{i}")
    assert Path(sgs.LOG_PATH).stat().st_size <= 4000
    assert log_lines()[-1]["repo"] == "o/r199"  # the newest kept


# --- a standby Mac: the producer's copy, fetched once; the producer offline: its own state, read once ---

@pytest.fixture
def standby(monkeypatch):
    peer = {"text": None, "calls": 0, "delay": 0.0}
    lock = threading.Lock()

    def fetch():
        with lock:
            peer["calls"] += 1
        time.sleep(peer["delay"])
        return peer["text"]
    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: False)
    monkeypatch.setattr(sgs, "_peer_feed_text", fetch)
    return peer


def test_standby_with_ten_callers_fetches_the_producers_copy_once_and_never_calls_github(clock, direct, standby):
    standby["text"] = json.dumps(feed({REPO: {"issues": [_gh_issue(1, "a")], "prs": [_gh_pr(2)], "merged": [_merged_pr(3)]}}))
    standby["delay"] = 0.2
    results, errors = burst(lambda: sgs.open_issues(REPO))
    assert not errors and all([i["number"] for i in r] == [1] for r in results)
    assert standby["calls"] == 1 and direct["calls"] == []
    assert sgs.prs(REPO, "open")[0]["number"] == 2  # the mirror answers the next fact too
    assert sgs.prs(REPO, "merged")[0]["number"] == 3
    assert standby["calls"] == 1


def test_standby_uses_its_own_fresh_local_copy_without_asking_the_producer(clock, direct, standby):
    write_feed(feed({REPO: {"issues": [_gh_issue(1, "a")]}}))  # the box's 2-minute copy, say
    sgs.open_issues(REPO)
    assert standby["calls"] == 0 and direct["calls"] == []


def test_producer_offline_ten_callers_one_peer_attempt_one_direct_read(clock, direct, standby):
    standby["text"] = None  # ssh failed: asleep, Tailscale down
    standby["delay"] = 0.1
    direct["issues"] = [{"number": 8, "title": "x", "labels": [], "createdAt": "x", "updatedAt": "y", "body": ""}]
    results, errors = burst(lambda: sgs.open_issues(REPO))
    assert not errors and all([i["number"] for i in r] == [8] for r in results)
    assert standby["calls"] == 1 and direct["calls"] == [("issues", REPO)]
    # A second wave a minute later: the standby's own state answers, nobody polls the producer or GitHub again.
    clock["now"] += timedelta(seconds=60)
    burst(lambda: sgs.open_issues(REPO))
    assert standby["calls"] == 1 and len(direct["calls"]) == 1


def test_producer_offline_its_other_facts_do_not_each_retry_the_peer(clock, direct, standby):
    standby["text"] = None
    sgs.open_issues(REPO)
    sgs.prs(REPO, "open")
    sgs.open_issues("o/other")
    assert standby["calls"] == 1


def test_producer_back_after_its_retry_wait_is_asked_again(clock, direct, standby):
    standby["text"] = None
    sgs.open_issues(REPO)
    clock["now"] = NOW + timedelta(seconds=max(sgs.PEER_RETRY_S, sgs.FALLBACK_TOLERANCE_S["open issues"]) + 1)
    standby["text"] = json.dumps(feed({REPO: {"issues": [_gh_issue(1, "a")]}}, alive_at=clock["now"]))
    assert [i["number"] for i in sgs.open_issues(REPO)] == [1]
    assert standby["calls"] == 2 and len(direct["calls"]) == 1


def test_a_producer_whose_own_copy_is_stale_is_not_trusted(clock, direct, standby):
    standby["text"] = json.dumps(feed({REPO: {"issues": [_gh_issue(1, "old")]}}, alive_at=NOW - timedelta(hours=2)))
    sgs.open_issues(REPO)
    assert direct["calls"] == [("issues", REPO)]
    assert "stale" in log_lines()[0]["why"]


@pytest.mark.parametrize("text", ["", "not json", "[1, 2]", '{"repos": []}', "null", "x" * 100_000])
def test_a_garbage_peer_reply_is_a_direct_read_never_a_crash(clock, direct, standby, text):
    standby["text"] = text
    assert sgs.open_issues(REPO) == []
    assert direct["calls"] == [("issues", REPO)]


def test_the_peer_fetch_raising_is_the_producer_offline(clock, direct, standby, monkeypatch):
    def boom():
        standby["calls"] += 1
        raise OSError("ssh exploded")
    monkeypatch.setattr(sgs, "_peer_feed_text", boom)
    sgs.open_issues(REPO)
    assert direct["calls"] == [("issues", REPO)]


def test_the_producer_never_asks_a_peer_even_when_its_own_feed_is_stale(clock, direct, monkeypatch):
    asked = []
    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)
    monkeypatch.setattr(sgs, "_peer_feed_text", lambda: asked.append(1))
    write_feed(feed({REPO: {"issues": []}}, alive_at=NOW - timedelta(hours=1)))
    sgs.open_issues(REPO)
    assert asked == [] and direct["calls"] == [("issues", REPO)]


def test_an_unknown_identity_is_treated_as_a_standby_not_a_crash(clock, direct, monkeypatch):
    def who():
        raise RuntimeError("no registry")
    monkeypatch.setattr(sgs, "_who_am_i", who)
    assert sgs._this_mac_is_producer() is False
    sgs.open_issues(REPO)
    assert direct["calls"] == [("issues", REPO)]


REGISTRY = {"mac-mini-1": {"kind": "desktop", "tailscale_hostname": "the-mini"},
            "macbook-pro-1": {"kind": "laptop", "tailscale_hostname": "the-laptop"},
            "mac-mini-2012": {"kind": "desktop", "tailscale_hostname": "the-box"}}


def test_the_producer_is_the_registrys_desktop_as_the_feed_writer_decides(monkeypatch):
    # The webhook server writes the feed when this Mac is a desktop (device_identity.isPrimaryHost).
    monkeypatch.setattr(sgs, "_registry", lambda: REGISTRY)
    monkeypatch.setattr(sgs, "_who_am_i", lambda: "mac-mini-1")
    assert sgs._this_mac_is_producer() is True
    monkeypatch.setattr(sgs, "_who_am_i", lambda: "macbook-pro-1")
    assert sgs._this_mac_is_producer() is False


def test_the_default_peer_fetch_reads_the_primarys_feed_over_ssh_never_the_boxes(monkeypatch):
    # The first desktop is the primary (device_identity.primaryDeviceId); the box is also a desktop and comes later.
    seen = []
    monkeypatch.setattr(sgs, "_registry", lambda: REGISTRY)
    monkeypatch.setattr(sgs.brief_fallback, "read_remote", lambda path, host=None, **kw: seen.append((path, host)) or '{"repos": {}}')
    assert sgs._real_peer_feed_text() == '{"repos": {}}'
    assert seen == [("$HOME/.claude/logs/github-feed.json", "the-mini")]


def test_the_default_peer_fetch_with_no_primary_registered_asks_nobody(monkeypatch):
    seen = []
    monkeypatch.setattr(sgs, "_registry", lambda: {"macbook-pro-1": {"kind": "laptop"}})
    monkeypatch.setattr(sgs.brief_fallback, "read_remote", lambda *a, **kw: seen.append(a))
    assert sgs._real_peer_feed_text() is None and seen == []


def test_tests_never_reach_a_real_peer():
    # conftest's isolation: the peer fetch is stubbed out, so a stale feed in a test can never ssh anywhere.
    assert sgs._peer_feed_text() is None


# --- the direct reads themselves: the ETag list from part 2, and one gh pr list ---

def test_the_direct_issue_read_is_part_twos_etag_list(monkeypatch):
    seen = []
    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", lambda repo, *, state, limit: seen.append((repo, state, limit)) or [])
    sgs._real_direct_open_issues(REPO)
    assert seen == [(REPO, "open", 1000)]


def test_the_direct_pr_read_is_one_gh_pr_list_and_a_failure_raises(monkeypatch):
    import subprocess
    import gh_env
    seen = []

    def fake_run(cmd, check=True, **kw):
        seen.append(cmd)
        if "--state" in cmd and cmd[cmd.index("--state") + 1] == "merged":
            return subprocess.CompletedProcess(cmd, 1, "", "HTTP 502")
        return subprocess.CompletedProcess(cmd, 0, json.dumps([{"number": 1, "body": "", "headRefName": "x"}]), "")
    monkeypatch.setattr(gh_env, "run", fake_run)
    assert sgs._real_direct_prs(REPO, "open") == [{"number": 1, "body": "", "headRefName": "x"}]
    assert seen[0][:3] == ["gh", "pr", "list"] and "number,body,headRefName" in seen[0]
    with pytest.raises(gh_etag_cache.GhListError):
        sgs._real_direct_prs(REPO, "merged")


def test_a_direct_pr_read_that_answers_garbage_raises(monkeypatch):
    import subprocess
    import gh_env
    monkeypatch.setattr(gh_env, "run", lambda cmd, check=True, **kw: subprocess.CompletedProcess(cmd, 0, "{oops", ""))
    with pytest.raises(gh_etag_cache.GhListError):
        sgs._real_direct_prs(REPO, "open")
    monkeypatch.setattr(gh_env, "run", lambda cmd, check=True, **kw: subprocess.CompletedProcess(cmd, 0, '{"a": 1}', ""))
    with pytest.raises(gh_etag_cache.GhListError):
        sgs._real_direct_prs(REPO, "open")
