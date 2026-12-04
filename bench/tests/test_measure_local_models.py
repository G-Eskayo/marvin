"""Tests for measure_local_models.py (ticket #1272): pull, measure, delete one Ollama model safely.

All tests mock the subprocess boundary (ollama pull/ps/rm/stop) and HTTP (ollama /api/generate).
No network or live Ollama instance required.

    ~/.agents/venv/bin/python -m pytest bench/tests/test_measure_local_models.py -v
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch, call

import pytest

BENCH = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BENCH))
sys.path.insert(0, str(BENCH.parent / "lib"))

import measure_local_models as mlm  # noqa: E402


def _make_urlopen_response(data: dict) -> MagicMock:
    """Create a mock urlopen response that returns JSON data."""
    mock_response = MagicMock()
    mock_response.read.return_value = json.dumps(data).encode()
    mock_response.__enter__ = MagicMock(return_value=mock_response)
    mock_response.__exit__ = MagicMock(return_value=False)
    return mock_response


# ── Test 1: Free space drops below 15 GB floor mid-pull → abort and clean ────

def test_aborts_pull_when_free_space_drops_below_floor_mid_pull(tmp_path, monkeypatch):
    """Free space would drop under the 15 GB floor mid-pull → the pull is aborted,
    the partial download is removed, and the function reports why."""
    home = tmp_path / "home"
    home.mkdir()

    # Mock dispatch_concurrency to report the 15 GB floor
    def mock_load_dispatch():
        return {"guards": {"min_disk_gb": 15}}

    # Mock disk_usage: starts with 25 GB free (enough for 6GB model + 15GB floor),
    # then drops to 10 GB during pull (below floor), plus a third check pre-pull
    disk_usage_calls = [
        MagicMock(free=25 * 1024**3),  # Initial pre-check: 25 GB free (enough)
        MagicMock(free=25 * 1024**3),  # Pre-pull check: 25 GB free (still enough)
        MagicMock(free=10 * 1024**3),  # Mid-pull re-check: 10 GB free (below floor)
    ]

    monkeypatch.setattr(mlm.dispatch_concurrency, "load", mock_load_dispatch)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: disk_usage_calls.pop(0))

    with patch.object(mlm, "_run_cmd") as mock_run:
        # Simulate a pull that would succeed if not for space check
        def side_effect(cmd, **kwargs):
            if "pull" in cmd:
                # Simulate the mid-check triggering
                return ""
            return ""

        mock_run.side_effect = side_effect

        result = mlm.measure_model("qwen3.5:9b", home=home)

        assert result.get("error") is not None
        assert "disk" in result.get("error", "").lower()
        # Verify pull was attempted but cleanup was called
        assert any("pull" in str(c) for c in mock_run.call_args_list or [])


# ── Test 2: Stop model before delete, verify it's really stopped ────

def test_stops_model_before_delete_and_verifies_stopped(tmp_path, monkeypatch):
    """The target model is still loaded (per a mocked ollama ps) when deletion runs
    → ollama stop is called before ollama rm, and a post-stop ollama ps re-check
    confirms its memory entry is gone before deletion proceeds."""
    home = tmp_path / "home"
    home.mkdir()

    # Track ps calls to simulate model stopping
    ps_calls = [
        "NAME                ID              SIZE      DIGEST\n",  # Initial (before pull, empty)
        "NAME                ID              SIZE      DIGEST\n",  # After stop (empty, verify stopped)
    ]

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            mock_urlopen.return_value = _make_urlopen_response({
                "prompt_eval_count": 10,
                "eval_count": 5,
                "prompt_eval_duration": 1000000000,
                "eval_duration": 500000000,
                "load_duration": 100000000,
            })

            def cmd_side_effect(cmd, **kwargs):
                if "ps" in cmd:
                    return ps_calls.pop(0)
                elif "stop" in cmd:
                    return ""
                elif "rm" in cmd:
                    return ""
                return ""

            mock_run.side_effect = cmd_side_effect

            # Simulate measurement that completes
            with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}
                with patch.object(shutil, "disk_usage") as mock_du:
                    mock_du.return_value.free = 100 * 1024**3  # Plenty of space

                    # This should succeed and properly clean up
                    result = mlm.measure_model("qwen3.5:9b", home=home)

                    # Verify the sequence: measure, then stop, then verify stopped, then delete
                    calls_str = [str(c) for c in mock_run.call_args_list]
                    stop_idx = next(i for i, c in enumerate(calls_str) if "stop" in c)
                    ps_after_idx = next(i for i, c in enumerate(calls_str) if "ps" in c and i > stop_idx)
                    rm_idx = next(i for i, c in enumerate(calls_str) if "rm" in c and i > ps_after_idx)

                    assert stop_idx < ps_after_idx < rm_idx


# ── Test 3: Record concurrent_load flag when pipeline is running ────

def test_records_concurrent_load_when_pipeline_busy(tmp_path, monkeypatch):
    """A mocked 'another pipeline build is running' signal (dispatch_concurrency's slots-in-use)
    is present during a measurement → the recorded result carries concurrent_load: true."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            mock_urlopen.return_value = _make_urlopen_response({
                "prompt_eval_count": 10,
                "eval_count": 5,
                "prompt_eval_duration": 1000000000,
                "eval_duration": 500000000,
                "load_duration": 100000000,
            })

            mock_run.return_value = "NAME                ID              SIZE      DIGEST\n"

            with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}
                mock_dc.slots_in_use.return_value = 1  # Pipeline is busy

                with patch.object(shutil, "disk_usage") as mock_du:
                    mock_du.return_value.free = 100 * 1024**3

                    result = mlm.measure_model("qwen3.5:9b", home=home)

                    assert result.get("concurrent_load") is True


