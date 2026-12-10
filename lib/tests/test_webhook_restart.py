"""Auto-restart of the webhook-server node process when its code or dependencies change.

The webhook-server (launchd job com.marvin.dashboard-webhook) is a long-running node
process that directly imports from ../electron/main. When #258 moved portfolio.js,
the webhook-server's already-loaded module graph kept the stale path until a manual
launchctl kickstart -k force-restart. This test mirrors dashboard_rebuild.py's pattern:
a pure decide() function (easy to test) + _facts() to gather facts + main() to act.

marvin#1247: respects merge-in-flight (won't restart webhook while a merge is running).
"""
from __future__ import annotations
import json
import tempfile
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webhook_restart as wr  # noqa: E402

H = 3600
NOW = 1_800_000_000


def d(**kw):
    base = dict(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 6 * H,
                last_attempt_ts=None, now=NOW, merge_in_flight=False)
    base.update(kw)
    return wr.decide(**base)


def test_restarts_when_the_server_is_behind_the_latest_code():
    assert d()[0] == "restart"


def test_skips_when_the_server_is_already_current():
    assert d(server_start_ts=NOW - 1 * H, webhook_commit_ts=NOW - 3 * H)[0] == "skip"
    assert d(server_start_ts=NOW - 3 * H, webhook_commit_ts=NOW - 3 * H)[0] == "skip"


def test_waits_for_a_fresh_change_to_settle_before_restarting():
    assert d(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 30)[0] == "skip"


def test_a_change_that_has_settled_for_a_minute_restarts():
    assert d(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 2 * 60)[0] == "restart"


def test_backs_off_after_a_recent_attempt_so_a_failed_restart_cannot_loop():
    assert d(last_attempt_ts=NOW - 1 * H)[0] == "skip"
    assert d(last_attempt_ts=NOW - 7 * H)[0] == "restart"


def test_restarts_when_the_server_is_not_running():
    assert d(server_start_ts=None)[0] == "restart"


def test_skips_when_there_is_no_webhook_commit_to_compare_against():
    assert d(webhook_commit_ts=None)[0] == "skip"


def test_every_decision_carries_a_human_readable_reason():
    for kw in ({}, {"server_start_ts": None}, {"webhook_commit_ts": None}):
        assert d(**kw)[1]


def test_only_webhook_and_electron_main_changes_count():
    # dashboard/electron/preload and dashboard/src only matter to the Electron app.
    paths = " ".join(wr.WEBHOOK_SOURCE_PATHS)
    assert "dashboard/webhook-server" in paths and "dashboard/electron/main" in paths
    assert "dashboard/electron/preload" not in paths and "dashboard/src" not in paths


def test_waits_when_a_merge_is_in_flight():
    # marvin#1247: don't restart webhook while a merge is running
    action, reason = d(merge_in_flight=True)
    assert action == "wait"
    assert "merge" in reason.lower()


def test_merge_in_flight_check_ordered_after_backoff_and_settle():
    # Ordering: backoff → settle → merge_in_flight → restart branches
    # So "wait" takes priority over "restart" but not over "skip" for recent attempts
    assert d(last_attempt_ts=NOW - 1 * H, merge_in_flight=True)[0] == "skip"  # backoff first
    assert d(webhook_commit_ts=NOW - 30, merge_in_flight=True)[0] == "skip"  # settle first
    # merge_in_flight prevents restart when settled and not backing off
    assert d(merge_in_flight=True)[0] == "wait"


