#!/usr/bin/env python3
"""Tests for the selectable synthesis backend (ticket #1414) with escalation fallback (ticket #1415).

The colony digest can be synthesised by the hosted Claude path (default) or by
a local Ollama model, chosen by the COLONY_SYNTH_BACKEND env var. These tests
pin the selector and the Ollama branch's LaunchResult-shaped contract, and —
adversarially — that a dead Ollama fails gracefully instead of crashing the run.

Escalation tests verify that when Ollama fails or is quarantined, synthesis retries
once via Claude before giving up. The final safety-monitor check runs on whichever
backend succeeded (or the last one tried).
"""
from __future__ import annotations
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path.home() / ".agents" / "lib"))

import research_digest as rd
import marvin_launcher


class TestBackendSelector:
    def test_defaults_to_claude_when_unset(self, monkeypatch):
        monkeypatch.delenv("COLONY_SYNTH_BACKEND", raising=False)
        assert rd._select_backend() == "claude"

    def test_env_selects_ollama(self, monkeypatch):
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        assert rd._select_backend() == "ollama"

    def test_env_is_case_insensitive_and_trimmed(self, monkeypatch):
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "  Ollama ")
        assert rd._select_backend() == "ollama"

    def test_unknown_backend_falls_back_to_claude(self, monkeypatch):
        # A typo in the env must never silently route nowhere — keep the budget path.
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "gpt5")
        assert rd._select_backend() == "claude"


class TestOllamaSynthesis:
    def test_happy_path_returns_launchresult_shape(self):
        posted = {}

        def poster(url, payload, timeout):
            posted["url"] = url
            posted["payload"] = payload
            return {"response": "## Directly Relevant\n**X** — matters. [link]"}

        result = rd._synthesize_ollama("PROMPT", model="qwen2.5:3b", poster=poster, timeout=120)

        assert result.exit_code == 0
        assert "Directly Relevant" in result.text
        assert result.cost_usd == 0.0  # local run is free — must report zero, not None

    def test_sends_model_prompt_and_disables_streaming(self):
        posted = {}

        def poster(url, payload, timeout):
            posted["url"] = url
            posted["payload"] = payload
            return {"response": "ok"}

        rd._synthesize_ollama("THE PROMPT", model="qwen2.5:7b", poster=poster, timeout=99)

        assert posted["url"].endswith("/api/generate")
        assert posted["payload"]["model"] == "qwen2.5:7b"
        assert posted["payload"]["prompt"] == "THE PROMPT"
        assert posted["payload"]["stream"] is False

    def test_empty_response_is_a_failure(self):
        # An empty body downstream becomes a silent no-digest; make it an explicit non-zero exit.
        def poster(url, payload, timeout):
            return {"response": "   "}

        result = rd._synthesize_ollama("PROMPT", model="qwen2.5:3b", poster=poster, timeout=120)
        assert result.exit_code != 0

    def test_missing_response_key_is_a_failure(self):
        def poster(url, payload, timeout):
            return {"error": "model not found"}

        result = rd._synthesize_ollama("PROMPT", model="qwen2.5:3b", poster=poster, timeout=120)
        assert result.exit_code != 0
        # Verify the error message is in stderr, not just that stderr is non-empty
        assert "model not found" in result.stderr

    def test_connection_error_is_graceful_not_raised(self):
        # Ollama not running must notify-and-return like the Claude path, never crash the colony.
        def poster(url, payload, timeout):
            raise ConnectionRefusedError("connection refused")

        result = rd._synthesize_ollama("PROMPT", model="qwen2.5:3b", poster=poster, timeout=120)
        assert result.exit_code != 0
        assert "connection refused" in result.stderr.lower()


