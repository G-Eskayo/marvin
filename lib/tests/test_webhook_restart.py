"""Auto-restart of the webhook-server node process when its code or dependencies change.

The webhook-server (launchd job com.marvin.dashboard-webhook) is a long-running node
process that directly imports from ../electron/main. When #258 moved portfolio.js,
the webhook-server's already-loaded module graph kept the stale path until a manual
launchctl kickstart -k force-restart. This test mirrors dashboard_rebuild.py's pattern:
a pure decide() function (easy to test) + _facts() to gather facts + main() to act.
"""
from __future__ import annotations
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import webhook_restart as wr  # noqa: E402

H = 3600
NOW = 1_800_000_000


def d(**kw):
    base = dict(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 6 * H,
                last_attempt_ts=None, merge_inflight=False, now=NOW)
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


def test_skips_when_a_merge_is_inflight():
    """Do not restart the webhook server while a merge is in progress."""
    # Normal conditions but merge_inflight=True
    assert d(merge_inflight=True)[0] == "skip"
    assert "merge is in flight" in d(merge_inflight=True)[1]


def test_checks_merge_inflight_before_other_conditions():
    """The merge_inflight check takes precedence over all other decision logic."""
    # Even if the server is behind, skip if merge is inflight
    assert d(server_start_ts=NOW - 20 * H, webhook_commit_ts=NOW - 1 * H, merge_inflight=True)[0] == "skip"


def test_merge_inflight_false_allows_normal_decision():
    """When merge_inflight=False, normal logic applies."""
    assert d(merge_inflight=False, server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 6 * H)[0] == "restart"


def test_merge_inflight_does_not_affect_other_skip_conditions():
    """Other skip conditions still work when merge_inflight=False."""
    # Server is current
    assert d(merge_inflight=False, server_start_ts=NOW - 1 * H, webhook_commit_ts=NOW - 3 * H)[0] == "skip"
    # No webhook commit
    assert d(merge_inflight=False, webhook_commit_ts=None)[0] == "skip"


def test_merge_ending_skips_the_settle_window():
    """When triggered by a merge ending, skip the settle window (code is known fresh)."""
    # A fresh change normally waits for settle
    assert d(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 30)[0] == "skip"
    # But with merge_ending=True, restart immediately
    base = dict(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 30,
                last_attempt_ts=None, merge_inflight=False, now=NOW)
    assert wr.decide(**base, merge_ending=True)[0] == "restart"


def test_merge_ending_respects_other_skip_conditions():
    """Even with merge_ending=True, other conditions (backoff, current, inflight) still apply."""
    # Backoff still applies
    base = dict(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 30,
                last_attempt_ts=NOW - 1 * H, merge_inflight=False, now=NOW)
    assert wr.decide(**base, merge_ending=True)[0] == "skip"
    # merge_inflight still applies
    base = dict(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 30,
                last_attempt_ts=None, merge_inflight=True, now=NOW)
    assert wr.decide(**base, merge_ending=True)[0] == "skip"
    # Server is current still applies
    base = dict(server_start_ts=NOW - 1 * H, webhook_commit_ts=NOW - 3 * H,
                last_attempt_ts=None, merge_inflight=False, now=NOW)
    assert wr.decide(**base, merge_ending=True)[0] == "skip"


def test_merge_ending_false_respects_settle_window():
    """With merge_ending=False (default), settle window still applies."""
    base = dict(server_start_ts=NOW - 10 * H, webhook_commit_ts=NOW - 30,
                last_attempt_ts=None, merge_inflight=False, now=NOW)
    assert wr.decide(**base, merge_ending=False)[0] == "skip"


# ── #998 review: a dead server restarts whatever the in-flight file says; a leftover entry can't block forever ──

def test_a_dead_server_restarts_even_with_a_merge_listed_in_flight():
    assert d(server_start_ts=None, merge_inflight=True)[0] == "restart"


def test_merge_inflight_reads_fresh_entries_only(tmp_path, monkeypatch):
    import json as _j
    import time as _t
    f = tmp_path / "merge-inflight.json"
    monkeypatch.setattr(wr, "MERGE_INFLIGHT_FILE", f)
    now_ms = int(_t.time() * 1000)
    f.write_text(_j.dumps({"u1": {"stage": "gate", "startedAt": now_ms - 60_000}}))
    assert wr._merge_inflight() is True
    old = now_ms - (wr.MERGE_INFLIGHT_STALE_SECONDS + 60) * 1000
    f.write_text(_j.dumps({"u1": {"stage": "gate", "startedAt": old}}))
    assert wr._merge_inflight() is False   # a crash's leftover never blocks restarts forever
    f.write_text(_j.dumps({"u1": {"stage": "gate", "startedAt": old}, "u2": {"startedAt": now_ms}}))
    assert wr._merge_inflight() is True


