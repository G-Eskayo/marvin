"""Cross-ticket circuit breaker for the ticket pipeline.

Found 2026-10-01: the 3-strike guard is per-ticket, so a SYSTEMIC failure (a broken
environment, not a bad ticket) failed every ticket in the queue in sequence, each
burning its own strikes, and nothing noticed -- the Activity tab showed the cascade
but no automated consumer reacted to it. Every systemic bug that day was found by
hand. The breaker recognises "the same failure across DIFFERENT tickets" and stops
dispatch.
"""
from __future__ import annotations
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import failure_breaker as fb  # noqa: E402

NOW = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def isolated_log(tmp_path, monkeypatch):
    monkeypatch.setattr(fb, "LOG_PATH", tmp_path / "pipeline-failures.jsonl")


def _fail(ticket, reason, minutes_ago=5):
    fb.record_failure(ticket, reason, now=NOW - timedelta(minutes=minutes_ago))


VITEST = "Unhandled exception: vitest produced no test summary (crashed or never ran): ...vite-node/dist/server.mjs:504:17"


# ── signature: collapse the many spellings of one failure ──────────────────

@pytest.mark.parametrize("reason,expected", [
    (VITEST, "measure:vitest-no-summary"),
    ("Unhandled exception: pytest produced no test summary (crashed or never ran): OSError", "measure:pytest-no-summary"),
    ("Did not reach a passing comparison after 3 iterations (max_iterations). Final verdict: unchanged.", "verdict:unchanged"),
    ("Did not reach a passing comparison after 3 iterations (max_iterations). Final verdict: regressed.", "verdict:regressed"),
    ("Unhandled exception: Command '['claude', '-p', 'x', '--model', 'm']' timed out after 300 seconds", "claude-timeout"),
    ("Unhandled exception: Command '['npm', 'run', 'build']' returned non-zero exit status 1.", "npm-build-failed"),
    ("Unhandled exception: [Errno 2] No such file or directory: 'claude'", "claude-not-found"),
    ("Unhandled exception: Command '['git', 'worktree', 'add', '-b', 'x']' returned non-zero exit status 128.", "git-worktree-add-failed"),
])
def test_signature_collapses_known_failures(reason, expected):
    assert fb.signature(reason) == expected


def test_signature_of_an_unknown_failure_ignores_digits_and_paths_so_it_still_groups():
    a = fb.signature("Unhandled exception: weird thing at /Users/x/wt-12/file.py line 41")
    b = fb.signature("Unhandled exception: weird thing at /Users/x/wt-99/file.py line 77")
    assert a == b


# ── tripping ────────────────────────────────────────────────────────────────

def test_same_failure_across_three_different_tickets_trips_the_breaker():
    for t in (32, 35, 37):
        _fail(t, VITEST)
    [trip] = fb.tripped(now=NOW)
    assert trip["signature"] == "measure:vitest-no-summary"
    assert sorted(trip["tickets"]) == [32, 35, 37]


def test_two_tickets_is_not_enough():
    for t in (32, 35):
        _fail(t, VITEST)
    assert fb.tripped(now=NOW) == []


def test_one_ticket_failing_repeatedly_does_not_trip_it_that_is_the_per_ticket_guards_job():
    for _ in range(6):
        _fail(94, VITEST)
    assert fb.tripped(now=NOW) == []


def test_different_failures_do_not_pool_into_one_trip():
    _fail(1, VITEST); _fail(2, "Did not reach a passing comparison ... Final verdict: unchanged."); _fail(3, "Unhandled exception: Command '['claude', '-p']' timed out after 300 seconds")
    assert fb.tripped(now=NOW) == []


def test_failures_older_than_the_window_do_not_count():
    for t in (32, 35, 37):
        _fail(t, VITEST, minutes_ago=60 * 5)
    assert fb.tripped(now=NOW) == []


def test_any_success_after_the_failures_clears_the_breaker():
    for t in (32, 35, 37):
        _fail(t, VITEST, minutes_ago=30)
    fb.record_success(41, now=NOW - timedelta(minutes=10))
    assert fb.tripped(now=NOW) == []


def test_a_success_BEFORE_the_failures_does_not_clear_it():
    fb.record_success(41, now=NOW - timedelta(minutes=50))
    for t in (32, 35, 37):
        _fail(t, VITEST, minutes_ago=30)
    assert len(fb.tripped(now=NOW)) == 1


def test_manual_clear_resets_it_and_new_failures_can_trip_it_again():
    for t in (32, 35, 37):
        _fail(t, VITEST, minutes_ago=30)
    fb.clear(now=NOW - timedelta(minutes=20))
    assert fb.tripped(now=NOW) == []
    for t in (40, 41, 42):
        _fail(t, VITEST, minutes_ago=5)
    assert len(fb.tripped(now=NOW)) == 1


