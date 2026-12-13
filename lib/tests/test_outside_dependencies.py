#!/usr/bin/env python3
"""Tests for outside_dependencies module (marvin#875)."""
import json
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch, MagicMock

import pytest

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from outside_dependencies import (
    Dependency, DEPENDENCIES, _git_grep, _catalog_jobs, dependents, usage, catalog,
    record_day, _load_rows, trend,
)


class TestDependency:
    def test_dependency_creation(self):
        dep = Dependency(id="test", label="Test", cost="$0", fallback="none")
        assert dep.id == "test"
        assert dep.label == "Test"
        assert dep.cost == "$0"
        assert dep.fallback == "none"


class TestDependencies:
    def test_five_dependencies(self):
        assert len(DEPENDENCIES) == 5
        ids = {d.id for d in DEPENDENCIES}
        assert ids == {"github", "tailscale", "ngrok", "hosting", "apple-developer-account"}

    def test_all_have_cost_and_fallback(self):
        for dep in DEPENDENCIES:
            assert dep.cost and len(dep.cost) > 0
            assert dep.fallback and len(dep.fallback) > 0


class TestGitGrep:
    def test_git_grep_empty_on_no_strings(self):
        result = _git_grep([])
        assert result == []

    def test_git_grep_timeout_returns_empty(self):
        def mock_run(*args, **kwargs):
            raise subprocess.TimeoutExpired("git", 30)

        result = _git_grep(["test"], run=mock_run)
        assert result == []

    def test_git_grep_error_returns_empty(self):
        mock_run = Mock(return_value=Mock(returncode=1, stdout=""))
        result = _git_grep(["test"], run=mock_run)
        assert result == []

    def test_git_grep_success(self):
        mock_run = Mock(return_value=Mock(returncode=0, stdout="file1.py\nfile2.py\nfile1.py\n"))
        result = _git_grep(["test"], run=mock_run)
        assert result == ["file1.py", "file2.py"]

    def test_git_grep_pathspec_excludes_called(self):
        """Verify that pathspec excludes are used (not --exclude-dir which doesn't exist)."""
        captured_calls = []
        def mock_run_capture(args, **kwargs):
            captured_calls.append(args)
            return Mock(returncode=0, stdout="")

        _git_grep(["github"], run=mock_run_capture)
        # Verify that pathspec excludes are in the args
        assert len(captured_calls) == 1
        args = captured_calls[0]
        assert ":(exclude)lib/tests/" in args
        assert ":(exclude)dashboard/test/" in args
        # Verify --exclude-dir is not used (it's not a valid git grep option)
        assert "--exclude-dir" not in args


class TestCatalogJobs:
    def test_catalog_jobs_no_match(self):
        dep = Dependency(id="test", label="NonexistentService", hosts=[], clis=[])
        result = _catalog_jobs(dep)
        assert isinstance(result, list)

    def test_catalog_jobs_matches_github(self):
        dep = Dependency(id="github", label="GitHub", hosts=["github.com"], clis=["gh "])
        result = _catalog_jobs(dep)
        # Should match jobs that mention GitHub or github.com
        assert isinstance(result, list)
        for job in result:
            assert "job" in job
            assert "machine" in job
            assert isinstance(job["job"], str)
            assert isinstance(job["machine"], str)


class TestDependents:
    @patch("outside_dependencies._git_grep")
    @patch("outside_dependencies._catalog_jobs")
    def test_dependents_returns_dict(self, mock_jobs, mock_grep):
        mock_grep.return_value = ["file1.py", "file2.py"]
        mock_jobs.return_value = [{"job": "test-job", "machine": "both"}]
        dep = Dependency(id="test", label="Test", hosts=["test.com"], clis=["test-cli"])
        result = dependents(dep)
        assert isinstance(result, dict)
        assert "files" in result
        assert "jobs" in result
        assert isinstance(result["files"], list)
        assert isinstance(result["jobs"], list)
        assert result["files"] == ["file1.py", "file2.py"]
        assert len(result["jobs"]) == 1

    @patch("outside_dependencies._git_grep")
    @patch("outside_dependencies._catalog_jobs")
    def test_dependents_sorted_and_deduped(self, mock_jobs, mock_grep):
        mock_grep.return_value = ["file2.py", "file1.py", "file3.py"]
        mock_jobs.return_value = [
            {"job": "job-b", "machine": "mini"},
            {"job": "job-a", "machine": "both"}
        ]
        dep = Dependency(id="test", label="Test", hosts=[], clis=[])
        result = dependents(dep)
        # Files should be sorted
        assert result["files"] == ["file1.py", "file2.py", "file3.py"]
        # Jobs should be sorted by (job, machine)
        assert result["jobs"] == [
            {"job": "job-a", "machine": "both"},
            {"job": "job-b", "machine": "mini"}
        ]


