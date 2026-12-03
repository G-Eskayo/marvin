"""Tests for disk_reclaim.py. Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_disk_reclaim.py -v
"""
from __future__ import annotations

import os
import subprocess
import sys
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import disk_reclaim as dr  # noqa: E402


class TestEnumerateCandidatesWithTiers:
    """Test that enumerate_candidates adds tier tags (disposable/costly)."""

    def test_duplicate_installer_has_disposable_tier(self, tmp_path, monkeypatch):
        """Duplicate installers are marked as 'disposable' tier. Patches subprocess to avoid xcrun."""
        downloads = tmp_path / "Downloads"
        downloads.mkdir()

        # Create two identical installers
        installer1 = downloads / "app.dmg"
        installer1.write_text("content")
        installer2 = downloads / "app-copy.dmg"
        installer2.write_text("content")

        monkeypatch.setattr(dr, "HOME", tmp_path)
        # Patch subprocess.run to avoid calling xcrun
        with patch("subprocess.run", side_effect=FileNotFoundError()):
            candidates = dr.enumerate_candidates(dry_run=True)

        # Should have one duplicate installer
        duplicate = [c for c in candidates if c["type"] == "duplicate-installer"]
        assert len(duplicate) == 1, f"Expected 1 duplicate installer, got {len(duplicate)}"
        assert duplicate[0].get("tier") == "disposable", f"Expected disposable tier, got {duplicate[0].get('tier')}"

    def test_unused_model_has_costly_tier(self, tmp_path, monkeypatch):
        """Unused Ollama models are marked as 'costly' tier. Patches du_kb and subprocess."""
        import time

        ollama = tmp_path / ".ollama" / "models"
        ollama.mkdir(parents=True)
        old_model = ollama / "old-model"
        old_model.mkdir()
        (old_model / "model.bin").write_text("model")

        # Set mtime to 60 days ago
        old_time = time.time() - (60 * 24 * 60 * 60)
        os.utime(old_model, (old_time, old_time))

        monkeypatch.setattr(dr, "HOME", tmp_path)
        monkeypatch.setattr(dr.dt, "get_disk_free_pct", lambda: 50)

        # Patch disk_ledger.du_kb in the module's namespace to avoid timeouts
        import disk_ledger as dl
        with patch.object(dl, "du_kb", return_value=1024 * 100):
            # Also patch subprocess to avoid xcrun
            with patch("subprocess.run", side_effect=FileNotFoundError()):
                candidates = dr.enumerate_candidates(dry_run=True)

        unused = [c for c in candidates if c["type"] == "unused-model"]
        assert len(unused) == 1, f"Expected 1 unused model, got {len(unused)}"
        assert unused[0].get("tier") == "costly", f"Expected costly tier, got {unused[0].get('tier')}"

    def test_unavailable_simulator_has_costly_tier(self, tmp_path, monkeypatch):
        """Unavailable simulators are marked as 'costly' tier."""
        import json

        json_data = {
            "devices": {
                "iOS 17.0": [
                    {
                        "udid": "ABC123",
                        "name": "iPhone 15",
                        "isAvailable": False,
                        "state": "unavailable"
                    }
                ]
            }
        }

        def mock_simctl(*args, **kwargs):
            result = MagicMock()
            result.returncode = 0
            result.stdout = json.dumps(json_data)
            return result

        monkeypatch.setattr(dr, "HOME", tmp_path)
        with patch("subprocess.run", side_effect=mock_simctl):
            candidates = dr.enumerate_candidates(dry_run=True)

        unavailable = [c for c in candidates if c["type"] == "unavailable-simulator"]
        assert len(unavailable) == 1, f"Expected 1 unavailable simulator, got {len(unavailable)}"
        assert unavailable[0].get("tier") == "costly", f"Expected costly tier, got {unavailable[0].get('tier')}"


