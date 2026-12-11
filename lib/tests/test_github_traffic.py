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


def test_extract_daily_data():
    data_array = [
        {"timestamp": "2026-01-15T00:00:00Z", "count": 100, "uniques": 50},
        {"timestamp": "2026-01-16T00:00:00Z", "count": 50, "uniques": 25},
    ]
    # Extract for 2026-01-15
    result = gt._extract_daily_data(data_array, "2026-01-15")
    assert result == {"timestamp": "2026-01-15T00:00:00Z", "count": 100, "uniques": 50}

    # Extract for a date not in the data
    result = gt._extract_daily_data(data_array, "2026-01-20")
    assert result is None

    # Empty data array
    result = gt._extract_daily_data([], "2026-01-15")
    assert result is None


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


def test_fetch_repo_traffic_success():
    now = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)

    # GitHub returns rolling 14-day totals in count/uniques, with daily breakdown in data
    views_data = {
        "count": 1400,  # 14-day rolling total (not what we store)
        "uniques": 500,
        "data": [
            {"timestamp": "2026-01-02T00:00:00Z", "count": 95, "uniques": 40},
            {"timestamp": "2026-01-15T00:00:00Z", "count": 100, "uniques": 50},  # today's data
        ]
    }
    clones_data = {
        "count": 140,
        "uniques": 50,
        "data": [
            {"timestamp": "2026-01-02T00:00:00Z", "count": 9, "uniques": 4},
            {"timestamp": "2026-01-15T00:00:00Z", "count": 10, "uniques": 5},  # today's data
        ]
    }
    referrers_data = [{"referrer": "github.com", "count": 50, "uniques": 25}]
    paths_data = [{"path": "/readme", "count": 100, "uniques": 50}]
    repo_data = {"stargazers_count": 1000}

    with patch("github_traffic._run_gh") as mock_run_gh:
        def side_effect(repo, path):
            if path == "traffic/views":
                return 0, json.dumps(views_data)
            elif path == "traffic/clones":
                return 0, json.dumps(clones_data)
            elif path == "traffic/popular/referrers":
                return 0, json.dumps(referrers_data)
            elif path == "traffic/popular/paths":
                return 0, json.dumps(paths_data)
            elif path == "":
                return 0, json.dumps(repo_data)
            return 404, ""

        mock_run_gh.side_effect = side_effect

        entry = gt.fetch_repo_traffic("owner/repo", "device1", now)

        assert entry["device"] == "device1"
        assert entry["repo"] == "owner/repo"
        assert entry["date"] == "2026-01-15"
        assert entry["views"]["status"] == "success"
        # Extract daily value, not rolling total
        assert entry["views"]["count"] == 100
        assert entry["views"]["uniques"] == 50
        assert entry["clones"]["status"] == "success"
        assert entry["clones"]["count"] == 10
        assert entry["clones"]["uniques"] == 5
        assert entry["stargazers_count"] == 1000


def test_fetch_repo_traffic_forbidden():
    now = datetime(2026, 1, 15, 12, 0, 0, tzinfo=timezone.utc)

    # gh api exits 1 on HTTP errors, with error details in JSON
    error_response = json.dumps({"status": 403, "message": "Forbidden"})

    with patch("github_traffic._run_gh") as mock_run_gh:
        mock_run_gh.return_value = (1, error_response)

        entry = gt.fetch_repo_traffic("owner/repo", "device1", now)

        assert entry["views"]["status"] == "forbidden"
        assert entry["clones"]["status"] == "forbidden"
        assert entry["referrers"]["status"] == "forbidden"
        assert entry["paths"]["status"] == "forbidden"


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


def test_run_daily_traffic_partial_failure(temp_logs, temp_instance):
    config_dir = temp_instance / "config"
    config_dir.mkdir()
    traffic_config = {"repos": ["owner/repo1", "owner/repo2"]}
    (config_dir / "traffic.json").write_text(json.dumps(traffic_config))

    with patch("github_traffic.fetch_repo_traffic") as mock_fetch:
        # First repo succeeds, second raises exception
        def side_effect(repo, device, now):
            if repo == "owner/repo1":
                return {"device": device, "repo": repo, "date": now.strftime("%Y-%m-%d"), "views": {"status": "success", "count": 100}}
            else:
                raise ValueError("network error")

        mock_fetch.side_effect = side_effect

        gt.run_daily_traffic()

        # State file should indicate partial success
        state_data = json.loads(gt.STATE_PATH.read_text())
        assert state_data["status"] == "partial"
        assert state_data["entries_recorded"] == 1
        assert state_data["failed_repos"] == 1


def test_run_daily_traffic_all_failures(temp_logs, temp_instance):
    config_dir = temp_instance / "config"
    config_dir.mkdir()
    traffic_config = {"repos": ["owner/repo1"]}
    (config_dir / "traffic.json").write_text(json.dumps(traffic_config))

    with patch("github_traffic.fetch_repo_traffic") as mock_fetch:
        mock_fetch.side_effect = ValueError("network error")

        gt.run_daily_traffic()

        # State file should indicate failure
        state_data = json.loads(gt.STATE_PATH.read_text())
        assert state_data["status"] == "failed"
        assert state_data["entries_recorded"] == 0
        assert state_data["failed_repos"] == 1
