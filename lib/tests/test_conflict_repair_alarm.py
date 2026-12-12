"""Conflict repair that keeps failing turns Health red (marvin#1683).

Until #1670 the repair could not edit at all and failed 39 times with nothing turning red. These tests pin the alarm:
each failure is stamped with its time, Health counts the failures inside a window, and a probe counts them for the
recurrence check.
    ~/.agents/venv/bin/python -m pytest lib/tests/test_conflict_repair_alarm.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import conflict_repair as cr  # noqa: E402
import health_checks as hc  # noqa: E402
import morning_brief as mb  # noqa: E402
import purpose_metrics as pm  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
MODEL = "model resolution verification failed"


def _iso(hours_ago: float) -> str:
    return (NOW - timedelta(hours=hours_ago)).isoformat()


def _entry(*hours_ago: float, reason: str = MODEL, sha: str = "sha1") -> dict:
    times = [_iso(h) for h in sorted(hours_ago, reverse=True)]
    return {"failed_sha": sha, "files": ["a.py"], "reason": reason, "resolver": cr.RESOLVER_VERSION,
            "at": times[-1], "history": times}


def _write(path: Path, state) -> Path:
    path.write_text(json.dumps(state) if not isinstance(state, str) else state)
    return path


def _check(path: Path, **kw) -> dict:
    return hc.check_conflict_repair(state_path=path, now=NOW, **kw)


# ── recording: every failure carries its time ───────────────────────────────

def _failing(reason=MODEL):
    return lambda repo, head, clone, base, pr=None: {"outcome": "rebuild", "files": ["a.py"], "reason": reason,
                                                       "cost_usd": 0.0}


def test_a_failed_repair_is_stamped_with_its_time(tmp_path, monkeypatch):
    monkeypatch.setattr(cr, "where", lambda repo: ("/clone", "main"))
    monkeypatch.setattr(cr, "_now", lambda: NOW)
    state = tmp_path / "s.json"
    cr.attempt("o/r", {"number": 5, "headRefName": "h", "headRefOid": "sha1"}, cr.Budget(5), state, _failing())
    rec = json.loads(state.read_text())["o/r#5"]
    assert rec["at"] == NOW.isoformat() and rec["history"] == [NOW.isoformat()]


def test_the_same_pr_failing_again_keeps_a_short_history(tmp_path, monkeypatch):
    monkeypatch.setattr(cr, "where", lambda repo: ("/clone", "main"))
    state = tmp_path / "s.json"
    for i in range(cr.HISTORY_MAX + 5):  # a new commit each time, so each one is really tried
        monkeypatch.setattr(cr, "_now", lambda i=i: NOW + timedelta(minutes=i))
        cr.attempt("o/r", {"number": 5, "headRefName": "h", "headRefOid": f"sha{i}"}, cr.Budget(5), state, _failing())
    rec = json.loads(state.read_text())["o/r#5"]
    assert len(rec["history"]) == cr.HISTORY_MAX
    assert rec["history"][-1] == rec["at"] == (NOW + timedelta(minutes=cr.HISTORY_MAX + 4)).isoformat()


def test_a_successful_repair_records_no_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(cr, "where", lambda repo: ("/clone", "main"))
    state = tmp_path / "s.json"
    cr.attempt("o/r", {"number": 5, "headRefName": "h", "headRefOid": "sha1"}, cr.Budget(5), state,
               lambda *a, **k: {"outcome": "repaired", "detail": "ok", "cost_usd": 0.0})
    assert not state.exists() or "o/r#5" not in json.loads(state.read_text())


# ── reading: one reader for Health and the probe ────────────────────────────

def test_a_missing_log_reads_as_no_failures(tmp_path):
    assert cr.read_failures(tmp_path / "nope.json") == ([], 0)


@pytest.mark.parametrize("text", ["", "{", "null", "[]", "\"x\""])
def test_an_unreadable_log_is_an_error_not_an_empty_one(tmp_path, text):
    with pytest.raises(ValueError):
        cr.read_failures(_write(tmp_path / "s.json", text))


def test_entries_from_before_times_were_recorded_are_counted_apart(tmp_path):
    path = _write(tmp_path / "s.json", {"o/r#1": {"failed_sha": "x", "reason": MODEL}, "o/r#2": _entry(1)})
    events, undated = cr.read_failures(path)
    assert [e["pr"] for e in events] == ["o/r#2"] and undated == 1


def test_malformed_entries_never_crash_the_reader(tmp_path):
    path = _write(tmp_path / "s.json", {
        "o/r#1": "not a dict", "o/r#2": {"history": "nope", "at": 7}, "o/r#3": {"history": ["garbage", None, 3]},
        "o/r#4": {"at": "2026-12-10T11:00:00"},  # no timezone: read as UTC, not dropped
        "o/r#5": _entry(2)})
    events, undated = cr.read_failures(path)
    assert sorted(e["pr"] for e in events) == ["o/r#4", "o/r#5"]
    assert undated == 3


# ── Health ──────────────────────────────────────────────────────────────────

def test_no_log_is_green(tmp_path):
    assert _check(tmp_path / "nope.json")["severity"] == "green"


@pytest.mark.parametrize("text", ["", "{", "[]"])
def test_an_unreadable_log_is_yellow_never_green(tmp_path, text):
    r = _check(_write(tmp_path / "s.json", text))
    assert r["severity"] == "yellow" and "can't read" in r["detail"]


def test_three_prs_failing_the_same_way_in_a_day_is_red_and_says_the_reason_once(tmp_path):
    r = _check(_write(tmp_path / "s.json", {"o/r#5": _entry(1), "o/r#6": _entry(3), "o/r#7": _entry(20)}))
    assert r["severity"] == "red"
    assert r["detail"].count(MODEL) == 1
    assert "3 PRs" in r["detail"] and "o/r#5" in r["detail"] and r["value"] == 3


def test_one_pr_failing_three_times_is_red_and_worded_for_one_pr(tmp_path):
    r = _check(_write(tmp_path / "s.json", {"o/r#5": _entry(1, 2, 3)}))
    assert r["severity"] == "red"
    assert "o/r#5" in r["detail"] and "3 times" in r["detail"]


def test_different_reasons_are_each_named_with_their_count(tmp_path):
    r = _check(_write(tmp_path / "s.json", {"o/r#5": _entry(1), "o/r#6": _entry(2),
                                           "o/r#7": _entry(3, reason="tests fail after resolving the conflict:\nlong")}))
    assert r["severity"] == "red"
    assert f"{MODEL} ×2" in r["detail"] and "tests fail after resolving the conflict ×1" in r["detail"]
    assert "long" not in r["detail"]  # only a reason's first line


def test_below_the_threshold_or_outside_the_window_is_green(tmp_path):
    r = _check(_write(tmp_path / "s.json", {"o/r#5": _entry(1), "o/r#6": _entry(2), "o/r#7": _entry(30, 40, 50)}))
    assert r["severity"] == "green" and r["value"] == 2


def test_the_threshold_and_window_come_from_config(tmp_path, monkeypatch):
    path = _write(tmp_path / "s.json", {"o/r#5": _entry(1), "o/r#6": _entry(30)})
    monkeypatch.setenv("MARVIN_REPAIR_ALARM_FAILURES", "2")
    assert _check(path)["severity"] == "green"           # the second failure is outside 24 h
    monkeypatch.setenv("MARVIN_REPAIR_ALARM_HOURS", "48")
    assert _check(path)["severity"] == "red"


@pytest.mark.parametrize("bad", ["0", "-3", "lots", ""])
def test_a_bad_config_value_falls_back_to_the_default(tmp_path, monkeypatch, bad):
    monkeypatch.setenv("MARVIN_REPAIR_ALARM_FAILURES", bad)
    monkeypatch.setenv("MARVIN_REPAIR_ALARM_HOURS", bad)
    path = _write(tmp_path / "s.json", {"o/r#5": _entry(1), "o/r#6": _entry(2), "o/r#7": _entry(3)})
    assert _check(path)["severity"] == "red"             # default 3 in 24 h still applies


def test_old_undated_failures_are_mentioned_but_never_turn_it_red(tmp_path):
    path = _write(tmp_path / "s.json", {f"o/r#{n}": {"failed_sha": "x", "reason": MODEL} for n in range(39)})
    r = _check(path)
    assert r["severity"] == "green" and "39" in r["detail"]


def test_the_check_runs_in_the_health_sweep():
    assert "pipeline:conflict-repair" in [c[0] for c in hc.default_checks()]


def test_a_red_check_reaches_the_briefs_needs_you(tmp_path):
    r = _check(_write(tmp_path / "s.json", {"o/r#5": _entry(1), "o/r#6": _entry(3), "o/r#7": _entry(5)}))
    text = mb.render({"red_checks": [r]}, NOW)
    needs = text.split("## Needs you", 1)[1].split("\n## ", 1)[0]
    assert r["label"] in needs and MODEL in needs


# ── recurrence probe ────────────────────────────────────────────────────────

def test_the_probe_counts_dated_failures_over_its_window(tmp_path, monkeypatch):
    path = _write(tmp_path / "s.json", {"o/r#5": _entry(1, 2), "o/r#6": _entry(24 * 6), "o/r#7": _entry(24 * 9),
                                        "o/r#8": {"failed_sha": "x", "reason": MODEL}})
    monkeypatch.setattr(cr, "STATE_PATH", path)
    monkeypatch.setattr(cr, "_now", lambda: NOW)
    counter, _limit, what = pm.PROBES["conflict-repair-failed"]
    assert counter(days=7) == 3.0 and "conflict repair" in what


def test_the_probe_reads_an_unreadable_log_as_an_error(tmp_path, monkeypatch):
    monkeypatch.setattr(cr, "STATE_PATH", _write(tmp_path / "s.json", "{"))
    with pytest.raises(ValueError):
        pm.PROBES["conflict-repair-failed"][0](days=7)