class TestRunSynthesisEscalation:
    """Test the Ollama-to-Claude escalation fallback when Ollama fails."""

    def test_ollama_failure_escalates_to_claude(self, monkeypatch):
        """When Ollama fails, should escalate to Claude once."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to fail
        def mock_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=1,
                                               stderr="ollama dead")

        # Mock Claude to succeed
        def mock_claude(prompt):
            return "## Directly Relevant\n**Item** — matters. [link]", "claude", False

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)
        monkeypatch.setattr("research_digest._run_synthesis_claude", mock_claude)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        assert text == "## Directly Relevant\n**Item** — matters. [link]"
        assert backend == "claude"
        assert was_escalated is True
        assert quarantine_checked is False

    def test_ollama_success_no_escalation(self, monkeypatch):
        """When Ollama succeeds, should not escalate to Claude."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to succeed
        def mock_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(text="## Directly Relevant\n**Item** — matters. [link]",
                                               cost_usd=0.0, exit_code=0, stderr="")

        # Mock safety-monitor to pass
        def mock_quarantine(text, **kwargs):
            return True

        # Mock Claude should NOT be called
        def mock_claude(prompt):
            raise AssertionError("Claude should not be called when Ollama succeeds")

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)
        monkeypatch.setattr("research_digest.pass_or_quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest._run_synthesis_claude", mock_claude)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        assert "Directly Relevant" in text
        assert backend == "ollama"
        assert was_escalated is False
        assert quarantine_checked is True

    def test_claude_always_no_escalation_attempted(self, monkeypatch):
        """When backend is Claude, never attempt escalation."""
        monkeypatch.delenv("COLONY_SYNTH_BACKEND", raising=False)

        # Mock Claude to succeed
        def mock_claude(prompt):
            return "## Directly Relevant\n**Item** — matters. [link]", "claude", False

        # Mock Ollama should NOT be called
        def mock_ollama(prompt, **kwargs):
            raise AssertionError("Ollama should not be called when backend is Claude")

        monkeypatch.setattr("research_digest._run_synthesis_claude", mock_claude)
        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        assert "Directly Relevant" in text
        assert backend == "claude"
        assert was_escalated is False
        assert quarantine_checked is False

    def test_ollama_empty_response_escalates(self, monkeypatch):
        """When Ollama returns empty text, should escalate to Claude."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to return empty
        def mock_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=0, stderr="")

        # Mock Claude to succeed
        def mock_claude(prompt):
            return "## Recovered\n**Item** — recovered from ollama failure. [link]", "claude", False

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)
        monkeypatch.setattr("research_digest._run_synthesis_claude", mock_claude)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        assert "Recovered" in text
        assert backend == "claude"
        assert was_escalated is True
        assert quarantine_checked is False

    def test_ollama_quarantine_escalates_to_claude(self, monkeypatch):
        """When Ollama succeeds but safety-monitor quarantines it, escalate to Claude."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to succeed
        def mock_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(text="## Content\n**Item** — risky claim. [link]",
                                               cost_usd=0.0, exit_code=0, stderr="")

        # Mock safety-monitor to reject Ollama's output
        def mock_quarantine(text, **kwargs):
            if "risky claim" in text:
                return False  # Quarantine the Ollama result
            return True

        # Mock Claude to succeed and pass safety-monitor
        def mock_claude(prompt):
            return "## Recovered\n**Item** — safe claim. [link]", "claude", False

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)
        monkeypatch.setattr("research_digest.pass_or_quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest._run_synthesis_claude", mock_claude)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        assert "Recovered" in text
        assert backend == "claude"
        assert was_escalated is True
        assert quarantine_checked is False


class TestDoubleCheckDefect:
    """Test that the fixed double-check and double-entry defects are resolved.

    Defect 1: When Ollama succeeds, pass_or_quarantine was called twice (lines 194 and 239),
    wasting scorer calls and potentially producing inconsistent results with nondeterministic scorers.

    Defect 2: When Ollama was quarantined and Claude escalation failed, quarantine.md had
    duplicate entries for the same run.

    These tests verify that:
    - Ollama success path returns quarantine_checked=True, so generate() skips the second check
    - Escalation path returns quarantine_checked=False, so generate() checks only once
    """

    def test_ollama_success_returns_quarantine_checked_true(self, monkeypatch):
        """When Ollama succeeds and passes quarantine, quarantine_checked should be True."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to succeed
        def mock_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(text="## Directly Relevant\n**Item** — matters. [link]",
                                               cost_usd=0.0, exit_code=0, stderr="")

        # Mock safety-monitor to pass
        def mock_quarantine(text, **kwargs):
            return True  # Pass quarantine

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)
        monkeypatch.setattr("research_digest.pass_or_quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        # Verify that quarantine_checked is True (don't check again in generate())
        assert quarantine_checked is True
        assert backend == "ollama"
        assert was_escalated is False

    def test_claude_escalation_returns_quarantine_checked_false(self, monkeypatch):
        """When escalating to Claude, quarantine_checked should be False (needs checking in generate())."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to fail
        def mock_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(text="", cost_usd=0.0, exit_code=1,
                                               stderr="ollama dead")

        # Mock Claude to succeed
        def mock_claude(prompt):
            return "## Directly Relevant\n**Item** — matters. [link]", "claude", False

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)
        monkeypatch.setattr("research_digest._run_synthesis_claude", mock_claude)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        # Verify that quarantine_checked is False (should check in generate())
        assert quarantine_checked is False
        assert backend == "claude"
        assert was_escalated is True

    def test_ollama_quarantine_escalation_returns_checked_false(self, monkeypatch):
        """When Ollama is quarantined and we escalate to Claude, quarantine_checked should be False."""
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to succeed but be quarantined
        def mock_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(text="## Content\n**Item** — risky. [link]",
                                               cost_usd=0.0, exit_code=0, stderr="")

        # Mock safety-monitor to reject Ollama's output
        def mock_quarantine(text, **kwargs):
            if "risky" in text:
                return False  # Quarantine
            return True

        # Mock Claude to succeed and pass
        def mock_claude(prompt):
            return "## Safe\n**Item** — safe. [link]", "claude", False

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_ollama)
        monkeypatch.setattr("research_digest.pass_or_quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest._run_synthesis_claude", mock_claude)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        text, backend, was_escalated, quarantine_checked = rd._run_synthesis("test prompt")

        # Verify that quarantine_checked is False (Claude result needs checking in generate())
        assert quarantine_checked is False
        assert backend == "claude"
        assert was_escalated is True


