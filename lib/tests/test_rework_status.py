import json
"""rework_status: where a sent-back ticket stands, so a card never just says 'a new version is coming'."""
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import rework_status as rs  # noqa: E402

NOW = datetime(2026, 10, 7, 12, 0, tzinfo=timezone.utc)


def ticket(n=143, labels=("ready-for-agent", "needs-reengagement")):
    return {"number": n, "labels": [{"name": l} for l in labels], "title": f"T{n}"}


def ctx(**over):
    base = dict(queue=[143, 148, 156], attempts=1, max_attempts=3, claim_started=None, paused=None, blockers=[],
                running=[], project="marvin", machines=["mac-mini-1"], now=NOW)
    base.update(over)
    return base


def test_a_claimed_ticket_is_being_rebuilt_right_now_with_how_long_and_which_attempt():
    s = rs.status_for(ticket(labels=("needs-reengagement", "claimed:mac-mini")), ctx(claim_started=NOW - timedelta(minutes=12), attempts=1))
    assert s["state"] == "running"
    assert "mac-mini" in s["detail"] and "12 min" in s["detail"] and "attempt 2 of 3" in s["detail"]


def test_an_eligible_ticket_is_queued_with_its_position_and_what_is_running_ahead_of_it():
    s = rs.status_for(ticket(143), ctx(queue=[148, 156, 143, 190], running=["#150 Some running ticket"]))
    assert s["state"] == "queued"
    assert s["position"] == 3 and s["of"] == 4
    assert "3rd of 4" in s["headline"]
    assert "#150" in s["detail"]


def test_queued_says_when_nothing_is_running_so_a_stall_is_visible():
    s = rs.status_for(ticket(143), ctx(queue=[143], running=[]))
    assert s["state"] == "queued" and "nothing is running" in s["detail"].lower()


def test_a_paused_project_says_why_it_is_not_starting():
    s = rs.status_for(ticket(), ctx(paused="claude-not-found failed across tickets 148, 156, 157"))
    assert s["state"] == "paused"
    assert "claude-not-found" in s["detail"]


def test_attempts_used_up_means_it_needs_a_person():
    s = rs.status_for(ticket(), ctx(attempts=3))
    assert s["state"] == "needs-person" and "3" in s["detail"]


def test_held_or_pinned_is_untouched_on_purpose():
    for lab in ("held", "pinned"):
        s = rs.status_for(ticket(labels=("needs-reengagement", lab)), ctx())
        assert s["state"] == "held"


def test_a_ticket_waiting_on_another_names_it():
    s = rs.status_for(ticket(), ctx(blockers=[141]))
    assert s["state"] == "blocked" and "#141" in s["detail"]


def test_a_ticket_that_is_not_in_the_queue_for_no_stated_reason_says_so_honestly():
    s = rs.status_for(ticket(143), ctx(queue=[148, 156]))
    assert s["state"] == "not-queued"
    assert "not in the dispatch queue" in s["detail"].lower()


def test_ordinals():
    assert [rs.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 22, 23)] == ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "22nd", "23rd"]


def test_a_ticket_the_pipeline_parked_says_so_instead_of_not_queued():
    """#148 failed three automated attempts, so the pipeline removed ready-for-agent and the claim. The card then said
    'Not queued, nothing explains why' although the pipeline had stopped on purpose and the ticket's own comment said so."""
    s = rs.status_for(ticket(148, labels=("needs-reengagement",)), ctx(queue=[143, 156]))
    assert s["state"] == "needs-person" and s["headline"].startswith("Parked")
    assert "ready-for-agent" in s["detail"] and "latest comment" in s["detail"]


def test_parked_beats_a_stale_pause_or_blocker_because_nothing_will_run_either_way():
    assert rs.status_for(ticket(labels=("needs-reengagement",)), ctx(paused="x failed", blockers=[5]))["headline"].startswith("Parked")


def test_a_running_ticket_without_ready_for_agent_is_still_running():
    assert rs.status_for(ticket(labels=("needs-reengagement", "claimed:mac-mini")), ctx())["state"] == "running"


