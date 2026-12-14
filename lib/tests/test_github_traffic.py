#!/usr/bin/env python3
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import github_traffic as gt


@pytest.fixture
def temp_logs(tmp_path, monkeypatch):
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir()
    monkeypatch.setattr(gt, "LOGS", logs_dir)
    monkeypatch.setattr(gt, "LEDGER_PATH", logs_dir / "github-traffic.jsonl")
    monkeypatch.setattr(gt, "STATE_PATH", logs_dir / "github-traffic-state.json")
    return logs_dir


@pytest.fixture
def temp_instance(tmp_path, monkeypatch):
    instance_dir = tmp_path / "instance"
    instance_dir.mkdir()
    monkeypatch.setenv("MARVIN_INSTANCE_DIR", str(instance_dir))
    return instance_dir


def test_load_config_missing(temp_instance):
    config = gt._load_config()
    assert config == {}


def test_load_config_with_traffic_config(temp_instance):
    config_dir = temp_instance / "config"
    config_dir.mkdir()
    traffic_config = {"repos": ["owner/repo1", "owner/repo2"], "launch_moments": []}
    (config_dir / "traffic.json").write_text(json.dumps(traffic_config))

    config = gt._load_config()
    assert config["repos"] == ["owner/repo1", "owner/repo2"]


def test_get_repos_empty(temp_instance):
    repos = gt._get_repos()
    assert repos == []


def test_get_repos_from_config(temp_instance):
    config_dir = temp_instance / "config"
    config_dir.mkdir()
    traffic_config = {"repos": ["owner/repo1", "owner/repo2"]}
    (config_dir / "traffic.json").write_text(json.dumps(traffic_config))

    repos = gt._get_repos()
    assert repos == ["owner/repo1", "owner/repo2"]


def test_classify_outcome():
    assert gt._classify_outcome(0, '{}') == "success"
    assert gt._classify_outcome(0, 'invalid json') == "non-json"
    assert gt._classify_outcome(75, '') == "deferred"
    # Exit code 1 with error JSON response
    assert gt._classify_outcome(1, json.dumps({"status": 403})) == "forbidden"
    assert gt._classify_outcome(1, json.dumps({"status": 404})) == "not-found"
    assert gt._classify_outcome(1, json.dumps({"status": 429})) == "rate-limited"
    assert gt._classify_outcome(1, 'invalid json') == "error-1"
    assert gt._classify_outcome(500, '') == "error-500"


NOW = datetime(2026, 1, 15, 2, 15, 0, tzinfo=timezone.utc)  # the job's 02:15 UTC run


def _bucket(day, count, uniques):
    return {"timestamp": f"2026-01-{day:02d}T00:00:00Z", "count": count, "uniques": uniques}


def _gh(views=None, clones=None, referrers=None, paths=None, repo=None, fail=None):
    """A fake _run_gh. `fail` maps an endpoint to (code, body)."""
    answers = {
        "traffic/views": views if views is not None else {"count": 0, "uniques": 0, "data": []},
        "traffic/clones": clones if clones is not None else {"count": 0, "uniques": 0, "data": []},
        "traffic/popular/referrers": referrers if referrers is not None else [],
        "traffic/popular/paths": paths if paths is not None else [],
        "": repo if repo is not None else {"stargazers_count": 7},
    }
    def run(_repo, path):
        if fail and path in fail:
            return fail[path]
        return 0, json.dumps(answers[path])
    return run


def _by_date(result):
    return {e["date"]: e for e in result["entries"]}


