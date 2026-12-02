#!/usr/bin/env python3
"""Tests for research_digest.py synthesis backend selection and local/Claude fallback."""
from __future__ import annotations
import json
import os
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch, MagicMock, mock_open

import pytest

# Add paths for imports
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

import research_digest
import marvin_launcher


class TestSynthesizeOllama:
    """Test the local Ollama synthesis backend."""

    def test_synthesize_ollama_valid_response(self):
        """_synthesize_ollama returns LaunchResult with text from Ollama."""
        with patch('research_digest.urllib.request.urlopen') as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = json.dumps({
                "response": "This is a test digest.\n\n## Section\nContent",
                "model": "qwen2.5:3b",
            }).encode('utf-8')
            mock_urlopen.return_value.__enter__.return_value = mock_response

            result = research_digest._synthesize_ollama("Test prompt")

            assert result.exit_code == 0
            assert result.cost_usd == 0.0
            assert "test digest" in result.text.lower()
            assert result.stderr == ""

    def test_synthesize_ollama_connection_refused(self):
        """_synthesize_ollama handles connection refused gracefully."""
        with patch('research_digest.urllib.request.urlopen') as mock_urlopen:
            mock_urlopen.side_effect = OSError("Connection refused")

            result = research_digest._synthesize_ollama("Test prompt")

            assert result.exit_code != 0
            assert result.text == ""
            assert "Connection refused" in result.stderr

    def test_synthesize_ollama_json_parse_error(self):
        """_synthesize_ollama handles malformed JSON response."""
        with patch('research_digest.urllib.request.urlopen') as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = b"not valid json"
            mock_urlopen.return_value.__enter__.return_value = mock_response

            result = research_digest._synthesize_ollama("Test prompt")

            assert result.exit_code != 0
            assert result.text == ""

    def test_synthesize_ollama_http_error(self):
        """_synthesize_ollama handles HTTP errors."""
        import urllib.error
        with patch('research_digest.urllib.request.urlopen') as mock_urlopen:
            mock_urlopen.side_effect = urllib.error.HTTPError(
                "http://localhost:11434", 500, "Server Error", {}, None
            )

            result = research_digest._synthesize_ollama("Test prompt")

            assert result.exit_code != 0
            assert result.text == ""

    def test_synthesize_ollama_custom_model(self):
        """_synthesize_ollama accepts custom model parameter."""
        with patch('research_digest.urllib.request.urlopen') as mock_urlopen:
            mock_response = MagicMock()
            mock_response.read.return_value = json.dumps({
                "response": "Result from 7b model"
            }).encode('utf-8')
            mock_urlopen.return_value.__enter__.return_value = mock_response

            result = research_digest._synthesize_ollama("Test prompt", model="qwen2.5:7b")

            assert result.exit_code == 0
            # Verify the payload included the custom model
            call_args = mock_urlopen.call_args
            assert call_args is not None
            # Decode the request payload to verify the model was sent
            request_obj = call_args[0][0]
            payload = json.loads(request_obj.data.decode('utf-8'))
            assert payload['model'] == "qwen2.5:7b"