def test_diagnosis_is_included_when_present(monkeypatch, tmp_path):
    """status_for() includes a diagnosis field if one is logged for this ticket."""
    import rework_status as rs_module
    monkeypatch.setattr(rs_module, "_read_diagnosis",
                       lambda ticket_number, repo: {"kind": "missing-tests", "route": "fix_forward"} if ticket_number == 143 else None)

    s = rs.status_for(ticket(143), ctx(queue=[143], project="G-Eskayo/marvin"))
    assert "diagnosis" in s
    assert s["diagnosis"]["kind"] == "missing-tests"
    assert s["diagnosis"]["route"] == "fix_forward"


def test_diagnosis_is_omitted_when_not_logged(monkeypatch, tmp_path):
    """status_for() doesn't include diagnosis if none is logged."""
    import rework_status as rs_module
    monkeypatch.setattr(rs_module, "_read_diagnosis", lambda ticket_number, repo: None)

    s = rs.status_for(ticket(143), ctx(queue=[143]))
    assert "diagnosis" not in s


def test_collect_reads_each_projects_open_issues_once(monkeypatch):
    # #324: the queue and the sent-back tickets come from one issue list per project, not two.
    import gh_etag_cache
    import ticket_pipeline as tp
    import rework_status as rs
    calls = []
    issues = [{"number": 5, "title": "Sent back", "labels": [{"name": "needs-reengagement"}], "body": "", "createdAt": "2026-10-01T00:00:00Z"},
              {"number": 6, "title": "Ready", "labels": [{"name": "ready-for-agent"}], "body": "", "createdAt": "2026-10-02T00:00:00Z"}]

    def fake_list(repo, *, state, limit):
        calls.append((repo, state, limit))
        return issues

    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", fake_list)
    monkeypatch.setattr(tp, "_attempts", lambda repo, n: 0)
    out = rs.collect(repos=["G-Eskayo/marvin", "G-Eskayo/clarity-captions"])
    assert len(calls) == 2
    assert set(out) == {"G-Eskayo/marvin#5", "G-Eskayo/clarity-captions#5"}
    assert out["G-Eskayo/marvin#5"]["state"] in {"queued", "not-queued", "blocked", "paused", "running", "held", "needs-person", "parked"}


def test_hold_info_caches_results(monkeypatch):
    """_hold_info should cache results to avoid repeated API calls."""
    import rework_status as rs_module
    call_count = [0]

    def mock_gh(*args, **kwargs):
        call_count[0] += 1
        # Return a mock process with valid JSON output
        class MockProc:
            returncode = 0
            stdout = '[]'
        return MockProc()

    # Clear cache first
    rs_module._HOLD_INFO_CACHE.clear()

    # First call should make an API call
    result1 = rs_module._hold_info("G-Eskayo/marvin", 123, gh=mock_gh)
    calls_after_first = call_count[0]

    # Second call with same repo/number should use cache
    result2 = rs_module._hold_info("G-Eskayo/marvin", 123, gh=mock_gh)
    calls_after_second = call_count[0]

    # Should not have made additional API calls
    assert calls_after_second == calls_after_first
    assert result1 is result2


def test_hold_info_handles_paginated_response_with_slurp(monkeypatch):
    """_hold_info should use --slurp to handle paginated responses correctly."""
    import rework_status as rs_module

    # Mock gh to return a slurped response (array of arrays that gets flattened)
    def mock_gh(*args, **kwargs):
        class MockProc:
            returncode = 0
            # With --slurp, gh returns an array containing all pages as arrays
            stdout = '[[{"event":"labeled","label":{"name":"held"},"created_at":"2026-10-05T12:00:00Z","actor":{"login":"test-user"}}]]'
        return MockProc()

    # Clear cache
    rs_module._HOLD_INFO_CACHE.clear()

    result = rs_module._hold_info("G-Eskayo/marvin", 123, gh=mock_gh)
    # Should successfully parse and extract actor and label from slurped response
    assert result is not None
    assert result["actor"] == "test-user"
    assert result["label"] == "held"


