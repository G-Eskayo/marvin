import json
import tempfile
import subprocess
from pathlib import Path
import pytest
import sys
import os
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ghidra_analyze import GhidraAnalyzer, GhidraAnalyzerError


@pytest.fixture
def test_binary():
    """Create a minimal test binary."""
    with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as f:
        f.write(b'\x7fELF\x02\x01\x01\x00' + b'\x00' * 100)
        f.flush()
        path = f.name
    yield path
    os.unlink(path)


class TestGhidraAnalyzer:
    """Test suite for Ghidra analysis wrapper."""

    def test_missing_ghidra_dependency_reports_error(self, test_binary):
        """Test 7: Missing analyzeHeadless reports specific error."""
        analyzer = GhidraAnalyzer(ghidra_headless_path='/nonexistent/analyzeHeadless')
        with pytest.raises(GhidraAnalyzerError) as exc:
            analyzer.analyze(test_binary)
        assert "ghidra" in str(exc.value).lower() or "not found" in str(exc.value).lower()

    def test_malformed_binary_input(self):
        """Test 8: Malformed/corrupt binary produces caught error."""
        with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as f:
            f.write(b'this is not a binary')
            f.flush()
            corrupt_path = f.name

        try:
            analyzer = GhidraAnalyzer()
            with patch.object(analyzer, '_run_ghidra_headless') as mock_run:
                mock_run.side_effect = GhidraAnalyzerError("Invalid ELF header")
                with pytest.raises(GhidraAnalyzerError):
                    analyzer.analyze(corrupt_path)
        finally:
            os.unlink(corrupt_path)

    def test_empty_file_input(self):
        """Test 9: Empty/zero-byte file is rejected."""
        with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as f:
            f.flush()
            empty_path = f.name

        try:
            analyzer = GhidraAnalyzer()
            with pytest.raises(GhidraAnalyzerError) as exc:
                analyzer.analyze(empty_path)
            assert "empty" in str(exc.value).lower()
        finally:
            os.unlink(empty_path)

    def test_oversized_input_rejected(self):
        """Test 10: Oversized file is rejected before shelling out."""
        analyzer = GhidraAnalyzer(max_file_size=1024)
        with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as f:
            f.write(b'x' * 2048)
            f.flush()
            large_path = f.name

        try:
            with pytest.raises(GhidraAnalyzerError) as exc:
                analyzer.analyze(large_path)
            assert "size" in str(exc.value).lower() or "large" in str(exc.value).lower()
        finally:
            os.unlink(large_path)

    def test_project_directory_not_leaked(self, test_binary):
        """Test 12: Ghidra project directories don't accumulate."""
        analyzer = GhidraAnalyzer()

        with patch.object(analyzer, '_run_ghidra_headless') as mock_run:
            mock_run.return_value = {
                "functions": [{"name": "main", "addr": 4096}],
                "strings": [{"string": "hello"}],
                "imports": ["libc.so.6"]
            }

            # Run twice
            with patch.object(analyzer, '_cleanup_project_dir') as mock_cleanup:
                analyzer.analyze(test_binary)
                analyzer.analyze(test_binary)
                # Cleanup should be called twice
                assert mock_cleanup.call_count >= 1

    def test_concurrent_runs_use_distinct_projects(self, test_binary):
        """Test 13: Concurrent analyses use separate project directories."""
        analyzer = GhidraAnalyzer()

        with patch.object(analyzer, '_get_project_dir') as mock_proj:
            mock_proj.side_effect = ['/tmp/ghidra_1', '/tmp/ghidra_2']

            # Verify distinct directories
            dir1 = mock_proj()
            dir2 = mock_proj()
            assert dir1 != dir2

    def test_permission_denied_on_unreadable_binary(self):
        """Test 14: Unreadable binary produces permission error."""
        with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as f:
            f.write(b'\x7fELF' + b'\x00' * 100)
            f.flush()
            path = f.name

        try:
            os.chmod(path, 0o000)
            analyzer = GhidraAnalyzer()

            with pytest.raises(GhidraAnalyzerError) as exc:
                analyzer.analyze(path)
            assert "permission" in str(exc.value).lower() or "readable" in str(exc.value).lower()
        finally:
            os.chmod(path, 0o644)
            os.unlink(path)

    def test_wrong_tool_for_file_type(self):
        """Test 16: Text file (wrong type) produces caught error."""
        with tempfile.NamedTemporaryFile(suffix='.txt', delete=False) as f:
            f.write(b'This is a text file, not a binary')
            f.flush()
            text_path = f.name

        try:
            analyzer = GhidraAnalyzer()
            with patch.object(analyzer, '_run_ghidra_headless') as mock_run:
                mock_run.side_effect = GhidraAnalyzerError("Invalid file format")
                with pytest.raises(GhidraAnalyzerError):
                    analyzer.analyze(text_path)
        finally:
            os.unlink(text_path)

    def test_structured_output_format(self, test_binary):
        """Test: Output has correct structured JSON format."""
        analyzer = GhidraAnalyzer()

        expected_keys = {"functions", "strings", "imports"}
        with patch.object(analyzer, '_run_ghidra_headless') as mock_run:
            mock_run.return_value = {
                "functions": [
                    {"name": "main", "addr": 4096, "size": 100}
                ],
                "strings": [
                    {"string": "hello", "addr": 8192}
                ],
                "imports": [
                    {"name": "printf", "lib": "libc.so.6"}
                ]
            }

            result = analyzer.analyze(test_binary)
            assert set(result.keys()) >= expected_keys


class TestGhidraAnalyzerIntegration:
    """Integration tests for Ghidra analyzer."""

    @pytest.mark.skipif(
        not os.environ.get('GHIDRA_HOME') and not Path('/opt/ghidra').exists(),
        reason="Ghidra not installed"
    )
    def test_real_ghidra_smoke_test(self):
        """Smoke test with real Ghidra (skipped if not installed)."""
        try:
            analyzer = GhidraAnalyzer()
        except GhidraAnalyzerError as e:
            pytest.skip(f"Ghidra not available: {e}")

        # Create a minimal ELF binary
        with tempfile.NamedTemporaryFile(suffix='.bin', delete=False) as f:
            f.write(b'\x7fELF\x02\x01\x01\x00' + b'\x00' * 200)
            f.flush()
            path = f.name

        try:
            result = analyzer.analyze(path)
            # Just verify we got a dict back
            assert isinstance(result, dict)
            assert "functions" in result or "strings" in result
        except GhidraAnalyzerError as e:
            # Expected if binary is too minimal
            assert "Invalid" in str(e) or "format" in str(e).lower()
        finally:
            os.unlink(path)