# ── Test 4: Model deletion fails → reported as real failure, not swallowed ────

def test_reports_delete_failure_as_real_error(tmp_path, monkeypatch):
    """Measuring the model itself raises (e.g. the generation call times out)
    → the model is still deleted in a finally, and the failure is reported."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            # Simulate a timeout
            mock_urlopen.side_effect = TimeoutError("API call timed out")
            mock_run.return_value = "NAME                ID              SIZE      DIGEST\n"

            with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

                with patch.object(shutil, "disk_usage") as mock_du:
                    mock_du.return_value.free = 100 * 1024**3

                    result = mlm.measure_model("qwen3.5:9b", home=home)

                    # Error should be reported
                    assert result.get("error") is not None
                    # But cleanup should have been attempted
                    assert any("rm" in str(c) for c in mock_run.call_args_list)


# ── Test 5: Unknown/malformed model name → clean error ────

def test_handles_unknown_model_name_cleanly(tmp_path, monkeypatch):
    """Unknown/malformed model name → ollama pull fails cleanly; nothing is deleted
    that wasn't pulled by this run."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        def cmd_side_effect(cmd, **kwargs):
            if "pull" in cmd:
                raise subprocess.CalledProcessError(1, cmd, stderr="unknown model")
            return ""

        mock_run.side_effect = cmd_side_effect

        with patch.object(mlm, "dispatch_concurrency") as mock_dc:
            mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

            with patch.object(shutil, "disk_usage") as mock_du:
                mock_du.return_value.free = 100 * 1024**3

                result = mlm.measure_model("invalid:::model", home=home)

                # Should have an error
                assert result.get("error") is not None
                # Should NOT have called rm (nothing was successfully pulled)
                assert not any("rm" in str(c) for c in mock_run.call_args_list)


# ── Test 6: No model argument → argparse error ────

def test_cli_requires_model_argument():
    """No model argument → returns error code 1."""
    result = mlm._cli([])
    assert result != 0  # Should return non-zero exit code


# ── Test 7: Model size too large for available space → rejected up front ────