def test_a_corrupt_log_line_never_crashes_the_breaker():
    fb.LOG_PATH.write_text("not json\n")
    for t in (32, 35, 37):
        _fail(t, VITEST)
    assert len(fb.tripped(now=NOW)) == 1


def test_a_failure_line_written_by_the_node_webhook_is_read_and_grouped():
    # dashboard/webhook-server/failure_log.js writes approve/merge failures into this
    # same log. Cross-language contract: an ISO time with a trailing 'Z' (JS
    # toISOString), kind "failure", an int ticket, and a "merge:<CODE>" signature.
    import json
    lines = [json.dumps({"t": (NOW - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                         "kind": "failure", "ticket": t, "sig": "merge:GH_AUTH_INVALID",
                         "reason": "GH_AUTH_INVALID: Bad credentials"})
             for m, t in ((9, 123), (6, 124), (3, 125))]
    fb.LOG_PATH.write_text("\n".join(lines) + "\n")
    [trip] = fb.tripped(now=NOW)
    assert trip["signature"] == "merge:GH_AUTH_INVALID"
    assert sorted(trip["tickets"]) == [123, 124, 125]


# ── one project's broken environment must not pause the others ──────────────

def test_the_same_failure_in_three_tickets_of_one_other_project_trips_only_that_project(monkeypatch, tmp_path):
    monkeypatch.setattr(fb, "LOG_PATH", tmp_path / "f.jsonl")
    for n in (7, 11, 17):
        fb.record_failure(n, "swift test: no such module 'XCTest'", project="G-Eskayo/clarity-captions")
    trips = fb.tripped()
    assert [t["project"] for t in trips] == ["G-Eskayo/clarity-captions"]
    assert fb.tripped(project="G-Eskayo/marvin") == []
    assert len(fb.tripped(project="G-Eskayo/clarity-captions")) == 1


def test_ticket_7_in_two_projects_counts_as_two_tickets_not_one(monkeypatch, tmp_path):
    monkeypatch.setattr(fb, "LOG_PATH", tmp_path / "f.jsonl")
    fb.record_failure(7, "boom the same way", project="G-Eskayo/marvin")
    fb.record_failure(7, "boom the same way", project="G-Eskayo/clarity-captions")
    fb.record_failure(8, "boom the same way", project="G-Eskayo/marvin")
    fb.record_failure(9, "boom the same way", project="G-Eskayo/marvin")
    assert [t["project"] for t in fb.tripped()] == ["G-Eskayo/marvin"]  # marvin has 3 distinct, clarity only 1


def test_a_success_in_one_project_does_not_clear_another_projects_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(fb, "LOG_PATH", tmp_path / "f.jsonl")
    for n in (1, 2, 3):
        fb.record_failure(n, "xcode exploded", project="G-Eskayo/clarity-captions")
    fb.record_success(99, project="G-Eskayo/marvin")
    assert len(fb.tripped(project="G-Eskayo/clarity-captions")) == 1
    fb.record_success(4, project="G-Eskayo/clarity-captions")
    assert fb.tripped(project="G-Eskayo/clarity-captions") == []


def test_old_log_lines_without_a_project_are_marvins(monkeypatch, tmp_path):
    p = tmp_path / "f.jsonl"
    monkeypatch.setattr(fb, "LOG_PATH", p)
    import json as _j
    now = fb._now().isoformat()
    p.write_text("\n".join(_j.dumps({"t": now, "kind": "failure", "ticket": n, "sig": "s", "reason": "r"}) for n in (1, 2, 3)) + "\n")
    assert [t["project"] for t in fb.tripped()] == ["G-Eskayo/marvin"]


def test_a_manual_clear_resets_every_projects_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(fb, "LOG_PATH", tmp_path / "f.jsonl")
    for n in (1, 2, 3):
        fb.record_failure(n, "xcode exploded", project="G-Eskayo/clarity-captions")
    assert fb.tripped()
    fb.clear()
    assert fb.tripped() == []


def test_merge_refusals_never_trip_the_breaker(tmp_path, monkeypatch):
    # #215: the dashboard records refused Approve clicks (wrong order, sent back) as kind "refusal". Three of them
    # on different tickets are the review screen doing its job, not a broken environment.
    log = tmp_path / "f.jsonl"
    monkeypatch.setattr(fb, "LOG_PATH", log)
    now = fb._now()
    with log.open("w") as f:
        for ticket in (208, 209, 210):
            f.write(json.dumps({"t": now.isoformat(), "kind": "refusal", "ticket": ticket, "sig": "merge:OUT_OF_ORDER"}) + "\n")
    assert fb.tripped(now=now) == []


# --- #597: the real claude path is absolute, so the old `'claude'` match never fired; a worktree-add crash was also unmatched ---
@pytest.mark.parametrize("reason,sig", [
    ("Unhandled exception: Command '['/Users/x/.local/bin/claude', '-p', '=== Work rules'...]' timed out after 900 seconds", "claude-timeout"),
    ("Unhandled exception: Command '['/opt/homebrew/bin/claude', '-p', 'x']' timed out after 300 seconds", "claude-timeout"),
    ("Unhandled exception: git worktree add failed in /Users/x/.agents (exit 255): could not lock config file", "git-worktree-add-failed"),
    ("Unhandled exception: Command '['/usr/bin/git', 'status']' timed out after 5 seconds", None),
])
def test_signature_recognises_absolute_claude_timeouts_and_worktree_failures(reason, sig):
    import failure_breaker as fb
    got = fb.signature(reason)
    assert (got == sig) if sig else got.startswith("other:")


# ── #881: a verify timeout is one failure however much progress output it cut off ─────────────────────────────────
# The three real reasons from the Mac mini, 2026-10-30: the dots and s's are pytest's progress line at the moment of the
# kill, so they differ every time and used to give three different "other:" signatures that never grouped.
@pytest.mark.parametrize("reason", [
    "timed out after 1200s running .....................................",
    "timed out after 1200s running ..........................sssssss...........",
    "timed out after 900s running pytest -q",
    "Automated verification timed out: timed out after 1200s running ....",
])
def test_every_verify_timeout_has_one_signature(reason):
    assert fb.signature(reason) == "verify-timeout"


def test_a_claude_timeout_is_still_its_own_signature():
    assert fb.signature("Unhandled exception: Command '['/x/claude', '-p']' timed out after 300 seconds") == "claude-timeout"


# --- the code review rejecting three tickets' work is three per-ticket outcomes, not one broken environment ---
REVIEW = "Did not reach a passing comparison after 3 iterations (max_iterations). Final verdict: code review found must-fix issues."


def test_three_tickets_failing_code_review_do_not_trip_it():
    # 2026-11-30: #902, #1422 and #909 each failed review on their own findings (a reload race, test timing, ...); the
    # breaker paused all MARVIN dispatch and flapped red, cleared, red within the hour. Over 52 days this signature
    # paused MARVIN 12.3 h on 8 days, every time a false trip. Each ticket's own retries and parking still apply.
    for t, m in ((902, 100), (1422, 60), (909, 10)):
        _fail(t, REVIEW, minutes_ago=m)
    assert fb.signature(REVIEW) == "verdict:code"
    assert fb.tripped(now=NOW) == []


def test_review_failures_are_still_recorded_for_history():
    _fail(902, REVIEW)
    assert [r["sig"] for r in fb._read()] == ["verdict:code"]


def test_test_result_verdicts_still_trip_it():
    # three tickets whose tests got worse at once can mean main is red: that is the environment
    for t in (1, 2, 3):
        _fail(t, "Did not reach a passing comparison after 3 iterations (max_iterations). Final verdict: regressed.")
    assert [x["signature"] for x in fb.tripped(now=NOW)] == ["verdict:regressed"]


def test_review_failures_do_not_hide_a_real_trip_beside_them():
    for t in (1, 2, 3):
        _fail(t, REVIEW)
        _fail(t, VITEST)
    assert [x["signature"] for x in fb.tripped(now=NOW)] == ["measure:vitest-no-summary"]


# ── network-down: system failure, not a ticket failure ──────────────────────

def test_signature_recognises_the_preflight_network_check_message_as_network_down():
    # Only the specific message from network_reachability.unreachable_message() is classified as network-down.
    # This avoids false positives from local service failures (e.g., a test server on localhost refusing connections).
    reason = "This machine has no network or DNS: waited 60s and could not reach github.com, api.anthropic.com"
    assert fb.signature(reason) == "network-down"


@pytest.mark.parametrize("reason", [
    # These are NOT classified as network-down: they could be from a local service failure.
    # Only the preflight check message (above) triggers network-down classification.
    "Unhandled exception: Could not resolve host github.com",
    "Connection refused (ECONNREFUSED) trying to reach api.anthropic.com",
    "Network is unreachable",
    "getaddrinfo ENOTFOUND github.com",
    "ETIMEDOUT connecting to github.com",
])
def test_signature_does_not_classify_generic_network_errors_as_network_down(reason):
    # These are classified as "other:" signatures, not "network-down".
    # They could be from local failures (e.g., a test server on localhost:9999).
    # Only the preflight check detects true machine network outages.
    sig = fb.signature(reason)
    assert sig.startswith("other:"), f"expected 'other:...' but got {sig!r}"
    assert sig != "network-down"


def test_same_network_failure_across_three_different_tickets_trips_the_breaker():
    for t in (101, 102, 103):
        _fail(t, "This machine has no network or DNS: waited 60s and could not reach github.com, api.anthropic.com")
    [trip] = fb.tripped(now=NOW)
    assert trip["signature"] == "network-down"
    assert sorted(trip["tickets"]) == [101, 102, 103]