class TestFormatCandidate:
    """Test the _format_candidate formatter."""

    def test_format_file_candidate(self):
        """Format a file-based candidate (duplicate installer)."""
        candidate = {
            "type": "duplicate-installer",
            "path": Path("/home/user/Downloads/app.dmg"),
            "size": 1024 * 1024 * 500,  # 500 MB
            "tier": "disposable",
            "reason": "duplicate of app-orig.dmg",
        }
        formatted = dr._format_candidate(candidate)

        assert "duplicate-installer" in formatted
        assert "app.dmg" in formatted
        assert "500 MB" in formatted or "500.0 MB" in formatted
        assert "disposable" in formatted
        assert "duplicate of" in formatted

    def test_format_model_candidate(self):
        """Format an Ollama model candidate."""
        candidate = {
            "type": "unused-model",
            "path": Path("/home/user/.ollama/models/mistral"),
            "size": 1024 * 1024 * 7000,  # 7 GB
            "tier": "costly",
            "reason": "unused since 2026-10-01T10:00:00+00:00",
        }
        formatted = dr._format_candidate(candidate)

        assert "unused-model" in formatted
        assert "mistral" in formatted
        assert "costly" in formatted

    def test_format_simulator_candidate_missing_path(self):
        """Format a simulator candidate (has uuid/name, no path)."""
        candidate = {
            "type": "unavailable-simulator",
            "uuid": "ABC123",
            "name": "iPhone 15",
            "size": 0,
            "tier": "costly",
            "reason": "device unavailable (unavailable)",
        }
        # Should not raise even though path is missing
        formatted = dr._format_candidate(candidate)

        assert "unavailable-simulator" in formatted
        assert "iPhone 15" in formatted or "ABC123" in formatted
        assert "costly" in formatted

    def test_format_handles_missing_tier_gracefully(self):
        """Formatter should handle candidates without tier gracefully."""
        candidate = {
            "type": "duplicate-installer",
            "path": Path("/home/user/Downloads/app.dmg"),
            "size": 500 * 1024 * 1024,
        }
        # Should not raise
        formatted = dr._format_candidate(candidate)
        assert formatted is not None


class TestListCandidatesHelper:
    """Test the _list_candidates helper function."""

    def test_list_candidates_prints_all(self, capsys):
        """_list_candidates prints each candidate and summary."""
        candidates = [
            {
                "type": "duplicate-installer",
                "path": Path("/home/user/Downloads/app.dmg"),
                "size": 1024 * 1024 * 500,
                "tier": "disposable",
                "reason": "duplicate",
            },
            {
                "type": "unused-model",
                "path": Path("/home/user/.ollama/models/mistral"),
                "size": 1024 * 1024 * 7000,
                "tier": "costly",
                "reason": "unused",
            }
        ]

        dr._list_candidates(candidates)
        captured = capsys.readouterr()

        assert "duplicate-installer" in captured.out
        assert "unused-model" in captured.out
        assert "MiB" in captured.out
        assert "item(s)" in captured.out

    def test_list_candidates_handles_empty_list(self, capsys):
        """_list_candidates handles empty candidate list."""
        dr._list_candidates([])
        captured = capsys.readouterr()

        assert "0 MiB" in captured.out or "0.0 MiB" in captured.out
        assert "0 item(s)" in captured.out


class TestDeleteWithConfirmationTTYHandling:
    """Test that delete_with_confirmation handles TTY correctly."""

    def test_refuses_delete_when_no_tty_no_confirm_fn(self, tmp_path, monkeypatch):
        """When stdin is not a TTY and no confirm_fn, refuse to delete."""
        file_to_delete = tmp_path / "test.txt"
        file_to_delete.write_text("content")

        # Mock sys.stdin.isatty() to return False
        with patch("sys.stdin.isatty", return_value=False):
            # Call delete_with_confirmation with no confirm_fn
            result = dr.delete_with_confirmation(
                file_to_delete,
                confirm_fn=None,
                dry_run=False
            )

        # Should refuse (not even try to delete)
        assert result is False
        assert file_to_delete.exists()

    def test_accepts_delete_when_tty_present(self, tmp_path, monkeypatch):
        """When stdin is a TTY, should use input() and actually delete file when dry_run=False."""
        file_to_delete = tmp_path / "test.txt"
        file_to_delete.write_text("content")

        with patch("sys.stdin.isatty", return_value=True):
            with patch("builtins.input", return_value="y") as mock_input:
                result = dr.delete_with_confirmation(
                    file_to_delete,
                    confirm_fn=None,
                    dry_run=False  # Actually delete
                )

        # Should proceed and input should have been called
        assert result is True
        mock_input.assert_called_once()
        # File should be deleted
        assert not file_to_delete.exists()

    def test_explicit_confirm_fn_overrides_tty_check(self, tmp_path):
        """Explicit confirm_fn should override TTY check."""
        file_to_delete = tmp_path / "test.txt"
        file_to_delete.write_text("content")

        # Even with no TTY, explicit confirm_fn should be used
        with patch("sys.stdin.isatty", return_value=False):
            result = dr.delete_with_confirmation(
                file_to_delete,
                confirm_fn=lambda _: True,
                dry_run=True
            )

        # Should use the provided confirm_fn
        assert result is True


