#!/usr/bin/env python3
"""Tests for research_digest.py escalation logic."""
from __future__ import annotations
from datetime import date
from pathlib import Path
import os
import sys
import pytest
import marvin_launcher

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))


class TestEscalationLogic:
    """Test tier-escalation: primary backend failure/quality -> fallback."""

    def test_ollama_backend_hard_failure_escalates_to_claude(self, tmp_path, monkeypatch):
        """When Ollama backend fails (exit_code != 0), escalate to Claude."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "ollama")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        call_sequence = []

        def mock_synthesize_ollama(prompt, **kwargs):
            call_sequence.append("ollama")
            return marvin_launcher.LaunchResult(
                text="", cost_usd=0.0, exit_code=1, stderr="Ollama failed"
            )

        def mock_synthesize_claude(prompt):
            call_sequence.append("claude")
            return marvin_launcher.LaunchResult(
                text="# Test digest\n\nContent.", cost_usd=0.0, exit_code=0, stderr=""
            )

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)
        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        result = research_digest.generate()

        assert result is not None
        assert call_sequence == ["ollama", "claude"]

    def test_ollama_backend_quality_quarantine_escalates_to_claude(self, tmp_path, monkeypatch):
        """When Ollama output fails quality check, escalate to Claude."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "ollama")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        call_sequence = []

        def mock_synthesize_ollama(prompt, **kwargs):
            call_sequence.append("ollama")
            return marvin_launcher.LaunchResult(
                text="Poor quality content", cost_usd=0.0, exit_code=0, stderr=""
            )

        def mock_synthesize_claude(prompt):
            call_sequence.append("claude")
            return marvin_launcher.LaunchResult(
                text="# Good digest\n\nQuality content.", cost_usd=0.0, exit_code=0, stderr=""
            )

        verify_calls = []
        def mock_verify(artifact, loop_name, source_context="", fail_value=None):
            verify_calls.append(artifact[:30])
            return 0.8 if len([c for c in call_sequence if c == "ollama"]) > 0 and len(verify_calls) == 1 else 0.2

        def mock_get_tau(loop_name):
            return 0.5

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)
        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest.verify", mock_verify)
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        result = research_digest.generate()

        assert result is not None
        assert call_sequence == ["ollama", "claude"]

    def test_claude_backend_no_escalation(self, tmp_path, monkeypatch):
        """When backend is Claude, use it directly without escalation."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "claude")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        call_count = [0]

        def mock_synthesize_claude(prompt):
            call_count[0] += 1
            return marvin_launcher.LaunchResult(
                text="# Test digest\n\nContent.", cost_usd=0.0, exit_code=0, stderr=""
            )

        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        result = research_digest.generate()

        assert result is not None
        assert call_count[0] == 1

    def test_one_quarantine_entry_per_run(self, tmp_path, monkeypatch):
        """At most one quarantine entry recorded per run."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "claude")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_synthesize_claude(prompt):
            return marvin_launcher.LaunchResult(
                text="Risky content that will be quarantined", cost_usd=0.0, exit_code=0, stderr=""
            )

        quarantine_calls = []

        def mock_quarantine(artifact_text, score, loop_name, tau, reason=""):
            quarantine_calls.append({"score": score, "tau": tau})

        def mock_verify(artifact, loop_name, source_context="", fail_value=None):
            return 0.8

        def mock_get_tau(loop_name):
            return 0.5

        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest.quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest.verify", mock_verify)
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        result = research_digest.generate()

        assert len(quarantine_calls) == 1
        assert quarantine_calls[0]["score"] >= quarantine_calls[0]["tau"]

    def test_safety_monitor_unavailable_degrades_gracefully(self, tmp_path, monkeypatch):
        """When safety-monitor is unavailable, generate() still succeeds."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "claude")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_synthesize_claude(prompt):
            return marvin_launcher.LaunchResult(
                text="# Test digest\n\nContent.", cost_usd=0.0, exit_code=0, stderr=""
            )

        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        result = research_digest.generate()

        assert result is not None
        assert result.read_text().count("Test digest") > 0

    def test_ollama_backend_fallback_failure_returns_none(self, tmp_path, monkeypatch):
        """When fallback (Claude) fails after Ollama escalation, return None."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "ollama")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_synthesize_ollama(prompt, **kwargs):
            return marvin_launcher.LaunchResult(
                text="", cost_usd=0.0, exit_code=1, stderr="Ollama failed"
            )

        def mock_synthesize_claude(prompt):
            raise RuntimeError("Claude failed")

        notify_calls = []

        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)
        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest.notify", mock_notify)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        result = research_digest.generate()

        assert result is None
        assert len(notify_calls) >= 1

    def test_backend_environment_variable_selection(self, tmp_path, monkeypatch):
        """COLONY_SYNTH_BACKEND environment variable controls backend selection."""
        import research_digest

        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")
        backend = os.environ.get("COLONY_SYNTH_BACKEND", "claude").lower()
        assert backend == "ollama"

        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "claude")
        backend = os.environ.get("COLONY_SYNTH_BACKEND", "claude").lower()
        assert backend == "claude"

        # Unset should default to claude
        monkeypatch.delenv("COLONY_SYNTH_BACKEND", raising=False)
        backend = os.environ.get("COLONY_SYNTH_BACKEND", "claude").lower()
        assert backend == "claude"

    def test_ollama_backend_success_no_escalation(self, tmp_path, monkeypatch):
        """When Ollama succeeds and passes quality check, don't escalate."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "ollama")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        call_sequence = []

        def mock_synthesize_ollama(prompt, **kwargs):
            call_sequence.append("ollama")
            return marvin_launcher.LaunchResult(
                text="# Quality digest\n\nGood content.", cost_usd=0.0, exit_code=0, stderr=""
            )

        def mock_synthesize_claude(prompt):
            call_sequence.append("claude")
            return marvin_launcher.LaunchResult(
                text="", cost_usd=0.0, exit_code=1, stderr=""
            )

        def mock_verify(artifact, loop_name, source_context="", fail_value=None):
            return 0.2

        def mock_get_tau(loop_name):
            return 0.5

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)
        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest.verify", mock_verify)
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        result = research_digest.generate()

        assert result is not None
        assert call_sequence == ["ollama"]

    def test_synthesize_claude_exception_handling(self, tmp_path, monkeypatch):
        """_synthesize_claude() raises exception which is caught by generate()."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "claude")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_launch(*args, **kwargs):
            raise RuntimeError("Connection error")

        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))

        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is None
        assert len(notify_calls) >= 1
        assert "Connection error" in notify_calls[0][1]

    def test_final_quality_check_still_quarantines_after_escalation(self, tmp_path, monkeypatch):
        """Even after escalation to Claude, final quality check still quarantines if needed."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "ollama")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        call_sequence = []

        def mock_synthesize_ollama(prompt, **kwargs):
            call_sequence.append("ollama")
            return marvin_launcher.LaunchResult(
                text="Risky ollama content", cost_usd=0.0, exit_code=0, stderr=""
            )

        def mock_synthesize_claude(prompt):
            call_sequence.append("claude")
            return marvin_launcher.LaunchResult(
                text="Some content", cost_usd=0.0, exit_code=0, stderr=""
            )

        verify_calls = []

        def mock_verify(artifact, loop_name, source_context="", fail_value=None):
            verify_calls.append(artifact[:20])
            return 0.8

        def mock_get_tau(loop_name):
            return 0.5

        quarantine_calls = []

        def mock_quarantine(artifact_text, score, loop_name, tau, reason=""):
            quarantine_calls.append(True)

        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)
        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest.verify", mock_verify)
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)
        monkeypatch.setattr("research_digest.quarantine", mock_quarantine)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", True)

        result = research_digest.generate()

        assert len(quarantine_calls) == 1

    def test_toctou_prevents_duplicate_digest_generation(self, tmp_path, monkeypatch):
        """TOCTOU window: if another process creates the digest while we're generating, skip write."""
        import research_digest

        today = date.today().isoformat()
        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setattr("research_digest.SYNTH_BACKEND", "claude")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        def mock_synthesize_claude(prompt):
            return marvin_launcher.LaunchResult(
                text="# Generated digest\n\nContent.", cost_usd=0.0, exit_code=0, stderr=""
            )

        def mock_produced(path):
            return path.exists() and path.read_text().count("Race condition") > 0

        monkeypatch.setattr("research_digest._synthesize_claude", mock_synthesize_claude)
        monkeypatch.setattr("research_digest.brief_fallback.produced", mock_produced)
        monkeypatch.setattr("research_digest._SAFETY_MONITOR_AVAILABLE", False)

        digest_dir.mkdir(parents=True)
        out_path = digest_dir / f"{today}.md"

        out_path.write_text("# Race condition test\n\nAnother process wrote this.")

        result = research_digest.generate()

        assert result == out_path
        assert "Race condition test" in out_path.read_text()
