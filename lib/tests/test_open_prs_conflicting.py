"""Open PRs that conflict with main, counted daily (marvin#1678, PRD #1676).

Read from the github-feed cache the merge server already writes (no GitHub calls). Only the Mac that produces the feed
counts, so the cross-Mac sum is one value; a missing or stale cache is no value, never 0.
    ~/.agents/venv/bin/python -m pytest lib/tests/test_open_prs_conflicting.py -v
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import morning_brief as mb  # noqa: E402
import purpose_metrics as pm  # noqa: E402

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
MS = lambda dt: int(dt.timestamp() * 1000)  # noqa: E731


def _pr(n, mergeable="MERGEABLE", draft=False):
    return {"number": n, "mergeable": mergeable, "isDraft": draft, "title": f"PR {n}"}


def _feed(tmp_path, repos, host="mac-mini-1", age=timedelta(hours=1)):
    at = MS(NOW - age)
    feed = {"version": 1, "host": host, "alive_at": at,
            "repos": {r: {"prs": {"at": at, "value": prs}} for r, prs in repos.items()}}
    path = tmp_path / "github-feed.json"
    path.write_text(json.dumps(feed))
    return path


def _count(path, here="mac-mini-1"):
    return pm.conflicting_prs(feed_path=path, now=NOW, here=here)


# ── counting ────────────────────────────────────────────────────────────────

def test_conflicting_unknown_and_clean_are_counted_apart(tmp_path):
    path = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING"), _pr(2, "UNKNOWN"), _pr(3), _pr(4, "CONFLICTING", draft=True)],
                            "o/b": [_pr(5), _pr(6, None)]})
    c = _count(path)
    assert (c["conflicting"], c["unknown"], c["open"]) == (2, 2, 6)
    assert c["by_repo"]["o/a"] == {"conflicting": 2, "unknown": 1, "open": 4}
    assert c["by_repo"]["o/b"] == {"conflicting": 0, "unknown": 1, "open": 2}


def test_a_repo_with_no_open_prs_is_zero_of_zero_not_an_error(tmp_path):
    c = _count(_feed(tmp_path, {"o/a": []}))
    assert (c["conflicting"], c["open"]) == (0, 0)


def test_a_missing_cache_is_no_value_with_a_reason(tmp_path):
    with pytest.raises(OSError, match="github-feed"):
        _count(tmp_path / "nope.json")


@pytest.mark.parametrize("text", ["", "{", "[]", "null", '{"repos": []}'])
def test_a_corrupt_cache_is_no_value(tmp_path, text):
    path = tmp_path / "github-feed.json"
    path.write_text(text)
    with pytest.raises(OSError):
        _count(path)


def test_a_stale_cache_is_no_value_never_zero(tmp_path):
    path = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING")]}, age=timedelta(hours=30))
    with pytest.raises(OSError, match="stale|old"):
        _count(path)


def test_one_stale_repo_makes_the_whole_value_unknown(tmp_path):
    # A partial count would read as an improvement.
    path = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING")], "o/b": [_pr(2, "CONFLICTING")]})
    feed = json.loads(path.read_text())
    feed["repos"]["o/b"]["prs"]["at"] = MS(NOW - timedelta(days=3))
    path.write_text(json.dumps(feed))
    with pytest.raises(OSError, match="o/b"):
        _count(path)


def test_malformed_pr_rows_never_crash_and_count_as_unknown(tmp_path):
    path = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING"), "junk", None, {"number": 3}]})
    c = _count(path)
    assert (c["conflicting"], c["unknown"], c["open"]) == (1, 1, 2)


def test_a_mac_that_does_not_produce_the_feed_counts_zero(tmp_path):
    path = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING")]}, host="mac-mini-1")
    c = _count(path, here="macbook-pro-1")
    assert c["producer"] is False and c["conflicting"] == 0


def test_the_measure_is_registered_and_reads_the_feed(tmp_path, monkeypatch):
    path = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING"), _pr(2, "CONFLICTING"), _pr(3)]})
    monkeypatch.setattr(pm, "FEED_PATH", path)
    monkeypatch.setattr(pm, "_here", lambda: "mac-mini-1")
    monkeypatch.setattr(pm, "_now", lambda: NOW)
    assert pm.MEASURES["open-prs-conflicting"]() == 2.0


# ── the daily record ────────────────────────────────────────────────────────

def _record(tmp_path, feed, now=NOW, here="mac-mini-1"):
    return pm.record_conflicting(feed_path=feed, log=tmp_path / "log.jsonl", now=now, here=here)


def test_a_day_is_recorded_once_per_repo(tmp_path):
    feed = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING"), _pr(2)], "o/b": [_pr(3)]})
    _record(tmp_path, feed)
    _record(tmp_path, feed, now=NOW + timedelta(hours=3))  # same day again: nothing added
    rows = [json.loads(line) for line in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert sorted((r["day"], r["repo"], r["conflicting"], r["open"]) for r in rows) == \
        [("2026-12-10", "o/a", 1, 2), ("2026-12-10", "o/b", 0, 1)]


def test_the_record_says_which_way_it_moved(tmp_path):
    _record(tmp_path, _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING"), _pr(2, "CONFLICTING"), _pr(3)]}),
            now=NOW - timedelta(days=1))
    out = _record(tmp_path, _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING"), _pr(3)]}))
    assert out["today"] == {"conflicting": 1, "unknown": 0, "open": 2}
    assert out["previous"]["conflicting"] == 2 and out["previous_day"] == "2026-12-09"


def test_a_non_producer_mac_records_nothing(tmp_path):
    feed = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING")]})
    assert _record(tmp_path, feed, here="macbook-pro-1") is None
    assert not (tmp_path / "log.jsonl").exists()


def test_a_stale_cache_records_nothing_and_raises(tmp_path):
    feed = _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING")]}, age=timedelta(days=2))
    with pytest.raises(OSError):
        _record(tmp_path, feed)
    assert not (tmp_path / "log.jsonl").exists()


def test_a_corrupt_log_line_is_skipped_not_fatal(tmp_path):
    (tmp_path / "log.jsonl").write_text("{broken\n" + json.dumps({"day": "2026-12-09", "repo": "o/a", "conflicting": 4,
                                                                   "unknown": 0, "open": 9}) + "\n")
    out = _record(tmp_path, _feed(tmp_path, {"o/a": [_pr(1, "CONFLICTING")]}))
    assert out["previous"]["conflicting"] == 4


# ── the brief ───────────────────────────────────────────────────────────────

def _brief(conflicts):
    return mb.render({"conflicts": conflicts}, NOW)


def test_the_brief_shows_the_count_and_a_down_arrow_when_it_fell():
    text = _brief({"today": {"conflicting": 20, "unknown": 0, "open": 60},
                   "previous": {"conflicting": 24, "unknown": 0, "open": 60}, "previous_day": "2026-12-09"})
    line = next(l for l in text.splitlines() if "conflict with main" in l)
    assert "20 of 60" in line and "↓ 4" in line and "lower is better" in line


def test_the_brief_shows_an_up_arrow_when_it_rose_and_names_unknowns():
    text = _brief({"today": {"conflicting": 26, "unknown": 3, "open": 60},
                   "previous": {"conflicting": 24, "unknown": 0, "open": 60}, "previous_day": "2026-12-09"})
    line = next(l for l in text.splitlines() if "conflict with main" in l)
    assert "↑ 2" in line and "3 not yet checked" in line


def test_the_brief_with_no_earlier_day_shows_just_the_count():
    text = _brief({"today": {"conflicting": 5, "unknown": 0, "open": 9}, "previous": None, "previous_day": None})
    line = next(l for l in text.splitlines() if "conflict with main" in l)
    assert "5 of 9" in line and "↑" not in line and "↓" not in line


def test_no_conflict_data_means_no_line():
    assert "conflict with main" not in _brief(None)


def test_the_brief_reads_the_conflicts_source():
    assert "conflicts" in mb.default_sources(NOW)


def test_no_test_reaches_the_real_log_or_cache():
    real = Path.home() / ".claude" / "logs"
    assert real not in pm.CONFLICT_LOG.parents and real not in pm.FEED_PATH.parents
