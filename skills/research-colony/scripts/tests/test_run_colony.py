#!/usr/bin/env python3
"""Tests for run_colony.py — gate and TOCTOU handling."""
from __future__ import annotations
from datetime import date
from pathlib import Path
import os
import sys
import pytest

# Add paths for imports
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))

import brief_fallback


class TestRunColonyGate:
    """Test that the fallback gate skips the entire colony run when appropriate."""

    def test_gate_off_skips_the_whole_colony_run(self, tmp_path, monkeypatch):
        """If should_run() returns False, main() should not run any steps."""
        import run_colony
        import source_monitor
        import correlate

        # Mock should_run to return False
        def mock_should_run(*args, **kwargs):
            return brief_fallback.Decision(False, "fallback: skipping")
        monkeypatch.setattr("brief_fallback.should_run", mock_should_run)

        # Mock the steps to track if they're called
        called = {"source_monitor": False, "correlate": False}

        def mock_source_monitor_main():
            called["source_monitor"] = True

        def mock_correlate():
            called["correlate"] = True
            return []

        monkeypatch.setattr("source_monitor.main", mock_source_monitor_main)
        monkeypatch.setattr("correlate.correlate", mock_correlate)

        # Run main
        result = run_colony.main()

        # Assert steps were not called
        assert called["source_monitor"] is False
        assert called["correlate"] is False
        assert result == 0

    def test_should_run_called_with_explicit_parameters(self, monkeypatch):
        """should_run() is called with usual_hour=9, usual_minute=0."""
        import run_colony
        import source_monitor
        import correlate

        # Track calls to should_run
        calls = []

        def mock_should_run(*args, **kwargs):
            calls.append(kwargs)
            return brief_fallback.Decision(False, "test: skipping")
        monkeypatch.setattr("brief_fallback.should_run", mock_should_run)

        # Mock the steps to prevent them from running
        monkeypatch.setattr("source_monitor.main", lambda: None)
        monkeypatch.setattr("correlate.correlate", lambda: [])

        # Run main
        run_colony.main()

        # Verify should_run was called with the right parameters
        assert len(calls) == 1
        assert calls[0].get("usual_hour") == 9
        assert calls[0].get("usual_minute") == 0

    def test_research_digest_toctou_uses_produced(self, tmp_path, monkeypatch):
        """If digest file has valid content, don't rebuild it."""
        import research_digest
        from datetime import date

        today = date.today().isoformat()
        digest_dir = tmp_path / "research-digest"
        digest_dir.mkdir(parents=True)
        out_path = digest_dir / f"{today}.md"

        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Pre-create the file with valid content to simulate a race condition
        existing_content = "# Existing research digest from another process\n\nRace condition test."
        out_path.write_text(existing_content)

        # Mock the data loading functions
        def mock_load_today_cache():
            return [{"title": "item1", "url": "http://example.com", "source": "arXiv"}]

        def mock_load_correlated_from_chroma():
            return []

        # Mock the marvin_launcher.launch to return content
        def mock_launch(*args, **kwargs):
            class Result:
                exit_code = 0
                text = "# New research digest\n\nThis should not overwrite existing content."
                stderr = ""
            return Result()

        monkeypatch.setattr("research_digest.load_today_cache", mock_load_today_cache)
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", mock_load_correlated_from_chroma)
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Run generate
        result = research_digest.generate()

        # Assert the original content was NOT overwritten
        assert out_path.read_text() == existing_content
        # But the function returns the path
        assert result == out_path