def test_an_entry_without_a_start_time_ages_by_the_file(tmp_path, monkeypatch):
    import json as _j
    import os as _os
    import time as _t
    f = tmp_path / "merge-inflight.json"
    monkeypatch.setattr(wr, "MERGE_INFLIGHT_FILE", f)
    f.write_text(_j.dumps({"u1": {"stage": "gate"}}))
    assert wr._merge_inflight() is True
    t = _t.time() - wr.MERGE_INFLIGHT_STALE_SECONDS - 60
    _os.utime(f, (t, t))
    assert wr._merge_inflight() is False


def test_stale_bound_outlasts_the_longest_merge():
    assert wr.MERGE_INFLIGHT_STALE_SECONDS >= 2 * 3600

# ── ticket 1573: the restart loop on PR 1528 (545 restarts on 2026-12-03/04) ─────────────────────────────────
# Chain: macOS ps has no `etimes`, so the server always looked "not running" → decide said restart; a test run (HOME =
# temp copy with ~/.agents linked through) wrote the backoff file into the temp home, so nothing ever backed off; and
# `--status-json` (PR 1528's health check) was ignored, running the full restart path.

import pytest  # noqa: E402


@pytest.mark.parametrize("text,secs", [("03-05:42:15", 3 * 86400 + 5 * 3600 + 42 * 60 + 15), ("01:02:03", 3723),
                                       ("05:42", 342), ("  00:07\n", 7)])
def test_etime_is_parsed_in_every_ps_shape(text, secs):
    assert wr.parse_etime(text) == secs


@pytest.mark.parametrize("text", ["", "ps: etimes: keyword not found", "1:2:3:4:5", "ab:cd"])
def test_unparseable_etime_is_none(text):
    assert wr.parse_etime(text) is None


def test_the_ps_call_uses_a_keyword_macos_has():
    assert "etimes=" not in wr.PS_ELAPSED_ARGS and "etime=" in wr.PS_ELAPSED_ARGS


class _Recorder:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, *a, **kw):
        self.calls.append(cmd)
        return type("P", (), {"stdout": "", "returncode": 0})()

    @property
    def kicks(self):
        return [c for c in self.calls if "kickstart" in c]


@pytest.fixture
def act(monkeypatch, tmp_path):
    """main() with the decision forced to restart and every subprocess recorded, never run."""
    rec = _Recorder()
    monkeypatch.setattr(wr.subprocess, "run", rec)
    monkeypatch.setattr(wr, "_facts", lambda now: dict(server_start_ts=None, webhook_commit_ts=NOW, last_attempt_ts=None,
                                                       merge_inflight=False, now=now))
    monkeypatch.setattr(wr, "ATTEMPT_FILE", tmp_path / "attempt")
    monkeypatch.setattr(wr, "LOG_FILE", tmp_path / "log")
    monkeypatch.setattr(wr, "LOCK_FILE", tmp_path / "lock")
    import code_sync
    monkeypatch.setattr(code_sync, "pull", lambda *a, **k: None)   # never pull real code from a test
    return rec


def test_unknown_flags_are_refused_and_nothing_restarts(act):
    with pytest.raises(SystemExit) as e:
        wr.main(["--no-such-flag"])
    assert e.value.code == 2 and act.kicks == []


def test_status_json_reports_and_never_restarts(act, capsys):
    # #998 made --status-json real (Health reads it); ticket 1573's loop was it being ignored and running the restart.
    wr.main(["--status-json"])
    assert act.kicks == [] and '"merge_inflight": false' in capsys.readouterr().out


def test_never_restarts_from_inside_a_test_home(act, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))            # not the account's real home
    monkeypatch.delenv("MARVIN_MERGE_GATE", raising=False)
    wr.main([])
    assert act.kicks == []


def test_never_restarts_from_inside_the_merge_gate(act, monkeypatch, tmp_path):
    monkeypatch.setattr(wr, "real_home", lambda: tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("MARVIN_MERGE_GATE", "1")
    wr.main([])
    assert act.kicks == []


def test_restarts_for_real_only_from_the_real_home_outside_the_gate(act, monkeypatch, tmp_path):
    monkeypatch.setattr(wr, "real_home", lambda: tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("MARVIN_MERGE_GATE", raising=False)
    wr.main([])
    assert len(act.kicks) == 1