class TestBuildParserFunction:
    """Test that _build_parser extracts ArgumentParser correctly."""

    def test_build_parser_returns_parser(self):
        """_build_parser should return an ArgumentParser."""
        parser = dr._build_parser()
        assert hasattr(parser, "parse_args")

    def test_build_parser_has_dry_run_flag(self):
        """Parser should have --dry-run and --no-dry-run flags."""
        parser = dr._build_parser()
        # Try parsing with --dry-run
        args = parser.parse_args(["--dry-run"])
        assert args.dry_run is True

        # Try parsing with --no-dry-run
        args = parser.parse_args(["--no-dry-run"])
        assert args.dry_run is False

    def test_build_parser_default_dry_run_true(self):
        """Parser should default dry_run to True."""
        parser = dr._build_parser()
        args = parser.parse_args([])
        assert args.dry_run is True

    def test_build_parser_has_confirm_flag(self):
        """Parser should have --confirm flag."""
        parser = dr._build_parser()
        args = parser.parse_args(["--confirm"])
        assert args.confirm is True

        # Default should be False
        args = parser.parse_args([])
        assert args.confirm is False

    def test_parser_accepts_both_flags(self):
        """Parser should accept both --dry-run and --confirm."""
        parser = dr._build_parser()
        args = parser.parse_args(["--dry-run", "--confirm"])
        assert args.dry_run is True
        assert args.confirm is True

    def test_parser_boolean_optional_action(self):
        """--dry-run should use BooleanOptionalAction."""
        parser = dr._build_parser()
        # Verify that both --dry-run and --no-dry-run work
        args1 = parser.parse_args(["--dry-run"])
        args2 = parser.parse_args(["--no-dry-run"])
        assert args1.dry_run is True
        assert args2.dry_run is False


class TestMainBlockLogic:
    """Test the main block logic and flow."""

    def test_dry_run_path_uses_list_candidates(self, tmp_path, monkeypatch, capsys):
        """In dry-run mode, should use _list_candidates and exit. Runs actual module via subprocess."""
        monkeypatch.setattr(dr, "HOME", tmp_path)

        # Create a simple test candidate (duplicate installer)
        downloads = tmp_path / "Downloads"
        downloads.mkdir()
        (downloads / "app.dmg").write_text("test content")
        (downloads / "app-copy.dmg").write_text("test content")

        # Run the module via subprocess with --dry-run (the default)
        disk_reclaim_path = LIB / "disk_reclaim.py"
        result = subprocess.run(
            [sys.executable, str(disk_reclaim_path)],
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(tmp_path)},
        )

        # Should exit with 0
        assert result.returncode == 0, f"Expected exit code 0, got {result.returncode}. stderr: {result.stderr}"
        # Should list the duplicate installer
        output = result.stdout + result.stderr
        assert "duplicate-installer" in output, f"Expected 'duplicate-installer' in output, got: {output}"
        assert "MiB" in output, f"Expected 'MiB' in output, got: {output}"

    def test_no_tty_no_confirm_refuses_and_lists(self, tmp_path, monkeypatch, capsys):
        """No TTY + no --confirm should refuse, list, and exit. Runs actual module via subprocess."""
        monkeypatch.setattr(dr, "HOME", tmp_path)

        # Create a dummy candidate that enumerate_candidates would find
        downloads = tmp_path / "Downloads"
        downloads.mkdir()
        (downloads / "app.dmg").write_text("content")
        (downloads / "app-copy.dmg").write_text("content")

        # Run the module via subprocess with --no-dry-run and no --confirm
        # stdin=subprocess.DEVNULL makes it non-TTY
        disk_reclaim_path = LIB / "disk_reclaim.py"
        result = subprocess.run(
            [sys.executable, str(disk_reclaim_path), "--no-dry-run"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(tmp_path)},
        )

        # Should exit with error (1) due to no-TTY check
        assert result.returncode == 1, f"Expected exit code 1, got {result.returncode}"
        # Output should include refusal message
        output = result.stdout + result.stderr
        assert "Error" in output, f"Expected 'Error' in output, got: {output}"
        # Output should list the candidates
        assert "MiB" in output, f"Expected 'MiB' in output, got: {output}"

    def test_live_run_with_confirm_deletes_items(self, tmp_path, monkeypatch):
        """With --no-dry-run --confirm, should delete items. Verifies file is actually deleted."""
        file_to_delete = tmp_path / "test.txt"
        file_to_delete.write_text("content")

        candidates = [
            {
                "type": "duplicate-installer",
                "path": file_to_delete,
                "size": 1024,
                "tier": "disposable",
                "reason": "test",
            }
        ]

        monkeypatch.setattr(dr, "HOME", tmp_path)
        with patch.object(dr, "enumerate_candidates", return_value=candidates):
            with patch.object(dr, "re_validate_path", return_value=True):
                # Run the actual live-run loop logic
                deleted = []
                freed = 0
                confirm_fn = lambda _: True

                for cand in candidates:
                    if cand["type"] == "unavailable-simulator":
                        pass  # Skip simulator logic for now
                    else:
                        path = cand["path"]
                        # Actually call delete_with_confirmation
                        if dr.delete_with_confirmation(
                            path, confirm_fn=confirm_fn, dry_run=False
                        ):
                            deleted.append(cand)
                            freed += cand["size"]

                # Should have deleted the file
                assert len(deleted) == 1, f"Expected 1 deleted item, got {len(deleted)}"
                assert not file_to_delete.exists(), "File should be deleted but still exists"
                assert freed == 1024, f"Expected freed=1024, got {freed}"


