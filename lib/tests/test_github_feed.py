#!/usr/bin/env python3
"""Tests for github_feed.py: feed reading, coalescing, and fallback behavior."""
import json
import tempfile
import time
from pathlib import Path
from unittest import mock

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import github_feed


def test_feed_status_missing():
    """Feed status when file is missing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            status = github_feed.feed_status()
            assert status["available"] is False
            assert "reason" in status


def test_feed_status_valid():
    """Feed status when file exists and is valid."""
    feed_data = {
        "version": 1,
        "host": "mac-mini-1",
        "hardware_uuid": "abc-123",
        "generated_at": "2026-11-10T12:00:00Z",
        "alive_at": int(time.time() * 1000),
        "tolerance_s": 1200,
        "repos": {"G-Eskayo/marvin": {"prs": {"at": int(time.time() * 1000), "value": []}}}
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        feed_path.write_text(json.dumps(feed_data))
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            status = github_feed.feed_status()
            assert status["available"] is True
            assert status["host"] == "mac-mini-1"
            assert status["hardware_uuid"] == "abc-123"


def test_read_feed_empty():
    """Read feed returns empty structure when file is missing."""
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            feed = github_feed.read_feed()
            assert feed["version"] == 1
            assert feed["repos"] == {}


def test_read_feed_valid():
    """Read feed returns parsed data when file exists."""
    feed_data = {
        "version": 1,
        "host": "mac-mini-1",
        "repos": {"G-Eskayo/marvin": {"prs": {"at": int(time.time() * 1000), "value": [{"number": 1, "title": "Test"}]}}}
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        feed_path.write_text(json.dumps(feed_data))
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            feed = github_feed.read_feed()
            assert feed["host"] == "mac-mini-1"
            assert "G-Eskayo/marvin" in feed["repos"]


def test_open_issues_from_feed():
    """Open issues are read from the feed when available and fresh."""
    issues = [
        {"number": 1, "title": "Issue 1", "labels": [], "state": "OPEN"},
        {"number": 2, "title": "Issue 2", "labels": [], "state": "OPEN"}
    ]
    now_ms = int(time.time() * 1000)
    feed_data = {
        "version": 1,
        "host": "mac-mini-1",
        "generated_at": now_ms,
        "alive_at": now_ms,
        "tolerance_s": 1200,
        "repos": {"G-Eskayo/marvin": {"issues": {"at": now_ms, "value": issues}}}
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        feed_path.write_text(json.dumps(feed_data))
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            result = github_feed.open_issues("G-Eskayo/marvin")
            assert len(result) == 2
            assert result[0]["number"] == 1


def test_open_issues_none_when_feed_stale():
    """Open issues returns None when feed is stale (exceeds tolerance_s)."""
    # Feed from 30 minutes ago (1800 seconds), with tolerance of 1200 seconds
    old_time_ms = int((time.time() - 1800) * 1000)
    feed_data = {
        "version": 1,
        "host": "mac-mini-1",
        "generated_at": old_time_ms,
        "alive_at": old_time_ms,
        "tolerance_s": 1200,
        "repos": {"G-Eskayo/marvin": {"issues": {"at": old_time_ms, "value": []}}}
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        feed_path.write_text(json.dumps(feed_data))
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            result = github_feed.open_issues("G-Eskayo/marvin")
            # Stale feed should return None, forcing fallback to direct gh call
            assert result is None


def test_open_issues_empty_when_no_feed():
    """Open issues returns None when feed is not available."""
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            result = github_feed.open_issues("G-Eskayo/marvin")
            assert result is None


def test_open_issues_none_when_repo_not_in_feed():
    """Open issues returns None when repo is not in the feed."""
    now_ms = int(time.time() * 1000)
    feed_data = {
        "version": 1,
        "host": "mac-mini-1",
        "generated_at": now_ms,
        "alive_at": now_ms,
        "tolerance_s": 1200,
        "repos": {"other-repo/marvin": {"issues": {"at": now_ms, "value": []}}}
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        feed_path.write_text(json.dumps(feed_data))
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            result = github_feed.open_issues("G-Eskayo/marvin")
            assert result is None


def test_open_issues_does_not_return_prs_as_issues():
    """Bug fix: open_issues() should not return PRs when only 'prs' field exists (old format).
    It should only return issues from the 'issues' field."""
    prs = [{"number": 1, "title": "PR 1", "isDraft": False}]
    now_ms = int(time.time() * 1000)
    # Old/wrong feed format that stores issues under "prs"
    bad_feed_data = {
        "version": 1,
        "host": "mac-mini-1",
        "generated_at": now_ms,
        "alive_at": now_ms,
        "tolerance_s": 1200,
        "repos": {"G-Eskayo/marvin": {"prs": {"at": now_ms, "value": prs}}}
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        feed_path.write_text(json.dumps(bad_feed_data))
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            result = github_feed.open_issues("G-Eskayo/marvin")
            # Should return None, not the PRs from "prs" field
            assert result is None


def test_feed_age():
    """Feed age is calculated from alive_at or generated_at."""
    now_ms = int(time.time() * 1000)
    old_time_ms = now_ms - 300_000  # 5 minutes ago
    feed_data = {
        "version": 1,
        "host": "mac-mini-1",
        "generated_at": old_time_ms,
        "alive_at": old_time_ms,
        "tolerance_s": 1200,
        "repos": {}
    }
    with tempfile.TemporaryDirectory() as tmpdir:
        feed_path = Path(tmpdir) / "github-feed.json"
        feed_path.write_text(json.dumps(feed_data))
        with mock.patch.object(github_feed, "FEED_PATH", feed_path):
            age = github_feed.feed_age()
            assert age is not None
            # Age should be approximately 5 minutes (300 seconds)
            assert 290 < age < 310