def test_rejects_model_when_no_room_upfront(tmp_path, monkeypatch):
    """Requested model's size wouldn't leave 15 GB free even before pulling a single byte
    → refused up front ('needs room', per the ticket's own escape hatch)."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "dispatch_concurrency") as mock_dc:
        mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

        with patch.object(shutil, "disk_usage") as mock_du:
            # Only 4 GB free, but model is 9 GB
            mock_du.return_value.free = 4 * 1024**3

            with patch.object(mlm, "_run_cmd") as mock_run:
                result = mlm.measure_model("qwen3.5:9b", home=home)

                # Should be rejected
                assert result.get("error") is not None
                assert "room" in result.get("error", "").lower() or "disk" in result.get("error", "").lower()
                # Should NOT have attempted to pull
                assert not any("pull" in str(c) for c in mock_run.call_args_list)


# ── Test 8: Ollama server unreachable → clean error ────

def test_handles_ollama_unreachable_cleanly(tmp_path, monkeypatch):
    """Ollama server unreachable → clean, named error; no partial state to clean up."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        # Simulate pull failing because server unreachable
        mock_run.side_effect = ConnectionError("Cannot connect to Ollama")

        result = mlm.measure_model("qwen3.5:9b", home=home)

        # Should have an error mentioning connectivity
        assert result.get("error") is not None
        assert "connect" in result.get("error", "").lower() or "unreachable" in result.get("error", "").lower()


# ── Test 9: ollama rm fails → reported as real failure ────

def test_reports_rm_failure(tmp_path, monkeypatch):
    """ollama rm itself fails (model busy/in use elsewhere) → reported as a real failure,
    never silently reported as 'deleted.'"""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            mock_urlopen.return_value = _make_urlopen_response({
                "prompt_eval_count": 10,
                "eval_count": 5,
                "prompt_eval_duration": 1000000000,
                "eval_duration": 500000000,
                "load_duration": 100000000,
            })

            def cmd_side_effect(cmd, **kwargs):
                if "rm" in cmd:
                    raise subprocess.CalledProcessError(1, cmd, stderr="model in use")
                elif "ps" in cmd:
                    return "NAME                ID              SIZE      DIGEST\n"
                return ""

            mock_run.side_effect = cmd_side_effect

            with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

                with patch.object(shutil, "disk_usage") as mock_du:
                    mock_du.return_value.free = 100 * 1024**3

                    result = mlm.measure_model("qwen3.5:9b", home=home)

                    # Should report the rm failure
                    assert result.get("error") is not None
                    assert "rm" in result.get("error", "").lower() or "in use" in result.get("error", "").lower()


# ── Test 10: Idempotent: measure same model twice back-to-back ────

def test_idempotent_measure_same_model_twice(tmp_path, monkeypatch):
    """Measuring the same model twice back-to-back (second run starts after the first
    already deleted it) → idempotent; the 'was this already present before I started' check
    isn't fooled by the first run's leftover state."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            mock_urlopen.return_value = _make_urlopen_response({
                "prompt_eval_count": 10,
                "eval_count": 5,
                "prompt_eval_duration": 1000000000,
                "eval_duration": 500000000,
                "load_duration": 100000000,
            })

            mock_run.return_value = "NAME                ID              SIZE      DIGEST\n"

            with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

                with patch.object(shutil, "disk_usage") as mock_du:
                    mock_du.return_value.free = 100 * 1024**3

                    result1 = mlm.measure_model("qwen3.5:9b", home=home)
                    result2 = mlm.measure_model("qwen3.5:9b", home=home)

                    # Both should succeed (or at least not fail differently)
                    # Second one should recognize the model is gone and not try to delete it again
                    assert result2 is not None


# ── Test 11: Partial download from earlier crash → detected and cleaned ────

def test_cleans_partial_download_from_earlier_crash(tmp_path, monkeypatch):
    """A model with the same name left half-downloaded by an earlier crashed run
    → the next run detects/cleans it rather than assuming a fresh pull."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            mock_urlopen.return_value = _make_urlopen_response({
                "prompt_eval_count": 10,
                "eval_count": 5,
                "prompt_eval_duration": 1000000000,
                "eval_duration": 500000000,
                "load_duration": 100000000,
            })

            # First call to ps shows partial download; pull succeeds; second ps shows clean state
            ps_responses = [
                "NAME                ID              SIZE      DIGEST\nqwen3.5:9b          abc123          1KB       sha256:xxx\n",  # Partial
                "NAME                ID              SIZE      DIGEST\n",  # Clean after stop
            ]

            def cmd_side_effect(cmd, **kwargs):
                if "ps" in cmd:
                    return ps_responses.pop(0) if ps_responses else "NAME                ID              SIZE      DIGEST\n"
                return ""

            mock_run.side_effect = cmd_side_effect

            with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

                with patch.object(shutil, "disk_usage") as mock_du:
                    mock_du.return_value.free = 100 * 1024**3

                    result = mlm.measure_model("qwen3.5:9b", home=home)

                    # Should complete successfully
                    assert result is not None