class TestShouldEscalate:
    """Test the escalation decision logic."""

    def test_should_escalate_successful_result_no_safety_monitor(self):
        """_should_escalate returns False for successful result when safety-monitor unavailable."""
        with patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', False):
            result = marvin_launcher.LaunchResult(
                text="Valid digest content",
                cost_usd=0.0,
                exit_code=0
            )
            should_escalate, reason = research_digest._should_escalate(result, "prompt")
            assert should_escalate is False
            assert reason == ""

    def test_should_escalate_failed_result(self):
        """_should_escalate returns True for failed local result."""
        result = marvin_launcher.LaunchResult(
            text="",
            cost_usd=0.0,
            exit_code=1,
            stderr="Connection timeout"
        )
        should_escalate, reason = research_digest._should_escalate(result, "prompt")
        assert should_escalate is True
        assert "failed" in reason.lower()

    def test_should_escalate_empty_text(self):
        """_should_escalate treats empty text as failure."""
        result = marvin_launcher.LaunchResult(
            text="   ",
            cost_usd=0.0,
            exit_code=0
        )
        should_escalate, reason = research_digest._should_escalate(result, "prompt")
        assert should_escalate is True

    def test_should_escalate_risky_score(self):
        """_should_escalate returns True when verify() score exceeds tau."""
        result = marvin_launcher.LaunchResult(
            text="Risky content that might be wrong",
            cost_usd=0.0,
            exit_code=0
        )
        with patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', True), \
             patch.object(research_digest, 'verify', return_value=0.75) as mock_verify, \
             patch.object(research_digest, 'get_tau', return_value=0.5):

            should_escalate, reason = research_digest._should_escalate(result, "prompt")
            assert should_escalate is True
            assert "risky" in reason.lower()
            mock_verify.assert_called_once()

    def test_should_escalate_safe_score(self):
        """_should_escalate returns False when verify() score below tau."""
        result = marvin_launcher.LaunchResult(
            text="Safe content that passed scoring",
            cost_usd=0.0,
            exit_code=0
        )
        with patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', True), \
             patch.object(research_digest, 'verify', return_value=0.2) as mock_verify, \
             patch.object(research_digest, 'get_tau', return_value=0.5):

            should_escalate, reason = research_digest._should_escalate(result, "prompt")
            assert should_escalate is False
            assert reason == ""
            mock_verify.assert_called_once()

    def test_should_escalate_verify_returns_none(self):
        """_should_escalate returns True when verify() returns None (judge failure)."""
        result = marvin_launcher.LaunchResult(
            text="Content that judge couldn't verify",
            cost_usd=0.0,
            exit_code=0
        )
        with patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', True), \
             patch.object(research_digest, 'verify', return_value=None) as mock_verify, \
             patch.object(research_digest, 'get_tau', return_value=0.5):

            should_escalate, reason = research_digest._should_escalate(result, "prompt")
            assert should_escalate is True
            assert "judge failed" in reason.lower()
            mock_verify.assert_called_once()

    def test_should_escalate_verify_raises_exception(self):
        """_should_escalate returns True when verify() raises an exception."""
        result = marvin_launcher.LaunchResult(
            text="Content to verify",
            cost_usd=0.0,
            exit_code=0
        )
        with patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', True), \
             patch.object(research_digest, 'verify', side_effect=TimeoutError("Judge timeout")) as mock_verify, \
             patch.object(research_digest, 'get_tau', return_value=0.5):

            should_escalate, reason = research_digest._should_escalate(result, "prompt")
            assert should_escalate is True
            assert "safety check failed" in reason.lower() or "timeout" in reason.lower()
            mock_verify.assert_called_once()

    def test_should_escalate_get_tau_raises_exception(self):
        """_should_escalate returns True when get_tau() raises an exception."""
        result = marvin_launcher.LaunchResult(
            text="Content to verify",
            cost_usd=0.0,
            exit_code=0
        )
        with patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', True), \
             patch.object(research_digest, 'verify', return_value=0.3) as mock_verify, \
             patch.object(research_digest, 'get_tau', side_effect=FileNotFoundError("Calibrate file missing")):

            should_escalate, reason = research_digest._should_escalate(result, "prompt")
            assert should_escalate is True
            assert "safety check failed" in reason.lower()
            mock_verify.assert_called_once()