class TestSourceMonitorErrorHandling:
    """Test source_monitor error handling for empty results."""

    def test_empty_sources_skip_cache_save(self, tmp_path, monkeypatch, capsys):
        """If all sources return empty, don't call save_raw_cache."""
        import source_monitor

        cache_dir = tmp_path / "research-feed"
        monkeypatch.setattr("source_monitor.CACHE_DIR", cache_dir)

        # Mock all fetch functions to return empty
        monkeypatch.setattr("source_monitor.fetch_arxiv", lambda: [])
        monkeypatch.setattr("source_monitor.fetch_github", lambda: [])
        monkeypatch.setattr("source_monitor.fetch_hackernews", lambda: [])

        # Mock store_items to track if called
        store_called = []
        def mock_store_items(items):
            store_called.append(len(items))
            return 0
        monkeypatch.setattr("source_monitor.store_items", mock_store_items)

        result = source_monitor.main()

        # Verify error message printed
        captured = capsys.readouterr()
        assert "[colony] ERROR: all sources returned 0 items" in captured.err

        # Verify cache file was not created
        assert not cache_dir.exists()

        # Verify store_items was still called (with empty list)
        assert store_called == [0]
        assert result == 0


class TestResearchDigestErrorHandling:
    """Test research_digest error handling and notifications."""

    def test_no_items_notifies_and_returns_none(self, tmp_path, monkeypatch):
        """When no items in cache, notify and return None."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load functions
        monkeypatch.setattr("research_digest.load_today_cache", lambda: [])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Track notify calls
        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is None
        assert len(notify_calls) == 1
        assert notify_calls[0][0] == "MARVIN research-colony failed"
        assert "no items fetched" in notify_calls[0][1]

    def test_claude_exception_notifies_and_returns_none(self, tmp_path, monkeypatch):
        """When claude call raises exception, notify and return None."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load functions with valid data
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock marvin_launcher to raise exception
        def mock_launch(*args, **kwargs):
            raise RuntimeError("Connection timeout")
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Track notify calls
        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is None
        assert len(notify_calls) == 1
        assert notify_calls[0][0] == "MARVIN research-colony failed"
        assert "claude call failed" in notify_calls[0][1]
        assert "Connection timeout" in notify_calls[0][1]

    def test_claude_bad_exit_code_notifies_and_returns_none(self, tmp_path, monkeypatch):
        """When claude call returns bad exit code, notify and return None."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load functions with valid data
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock marvin_launcher to return bad exit code
        def mock_launch(*args, **kwargs):
            class Result:
                exit_code = 1
                text = ""
                stderr = "Model error occurred"
            return Result()
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Track notify calls
        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is None
        assert len(notify_calls) == 1
        assert notify_calls[0][0] == "MARVIN research-colony failed"
        assert "claude call failed" in notify_calls[0][1]

    def test_claude_empty_text_notifies_and_returns_none(self, tmp_path, monkeypatch):
        """When claude call returns empty text, notify and return None."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load functions with valid data
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Mock marvin_launcher to return empty text
        def mock_launch(*args, **kwargs):
            class Result:
                exit_code = 0
                text = "   "  # whitespace only
                stderr = ""
            return Result()
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Track notify calls
        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        assert result is None
        assert len(notify_calls) == 1
        assert notify_calls[0][0] == "MARVIN research-colony failed"


class TestRunColonyReturnCode:
    """Test run_colony return code behavior."""

    def test_returns_1_when_digest_not_written(self, tmp_path, monkeypatch, capsys):
        """run_colony should return 1 when digest generation fails."""
        import run_colony
        import source_monitor
        import correlate
        import research_digest

        # Mock should_run to allow the run
        def mock_should_run(*args, **kwargs):
            return brief_fallback.Decision(True, "proceed")
        monkeypatch.setattr("run_colony.brief_fallback.should_run", mock_should_run)

        # Mock steps: source_monitor and correlate succeed
        monkeypatch.setattr("source_monitor.main", lambda: 0)
        monkeypatch.setattr("correlate.correlate", lambda: [])

        # Mock research_digest to fail (return None)
        monkeypatch.setattr("research_digest.generate", lambda correlated=None: None)

        result = run_colony.main()

        # Should return 1 on failure
        assert result == 1

        # Verify error message printed
        captured = capsys.readouterr()
        assert "no digest written — see errors above" in captured.err

    def test_returns_0_when_digest_written(self, tmp_path, monkeypatch, capsys):
        """run_colony should return 0 when digest is successfully written."""
        import run_colony
        import source_monitor
        import correlate
        import research_digest

        # Mock should_run to allow the run
        def mock_should_run(*args, **kwargs):
            return brief_fallback.Decision(True, "proceed")
        monkeypatch.setattr("run_colony.brief_fallback.should_run", mock_should_run)

        # Mock steps
        monkeypatch.setattr("source_monitor.main", lambda: 0)
        monkeypatch.setattr("correlate.correlate", lambda: [])

        # Mock research_digest to succeed
        fake_path = tmp_path / "digest.md"
        monkeypatch.setattr("research_digest.generate", lambda correlated=None: fake_path)

        result = run_colony.main()

        # Should return 0 on success
        assert result == 0

        # Verify success message printed
        captured = capsys.readouterr()
        assert "done — digest at" in captured.err


