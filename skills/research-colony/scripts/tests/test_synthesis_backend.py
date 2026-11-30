#!/usr/bin/env python3
"""Tests for synthesis backend selection and fallback behavior."""
from __future__ import annotations
from datetime import date
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

import marvin_launcher


class TestBackendSelection:
    """Test _select_backend() and backend environment variable handling."""

    def test_default_backend_is_claude(self, monkeypatch):
        """When no env var is set, default is claude."""
        import research_digest
        monkeypatch.delenv("COLONY_SYNTH_BACKEND", raising=False)
        # Re-import to pick up the new env var
        import importlib
        importlib.reload(research_digest)
        assert research_digest._select_backend() == "claude"

    def test_env_override_to_ollama(self, monkeypatch):
        """COLONY_SYNTH_BACKEND=ollama selects ollama."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        import research_digest
        import importlib
        importlib.reload(research_digest)
        assert research_digest._select_backend() == "ollama"

    def test_env_override_to_claude(self, monkeypatch):
        """COLONY_SYNTH_BACKEND=claude explicitly selects claude."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "claude")
        import research_digest
        import importlib
        importlib.reload(research_digest)
        assert research_digest._select_backend() == "claude"

    def test_invalid_backend_falls_back_to_claude(self, monkeypatch):
        """Unknown COLONY_SYNTH_BACKEND values fall back to claude."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "invalid-backend")
        import research_digest
        import importlib
        importlib.reload(research_digest)
        assert research_digest._select_backend() == "claude"


class TestOllamaSynthesis:
    """Test _ollama_synthesis() behavior."""

    def test_ollama_success(self, monkeypatch):
        """Successful Ollama call returns LaunchResult with exit_code 0."""
        import research_digest

        def mock_urlopen(*args, **kwargs):
            class MockResponse:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self):
                    return b'{"response": "# Research\\n\\nContent here"}'
            return MockResponse()

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 0
        assert "Research" in result.text
        assert result.cost_usd == 0.0

    def test_ollama_connection_failure(self, monkeypatch):
        """Failed Ollama connection returns non-zero exit_code."""
        import research_digest
        import urllib.error

        def mock_urlopen(*args, **kwargs):
            raise urllib.error.URLError("Connection refused")

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert "Connection refused" in result.stderr
        assert result.text == ""

    def test_ollama_empty_response(self, monkeypatch):
        """Ollama returning empty response is treated as failure."""
        import research_digest

        def mock_urlopen(*args, **kwargs):
            class MockResponse:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self):
                    return b'{"response": ""}'
            return MockResponse()

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert result.text == ""

    def test_ollama_json_decode_error(self, monkeypatch):
        """Invalid JSON from Ollama is handled gracefully."""
        import research_digest

        def mock_urlopen(*args, **kwargs):
            class MockResponse:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self):
                    return b'invalid json'
            return MockResponse()

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert result.text == ""

    def test_ollama_response_not_dict(self, monkeypatch):
        """Ollama returning non-dict JSON is handled gracefully."""
        import research_digest

        def mock_urlopen(*args, **kwargs):
            class MockResponse:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self):
                    return b'["list", "not", "dict"]'
            return MockResponse()

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert result.text == ""
        assert "not a dict" in result.stderr

    def test_ollama_response_null_value(self, monkeypatch):
        """Ollama returning null response field is handled gracefully."""
        import research_digest

        def mock_urlopen(*args, **kwargs):
            class MockResponse:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self):
                    return b'{"response": null}'
            return MockResponse()

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert result.text == ""

    def test_ollama_response_non_string_value(self, monkeypatch):
        """Ollama returning non-string response field is handled gracefully."""
        import research_digest

        def mock_urlopen(*args, **kwargs):
            class MockResponse:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self):
                    return b'{"response": 123}'
            return MockResponse()

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert result.text == ""

    def test_ollama_unicode_decode_error(self, monkeypatch):
        """Invalid UTF-8 from Ollama is handled gracefully."""
        import research_digest

        def mock_urlopen(*args, **kwargs):
            class MockResponse:
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    pass
                def read(self):
                    return b'\xff\xfe invalid utf-8'
            return MockResponse()

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert result.text == ""

    def test_ollama_incomplete_read(self, monkeypatch):
        """IncompleteRead (HTTPException) from Ollama is handled gracefully."""
        import research_digest
        import http.client

        def mock_urlopen(*args, **kwargs):
            raise http.client.IncompleteRead(b"partial", 100)

        monkeypatch.setattr("urllib.request.urlopen", mock_urlopen)

        result = research_digest._ollama_synthesis("test prompt")
        assert result.exit_code == 1
        assert result.text == ""


class TestRunSynthesis:
    """Test _run_synthesis() backend selection and fallback."""

    def test_explicit_claude_backend(self, monkeypatch):
        """When backend is explicitly claude, don't try ollama."""
        import research_digest
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "claude")
        import importlib
        importlib.reload(research_digest)

        def mock_claude_synthesis(prompt):
            return marvin_launcher.LaunchResult("# Claude digest", 0.1, 0, "")

        def mock_ollama_synthesis(prompt):
            raise AssertionError("Ollama should not be called when backend is claude")

        monkeypatch.setattr("research_digest._claude_synthesis", mock_claude_synthesis)
        monkeypatch.setattr("research_digest._ollama_synthesis", mock_ollama_synthesis)

        backend, result = research_digest._run_synthesis("test prompt")
        assert backend == "claude"
        assert result.text == "# Claude digest"

    def test_ollama_success_no_claude_fallback(self, monkeypatch, capsys):
        """When ollama succeeds, don't call claude."""
        import research_digest
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        import importlib
        importlib.reload(research_digest)

        def mock_ollama_synthesis(prompt):
            return marvin_launcher.LaunchResult("# Ollama digest", 0.0, 0, "")

        def mock_claude_synthesis(prompt):
            raise AssertionError("Claude should not be called when ollama succeeds")

        monkeypatch.setattr("research_digest._ollama_synthesis", mock_ollama_synthesis)
        monkeypatch.setattr("research_digest._claude_synthesis", mock_claude_synthesis)

        backend, result = research_digest._run_synthesis("test prompt")
        assert backend == "ollama"
        assert result.text == "# Ollama digest"

        captured = capsys.readouterr()
        assert "escalating to claude" not in captured.err

    def test_ollama_failure_escalates_to_claude(self, monkeypatch, capsys):
        """When ollama fails, classify exit and escalate to claude."""
        import research_digest
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        import importlib
        importlib.reload(research_digest)

        def mock_ollama_synthesis(prompt):
            return marvin_launcher.LaunchResult("", 0.0, 1, "Connection refused")

        def mock_claude_synthesis(prompt):
            return marvin_launcher.LaunchResult("# Claude fallback", 0.05, 0, "")

        monkeypatch.setattr("research_digest._ollama_synthesis", mock_ollama_synthesis)
        monkeypatch.setattr("research_digest._claude_synthesis", mock_claude_synthesis)

        backend, result = research_digest._run_synthesis("test prompt")
        assert backend == "claude (fallback)"
        assert result.text == "# Claude fallback"

        captured = capsys.readouterr()
        assert "[colony] ollama synthesis failed" in captured.err
        assert "escalating to claude" in captured.err

    def test_claude_fallback_failure_still_returns_result(self, monkeypatch):
        """If both ollama and claude fallback fail, return the failed result."""
        import research_digest
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        import importlib
        importlib.reload(research_digest)

        def mock_ollama_synthesis(prompt):
            return marvin_launcher.LaunchResult("", 0.0, 1, "Connection refused")

        def mock_claude_synthesis(prompt):
            return marvin_launcher.LaunchResult("", 0.0, 1, "Claude also failed")

        monkeypatch.setattr("research_digest._ollama_synthesis", mock_ollama_synthesis)
        monkeypatch.setattr("research_digest._claude_synthesis", mock_claude_synthesis)

        backend, result = research_digest._run_synthesis("test prompt")
        assert backend == "claude (fallback)"
        assert result.exit_code == 1
        assert result.text == ""

    def test_backend_label_distinguishes_explicit_from_fallback(self, monkeypatch):
        """Backend labels must distinguish 'claude' from 'claude (fallback)'."""
        import research_digest

        # Test explicit claude
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "claude")
        import importlib
        importlib.reload(research_digest)

        def mock_claude_synthesis(prompt):
            return marvin_launcher.LaunchResult("# Claude", 0.1, 0, "")

        monkeypatch.setattr("research_digest._claude_synthesis", mock_claude_synthesis)

        backend, result = research_digest._run_synthesis("test prompt")
        assert backend == "claude", "Explicit claude should not have '(fallback)' label"

        # Test fallback
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        importlib.reload(research_digest)

        def mock_ollama_synthesis(prompt):
            return marvin_launcher.LaunchResult("", 0.0, 1, "Failed")

        monkeypatch.setattr("research_digest._ollama_synthesis", mock_ollama_synthesis)
        monkeypatch.setattr("research_digest._claude_synthesis", mock_claude_synthesis)

        backend, result = research_digest._run_synthesis("test prompt")
        assert backend == "claude (fallback)", "Fallback claude should have '(fallback)' label"