class TestGenerateWithEscalation:
    """Test the generate() function with escalation and differentiated notify messages."""

    def test_ollama_failed_claude_succeeded_no_quarantine(self, tmp_path, monkeypatch):
        """When Ollama failed but Claude succeeded and passed safety-monitor."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock data loading
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock synthesis to escalate and succeed
        def mock_synthesis(prompt):
            return "## Recovered\n**Item** — recovered. [link]", "claude", True, False

        monkeypatch.setattr("research_digest._run_synthesis", mock_synthesis)

        # Mock safety monitor to pass
        monkeypatch.setattr("research_digest.pass_or_quarantine", lambda *args, **kwargs: True)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        # Track notify calls
        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is not None
        # Should NOT have notify calls (success, no quarantine)
        assert len(notify_calls) == 0

    def test_ollama_failed_claude_quarantined(self, tmp_path, monkeypatch):
        """When Ollama failed and Claude escalation was quarantined, differentiate message."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock data loading
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock synthesis to escalate and get valid content
        def mock_synthesis(prompt):
            return "## Some content\n**Item** — content. [link]", "claude", True, False

        monkeypatch.setattr("research_digest._run_synthesis", mock_synthesis)

        # Mock safety monitor to quarantine
        monkeypatch.setattr("research_digest.pass_or_quarantine", lambda *args, **kwargs: False)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        # Track notify calls
        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is not None
        assert len(notify_calls) == 1
        # Should have the escalation-specific message
        title, msg = notify_calls[0]
        assert "ollama failed" in title.lower()
        assert "claude" in title.lower() or "escalation" in msg.lower()

    def test_direct_claude_quarantined_different_message(self, tmp_path, monkeypatch):
        """When Claude was selected directly (not escalation) and quarantined, different message."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.delenv("COLONY_SYNTH_BACKEND", raising=False)  # Default to Claude

        # Mock data loading
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock synthesis to use Claude directly (no escalation)
        def mock_synthesis(prompt):
            return "## Some content\n**Item** — content. [link]", "claude", False, False

        monkeypatch.setattr("research_digest._run_synthesis", mock_synthesis)

        # Mock safety monitor to quarantine
        monkeypatch.setattr("research_digest.pass_or_quarantine", lambda *args, **kwargs: False)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        # Track notify calls
        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is not None
        assert len(notify_calls) == 1
        # Should have the standard (non-escalation) message
        title, msg = notify_calls[0]
        assert title == "MARVIN research-colony quarantined"
        assert "ollama" not in title.lower()

    def test_ollama_success_no_double_quarantine_check(self, tmp_path, monkeypatch):
        """When Ollama succeeds and passes quarantine, generate() should NOT call pass_or_quarantine again."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock data loading
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock synthesis to return ollama with quarantine_checked=True
        def mock_synthesis(prompt):
            return "## Ollama content\n**Item** — from ollama. [link]", "ollama", False, True

        monkeypatch.setattr("research_digest._run_synthesis", mock_synthesis)

        # Track quarantine calls — should NOT be called in generate()
        quarantine_calls = []
        def mock_quarantine(text, **kwargs):
            quarantine_calls.append(text)
            return True
        monkeypatch.setattr("research_digest.pass_or_quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        result = research_digest.generate()

        assert result is not None
        # Verify pass_or_quarantine was NOT called in generate() (already checked in _run_synthesis)
        assert len(quarantine_calls) == 0

    def test_claude_escalation_checks_once_in_generate(self, tmp_path, monkeypatch):
        """When Claude is used (escalation), generate() should call pass_or_quarantine exactly once."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock data loading
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock synthesis to escalate to Claude (quarantine_checked=False)
        def mock_synthesis(prompt):
            return "## Claude content\n**Item** — from claude. [link]", "claude", True, False

        monkeypatch.setattr("research_digest._run_synthesis", mock_synthesis)

        # Track quarantine calls — should be called exactly once
        quarantine_calls = []
        def mock_quarantine(text, **kwargs):
            quarantine_calls.append(text)
            return True
        monkeypatch.setattr("research_digest.pass_or_quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        result = research_digest.generate()

        assert result is not None
        # Verify pass_or_quarantine was called exactly once in generate()
        assert len(quarantine_calls) == 1