def test_every_complete_day_github_returns_is_recorded_not_just_today():
    """GitHub returns 14 daily buckets: all complete days are kept (the backfill), with their own daily numbers."""
    views = {"count": 1400, "uniques": 500, "data": [_bucket(d, 90 + d, 40 + d) for d in range(2, 16)]}
    clones = {"count": 140, "uniques": 50, "data": [_bucket(d, d, 1) for d in range(2, 16)]}
    with patch("github_traffic._run_gh", side_effect=_gh(views=views, clones=clones)):
        r = gt.fetch_repo_traffic("owner/repo", "device1", NOW)
    days = _by_date(r)
    assert sorted(days) == [f"2026-01-{d:02d}" for d in range(2, 15)]
    assert days["2026-01-14"]["views"] == {"count": 104, "uniques": 54, "status": "success"}
    assert days["2026-01-02"]["clones"] == {"count": 2, "uniques": 1, "status": "success"}
    assert all(e["device"] == "device1" and e["repo"] == "owner/repo" for e in r["entries"])
    assert r["problems"] == []


def test_todays_partial_bucket_is_never_recorded():
    """At 02:15 today's bucket holds ~2 hours: recording it as the day's traffic was the review's bug."""
    views = {"data": [_bucket(14, 300, 90), _bucket(15, 12, 3)]}
    with patch("github_traffic._run_gh", side_effect=_gh(views=views)):
        r = gt.fetch_repo_traffic("owner/repo", "device1", NOW)
    assert "2026-01-15" not in _by_date(r)
    assert _by_date(r)["2026-01-14"]["views"]["count"] == 300


def test_a_day_with_no_bucket_is_a_gap_not_zero():
    views = {"data": [_bucket(12, 30, 9)]}
    with patch("github_traffic._run_gh", side_effect=_gh(views=views)):
        r = gt.fetch_repo_traffic("owner/repo", "device1", NOW)
    days = _by_date(r)
    assert "2026-01-13" not in days
    assert "views" not in days["2026-01-14"], "yesterday exists only to hold the snapshot; its views are unknown"
    assert all(e.get("views", {}).get("count") != 0 for e in r["entries"])


def test_snapshot_fields_go_on_the_last_complete_day():
    with patch("github_traffic._run_gh", side_effect=_gh(referrers=[{"referrer": "news.ycombinator.com", "count": 5, "uniques": 4}],
                                                          paths=[{"path": "/x", "count": 1, "uniques": 1}],
                                                          repo={"stargazers_count": 1000})):
        r = gt.fetch_repo_traffic("owner/repo", "device1", NOW)
    y = _by_date(r)["2026-01-14"]
    assert y["referrers"] == {"data": [{"referrer": "news.ycombinator.com", "count": 5, "uniques": 4}], "status": "success"}
    assert y["paths"]["status"] == "success"
    assert y["stargazers_count"] == 1000
    assert y["at"] == NOW.isoformat()


def test_no_push_access_is_a_problem_not_a_success():
    """403 on the traffic endpoints is exactly what the Accounts check exists to catch."""
    forbidden = (1, json.dumps({"status": 403, "message": "Must have push access to repository"}))
    fail = {"traffic/views": forbidden, "traffic/clones": forbidden, "traffic/popular/referrers": forbidden,
            "traffic/popular/paths": forbidden}
    with patch("github_traffic._run_gh", side_effect=_gh(fail=fail)):
        r = gt.fetch_repo_traffic("owner/repo", "device1", NOW)
    assert r["problems"] == ["views: forbidden", "clones: forbidden", "referrers: forbidden", "paths: forbidden"]
    assert all("views" not in e and "clones" not in e for e in r["entries"])


def test_malformed_traffic_json_is_a_problem():
    with patch("github_traffic._run_gh", side_effect=_gh(fail={"traffic/views": (0, "<html>")})):
        r = gt.fetch_repo_traffic("owner/repo", "device1", NOW)
    assert r["problems"] == ["views: non-json"]


@pytest.mark.parametrize("bad", [[1, 2], {"data": "nope"}, {"data": [None, {"timestamp": 5}, {"count": 3}]}])
def test_odd_shapes_from_github_never_crash(bad):
    with patch("github_traffic._run_gh", side_effect=_gh(views=bad)):
        r = gt.fetch_repo_traffic("owner/repo", "device1", NOW)
    assert "2026-01-14" in _by_date(r)