def test_merge_in_flight_reads_inflight_json():
    # _merge_in_flight() reads ~/.claude/logs/merge-inflight.json
    # Non-empty dict → True, {} → False, missing → False
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)

        # Missing file → False
        old_merge_inflight = wr.MERGE_INFLIGHT_FILE
        wr.MERGE_INFLIGHT_FILE = tmpdir / "merge-inflight.json"
        try:
            assert wr._merge_in_flight() is False

            # Empty dict → False
            wr.MERGE_INFLIGHT_FILE.write_text("{}")
            assert wr._merge_in_flight() is False

            # Non-empty dict → True
            wr.MERGE_INFLIGHT_FILE.write_text('{"https://github.com/G-Eskayo/marvin/pull/123": {"id": 1}}')
            assert wr._merge_in_flight() is True

            # Valid non-dict JSON → False (not a dict, so no merge in flight)
            wr.MERGE_INFLIGHT_FILE.write_text('[]')
            assert wr._merge_in_flight() is False
            wr.MERGE_INFLIGHT_FILE.write_text('null')
            assert wr._merge_in_flight() is False
            wr.MERGE_INFLIGHT_FILE.write_text('"string"')
            assert wr._merge_in_flight() is False

            # Malformed JSON → True (fail-closed: on doubt, assume merge is in flight)
            wr.MERGE_INFLIGHT_FILE.write_text("{invalid json")
            assert wr._merge_in_flight() is True
        finally:
            wr.MERGE_INFLIGHT_FILE = old_merge_inflight


def test_deferred_retry_records_when_to_retry():
    # When decide() returns "skip" or "wait", main() records when to retry
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        old_deferred = wr.DEFERRED_RETRY_FILE
        wr.DEFERRED_RETRY_FILE = tmpdir / "deferred"
        try:
            # Record a retry in 60 seconds
            wr._record_deferred_retry(NOW, 60)
            assert wr.DEFERRED_RETRY_FILE.exists()
            assert int(wr.DEFERRED_RETRY_FILE.read_text()) == NOW + 60

            # Retrieve it
            assert wr._get_deferred_retry_time() == NOW + 60

            # Clear it
            wr._clear_deferred_retry()
            assert not wr.DEFERRED_RETRY_FILE.exists()
            assert wr._get_deferred_retry_time() is None
        finally:
            wr.DEFERRED_RETRY_FILE = old_deferred


def test_deferred_retry_returns_timestamp_even_if_in_past():
    # _get_deferred_retry_time() returns the timestamp even if it's already passed.
    # The caller (the JS trigger) is responsible for checking if it's due (currentTime >= timestamp).
    with tempfile.TemporaryDirectory() as tmpdir:
        tmpdir = Path(tmpdir)
        old_deferred = wr.DEFERRED_RETRY_FILE
        wr.DEFERRED_RETRY_FILE = tmpdir / "deferred"
        try:
            # Record a retry in the past
            past_retry_time = NOW - 1000
            wr._record_deferred_retry(past_retry_time, 0)
            # Should return the timestamp even though it's in the past
            assert wr._get_deferred_retry_time() == past_retry_time
        finally:
            wr.DEFERRED_RETRY_FILE = old_deferred


def test_decide_with_settle_indicates_deferred_retry_needed():
    # When decide() returns "skip" with settle reason, main() should record a deferred retry.
    # This test verifies that settle cases have the word "settle" in the reason.
    action, reason = d(webhook_commit_ts=NOW - 30)  # too fresh (< SETTLE_SECONDS)
    assert action == "skip"
    assert "settle" in reason.lower()


def test_decide_with_server_current_does_not_indicate_deferred_retry():
    # When decide() returns "skip" with "server is current" reason, no deferred retry is needed.
    # This test verifies that this skip case does NOT have "settle" in the reason.
    action, reason = d(server_start_ts=NOW - 2 * H, webhook_commit_ts=NOW - 3 * H)
    assert action == "skip"
    assert "settle" not in reason.lower()


def test_decide_with_wait_indicates_deferred_retry_needed():
    # When decide() returns "wait" (merge in flight), main() should record a deferred retry.
    # This test verifies that wait cases have "merge" in the reason.
    action, reason = d(merge_in_flight=True)
    assert action == "wait"
    assert "merge" in reason.lower()