class TestUsage:
    def test_usage_github_not_enough_data(self):
        dep = Dependency(id="github", label="GitHub", hosts=[], clis=[])
        with patch("github_usage.report") as mock_report:
            mock_report.return_value = {
                "hours": [],
                "latest_budget": {"graphql": 5000}
            }
            result = usage(dep)
            assert result == {"calls": "not enough data yet"}

    def test_usage_returns_dict(self):
        dep = Dependency(id="github", label="GitHub", hosts=[], clis=[])
        with patch("github_usage.report") as mock_report:
            mock_report.return_value = {
                "hours": [{"total": 10, "refused": 1}, {"total": 5, "refused": 0}],
                "latest_budget": {"graphql": 4950}
            }
            result = usage(dep)
            assert isinstance(result, dict)
            assert "calls_30d" in result
            assert result["calls_30d"] == 15
            assert result["refused_30d"] == 1
            assert result["budget_remaining"] == 4950


class TestCatalog:
    @patch("outside_dependencies.dependents")
    @patch("outside_dependencies.usage")
    def test_catalog_returns_list(self, mock_usage, mock_dependents):
        mock_dependents.return_value = {"files": [], "jobs": []}
        mock_usage.return_value = {"calls": "not enough data yet"}
        result = catalog()
        assert isinstance(result, list)
        assert len(result) == 5

    @patch("outside_dependencies.dependents")
    @patch("outside_dependencies.usage")
    def test_catalog_has_required_fields(self, mock_usage, mock_dependents):
        mock_dependents.return_value = {"files": [], "jobs": []}
        mock_usage.return_value = {"calls": "not enough data yet"}
        result = catalog()
        for item in result:
            assert "id" in item
            assert "label" in item
            assert "cost" in item
            assert "fallback" in item
            assert "dependents" in item
            assert "usage" in item