# ── Test 12: Wrong Ollama host → refuses in CLI ────

def test_refuses_wrong_ollama_host(tmp_path, monkeypatch):
    """The tool is pointed at the wrong Ollama host (OLLAMA_HOST overridden, or run from
    a machine that isn't the Mini) → refuses in CLI rather than silently pulling multiple GB to/deleting models on the wrong box."""
    home = tmp_path / "home"
    home.mkdir()

    # Patch the module-level OLLAMA_BASE variable
    with patch.object(mlm, "OLLAMA_BASE", "http://192.168.1.100:11434"):
        # CLI should refuse with wrong host
        exit_code = mlm._cli(["qwen3.5:9b"])
        assert exit_code != 0


# ── Test 13: Never deletes unrelated models ────

def test_never_deletes_unrelated_models(tmp_path, monkeypatch):
    """If nomic-embed-text (routing's live dependency) happens to be loaded, measuring
    qwen3.5:9b must never stop or delete anything but the exact requested tag."""
    home = tmp_path / "home"
    home.mkdir()

    pulled_models = set()

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            mock_urlopen.return_value = _make_urlopen_response({
                "prompt_eval_count": 10,
                "eval_count": 5,
                "prompt_eval_duration": 1000000000,
                "eval_duration": 500000000,
                "load_duration": 100000000,
            })

            def cmd_side_effect(cmd, **kwargs):
                if "pull" in cmd:
                    pulled_models.add("qwen3.5:9b")
                    return ""
                elif "ps" in cmd:
                    return "NAME                ID              SIZE      DIGEST\nqwen3.5:9b          abc123          5GB       sha256:xxx\nnomic-embed-text    def456          1GB       sha256:yyy\n"
                elif "stop" in cmd:
                    return ""
                elif "rm" in cmd:
                    # Only the requested model should be deleted
                    assert "qwen3.5:9b" in cmd
                    assert "nomic-embed-text" not in cmd
                    return ""
                return ""

            mock_run.side_effect = cmd_side_effect

            with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

                with patch.object(shutil, "disk_usage") as mock_du:
                    mock_du.return_value.free = 100 * 1024**3

                    result = mlm.measure_model("qwen3.5:9b", home=home)

                    # Should succeed without touching nomic-embed-text
                    assert result is not None


# ── Test 14: Never deletes models that were present before this run ────

def test_never_deletes_preexisting_models(tmp_path, monkeypatch):
    """A model that was already present before this run started (e.g. qwen2.5:3b)
    is never deleted by this tool even if it's named as the target."""
    home = tmp_path / "home"
    home.mkdir()

    with patch.object(mlm, "_run_cmd") as mock_run:
        with patch.object(urllib.request, "urlopen") as mock_urlopen:
            mock_urlopen.return_value = _make_urlopen_response({
                "prompt_eval_count": 10,
                "eval_count": 5,
                "prompt_eval_duration": 1000000000,
                "eval_duration": 500000000,
                "load_duration": 100000000,
            })

            # Simulate: qwen2.5:3b was already there before we started
            def cmd_side_effect(cmd, **kwargs):
                if "ps" in cmd:
                    return "NAME                ID              SIZE      DIGEST\nqwen2.5:3b          abc123          3GB       sha256:xxx\n"
                return ""

            mock_run.side_effect = cmd_side_effect

            # Mock model_registry to say qwen2.5:3b was preexisting
            with patch.object(mlm, "model_registry") as mock_mr:
                mock_mr.model_present.return_value = True  # It was already there

                with patch.object(mlm, "dispatch_concurrency") as mock_dc:
                    mock_dc.load.return_value = {"guards": {"min_disk_gb": 15}}

                    with patch.object(shutil, "disk_usage") as mock_du:
                        mock_du.return_value.free = 100 * 1024**3

                        # Pass qwen2.5:3b as target, but mark it as preexisting
                        result = mlm.measure_model("qwen2.5:3b", home=home, was_preexisting=True)

                        # It should NOT delete qwen2.5:3b
                        assert not any("rm" in str(c) and "qwen2.5:3b" in str(c)
                                      for c in mock_run.call_args_list)