class TestGenerateWithBackend:
    """Test generate() function with different backends."""

    def test_generate_backend_from_parameter(self, tmp_path):
        """generate() respects explicit backend parameter."""
        with patch('research_digest.DIGEST_DIR', tmp_path / "digest"), \
             patch('research_digest.notify'), \
             patch('research_digest.load_today_cache', return_value=[{"title": "Item 1"}]), \
             patch('research_digest.load_correlated_from_chroma', return_value=[]), \
             patch('research_digest.brief_fallback.produced', return_value=False), \
             patch('research_digest._synthesize_ollama') as mock_ollama, \
             patch('research_digest._should_escalate', return_value=(False, "")):

            mock_ollama.return_value = marvin_launcher.LaunchResult(
                text="## Directly Relevant\nItem 1",
                cost_usd=0.0,
                exit_code=0
            )

            research_digest.generate(backend="ollama")
            mock_ollama.assert_called_once()

    def test_generate_backend_from_env_var(self, tmp_path):
        """generate() uses COLONY_SYNTH_BACKEND environment variable."""
        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}), \
             patch('research_digest.DIGEST_DIR', tmp_path / "digest"), \
             patch('research_digest.notify'), \
             patch('research_digest.load_today_cache', return_value=[{"title": "Item 1"}]), \
             patch('research_digest.load_correlated_from_chroma', return_value=[]), \
             patch('research_digest.brief_fallback.produced', return_value=False), \
             patch('research_digest._synthesize_ollama') as mock_ollama, \
             patch('research_digest._should_escalate', return_value=(False, "")):

            mock_ollama.return_value = marvin_launcher.LaunchResult(
                text="## Directly Relevant\nItem 1",
                cost_usd=0.0,
                exit_code=0
            )

            research_digest.generate()
            mock_ollama.assert_called_once()

    def test_generate_ollama_escalates_to_claude(self, tmp_path):
        """generate() falls back to Claude when Ollama result is risky."""
        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}), \
             patch('research_digest.DIGEST_DIR', tmp_path / "digest"), \
             patch('research_digest.notify'), \
             patch('research_digest.load_today_cache', return_value=[{"title": "Item 1"}]), \
             patch('research_digest.load_correlated_from_chroma', return_value=[]), \
             patch('research_digest.brief_fallback.produced', return_value=False), \
             patch('research_digest._synthesize_ollama') as mock_ollama, \
             patch('research_digest._should_escalate', return_value=(True, "risky score")), \
             patch('research_digest.marvin_launcher.launch') as mock_launch, \
             patch('research_digest.pass_or_quarantine', return_value=True):

            mock_ollama.return_value = marvin_launcher.LaunchResult(
                text="Risky",
                cost_usd=0.0,
                exit_code=0
            )
            mock_launch.return_value = marvin_launcher.LaunchResult(
                text="## Directly Relevant\nItem 1",
                cost_usd=0.01,
                exit_code=0
            )

            research_digest.generate()
            # Both should be called: ollama first, then claude after escalation
            mock_ollama.assert_called_once()
            mock_launch.assert_called_once()

    def test_generate_default_backend_is_claude(self, tmp_path):
        """generate() defaults to Claude when no backend specified."""
        with patch.dict(os.environ, {}, clear=True), \
             patch('research_digest.DIGEST_DIR', tmp_path / "digest"), \
             patch('research_digest.notify'), \
             patch('research_digest.load_today_cache', return_value=[{"title": "Item 1"}]), \
             patch('research_digest.load_correlated_from_chroma', return_value=[]), \
             patch('research_digest.brief_fallback.produced', return_value=False), \
             patch('research_digest._synthesize_ollama') as mock_ollama, \
             patch('research_digest.marvin_launcher.launch') as mock_launch, \
             patch('research_digest.pass_or_quarantine', return_value=True):

            mock_launch.return_value = marvin_launcher.LaunchResult(
                text="## Directly Relevant\nItem 1",
                cost_usd=0.01,
                exit_code=0
            )

            research_digest.generate()
            # Only Claude should be called, not Ollama
            mock_ollama.assert_not_called()
            mock_launch.assert_called_once()

    def test_generate_unknown_backend_falls_back_to_claude(self, tmp_path):
        """generate() treats unknown backend as Claude."""
        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "unknown"}), \
             patch('research_digest.DIGEST_DIR', tmp_path / "digest"), \
             patch('research_digest.notify'), \
             patch('research_digest.load_today_cache', return_value=[{"title": "Item 1"}]), \
             patch('research_digest.load_correlated_from_chroma', return_value=[]), \
             patch('research_digest.brief_fallback.produced', return_value=False), \
             patch('research_digest._synthesize_ollama') as mock_ollama, \
             patch('research_digest.marvin_launcher.launch') as mock_launch, \
             patch('research_digest.pass_or_quarantine', return_value=True):

            mock_launch.return_value = marvin_launcher.LaunchResult(
                text="## Directly Relevant\nItem 1",
                cost_usd=0.01,
                exit_code=0
            )

            research_digest.generate()
            mock_ollama.assert_not_called()
            mock_launch.assert_called_once()

    def test_generate_ollama_escalates_on_verify_none(self, tmp_path):
        """generate() escalates to Claude when verify() returns None."""
        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}), \
             patch('research_digest.DIGEST_DIR', tmp_path / "digest"), \
             patch('research_digest.notify'), \
             patch('research_digest.load_today_cache', return_value=[{"title": "Item 1"}]), \
             patch('research_digest.load_correlated_from_chroma', return_value=[]), \
             patch('research_digest.brief_fallback.produced', return_value=False), \
             patch('research_digest._synthesize_ollama') as mock_ollama, \
             patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', True), \
             patch.object(research_digest, 'verify', return_value=None), \
             patch.object(research_digest, 'get_tau', return_value=0.5), \
             patch('research_digest.marvin_launcher.launch') as mock_launch, \
             patch('research_digest.pass_or_quarantine', return_value=True):

            mock_ollama.return_value = marvin_launcher.LaunchResult(
                text="Ollama result",
                cost_usd=0.0,
                exit_code=0
            )
            mock_launch.return_value = marvin_launcher.LaunchResult(
                text="## Directly Relevant\nItem 1",
                cost_usd=0.01,
                exit_code=0
            )

            research_digest.generate()
            mock_ollama.assert_called_once()
            # Must escalate to Claude because verify() returned None
            mock_launch.assert_called_once()

    def test_generate_ollama_escalates_on_verify_exception(self, tmp_path):
        """generate() escalates to Claude when verify() raises an exception."""
        with patch.dict(os.environ, {"COLONY_SYNTH_BACKEND": "ollama"}), \
             patch('research_digest.DIGEST_DIR', tmp_path / "digest"), \
             patch('research_digest.notify'), \
             patch('research_digest.load_today_cache', return_value=[{"title": "Item 1"}]), \
             patch('research_digest.load_correlated_from_chroma', return_value=[]), \
             patch('research_digest.brief_fallback.produced', return_value=False), \
             patch('research_digest._synthesize_ollama') as mock_ollama, \
             patch.object(research_digest, '_SAFETY_MONITOR_AVAILABLE', True), \
             patch.object(research_digest, 'verify', side_effect=TimeoutError("Judge timeout")), \
             patch.object(research_digest, 'get_tau', return_value=0.5), \
             patch('research_digest.marvin_launcher.launch') as mock_launch, \
             patch('research_digest.pass_or_quarantine', return_value=True):

            mock_ollama.return_value = marvin_launcher.LaunchResult(
                text="Ollama result",
                cost_usd=0.0,
                exit_code=0
            )
            mock_launch.return_value = marvin_launcher.LaunchResult(
                text="## Directly Relevant\nItem 1",
                cost_usd=0.01,
                exit_code=0
            )

            research_digest.generate()
            mock_ollama.assert_called_once()
            # Must escalate to Claude because verify() raised an exception
            mock_launch.assert_called_once()