def test_append_entries_new_ledger(temp_logs):
    entries = [
        {"device": "device1", "repo": "repo1", "date": "2026-01-15", "views": {"count": 100}},
        {"device": "device1", "repo": "repo2", "date": "2026-01-15", "views": {"count": 50}},
    ]

    gt.append_entries(entries)

    assert temp_logs.joinpath("github-traffic.jsonl").exists()
    lines = temp_logs.joinpath("github-traffic.jsonl").read_text().strip().split("\n")
    assert len(lines) == 2


def test_append_entries_idempotent_overwrite(temp_logs):
    # First write
    entries1 = [
        {"device": "device1", "repo": "repo1", "date": "2026-01-15", "views": {"count": 100}},
    ]
    gt.append_entries(entries1)

    # Second write, same day, same repo (should overwrite)
    entries2 = [
        {"device": "device1", "repo": "repo1", "date": "2026-01-15", "views": {"count": 200}},
    ]
    gt.append_entries(entries2)

    lines = temp_logs.joinpath("github-traffic.jsonl").read_text().strip().split("\n")
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["views"]["count"] == 200


def test_read_ledger_empty(temp_logs):
    entries = gt._read_ledger()
    assert entries == []


def test_read_ledger_with_entries(temp_logs):
    entries = [
        {"device": "device1", "repo": "repo1", "date": "2026-01-15", "views": {"count": 100}},
        {"device": "device1", "repo": "repo2", "date": "2026-01-15", "views": {"count": 50}},
    ]
    gt.append_entries(entries)

    read_entries = gt._read_ledger()
    assert len(read_entries) == 2
    assert read_entries[0]["views"]["count"] == 100


def test_report_empty(temp_logs, temp_instance):
    report = gt.report()
    assert "generated_at" in report
    assert report["repos"] == {}
    assert report["launch_moments"] == []


def test_report_with_data(temp_logs, temp_instance):
    entries = [
        {
            "device": "device1",
            "repo": "owner/repo1",
            "date": "2026-01-15",
            "views": {"status": "success", "count": 100, "uniques": 50},
            "clones": {"status": "success", "count": 10, "uniques": 5},
            "stargazers_count": 1000,
        },
        {
            "device": "device1",
            "repo": "owner/repo1",
            "date": "2026-01-16",
            "views": {"status": "success", "count": 150, "uniques": 75},
            "clones": {"status": "success", "count": 15, "uniques": 8},
            "stargazers_count": 1050,
        },
    ]
    gt.append_entries(entries)

    report = gt.report()
    assert "owner/repo1" in report["repos"]
    assert len(report["repos"]["owner/repo1"]["time_series"]) == 2
    assert report["repos"]["owner/repo1"]["time_series"][0]["views_count"] == 100
    assert report["repos"]["owner/repo1"]["time_series"][1]["views_count"] == 150


def test_report_with_launch_moments(temp_logs, temp_instance):
    config_dir = temp_instance / "config"
    config_dir.mkdir()
    launch_moments = [
        {"date": "2026-01-15", "event": "major launch"},
    ]
    traffic_config = {"repos": [], "launch_moments": launch_moments}
    (config_dir / "traffic.json").write_text(json.dumps(traffic_config))

    report = gt.report()
    assert report["launch_moments"] == launch_moments


def _config(temp_instance, repos):
    (temp_instance / "config").mkdir(exist_ok=True)
    (temp_instance / "config" / "traffic.json").write_text(json.dumps({"repos": repos}))


def _day(repo, date="2026-01-14"):
    return {"device": "d", "repo": repo, "date": date, "views": {"status": "success", "count": 1, "uniques": 1}}


def test_run_daily_traffic_partial_failure(temp_logs, temp_instance):
    _config(temp_instance, ["owner/repo1", "owner/repo2"])
    def fetch(repo, device, now):
        if repo == "owner/repo1":
            return {"entries": [_day(repo)], "problems": []}
        raise ValueError("network error")
    with patch("github_traffic.fetch_repo_traffic", side_effect=fetch):
        gt.run_daily_traffic()
    state = json.loads(gt.STATE_PATH.read_text())
    assert (state["status"], state["entries_recorded"], state["failed_repos"]) == ("partial", 1, 1)
    assert state["failed_details"] == [{"repo": "owner/repo2", "error": "network error"}]