def test_hold_info_finds_hold_event_on_later_page(monkeypatch):
    """_hold_info should correctly find hold events on pages beyond the first."""
    import rework_status as rs_module

    # Mock gh to return a two-page response where the hold event is on page 2
    def mock_gh(*args, **kwargs):
        class MockProc:
            returncode = 0
            # First page: unlabeled events, second page: hold event
            if "comments" in args[1]:
                stdout = '[[{"created_at":"2026-10-05T10:00:00Z","body":"test comment","user":{"login":"bot"}}]]'
            else:
                stdout = '[[{"event":"unlabeled","label":{"name":"old-label"},"created_at":"2026-10-05T11:00:00Z","actor":{"login":"other-user"}}],[{"event":"labeled","label":{"name":"pinned"},"created_at":"2026-10-05T12:00:00Z","actor":{"login":"maintainer"}}]]'
        return MockProc()

    # Clear cache
    rs_module._HOLD_INFO_CACHE.clear()

    result = rs_module._hold_info("G-Eskayo/marvin", 456, gh=mock_gh)
    # Should find the pinned event on the second page, not return None
    assert result is not None
    assert result["actor"] == "maintainer"
    assert result["label"] == "pinned"


def test_hold_info_returns_none_on_api_error(monkeypatch):
    """_hold_info should return None on API errors."""
    import rework_status as rs_module

    def mock_gh_error(*args, **kwargs):
        class MockProc:
            returncode = 1
            stdout = ''
        return MockProc()

    # Clear cache
    rs_module._HOLD_INFO_CACHE.clear()

    result = rs_module._hold_info("G-Eskayo/marvin", 123, gh=mock_gh_error)
    assert result is None


def test_hold_info_caches_none_result(monkeypatch):
    """_hold_info should cache None results but respect TTL."""
    import rework_status as rs_module
    import time
    call_count = [0]

    def mock_gh(*args, **kwargs):
        call_count[0] += 1
        class MockProc:
            returncode = 1
            stdout = ''
        return MockProc()

    # Clear cache
    rs_module._HOLD_INFO_CACHE.clear()

    # First call returns None
    result1 = rs_module._hold_info("G-Eskayo/marvin", 456, gh=mock_gh)
    calls_after_first = call_count[0]

    # Second call within TTL should use cached None
    result2 = rs_module._hold_info("G-Eskayo/marvin", 456, gh=mock_gh)
    calls_after_second = call_count[0]

    assert result1 is None
    assert result2 is None
    # Should not have made additional calls
    assert calls_after_second == calls_after_first


def test_hold_info_cache_expires_after_ttl(monkeypatch):
    """_hold_info cache should expire after TTL and retry API calls."""
    import rework_status as rs_module
    import time
    call_count = [0]

    def mock_gh(*args, **kwargs):
        call_count[0] += 1
        class MockProc:
            returncode = 0
            stdout = '[{"event":"labeled","label":{"name":"held"},"created_at":"2026-10-05T12:00:00Z","actor":{"login":"user"}}]'
        return MockProc()

    # Clear cache
    rs_module._HOLD_INFO_CACHE.clear()

    # First call
    result1 = rs_module._hold_info("G-Eskayo/marvin", 789, gh=mock_gh)
    calls_after_first = call_count[0]

    # Simulate cache expiration by manually advancing the timestamp
    cache_key = ("G-Eskayo/marvin", 789)
    cached_result, old_timestamp = rs_module._HOLD_INFO_CACHE[cache_key]
    new_timestamp = old_timestamp - rs_module._HOLD_INFO_CACHE_TTL_SEC - 1
    rs_module._HOLD_INFO_CACHE[cache_key] = (cached_result, new_timestamp)
    rs_module._HOLD_INFO_CACHE_PATH.unlink()   # and the persisted copy has gone too (expired or another machine)

    # Second call after TTL expiration should make a new API call
    result2 = rs_module._hold_info("G-Eskayo/marvin", 789, gh=mock_gh)
    calls_after_second = call_count[0]

    assert result1 is not None
    assert result2 is not None
    # Should have made an additional API call
    assert calls_after_second > calls_after_first