class TestCorrelatedParameter:
    """Test the correlated parameter functionality in research_digest.generate()."""

    def test_generate_uses_provided_correlated_list(self, tmp_path, monkeypatch):
        """When correlated is provided, use it directly instead of loading from ChromaDB."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load_today_cache with valid data
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])

        # Track whether load_correlated_from_chroma was called
        chroma_called = []
        def mock_load_correlated():
            chroma_called.append(True)
            return [{"title": "chroma_item", "url": "http://chroma.com", "source": "chroma"}]
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", mock_load_correlated)

        # Provide correlated items directly
        provided_correlated = [
            {"title": "provided_item1", "url": "http://provided1.com", "source": "provided"},
            {"title": "provided_item2", "url": "http://provided2.com", "source": "provided"}
        ]

        # Mock marvin_launcher to return success
        def mock_launch(*args, **kwargs):
            class Result:
                exit_code = 0
                text = "# Test digest\n\nTest content."
                stderr = ""
            return Result()
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Call generate with provided correlated
        result = research_digest.generate(correlated=provided_correlated)

        # Verify generate succeeded
        assert result is not None
        # Verify load_correlated_from_chroma was NOT called
        assert len(chroma_called) == 0

    def test_generate_falls_back_to_chroma_when_correlated_none(self, tmp_path, monkeypatch):
        """When correlated is None, fall back to loading from ChromaDB."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load_today_cache with valid data
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])

        # Track whether load_correlated_from_chroma was called
        chroma_called = []
        def mock_load_correlated():
            chroma_called.append(True)
            return [{"title": "chroma_item", "url": "http://chroma.com", "source": "chroma"}]
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", mock_load_correlated)

        # Mock marvin_launcher to return success
        def mock_launch(*args, **kwargs):
            class Result:
                exit_code = 0
                text = "# Test digest\n\nTest content."
                stderr = ""
            return Result()
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Call generate with None (explicit)
        result = research_digest.generate(correlated=None)

        # Verify generate succeeded
        assert result is not None
        # Verify load_correlated_from_chroma WAS called
        assert len(chroma_called) == 1

    def test_generate_falls_back_to_chroma_when_no_argument(self, tmp_path, monkeypatch):
        """When no correlated argument provided, fall back to loading from ChromaDB."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load_today_cache with valid data
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])

        # Track whether load_correlated_from_chroma was called
        chroma_called = []
        def mock_load_correlated():
            chroma_called.append(True)
            return [{"title": "chroma_item", "url": "http://chroma.com", "source": "chroma"}]
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", mock_load_correlated)

        # Mock marvin_launcher to return success
        def mock_launch(*args, **kwargs):
            class Result:
                exit_code = 0
                text = "# Test digest\n\nTest content."
                stderr = ""
            return Result()
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Call generate with no arguments
        result = research_digest.generate()

        # Verify generate succeeded
        assert result is not None
        # Verify load_correlated_from_chroma WAS called
        assert len(chroma_called) == 1

    def test_run_colony_passes_correlated_to_generate(self, tmp_path, monkeypatch):
        """run_colony.main() should pass correlated from correlate.correlate() to generate()."""
        import run_colony
        import source_monitor
        import correlate

        # Mock should_run to allow the run
        def mock_should_run(*args, **kwargs):
            return brief_fallback.Decision(True, "proceed")
        monkeypatch.setattr("run_colony.brief_fallback.should_run", mock_should_run)

        # Mock source_monitor.main
        monkeypatch.setattr("source_monitor.main", lambda: 0)

        # Mock correlate.correlate to return test data
        test_correlated = [
            {"title": "test_item", "url": "http://test.com", "source": "test"}
        ]
        monkeypatch.setattr("correlate.correlate", lambda: test_correlated)

        # Track the correlated argument passed to generate
        generate_calls = []
        def mock_generate(correlated=None):
            generate_calls.append(correlated)
            fake_path = tmp_path / "digest.md"
            return fake_path
        monkeypatch.setattr("run_colony.research_digest.generate", mock_generate)

        # Run main
        result = run_colony.main()

        # Verify generate was called with the correlated data
        assert len(generate_calls) == 1
        assert generate_calls[0] == test_correlated

    def test_empty_correlated_list_uses_provided(self, tmp_path, monkeypatch):
        """When correlated is an empty list, use it (don't fall back to ChromaDB)."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        # Mock load_today_cache with valid data
        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])

        # Track whether load_correlated_from_chroma was called
        chroma_called = []
        def mock_load_correlated():
            chroma_called.append(True)
            return [{"title": "chroma_item", "url": "http://chroma.com", "source": "chroma"}]
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", mock_load_correlated)

        # Mock marvin_launcher to return success
        def mock_launch(*args, **kwargs):
            class Result:
                exit_code = 0
                text = "# Test digest\n\nTest content."
                stderr = ""
            return Result()
        monkeypatch.setattr("research_digest.marvin_launcher.launch", mock_launch)

        # Call generate with empty list
        result = research_digest.generate(correlated=[])

        # Verify generate succeeded
        assert result is not None
        # Verify load_correlated_from_chroma was NOT called (empty list is falsy but provided)
        assert len(chroma_called) == 0