class TestGenerateWithBackendLabel:
    """Test generate() uses backend label in digest header."""

    def test_digest_header_includes_backend_label(self, tmp_path, monkeypatch):
        """Digest file header includes '... synthesized via {backend}'."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_run_synthesis(prompt):
            return ("claude", marvin_launcher.LaunchResult("# Test digest\n\nContent.", 0.1, 0, ""))

        monkeypatch.setattr("research_digest._run_synthesis", mock_run_synthesis)

        result = research_digest.generate()

        assert result is not None
        content = result.read_text()
        assert "synthesized via claude" in content

    def test_digest_header_ollama_label(self, tmp_path, monkeypatch):
        """Digest header correctly shows 'ollama' label."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_run_synthesis(prompt):
            return ("ollama", marvin_launcher.LaunchResult("# Test digest\n\nContent.", 0.0, 0, ""))

        monkeypatch.setattr("research_digest._run_synthesis", mock_run_synthesis)

        result = research_digest.generate()

        assert result is not None
        content = result.read_text()
        assert "synthesized via ollama" in content

    def test_digest_header_fallback_label(self, tmp_path, monkeypatch):
        """Digest header correctly shows 'claude (fallback)' label."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_run_synthesis(prompt):
            return ("claude (fallback)", marvin_launcher.LaunchResult("# Test digest\n\nContent.", 0.05, 0, ""))

        monkeypatch.setattr("research_digest._run_synthesis", mock_run_synthesis)

        result = research_digest.generate()

        assert result is not None
        content = result.read_text()
        assert "synthesized via claude (fallback)" in content


class TestTOCTOUIdempotency:
    """Test that TOCTOU checks prevent bypass of escalation logic."""

    def test_generate_respects_brief_fallback_before_synthesis(self, tmp_path, monkeypatch):
        """If digest already exists before synthesis, don't re-synthesize."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        today = date.today().isoformat()
        out_path = digest_dir / f"{today}.md"
        digest_dir.mkdir(parents=True)
        out_path.write_text("# Existing digest from another process")

        synthesis_called = []
        def mock_run_synthesis(prompt):
            synthesis_called.append(True)
            return ("claude", marvin_launcher.LaunchResult("# New", 0.1, 0, ""))

        monkeypatch.setattr("research_digest._run_synthesis", mock_run_synthesis)
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        result = research_digest.generate()

        # Synthesis should never have been called (TOCTOU gate caught it first)
        assert len(synthesis_called) == 0
        assert result == out_path
        assert "Existing digest from another process" in result.read_text()

    def test_generate_respects_toctou_window_after_synthesis(self, tmp_path, monkeypatch):
        """If digest appears during synthesis, don't overwrite it."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        today = date.today().isoformat()
        out_path = digest_dir / f"{today}.md"
        digest_dir.mkdir(parents=True)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock _run_synthesis to create the file (simulating another process racing)
        def mock_run_synthesis(prompt):
            # Simulate another process creating the digest during our synthesis
            out_path.write_text("# Existing digest from another process")
            return ("claude", marvin_launcher.LaunchResult("# New digest", 0.1, 0, ""))

        monkeypatch.setattr("research_digest._run_synthesis", mock_run_synthesis)

        # Leave brief_fallback.produced real so the TOCTOU check actually works
        result = research_digest.generate()

        # Should return the path but NOT overwrite existing content
        assert result == out_path
        assert "Existing digest from another process" in result.read_text()
        assert "New digest" not in result.read_text()


class TestClassifyExitIntegration:
    """Test classify_exit is used to identify failure reasons."""

    def test_ollama_failure_logs_reason(self, monkeypatch, capsys):
        """Classified failure reasons appear in log output."""
        import research_digest
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        import importlib
        importlib.reload(research_digest)

        # Mock ollama to return a usage-limit error
        def mock_ollama_synthesis(prompt):
            return marvin_launcher.LaunchResult("", 0.0, 1, "session limit reached")

        def mock_claude_synthesis(prompt):
            return marvin_launcher.LaunchResult("# Fallback", 0.05, 0, "")

        monkeypatch.setattr("research_digest._ollama_synthesis", mock_ollama_synthesis)
        monkeypatch.setattr("research_digest._claude_synthesis", mock_claude_synthesis)

        backend, result = research_digest._run_synthesis("test prompt")

        captured = capsys.readouterr()
        assert "[colony] ollama synthesis failed" in captured.err
        # The classify_exit should identify this as usage-limit or connection-error
        reason = marvin_launcher.classify_exit(1, "", "session limit reached")
        assert reason in captured.err