# ---- #1627 review: the cache must survive between CLI runs, and only sent-back held tickets are looked up ----

_HELD_EVENTS = '[{"event":"labeled","label":{"name":"held"},"created_at":"2026-10-05T12:00:00Z","actor":{"login":"user"}}]'


def _counting_gh(calls, stdout=_HELD_EVENTS, rc=0):
    def gh(*args, **kwargs):
        calls.append(args)
        return type("P", (), {"returncode": rc, "stdout": stdout})()
    return gh


def test_hold_info_is_reused_by_the_next_process(monkeypatch):
    """rework_status runs as a CLI, so an in-memory cache never hit. A second run (fresh memory) reads the file."""
    import rework_status as rs_module
    calls = []
    first = rs_module._hold_info("G-Eskayo/marvin", 901, gh=_counting_gh(calls), labels={"held"})
    rs_module._HOLD_INFO_CACHE.clear()                       # a new process
    second = rs_module._hold_info("G-Eskayo/marvin", 901, gh=_counting_gh(calls), labels={"held"})
    assert first == second and first["label"] == "held"
    assert len(calls) == 2                                   # events + comments, once


def test_a_hold_label_change_refetches(monkeypatch):
    import rework_status as rs_module
    calls = []
    rs_module._hold_info("G-Eskayo/marvin", 902, gh=_counting_gh(calls), labels={"held"})
    rs_module._HOLD_INFO_CACHE.clear()
    rs_module._hold_info("G-Eskayo/marvin", 902, gh=_counting_gh(calls), labels={"pinned"})
    assert len(calls) == 4


def test_a_failed_lookup_is_retried_on_the_next_run_not_cached_for_long(monkeypatch):
    import rework_status as rs_module
    calls = []
    assert rs_module._hold_info("G-Eskayo/marvin", 903, gh=_counting_gh(calls, stdout="", rc=1), labels={"held"}) is None
    rs_module._HOLD_INFO_CACHE.clear()
    rs_module._hold_info("G-Eskayo/marvin", 903, gh=_counting_gh(calls), labels={"held"})
    assert len(calls) == 3


def test_a_corrupt_cache_file_is_ignored(monkeypatch):
    import rework_status as rs_module
    rs_module._HOLD_INFO_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    rs_module._HOLD_INFO_CACHE_PATH.write_text("{not json")
    calls = []
    assert rs_module._hold_info("G-Eskayo/marvin", 904, gh=_counting_gh(calls), labels={"held"})["label"] == "held"


def test_collect_looks_up_holds_only_for_sent_back_tickets(monkeypatch):
    """#1627 review asked that held tickets without needs-reengagement cost no gh calls."""
    import gh_etag_cache, rework_status as rs, ticket_pipeline as tp
    looked = []
    monkeypatch.setattr(rs, "_hold_info", lambda r, n, gh=None, labels=None: looked.append((n, sorted(labels))) or None)
    mk = lambda n, *names: {"number": n, "title": "t", "body": "", "createdAt": "2026-10-01T00:00:00Z",
                            "labels": [{"name": x} for x in names]}
    issues = [mk(1, "held"), mk(2, "held", "needs-reengagement"), mk(3, "needs-reengagement")]
    monkeypatch.setattr(gh_etag_cache, "cached_issue_list", lambda repo, *, state, limit: issues)
    monkeypatch.setattr(tp, "_attempts", lambda repo, n: 0)
    rs.collect(repos=["G-Eskayo/marvin"])
    assert looked == [(2, ["held"])]


def test_the_rework_checker_covers_marvin_first_then_each_dispatchable_repo(monkeypatch):
    import project_profile as pp
    import ticket_pipeline as tp
    monkeypatch.setattr(pp, "dispatchable_repos", lambda: ["G-Eskayo/seal"])
    assert rs._repos() == [tp.REPO, "G-Eskayo/seal"]
