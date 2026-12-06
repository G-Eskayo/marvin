#!/usr/bin/env python3
"""Tests for lib/zizmor_check.py (marvin#1507 step 10)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import pytest

# Add parent to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import zizmor_check


class TestFindZizmor:
    """Tests 1–3: find_zizmor()."""

    def test_1_find_zizmor_returns_none_when_not_on_path(self):
        """Test that find_zizmor returns None when zizmor is not on PATH."""
        with mock.patch("shutil.which", return_value=None):
            assert zizmor_check.find_zizmor() is None

    def test_2_find_zizmor_returns_path_when_found(self):
        """Test that find_zizmor returns the path to zizmor when it exists."""
        with mock.patch("shutil.which", return_value="/usr/local/bin/zizmor"):
            assert zizmor_check.find_zizmor() == "/usr/local/bin/zizmor"

    def test_3_find_zizmor_uses_shutil_which(self):
        """Test that find_zizmor uses shutil.which correctly."""
        with mock.patch("shutil.which") as mock_which:
            mock_which.return_value = "/path/to/zizmor"
            result = zizmor_check.find_zizmor()
            mock_which.assert_called_once_with("zizmor")
            assert result == "/path/to/zizmor"


class TestRunZizmor:
    """Tests 4–6: run_zizmor()."""

    def test_4_run_zizmor_raises_on_missing_tool(self):
        """Test that run_zizmor raises when tool path doesn't exist."""
        with pytest.raises(RuntimeError, match="zizmor not found"):
            zizmor_check.run_zizmor("/nonexistent/zizmor", [".github/workflows"])

    def test_5_run_zizmor_returns_parsed_json_on_success(self):
        """Test that run_zizmor returns parsed JSON output from zizmor."""
        mock_output = {
            "findings": [
                {
                    "path": ".github/workflows/ci.yml",
                    "line": 10,
                    "check_name": "unpinned_action",
                    "message": "Action is unpinned",
                    "severity": "HIGH"
                }
            ]
        }
        with mock.patch("pathlib.Path.is_file", return_value=True):
            with mock.patch("subprocess.run") as mock_run:
                mock_process = mock.Mock()
                mock_process.returncode = 1
                mock_process.stdout = json.dumps(mock_output)
                mock_process.stderr = ""
                mock_run.return_value = mock_process

                result = zizmor_check.run_zizmor("/usr/bin/zizmor", [".github/workflows"])
                assert result == mock_output

    def test_6_run_zizmor_raises_on_unparseable_json(self):
        """Test that run_zizmor raises when JSON is unparseable."""
        with mock.patch("pathlib.Path.is_file", return_value=True):
            with mock.patch("subprocess.run") as mock_run:
                mock_process = mock.Mock()
                mock_process.returncode = 1
                mock_process.stdout = "not valid json"
                mock_process.stderr = ""
                mock_run.return_value = mock_process

                with pytest.raises(RuntimeError, match="unparseable JSON"):
                    zizmor_check.run_zizmor("/usr/bin/zizmor", [".github/workflows"])


class TestSeverity:
    """Tests 7–8: _severity()."""

    def test_7_severity_extracts_top_level_severity(self):
        """Test that _severity extracts severity from top-level field."""
        finding = {"severity": "HIGH", "message": "test"}
        assert zizmor_check._severity(finding) == "HIGH"

    def test_8_severity_extracts_from_determinations(self):
        """Test that _severity extracts severity from determinations.severity."""
        finding = {"determinations": {"severity": "MEDIUM"}, "message": "test"}
        assert zizmor_check._severity(finding) == "MEDIUM"


class TestGate:
    """Tests 9–13: gate()."""

    def test_9_gate_returns_clean_on_no_findings(self):
        """Test that gate returns exit 0 when there are no findings."""
        exit_code, report = zizmor_check.gate([])
        assert exit_code == 0
        assert "no findings" in report

    def test_10_gate_returns_findings_on_high_severity(self):
        """Test that gate returns exit 1 on high severity findings."""
        findings = [
            {
                "path": ".github/workflows/ci.yml",
                "check_name": "unpinned_action",
                "message": "Action is unpinned",
                "severity": "HIGH"
            }
        ]
        exit_code, report = zizmor_check.gate(findings)
        assert exit_code == 1
        assert "1 high severity" in report
        assert ".github/workflows/ci.yml" in report

    def test_11_gate_returns_findings_on_medium_severity(self):
        """Test that gate returns exit 1 on medium severity findings."""
        findings = [
            {
                "path": ".github/workflows/ci.yml",
                "check_name": "overly_permissive",
                "message": "Overly permissive permissions",
                "severity": "MEDIUM"
            }
        ]
        exit_code, report = zizmor_check.gate(findings)
        assert exit_code == 1
        assert "1 medium severity" in report

    def test_12_gate_returns_clean_on_low_severity_only(self):
        """Test that gate returns exit 0 on low severity findings only."""
        findings = [
            {
                "path": ".github/workflows/ci.yml",
                "check_name": "low_check",
                "message": "Low severity issue",
                "severity": "LOW"
            }
        ]
        exit_code, report = zizmor_check.gate(findings)
        assert exit_code == 0
        assert "low severity" in report

    def test_13_gate_aggregates_multiple_findings(self):
        """Test that gate aggregates findings of different severities."""
        findings = [
            {"path": "a.yml", "check_name": "high", "message": "h", "severity": "HIGH"},
            {"path": "b.yml", "check_name": "medium", "message": "m", "severity": "MEDIUM"},
            {"path": "c.yml", "check_name": "low", "message": "l", "severity": "LOW"},
        ]
        exit_code, report = zizmor_check.gate(findings)
        assert exit_code == 1  # has high and medium
        assert "1 high" in report
        assert "1 medium" in report
        assert "1 low" in report


class TestCI:
    """Tests 14–15: ci() entry point."""

    def test_14_ci_returns_tool_missing_when_zizmor_not_found(self):
        """Test that ci returns exit 3 when zizmor is not found."""
        with mock.patch("zizmor_check.find_zizmor", return_value=None):
            exit_code = zizmor_check.ci()
            assert exit_code == 3

    def test_15_ci_returns_exit_code_from_gate(self):
        """Test that ci returns the exit code from gate."""
        mock_output = {"findings": []}
        with mock.patch("zizmor_check.find_zizmor", return_value="/usr/bin/zizmor"):
            with mock.patch("zizmor_check.run_zizmor", return_value=mock_output):
                exit_code = zizmor_check.ci()
                assert exit_code == 0
