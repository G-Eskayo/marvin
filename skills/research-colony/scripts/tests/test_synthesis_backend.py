#!/usr/bin/env python3
"""Tests for hybrid local/Claude synthesis backend selection and escalation."""
import json
import os
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch, call

sys.path.insert(0, str(Path(__file__).parent.parent))
import research_digest  # noqa: E402


class TestSelectBackend:
    """Test backend selection logic."""

    def test_select_backend_prefers_env_var(self):
        """Backend selection respects COLONY_SYNTH_BACKEND env var."""
        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            assert research_digest._select_backend() == "ollama"
        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "claude"}, clear=True):
            assert research_digest._select_backend() == "claude"

    def test_select_backend_defaults_to_claude(self):
        """Backend defaults to Claude when no env var set."""
        with patch.dict(os.environ, {}, clear=True):
            # Ensure the env var is not set
            os.environ.pop("COLONY_SYNTH_BACKEND", None)
            assert research_digest._select_backend() == "claude"


class TestRunSynthesis:
    """Test the _run_synthesis function."""

    def test_run_synthesis_with_explicit_backend_overrides_env(self):
        """_run_synthesis with explicit backend parameter overrides env var."""
        mock_result = MagicMock()
        mock_result.exit_code = 0
        mock_result.text = "Generated digest"

        # Capture the env var during the launch call to verify the override happened
        env_during_launch = {}
        def capture_env_and_return(*args, **kwargs):
            env_during_launch["COLONY_SYNTH_BACKEND"] = os.environ.get("COLONY_SYNTH_BACKEND")
            return mock_result

        with patch("research_digest.marvin_launcher.launch", side_effect=capture_env_and_return) as mock_launch:
            with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
                # Test that explicit backend=claude overrides env var during the call
                result = research_digest._run_synthesis("test prompt", backend="claude")
                assert result.text == "Generated digest"
                # Verify launch was called once
                assert mock_launch.call_count == 1
                # Verify the env var was actually set to "claude" during launch (not "ollama")
                assert env_during_launch["COLONY_SYNTH_BACKEND"] == "claude"

    def test_run_synthesis_uses_env_backend_when_not_specified(self):
        """_run_synthesis uses env-selected backend when backend param is None."""
        mock_result = MagicMock()
        mock_result.exit_code = 0
        mock_result.text = "Generated digest"

        with patch("research_digest.marvin_launcher.launch", return_value=mock_result):
            with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
                # Test that it selects backend from env when backend is None
                result = research_digest._run_synthesis("test prompt", backend=None)
                assert result.text == "Generated digest"

    def test_run_synthesis_restores_env_var_after_call(self):
        """_run_synthesis restores the original COLONY_SYNTH_BACKEND env var."""
        mock_result = MagicMock()
        mock_result.exit_code = 0
        mock_result.text = "Generated digest"

        original_value = "ollama"
        with patch("research_digest.marvin_launcher.launch", return_value=mock_result):
            with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": original_value}):
                research_digest._run_synthesis("test prompt", backend="claude")
                # After the call, env var should be restored to original
                assert os.environ.get("COLONY_SYNTH_BACKEND") == original_value

    def test_run_synthesis_clears_env_var_if_not_set_originally(self):
        """_run_synthesis clears COLONY_SYNTH_BACKEND if it wasn't set."""
        mock_result = MagicMock()
        mock_result.exit_code = 0
        mock_result.text = "Generated digest"

        with patch("research_digest.marvin_launcher.launch", return_value=mock_result):
            with patch.dict(os.environ, {}, clear=True):
                os.environ.pop("COLONY_SYNTH_BACKEND", None)
                research_digest._run_synthesis("test prompt", backend="claude")
                # After the call, env var should be unset
                assert "COLONY_SYNTH_BACKEND" not in os.environ