def test_run_daily_traffic_all_failures(temp_logs, temp_instance):
    _config(temp_instance, ["owner/repo1"])
    with patch("github_traffic.fetch_repo_traffic", side_effect=ValueError("network error")):
        gt.run_daily_traffic()
    state = json.loads(gt.STATE_PATH.read_text())
    assert (state["status"], state["entries_recorded"], state["failed_repos"]) == ("failed", 0, 1)


def test_a_repo_without_push_access_fails_the_run(temp_logs, temp_instance):
    """Every endpoint 403: the snapshot-only rows must not make the run look like a success."""
    _config(temp_instance, ["owner/repo1"])
    result = {"entries": [{"device": "d", "repo": "owner/repo1", "date": "2026-01-14", "stargazers_count": 3}],
              "problems": ["views: forbidden", "clones: forbidden"]}
    with patch("github_traffic.fetch_repo_traffic", return_value=result):
        gt.run_daily_traffic()
    state = json.loads(gt.STATE_PATH.read_text())
    assert state["status"] == "failed"
    assert state["entries_recorded"] == 0
    assert state["failed_details"] == [{"repo": "owner/repo1", "error": "views: forbidden, clones: forbidden"}]


def test_one_repo_forbidden_and_one_fine_is_partial(temp_logs, temp_instance):
    _config(temp_instance, ["owner/ok", "owner/locked"])
    def fetch(repo, device, now):
        if repo == "owner/ok":
            return {"entries": [_day(repo)], "problems": []}
        return {"entries": [], "problems": ["views: forbidden", "clones: forbidden"]}
    with patch("github_traffic.fetch_repo_traffic", side_effect=fetch):
        gt.run_daily_traffic()
    state = json.loads(gt.STATE_PATH.read_text())
    assert (state["status"], state["entries_recorded"], state["failed_repos"]) == ("partial", 1, 1)


def test_a_later_run_never_downgrades_a_recorded_day(temp_logs):
    """Day-by-day merge: a newer fetch adds fields and better data, but a failed or missing endpoint keeps the old."""
    gt.append_entries([{"device": "d", "repo": "r", "date": "2026-01-14",
                        "views": {"status": "success", "count": 9, "uniques": 2}, "stargazers_count": 5}])
    gt.append_entries([{"device": "d", "repo": "r", "date": "2026-01-14", "views": {"status": "forbidden"}},
                       {"device": "d", "repo": "r", "date": "2026-01-14", "clones": {"status": "success", "count": 1, "uniques": 1}}])
    [e] = gt._read_ledger()
    assert e["views"] == {"status": "success", "count": 9, "uniques": 2}
    assert e["clones"]["count"] == 1
    assert e["stargazers_count"] == 5
    gt.append_entries([{"device": "d", "repo": "r", "date": "2026-01-14", "views": {"status": "success", "count": 11, "uniques": 3}}])
    assert gt._read_ledger()[0]["views"]["count"] == 11


def test_report_shows_only_successful_numbers(temp_logs, temp_instance):
    gt.append_entries([
        {"device": "d", "repo": "r", "date": "2026-01-13", "views": {"status": "success", "count": 4, "uniques": 2},
         "clones": {"status": "success", "count": 3, "uniques": 1}},
        {"device": "d", "repo": "r", "date": "2026-01-14", "views": {"status": "forbidden"}, "clones": {"status": "non-json"}},
    ])
    ts = gt.report(NOW)["repos"]["r"]["time_series"]
    assert ts[0] == {"date": "2026-01-13", "views_count": 4, "views_uniques": 2, "clones_count": 3, "clones_uniques": 1,
                     "stargazers_count": None}
    assert [ts[1][k] for k in ("views_count", "views_uniques", "clones_count", "clones_uniques")] == [None] * 4
