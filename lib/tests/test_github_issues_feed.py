"""Tests for github_issues_feed module with caching and fallback logic."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

import github_issues_feed as gif

UTC = timezone.utc


@pytest.fixture
def now():
    """Fixed test time."""
    return datetime(2026, 12, 2, 10, 0, 0, tzinfo=UTC)


@pytest.fixture
def gh_feed_tmp(tmp_path, monkeypatch):
    """Redirect FEED_PATH and CACHE_DIR to tmp."""
    feed_path = tmp_path / "github-feed.json"
    cache_dir = tmp_path / "github-issues-fallback"
    monkeypatch.setattr(gif, "FEED_PATH", feed_path)
    monkeypatch.setattr(gif, "CACHE_DIR", cache_dir)
    return {"feed_path": feed_path, "cache_dir": cache_dir, "tmp": tmp_path}


def test_1_local_copy_reads_fresh_feed(gh_feed_tmp, now):
    """Test _local_copy reads a fresh feed."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 1, "state": "OPEN"}]},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    copy = gif._local_copy(now)
    assert not copy.missing
    assert not copy.stale
    assert copy.value["repos"]["G-Eskayo/marvin"] == [{"number": 1, "state": "OPEN"}]


def test_2_local_copy_missing(gh_feed_tmp, now):
    """Test _local_copy returns missing when file doesn't exist."""
    copy = gif._local_copy(now)
    assert copy.missing
    assert copy.stale


def test_3_remote_copy_success(now):
    """Test _remote_copy successfully reads from a remote Mac."""
    import stamped
    remote_data = {
        "host": "laptop",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 2, "state": "OPEN"}]},
    }

    def fake_ssh_run(*args, **kwargs):
        result = Mock()
        result.returncode = 0
        result.stdout = json.dumps(remote_data)
        return result

    copy = gif._remote_copy("laptop", now, ssh_run=fake_ssh_run)
    assert not copy.missing
    assert not copy.stale
    assert copy.value["repos"]["G-Eskayo/marvin"] == [{"number": 2, "state": "OPEN"}]


def test_4_remote_copy_ssh_timeout(now):
    """Test _remote_copy returns missing on SSH timeout."""
    def fake_ssh_run(*args, **kwargs):
        raise subprocess.TimeoutExpired("ssh", 10)

    copy = gif._remote_copy("laptop", now, ssh_run=fake_ssh_run)
    assert copy.missing
    assert copy.stale


def test_5_remote_copy_nonzero_exit(now):
    """Test _remote_copy returns missing on non-zero exit."""
    def fake_ssh_run(*args, **kwargs):
        result = Mock()
        result.returncode = 1
        result.stderr = "Connection refused"
        return result

    copy = gif._remote_copy("laptop", now, ssh_run=fake_ssh_run)
    assert copy.missing
    assert copy.stale


def test_6_remote_copy_bad_json(now):
    """Test _remote_copy returns missing on invalid JSON."""
    def fake_ssh_run(*args, **kwargs):
        result = Mock()
        result.returncode = 0
        result.stdout = "not valid json {"
        return result

    copy = gif._remote_copy("laptop", now, ssh_run=fake_ssh_run)
    assert copy.missing
    assert copy.stale


def test_7_cache_path(gh_feed_tmp):
    """Test _cache_path generates correct paths."""
    path = gif._cache_path("G-Eskayo/marvin")
    assert path == gh_feed_tmp["cache_dir"] / "G-Eskayo_marvin.json"

    path2 = gif._cache_path("my/project/name")
    assert path2 == gh_feed_tmp["cache_dir"] / "my_project_name.json"


def test_8_cache_put_and_get(gh_feed_tmp, now):
    """Test _cache_put writes and _cached_issues reads."""
    repo = "G-Eskayo/marvin"
    issues = [{"number": 1, "state": "OPEN"}, {"number": 2, "state": "CLOSED"}]

    gif._cache_put(repo, issues, now)
    cached = gif._cached_issues(repo, now)

    assert not cached.stale
    assert cached.value["issues"] == issues


def test_9_cached_issues_missing(gh_feed_tmp, now):
    """Test _cached_issues returns missing/stale when cache doesn't exist."""
    cached = gif._cached_issues("G-Eskayo/marvin", now)
    assert cached.missing
    assert cached.stale


def test_10_cached_issues_stale(gh_feed_tmp, now):
    """Test _cached_issues returns stale when cache is old."""
    repo = "G-Eskayo/marvin"
    old_time = now - timedelta(seconds=600)
    issues = [{"number": 1, "state": "OPEN"}]
    gif._cache_put(repo, issues, old_time)

    cached = gif._cached_issues(repo, now)
    assert cached.stale
    assert cached.value is not None