class TestGenerateWithEscalation:
    """Test the generate function with backend escalation logic."""

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_escalates_on_ollama_exception(self, mock_digest_dir, mock_notify):
        """When ollama raises exception, escalate to Claude."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # First call (ollama) raises exception
        # Second call (claude) succeeds
        claude_success = MagicMock()
        claude_success.exit_code = 0
        claude_success.text = "## Directly Relevant\nItem 1"

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ConnectionRefusedError("Ollama not running"), claude_success]):
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", False):
                                with patch("research_digest.pass_or_quarantine", return_value=True):
                                    with patch("research_digest.Path.write_text"):
                                        result = research_digest.generate()
                                        # Should succeed with Claude fallback
                                        assert result is not None
                                        # notify should not be called on success
                                        assert mock_notify.call_count == 0

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_escalates_on_ollama_failure(self, mock_digest_dir, mock_notify):
        """When ollama fails (exit_code != 0), escalate to Claude."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # First call (ollama) fails
        ollama_failure = MagicMock()
        ollama_failure.exit_code = 1
        ollama_failure.text = ""
        ollama_failure.stderr = "Connection refused"

        # Second call (claude) succeeds
        claude_success = MagicMock()
        claude_success.exit_code = 0
        claude_success.text = "## Directly Relevant\nItem 1"

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ollama_failure, claude_success]):
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", False):
                                with patch("research_digest.pass_or_quarantine", return_value=True):
                                    with patch("research_digest.Path.write_text"):
                                        result = research_digest.generate()
                                        # Should succeed with Claude fallback
                                        assert result is not None

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_escalates_on_quality_check_failure(self, mock_digest_dir, mock_notify):
        """When ollama quality is too low, escalate to Claude."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # First call (ollama) succeeds but low quality
        ollama_low_quality = MagicMock()
        ollama_low_quality.exit_code = 0
        ollama_low_quality.text = "## Skip\nAll items are skipped"

        # Second call (claude) succeeds with good quality
        claude_success = MagicMock()
        claude_success.exit_code = 0
        claude_success.text = "## Directly Relevant\nItem 1"

        # Mock the quality check
        mock_verify = MagicMock(return_value=0.8)  # Score above tau (0.3)
        mock_tau = 0.3
        mock_calibrate = MagicMock()
        mock_calibrate.get_tau = MagicMock(return_value=mock_tau)

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ollama_low_quality, claude_success]) as mock_launch:
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", True):
                                with patch("research_digest.safety_verify", mock_verify):
                                    with patch("research_digest.calibrate", mock_calibrate):
                                        with patch("research_digest.pass_or_quarantine", return_value=True):
                                            with patch("research_digest.Path.write_text"):
                                                result = research_digest.generate()
                                                # Should escalate because score >= tau
                                                assert result is not None
                                                # launch should be called twice (ollama + claude)
                                                assert mock_launch.call_count == 2

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_keeps_ollama_when_quality_good(self, mock_digest_dir, mock_notify):
        """When ollama succeeds and quality is good, use it (no escalation)."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # Only one call (ollama) which succeeds and passes quality
        ollama_success = MagicMock()
        ollama_success.exit_code = 0
        ollama_success.text = "## Directly Relevant\nGood item"

        # Mock the quality check with low score (passes)
        mock_verify = MagicMock(return_value=0.2)  # Score below tau (0.3)
        mock_tau = 0.3
        mock_calibrate = MagicMock()
        mock_calibrate.get_tau = MagicMock(return_value=mock_tau)

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      return_value=ollama_success) as mock_launch:
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", True):
                                with patch("research_digest.safety_verify", mock_verify):
                                    with patch("research_digest.calibrate", mock_calibrate):
                                        with patch("research_digest.pass_or_quarantine", return_value=True):
                                            with patch("research_digest.Path.write_text"):
                                                result = research_digest.generate()
                                                # Should NOT escalate because score < tau
                                                assert result is not None
                                                # Only one launch call should be made (no escalation)
                                                assert mock_launch.call_count == 1

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_handles_quality_check_exception(self, mock_digest_dir, mock_notify):
        """When quality check itself fails, escalate to Claude."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # First call (ollama) succeeds
        ollama_success = MagicMock()
        ollama_success.exit_code = 0
        ollama_success.text = "## Directly Relevant\nGood item"

        # Second call (claude) succeeds
        claude_success = MagicMock()
        claude_success.exit_code = 0
        claude_success.text = "## Directly Relevant\nClaude item"

        # Mock quality check to raise exception
        mock_verify = MagicMock(side_effect=RuntimeError("Verify failed"))

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ollama_success, claude_success]) as mock_launch:
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", True):
                                with patch("research_digest.safety_verify", mock_verify):
                                    with patch("research_digest.pass_or_quarantine", return_value=True):
                                        with patch("research_digest.Path.write_text"):
                                            result = research_digest.generate()
                                            # Should escalate on quality check exception
                                            assert result is not None
                                            # launch should be called twice
                                            assert mock_launch.call_count == 2

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_skips_pass_or_quarantine_when_ollama_verified(self, mock_digest_dir, mock_notify):
        """When ollama passes quality check, skip pass_or_quarantine to avoid double verification."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        ollama_success = MagicMock()
        ollama_success.exit_code = 0
        ollama_success.text = "## Directly Relevant\nGood item"

        mock_verify = MagicMock(return_value=0.2)  # Score below tau
        mock_tau = 0.3
        mock_calibrate = MagicMock()
        mock_calibrate.get_tau = MagicMock(return_value=mock_tau)
        mock_pass_or_quarantine = MagicMock(return_value=True)

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch", return_value=ollama_success):
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", True):
                                with patch("research_digest.safety_verify", mock_verify):
                                    with patch("research_digest.calibrate", mock_calibrate):
                                        with patch("research_digest.pass_or_quarantine", mock_pass_or_quarantine):
                                            with patch("research_digest.Path.write_text"):
                                                result = research_digest.generate()
                                                assert result is not None
                                                # pass_or_quarantine should NOT be called when ollama verified
                                                assert mock_pass_or_quarantine.call_count == 0

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_calls_pass_or_quarantine_on_claude_result(self, mock_digest_dir, mock_notify):
        """When using Claude result with safety-monitor available, call pass_or_quarantine."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        ollama_failure = MagicMock()
        ollama_failure.exit_code = 1
        ollama_failure.text = ""

        claude_success = MagicMock()
        claude_success.exit_code = 0
        claude_success.text = "## Directly Relevant\nClaude item"

        mock_pass_or_quarantine = MagicMock(return_value=True)

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ollama_failure, claude_success]):
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", True):
                                with patch("research_digest.pass_or_quarantine", mock_pass_or_quarantine):
                                    with patch("research_digest.Path.write_text"):
                                        result = research_digest.generate()
                                        assert result is not None
                                        # pass_or_quarantine should be called on Claude result
                                        assert mock_pass_or_quarantine.call_count == 1

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_tracks_backend_through_escalation(self, mock_digest_dir, mock_notify):
        """After escalation to Claude, used_backend should track Claude, not re-read env."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # Ollama fails (non-zero exit)
        ollama_failure = MagicMock()
        ollama_failure.exit_code = 1
        ollama_failure.text = ""
        ollama_failure.stderr = "Connection refused"

        # Claude succeeds
        claude_success = MagicMock()
        claude_success.exit_code = 0
        claude_success.text = "## Directly Relevant\nClaude item"

        mock_pass_or_quarantine = MagicMock(return_value=True)

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ollama_failure, claude_success]) as mock_launch:
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", False):
                                with patch("research_digest.pass_or_quarantine", mock_pass_or_quarantine):
                                    with patch("research_digest.Path.write_text"):
                                        result = research_digest.generate()
                                        # Should succeed with Claude result
                                        assert result is not None
                                        # Claude result should NOT trigger safety check in pass_or_quarantine
                                        # (it passes the final checks without safety monitor)
                                        assert mock_launch.call_count == 2

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_quarantines_ollama_on_claude_exception_after_quality_check(self, mock_digest_dir, mock_notify):
        """When Ollama passes quality check but Claude escalation raises, quarantine Ollama exactly once."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # Ollama succeeds with low quality (triggers escalation)
        ollama_low_quality = MagicMock()
        ollama_low_quality.exit_code = 0
        ollama_low_quality.text = "## Skip\nAll items are skipped"

        mock_verify = MagicMock(return_value=0.8)  # Score above tau (0.3)
        mock_tau = 0.3
        mock_calibrate = MagicMock()
        mock_calibrate.get_tau = MagicMock(return_value=mock_tau)
        mock_pass_or_quarantine = MagicMock(return_value=False)  # Quarantine the result

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ollama_low_quality, RuntimeError("Claude service error")]) as mock_launch:
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", True):
                                with patch("research_digest.safety_verify", mock_verify):
                                    with patch("research_digest.calibrate", mock_calibrate):
                                        with patch("research_digest.pass_or_quarantine", mock_pass_or_quarantine):
                                            with patch("research_digest.Path.write_text"):
                                                result = research_digest.generate()
                                                # Should return a quarantine digest
                                                assert result is not None
                                                # pass_or_quarantine should be called exactly once (on ollama text)
                                                # not twice (verify once, then pass_or_quarantine)
                                                assert mock_pass_or_quarantine.call_count == 1
                                                # Verify it was called with the ollama text
                                                call_args = mock_pass_or_quarantine.call_args
                                                assert "Skip" in str(call_args[0][0])

    @patch("research_digest.notify")
    @patch("research_digest.DIGEST_DIR")
    def test_generate_quarantines_ollama_on_claude_non_zero_after_quality_check(self, mock_digest_dir, mock_notify):
        """When Ollama passes quality check but Claude escalation returns non-zero, quarantine Ollama."""
        mock_digest_dir.__truediv__ = lambda self, x: Path(tempfile.gettempdir()) / "digest" / x
        mock_digest_dir.__str__ = lambda self: str(Path(tempfile.gettempdir()) / "digest")

        # Ollama succeeds with low quality (triggers escalation)
        ollama_low_quality = MagicMock()
        ollama_low_quality.exit_code = 0
        ollama_low_quality.text = "## Skip\nAll items are skipped"

        # Claude escalation returns non-zero
        claude_failure = MagicMock()
        claude_failure.exit_code = 1
        claude_failure.text = ""
        claude_failure.stderr = "Service error"

        mock_verify = MagicMock(return_value=0.8)  # Score above tau (0.3)
        mock_tau = 0.3
        mock_calibrate = MagicMock()
        mock_calibrate.get_tau = MagicMock(return_value=mock_tau)
        mock_pass_or_quarantine = MagicMock(return_value=False)  # Quarantine the result

        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}):
            with patch("research_digest.marvin_launcher.launch",
                      side_effect=[ollama_low_quality, claude_failure]) as mock_launch:
                with patch("research_digest.load_today_cache", return_value=[{"title": "Test"}]):
                    with patch("research_digest.load_correlated_from_chroma", return_value=[]):
                        with patch("research_digest.brief_fallback.produced", return_value=False):
                            with patch("research_digest._SAFETY_MONITOR_AVAILABLE", True):
                                with patch("research_digest.safety_verify", mock_verify):
                                    with patch("research_digest.calibrate", mock_calibrate):
                                        with patch("research_digest.pass_or_quarantine", mock_pass_or_quarantine):
                                            with patch("research_digest.Path.write_text"):
                                                result = research_digest.generate()
                                                # Should return a quarantine digest (not None)
                                                assert result is not None
                                                # pass_or_quarantine should be called exactly once (on ollama text)
                                                assert mock_pass_or_quarantine.call_count == 1
                                                # Verify it was called with the ollama text
                                                call_args = mock_pass_or_quarantine.call_args
                                                assert "Skip" in str(call_args[0][0])


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