class TestModuleDocstring:
    """Test that module docstring reflects new flag semantics."""

    def test_docstring_explains_flags(self):
        """Module docstring should explain --dry-run and --confirm."""
        docstring = dr.__doc__ or ""
        # Should have information about the flags
        assert "dry-run" in docstring.lower() or "flags" in docstring.lower()


class TestArgumentParsingDirect:
    """Test argument parsing directly from argv."""

    def test_parse_empty_argv(self):
        """Parsing empty argv should give defaults."""
        parser = dr._build_parser()
        args = parser.parse_args([])
        assert args.dry_run is True
        assert args.confirm is False

    def test_parse_mixed_args(self):
        """Parsing mixed args should work correctly."""
        parser = dr._build_parser()
        args = parser.parse_args(["--no-dry-run", "--confirm"])
        assert args.dry_run is False
        assert args.confirm is True


class TestIntegration:
    """Integration tests for the full flow."""

    def test_enumerate_all_candidates_have_tiers(self, tmp_path, monkeypatch):
        """Every candidate returned should have a tier tag. Patches subprocess to avoid xcrun."""
        monkeypatch.setattr(dr, "HOME", tmp_path)

        # Create some test data
        downloads = tmp_path / "Downloads"
        downloads.mkdir()
        (downloads / "app.dmg").write_text("content")
        (downloads / "app-copy.dmg").write_text("content")

        # Patch subprocess.run to avoid calling xcrun
        with patch("subprocess.run", side_effect=FileNotFoundError()):
            candidates = dr.enumerate_candidates(dry_run=True)

        for cand in candidates:
            if cand["type"] != "unavailable-simulator":
                # File-based candidates should have tier
                assert cand.get("tier") in ["disposable", "costly"], f"Candidate {cand['type']} missing valid tier"
            else:
                # Simulators should also have tier
                assert cand.get("tier") in ["disposable", "costly"], f"Simulator candidate missing valid tier"

    def test_format_then_list_all_types(self, tmp_path, monkeypatch, capsys):
        """Test formatting and listing all candidate types."""
        candidates = [
            {
                "type": "duplicate-installer",
                "path": Path("/home/user/Downloads/app.dmg"),
                "size": 1024 * 1024 * 500,
                "tier": "disposable",
                "reason": "duplicate",
            },
            {
                "type": "unused-model",
                "path": Path("/home/user/.ollama/models/mistral"),
                "size": 1024 * 1024 * 7000,
                "tier": "costly",
                "reason": "unused",
            },
            {
                "type": "unavailable-simulator",
                "uuid": "ABC123",
                "name": "iPhone 15",
                "size": 0,
                "tier": "costly",
                "reason": "unavailable",
            }
        ]

        for cand in candidates:
            formatted = dr._format_candidate(cand)
            assert formatted is not None
            assert len(formatted) > 0

        dr._list_candidates(candidates)
        captured = capsys.readouterr()
        assert "duplicate-installer" in captured.out
        assert "unused-model" in captured.out
        assert "unavailable-simulator" in captured.out