def test_11_best_copy_prefers_fresh_local(gh_feed_tmp, now):
    """Test _best_copy returns fresh local copy."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 1, "state": "OPEN"}]},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    best = gif._best_copy(now, remote_macs={})
    assert best.host == "mac-mini"
    assert not best.stale


def test_12_best_copy_tries_remote_when_local_stale(gh_feed_tmp, now):
    """Test _best_copy tries remote Macs when local is stale."""
    import stamped
    old_feed = {
        "host": "mac-mini",
        "generated_at": (now - timedelta(seconds=600)).isoformat(),
        "alive_at": (now - timedelta(seconds=600)).isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 1, "state": "OPEN"}]},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], old_feed, tolerance_s=300, now=now - timedelta(seconds=600))

    remote_data = {
        "host": "laptop",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 2, "state": "OPEN"}]},
    }

    def fake_ssh_run(*args, **kwargs):
        result = Mock()
        result.returncode = 0
        result.stdout = json.dumps(remote_data)
        return result

    remote_macs = {"laptop-id": {"host": "laptop", "label": "Laptop"}}
    best = gif._best_copy(now, remote_macs=remote_macs, ssh_run=fake_ssh_run)

    assert best.host == "laptop"
    assert not best.stale


def test_13_best_copy_falls_back_to_local_stale(gh_feed_tmp, now):
    """Test _best_copy returns local stale when remote fails."""
    import stamped
    old_feed = {
        "host": "mac-mini",
        "generated_at": (now - timedelta(seconds=600)).isoformat(),
        "alive_at": (now - timedelta(seconds=600)).isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 1, "state": "OPEN"}]},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], old_feed, tolerance_s=300, now=now - timedelta(seconds=600))

    def fake_ssh_run(*args, **kwargs):
        raise subprocess.TimeoutExpired("ssh", 10)

    remote_macs = {"laptop-id": {"host": "laptop", "label": "Laptop"}}
    best = gif._best_copy(now, remote_macs=remote_macs, ssh_run=fake_ssh_run)

    assert best.host == "mac-mini"
    assert best.stale


def test_14_open_issues_from_feed_fresh(gh_feed_tmp, now):
    """Test open_issues returns filtered issues from fresh feed."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {
            "G-Eskayo/marvin": [
                {"number": 1, "state": "OPEN", "title": "Issue 1"},
                {"number": 2, "state": "CLOSED", "title": "Issue 2"},
                {"number": 3, "state": "OPEN", "title": "Issue 3"},
            ]
        },
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, ssh_run=None)

    assert issues is not None
    assert len(issues) == 2
    assert issues[0]["number"] == 1
    assert issues[1]["number"] == 3


def test_15_open_issues_from_cache_when_feed_stale(gh_feed_tmp, now):
    """Test open_issues returns cached issues when feed is stale."""
    import stamped
    old_feed = {
        "host": "mac-mini",
        "generated_at": (now - timedelta(seconds=600)).isoformat(),
        "alive_at": (now - timedelta(seconds=600)).isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 99, "state": "OPEN"}]},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], old_feed, tolerance_s=300, now=now - timedelta(seconds=600))

    cached_issues = [{"number": 1, "state": "OPEN"}, {"number": 2, "state": "OPEN"}]
    gif._cache_put("G-Eskayo/marvin", cached_issues, now)

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, ssh_run=None)

    assert issues is not None
    assert len(issues) == 2
    assert issues[0]["number"] == 1


def test_16_open_issues_direct_query_on_fallback(gh_feed_tmp, now, capsys):
    """Test open_issues calls direct query when feed and cache are stale."""
    direct_issues = [{"number": 10, "state": "OPEN"}, {"number": 11, "state": "OPEN"}]

    def fake_direct(repo):
        return direct_issues

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, ssh_run=None, direct=fake_direct)

    assert issues is not None
    assert len(issues) == 2
    captured = capsys.readouterr()
    assert "[github-issues-feed] G-Eskayo/marvin: shared GitHub state stale or missing, reading directly" in captured.err


def test_17_open_issues_caches_direct_result(gh_feed_tmp, now):
    """Test open_issues caches the result from direct query."""
    direct_issues = [{"number": 10, "state": "OPEN"}]

    def fake_direct(repo):
        return direct_issues

    gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, ssh_run=None, direct=fake_direct)

    cached = gif._cached_issues("G-Eskayo/marvin", now)
    assert not cached.stale
    assert cached.value["issues"] == direct_issues


def test_18_open_issues_direct_failure_returns_none(gh_feed_tmp, now):
    """Test open_issues returns None when direct query fails."""
    def fake_direct(repo):
        return None

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, ssh_run=None, direct=fake_direct)

    assert issues is None