class TestBackendEscalation:
    """Test backend selection and escalation behavior."""

    def test_ollama_succeeds_passes_quality_gate(self, tmp_path, monkeypatch):
        """Ollama succeeds, passes quality gate → ships as-is; no escalation."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Mock Ollama to succeed
        def mock_synthesize_ollama(prompt):
            return "# Research Digest\n\nValid content."
        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)

        # Mock verify to return passing (not risky)
        def mock_verify(text, **kwargs):
            return {"risky": False, "score": 0.1}
        monkeypatch.setattr("research_digest.verify", mock_verify)

        def mock_get_tau(loop_name):
            return 0.5
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)

        # Mock pass_or_quarantine to track if called
        quarantine_calls = []
        def mock_quarantine(text, **kwargs):
            quarantine_calls.append(text)
            return True
        monkeypatch.setattr("research_digest.quarantine", mock_quarantine)

        result = research_digest.generate()

        # Quarantine was not called (not risky, so no recording needed)
        assert len(quarantine_calls) == 0
        # Digest was written
        assert result is not None

    def test_ollama_scores_risky_claude_escalation_passes(self, tmp_path, monkeypatch):
        """Ollama scores risky, Claude escalation succeeds and passes → Claude's text ships, no quarantine entry."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        ollama_text = "# Ollama Digest\n\nRisky content."
        claude_text = "# Claude Digest\n\nSafe content."

        def mock_synthesize_ollama(prompt):
            return ollama_text
        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)

        def mock_run_claude(prompt):
            return claude_text
        monkeypatch.setattr("research_digest._run_claude_synthesis", mock_run_claude)

        # Mock verify: Ollama is risky, Claude is not
        verify_calls = []
        def mock_verify(text, **kwargs):
            verify_calls.append(text)
            if text == ollama_text:
                return {"risky": True, "score": 0.7}
            elif text == claude_text:
                return {"risky": False, "score": 0.2}
            return {"risky": False, "score": 0.0}
        monkeypatch.setattr("research_digest.verify", mock_verify)

        def mock_get_tau(loop_name):
            return 0.5
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)

        quarantine_calls = []
        def mock_quarantine(text, **kwargs):
            quarantine_calls.append(text)
            return True
        monkeypatch.setattr("research_digest.quarantine", mock_quarantine)

        result = research_digest.generate()

        # Verify was called twice (Ollama text, then Claude text after escalation)
        assert len(verify_calls) == 2
        assert verify_calls[0] == ollama_text
        assert verify_calls[1] == claude_text

        # Quarantine was NOT called (Claude text passed, so no need to record)
        assert len(quarantine_calls) == 0

        # Digest was written with Claude's text
        assert result is not None
        content = result.read_text()
        assert "Claude Digest" in content

    def test_ollama_scores_risky_claude_also_scores_risky(self, tmp_path, monkeypatch):
        """Ollama scores risky, Claude escalation also scores risky → one quarantine entry for Claude's text."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        ollama_text = "# Ollama Digest\n\nRisky content."
        claude_text = "# Claude Digest\n\nAlso risky content."

        def mock_synthesize_ollama(prompt):
            return ollama_text
        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)

        def mock_run_claude(prompt):
            return claude_text
        monkeypatch.setattr("research_digest._run_claude_synthesis", mock_run_claude)

        # Both are risky
        def mock_verify(text, **kwargs):
            return {"risky": True, "score": 0.8}
        monkeypatch.setattr("research_digest.verify", mock_verify)

        def mock_get_tau(loop_name):
            return 0.5
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)

        quarantine_calls = []
        def mock_quarantine(text, **kwargs):
            quarantine_calls.append(text)
            return True
        monkeypatch.setattr("research_digest.quarantine", mock_quarantine)

        result = research_digest.generate()

        # Exactly one quarantine call for Claude's text
        assert len(quarantine_calls) == 1
        assert claude_text in quarantine_calls[0]
        # Ollama's text was never recorded (superseded by Claude)

    def test_ollama_fails_outright_escalates_to_claude(self, tmp_path, monkeypatch):
        """Ollama fails (empty text), escalates to Claude which succeeds → Claude's digest ships, no quarantine."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        claude_text = "# Claude Digest\n\nValid content from escalation."

        # Ollama raises exception
        def mock_synthesize_ollama(prompt):
            raise Exception("Ollama daemon not running")
        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)

        # Claude succeeds
        def mock_run_claude(prompt):
            return claude_text
        monkeypatch.setattr("research_digest._run_claude_synthesis", mock_run_claude)

        def mock_verify(text, **kwargs):
            return {"risky": False, "score": 0.1}
        monkeypatch.setattr("research_digest.verify", mock_verify)

        def mock_get_tau(loop_name):
            return 0.5
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)

        quarantine_calls = []
        def mock_quarantine(text, **kwargs):
            quarantine_calls.append(text)
            return True
        monkeypatch.setattr("research_digest.quarantine", mock_quarantine)

        result = research_digest.generate()

        # No quarantine (Claude succeeded)
        assert len(quarantine_calls) == 0
        # Digest written with Claude's content
        assert result is not None

    def test_both_backends_fail_notifies_once_returns_none(self, tmp_path, monkeypatch):
        """Both Ollama and Claude fail → notify once, return None, no quarantine."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "ollama")

        # Both fail
        def mock_synthesize_ollama(prompt):
            raise Exception("Ollama failed")
        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)

        def mock_run_claude(prompt):
            raise Exception("Claude failed")
        monkeypatch.setattr("research_digest._run_claude_synthesis", mock_run_claude)

        notify_calls = []
        def mock_notify(title, msg, **kwargs):
            notify_calls.append((title, msg))
        monkeypatch.setattr("research_digest.notify", mock_notify)

        result = research_digest.generate()

        # Notify called exactly once
        assert len(notify_calls) == 1
        assert "research-colony failed" in notify_calls[0][0]
        # Return None
        assert result is None

    def test_explicit_claude_backend_no_escalation(self, tmp_path, monkeypatch):
        """Explicit COLONY_SYNTH_BACKEND=claude: no escalation attempted."""
        import research_digest

        cache_dir = tmp_path / "research-feed"
        digest_dir = tmp_path / "research-digest"
        monkeypatch.setattr("research_digest.CACHE_DIR", cache_dir)
        monkeypatch.setattr("research_digest.DIGEST_DIR", digest_dir)
        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "claude")

        monkeypatch.setattr("research_digest.load_today_cache",
                           lambda: [{"title": "item1", "url": "http://example.com", "source": "test"}])
        monkeypatch.setattr("research_digest.load_correlated_from_chroma", lambda: [])

        # Ollama should not be called
        ollama_called = []
        def mock_synthesize_ollama(prompt):
            ollama_called.append(True)
            raise Exception("Ollama should not be called")
        monkeypatch.setattr("research_digest._synthesize_ollama", mock_synthesize_ollama)

        def mock_run_claude(prompt):
            return "# Claude Digest"
        monkeypatch.setattr("research_digest._run_claude_synthesis", mock_run_claude)

        def mock_verify(text, **kwargs):
            return {"risky": True, "score": 0.8}
        monkeypatch.setattr("research_digest.verify", mock_verify)

        def mock_get_tau(loop_name):
            return 0.5
        monkeypatch.setattr("research_digest.get_tau", mock_get_tau)

        quarantine_calls = []
        def mock_quarantine(text, **kwargs):
            quarantine_calls.append(text)
            return True
        monkeypatch.setattr("research_digest.quarantine", mock_quarantine)

        result = research_digest.generate()

        # Ollama was not called
        assert len(ollama_called) == 0
        # Quarantine was called (Claude is risky, no escalation path)
        assert len(quarantine_calls) == 1

    def test_run_colony_sets_backend_default(self, tmp_path, monkeypatch):
        """run_colony.main() sets COLONY_SYNTH_BACKEND=ollama before calling generate()."""
        import run_colony

        # Clear the env var if set
        monkeypatch.delenv("COLONY_SYNTH_BACKEND", raising=False)

        # Mock should_run to allow the run
        def mock_should_run(*args, **kwargs):
            return brief_fallback.Decision(True, "proceed")
        monkeypatch.setattr("run_colony.brief_fallback.should_run", mock_should_run)

        # Mock steps
        monkeypatch.setattr("run_colony.source_monitor.main", lambda: 0)
        monkeypatch.setattr("run_colony.correlate.correlate", lambda: [])

        # Track the env var value at the time generate is called
        env_at_generate_call = []
        def mock_generate(correlated=None):
            env_at_generate_call.append(os.environ.get("COLONY_SYNTH_BACKEND"))
            fake_path = tmp_path / "digest.md"
            fake_path.write_text("test")
            return fake_path
        monkeypatch.setattr("run_colony.research_digest.generate", mock_generate)

        result = run_colony.main()

        # generate was called with backend set to ollama
        assert len(env_at_generate_call) == 1
        assert env_at_generate_call[0] == "ollama"

    def test_run_colony_respects_explicit_backend_override(self, tmp_path, monkeypatch):
        """If COLONY_SYNTH_BACKEND already set, run_colony.main() does not override it."""
        import run_colony

        monkeypatch.setenv("COLONY_SYNTH_BACKEND", "claude")

        # Mock should_run to allow the run
        def mock_should_run(*args, **kwargs):
            return brief_fallback.Decision(True, "proceed")
        monkeypatch.setattr("run_colony.brief_fallback.should_run", mock_should_run)

        # Mock steps
        monkeypatch.setattr("run_colony.source_monitor.main", lambda: 0)
        monkeypatch.setattr("run_colony.correlate.correlate", lambda: [])

        # Track the env var value at the time generate is called
        env_at_generate_call = []
        def mock_generate(correlated=None):
            env_at_generate_call.append(os.environ.get("COLONY_SYNTH_BACKEND"))
            fake_path = tmp_path / "digest.md"
            fake_path.write_text("test")
            return fake_path
        monkeypatch.setattr("run_colony.research_digest.generate", mock_generate)

        result = run_colony.main()

        # generate was called with backend still claude (not overridden)
        assert len(env_at_generate_call) == 1
        assert env_at_generate_call[0] == "claude"