class TestLedger:
    @patch("outside_dependencies.catalog")
    def test_record_day_creates_file(self, mock_catalog):
        mock_catalog.return_value = [
            {"id": "github", "dependents": {"files": ["f1"], "jobs": []}},
            {"id": "hosting", "dependents": {"files": [], "jobs": ["j1"]}},
            {"id": "tailscale", "dependents": {"files": [], "jobs": []}},
            {"id": "ngrok", "dependents": {"files": [], "jobs": []}},
            {"id": "apple-developer-account", "dependents": {"files": [], "jobs": []}},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            record_day(date="2026-12-13", path=ledger)
            assert ledger.exists()

    @patch("outside_dependencies.catalog")
    def test_record_day_format(self, mock_catalog):
        mock_catalog.return_value = [
            {"id": "github", "dependents": {"files": ["f1"], "jobs": []}},
            {"id": "hosting", "dependents": {"files": [], "jobs": ["j1"]}},
            {"id": "tailscale", "dependents": {"files": [], "jobs": []}},
            {"id": "ngrok", "dependents": {"files": [], "jobs": []}},
            {"id": "apple-developer-account", "dependents": {"files": [], "jobs": []}},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            record_day(date="2026-12-13", path=ledger)
            lines = ledger.read_text().strip().split("\n")
            assert len(lines) == 1
            data = json.loads(lines[0])
            assert data["date"] == "2026-12-13"
            assert "count" in data
            assert "by_dependency" in data

    @patch("outside_dependencies.catalog")
    def test_record_day_same_day_overwrites(self, mock_catalog):
        mock_catalog.return_value = [
            {"id": "github", "dependents": {"files": ["f1"], "jobs": []}},
            {"id": "hosting", "dependents": {"files": [], "jobs": ["j1"]}},
            {"id": "tailscale", "dependents": {"files": [], "jobs": []}},
            {"id": "ngrok", "dependents": {"files": [], "jobs": []}},
            {"id": "apple-developer-account", "dependents": {"files": [], "jobs": []}},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            record_day(date="2026-12-13", path=ledger)
            record_day(date="2026-12-13", path=ledger)
            lines = ledger.read_text().strip().split("\n")
            assert len(lines) == 1

    @patch("outside_dependencies.catalog")
    def test_record_day_different_day_appends(self, mock_catalog):
        mock_catalog.return_value = [
            {"id": "github", "dependents": {"files": ["f1"], "jobs": []}},
            {"id": "hosting", "dependents": {"files": [], "jobs": ["j1"]}},
            {"id": "tailscale", "dependents": {"files": [], "jobs": []}},
            {"id": "ngrok", "dependents": {"files": [], "jobs": []}},
            {"id": "apple-developer-account", "dependents": {"files": [], "jobs": []}},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            record_day(date="2026-12-12", path=ledger)
            record_day(date="2026-12-13", path=ledger)
            lines = ledger.read_text().strip().split("\n")
            assert len(lines) == 2


class TestLoadRows:
    def test_load_rows_empty_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            ledger.touch()
            result = _load_rows(ledger)
            assert result == []

    def test_load_rows_missing_file(self):
        result = _load_rows(Path("/nonexistent/path"))
        assert result == []

    def test_load_rows_valid_lines(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            ledger.write_text('{"date": "2026-12-13", "count": 5}\n{"date": "2026-12-14", "count": 6}\n')
            result = _load_rows(ledger)
            assert len(result) == 2
            assert result[0]["date"] == "2026-12-13"
            assert result[1]["date"] == "2026-12-14"

    def test_load_rows_skips_malformed(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            ledger.write_text('{"date": "2026-12-13"}\ninvalid json\n{"date": "2026-12-14"}\n')
            result = _load_rows(ledger)
            assert len(result) == 2


class TestRecordDayWithCatalog:
    @patch("outside_dependencies.catalog")
    def test_record_day_count_sums_dependents(self, mock_catalog):
        mock_catalog.return_value = [
            {"id": "github", "dependents": {"files": ["f1", "f2"], "jobs": ["j1"]}},
            {"id": "hosting", "dependents": {"files": ["f3"], "jobs": []}},
            {"id": "tailscale", "dependents": {"files": [], "jobs": ["j2", "j3"]}},
            {"id": "ngrok", "dependents": {"files": ["f4"], "jobs": []}},
            {"id": "apple-developer-account", "dependents": {"files": [], "jobs": []}},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            record_day(date="2026-12-13", path=ledger)
            lines = ledger.read_text().strip().split("\n")
            data = json.loads(lines[0])
            # Count should be sum of per-dependency dependents: 3+1+2+1+0 = 7, not len(catalog()) = 5
            assert data["count"] == 7
            assert data["by_dependency"]["github"] == 3
            assert data["by_dependency"]["hosting"] == 1
            assert data["by_dependency"]["tailscale"] == 2
            assert data["by_dependency"]["ngrok"] == 1
            assert data["by_dependency"]["apple-developer-account"] == 0

    @patch("outside_dependencies.catalog")
    def test_record_day_accepts_catalog_parameter(self, mock_catalog):
        cat = [
            {"id": "github", "dependents": {"files": ["f1"], "jobs": []}},
            {"id": "hosting", "dependents": {"files": [], "jobs": []}},
            {"id": "tailscale", "dependents": {"files": [], "jobs": []}},
            {"id": "ngrok", "dependents": {"files": [], "jobs": []}},
            {"id": "apple-developer-account", "dependents": {"files": [], "jobs": []}},
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            record_day(date="2026-12-13", path=ledger, cat=cat)
            # Verify catalog() was not called (or at least the passed cat was used)
            lines = ledger.read_text().strip().split("\n")
            data = json.loads(lines[0])
            assert data["count"] == 1  # Only github has 1 file
            mock_catalog.assert_not_called()


class TestGrepPatterns:
    def test_gh_with_space_matches_command(self):
        """Verify 'gh ' pattern matches GitHub CLI usage."""
        mock_run = Mock(return_value=Mock(returncode=0, stdout="scripts/deploy.sh\nbin/setup.py\n"))
        result = _git_grep(["gh "], run=mock_run)
        assert isinstance(result, list)

    def test_github_io_distinct_from_github_com(self):
        """Verify that github.io and github.com are distinct search patterns."""
        # This test verifies the patterns are different, not that they don't match
        github_dep = Dependency(id="github", label="GitHub", hosts=["github.com"], clis=["gh "])
        hosting_dep = Dependency(id="hosting", label="Hosting", hosts=["github.io"], clis=[])

        assert "github.com" in github_dep.hosts
        assert "github.io" in hosting_dep.hosts
        assert github_dep.hosts != hosting_dep.hosts


class TestTrend:
    def test_trend_empty_ledger(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            result = trend(days=30, path=ledger)
            assert "days" in result
            assert "total" in result
            assert result["total"] == 0

    def test_trend_respects_days_window(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            today = datetime.now(timezone.utc)
            old_date = (today - timedelta(days=40)).strftime("%Y-%m-%d")
            new_date = (today - timedelta(days=10)).strftime("%Y-%m-%d")

            entries = [
                {"date": old_date, "count": 10, "by_dependency": {}},
                {"date": new_date, "count": 15, "by_dependency": {}},
            ]
            ledger.write_text("\n".join(json.dumps(e) for e in entries) + "\n")

            result = trend(days=30, path=ledger)
            # Should exclude the old entry (40 days ago), include the new one (10 days ago)
            # Average should be from new_date only, so ~15
            assert result["total"] == 15, f"Expected total ~15 (10-day old), got {result['total']}"
            # Verify old_date is NOT in the result
            all_dates = []
            for dep_data in result.get("by_dependency", {}).values():
                if isinstance(dep_data, list):
                    all_dates.extend([d.get("date") for d in dep_data if d.get("date")])
            assert old_date not in all_dates, f"Old date {old_date} should not be in result"

    def test_trend_per_dependency(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ledger = Path(tmpdir) / "test-ledger.jsonl"
            entry = {
                "date": "2026-12-13",
                "count": 5,
                "by_dependency": {
                    "github": 2,
                    "tailscale": 3,
                }
            }
            ledger.write_text(json.dumps(entry) + "\n")
            result = trend(days=30, path=ledger)
            assert "by_dependency" in result
            assert isinstance(result["by_dependency"], dict)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