def test_19_open_issues_handles_none_remote_macs(gh_feed_tmp, now, monkeypatch):
    """Test open_issues handles None remote_macs by calling machine_profile.remote_macs."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 1, "state": "OPEN"}]},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    def fake_remote_macs():
        return {}

    import machine_profile
    monkeypatch.setattr(machine_profile, "remote_macs", fake_remote_macs)

    issues = gif.open_issues("G-Eskayo/marvin", now=now)
    assert issues is not None
    assert len(issues) == 1


def test_20_open_issues_multiple_repos(gh_feed_tmp, now):
    """Test open_issues works for multiple different repos."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {
            "G-Eskayo/marvin": [{"number": 1, "state": "OPEN"}],
            "G-Eskayo/seal": [{"number": 2, "state": "OPEN"}],
        },
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    marvin_issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={})
    seal_issues = gif.open_issues("G-Eskayo/seal", now=now, remote_macs={})

    assert marvin_issues[0]["number"] == 1
    assert seal_issues[0]["number"] == 2


def test_21_remote_copy_handles_non_object_json(now):
    """Test _remote_copy returns missing when JSON is a list (not object)."""
    def fake_ssh_run(*args, **kwargs):
        result = Mock()
        result.returncode = 0
        result.stdout = json.dumps([{"number": 1}])
        return result

    copy = gif._remote_copy("laptop", now, ssh_run=fake_ssh_run)
    assert copy.missing
    assert copy.stale


def test_22_open_issues_handles_non_object_feed(gh_feed_tmp, now):
    """Test open_issues gracefully handles non-object feed (list or string)."""
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    gh_feed_tmp["feed_path"].write_text(json.dumps([]))

    def fake_direct(repo):
        return [{"number": 1, "state": "OPEN"}]

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, direct=fake_direct)
    assert issues == [{"number": 1, "state": "OPEN"}]


def test_23_open_issues_handles_missing_repos_key(gh_feed_tmp, now):
    """Test open_issues handles feed with no 'repos' key."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    def fake_direct(repo):
        return [{"number": 1, "state": "OPEN"}]

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, direct=fake_direct)
    assert issues == [{"number": 1, "state": "OPEN"}]


def test_24_best_copy_caches_result(gh_feed_tmp, now):
    """Test _best_copy caches result to avoid repeated SSH calls."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": (now - timedelta(seconds=600)).isoformat(),
        "alive_at": (now - timedelta(seconds=600)).isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 1, "state": "OPEN"}]},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now - timedelta(seconds=600))

    remote_data = {
        "host": "laptop",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": [{"number": 2, "state": "OPEN"}]},
    }

    ssh_call_count = 0

    def fake_ssh_run(*args, **kwargs):
        nonlocal ssh_call_count
        ssh_call_count += 1
        result = Mock()
        result.returncode = 0
        result.stdout = json.dumps(remote_data)
        return result

    remote_macs = {"laptop-id": {"host": "laptop", "label": "Laptop"}}
    best1 = gif._best_copy(now, remote_macs=remote_macs, ssh_run=fake_ssh_run)
    best2 = gif._best_copy(now, remote_macs=remote_macs, ssh_run=fake_ssh_run)

    assert ssh_call_count == 1
    assert best1.host == "laptop"
    assert best2.host == "laptop"


def test_25_open_issues_handles_non_dict_repo_entry(gh_feed_tmp, now):
    """Test open_issues handles repos entry that isn't a list of dicts."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {"G-Eskayo/marvin": "not-a-list"},
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    def fake_direct(repo):
        return [{"number": 1, "state": "OPEN"}]

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={}, direct=fake_direct)
    assert issues == [{"number": 1, "state": "OPEN"}]


def test_26_open_issues_handles_non_dict_items_in_issues_list(gh_feed_tmp, now):
    """Test open_issues filters out non-dict items from issues list."""
    import stamped
    feed_data = {
        "host": "mac-mini",
        "generated_at": now.isoformat(),
        "alive_at": now.isoformat(),
        "tolerance_s": 300,
        "repos": {
            "G-Eskayo/marvin": [
                {"number": 1, "state": "OPEN"},
                "invalid-string",
                {"number": 2, "state": "OPEN"},
            ]
        },
    }
    gh_feed_tmp["feed_path"].parent.mkdir(parents=True, exist_ok=True)
    stamped.write(gh_feed_tmp["feed_path"], feed_data, tolerance_s=300, now=now)

    issues = gif.open_issues("G-Eskayo/marvin", now=now, remote_macs={})
    assert len(issues) == 2
    assert issues[0]["number"] == 1
    assert issues[1]["number"] == 2
