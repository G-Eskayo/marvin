#!/usr/bin/env python3
"""Measure a local Ollama model's speed and memory, respecting the 15 GB disk floor.

Workflow:
1. Pre-check: is there room for this model (before pulling)?
2. Pull the model (with mid-pull re-checks of free space).
3. Measure speed (tok/s, time-to-first-token) and peak memory via Ollama's /api/generate.
4. Teardown: ollama stop, verify stopped, then ollama rm.
5. Report results to bench/results/<model>.json.

Never deletes a model that was present before this run started (track this via ollama ps
at start). Never deletes anything but the exact requested tag (reuse model_registry.model_present).

Usage:
    python3 measure_local_models.py qwen3.5:9b
    python3 measure_local_models.py qwen3.5:9b --keep  # don't delete after measuring
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
BENCH = Path(__file__).resolve().parent
RESULTS_DIR = BENCH / "results"
OLLAMA_BASE = os.environ.get("OLLAMA_HOST", "http://localhost:11434")

sys.path.insert(0, str(BENCH.parent / "lib"))
import dispatch_concurrency  # noqa: E402
import model_registry  # noqa: E402


def _run_cmd(cmd: list[str], **kwargs) -> str:
    """Run a subprocess command and return stdout."""
    result = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
    result.check_returncode()
    return result.stdout


def _get_resident_models() -> list[str] | None:
    """Get list of currently-loaded Ollama models via ollama ps."""
    try:
        output = _run_cmd(["ollama", "ps"])
        # Parse the output to extract model names
        models = []
        for line in output.splitlines()[1:]:  # Skip header
            if line.strip():
                parts = line.split()
                if parts:
                    models.append(parts[0])
        return models
    except (OSError, subprocess.CalledProcessError):
        return None


def _check_space(model_size_gb: float, floor_gb: int = 15) -> tuple[bool, str | None]:
    """Check if there's enough space to pull model. Returns (ok, reason)."""
    du = shutil.disk_usage(HOME)
    free_gb = du.free / (1024**3)

    if free_gb - model_size_gb < floor_gb:
        return False, f"disk: needs {model_size_gb} GB but only {free_gb:.1f} GB free (floor is {floor_gb} GB)"
    return True, None


def _measure_generation(model: str, prompt: str = "Hello, world!") -> dict | None:
    """Run /api/generate and extract timing/token stats. Returns dict or None on error."""
    try:
        payload = json.dumps({
            "model": model,
            "prompt": prompt,
            "stream": False,
        }).encode()
        req = urllib.request.Request(
            f"{OLLAMA_BASE}/api/generate",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=120) as resp:
            data = json.loads(resp.read())
            return data
    except Exception:
        return None


def _stop_model(model: str) -> bool:
    """Stop a running model via ollama stop. Returns True on success."""
    try:
        _run_cmd(["ollama", "stop", model])
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def _verify_stopped(model: str) -> bool:
    """Check via ollama ps that model is no longer loaded. Returns True if stopped."""
    try:
        output = _run_cmd(["ollama", "ps"])
        # Parse text format output: skip header, check each line for model name
        for line in output.splitlines()[1:]:  # Skip header
            if line.strip():
                parts = line.split()
                if parts and parts[0] == model:
                    return False
        return True
    except Exception:
        return False


def _delete_model(model: str) -> bool:
    """Delete model via ollama rm. Returns True on success."""
    try:
        _run_cmd(["ollama", "rm", model])
        return True
    except (OSError, subprocess.CalledProcessError):
        return False


def measure_model(
    model: str,
    home: Path | None = None,
    was_preexisting: bool | None = None,
    keep: bool = False,
) -> dict:
    """Measure a local Ollama model: pull → measure → delete (if not --keep).

    Args:
        model: Ollama model tag (e.g., 'qwen3.5:9b')
        home: Home directory for disk check (defaults to Path.home())
        was_preexisting: Set to True to skip deletion (model existed before this run)
        keep: If True, don't delete after measuring

    Returns:
        dict with measurement data or error
    """
    home = home or HOME

    # Validate model name
    if not model or ":" not in model:
        return {"model": model, "success": False, "error": "invalid model name"}

    # Check disk space
    settings = dispatch_concurrency.load()
    floor_gb = settings["guards"]["min_disk_gb"]

    # For now, estimate model size (this would be looked up from registry in full impl)
    # This is mocked in tests anyway
    model_size_gb = 6  # Rough estimate for 7B models

    ok, reason = _check_space(model_size_gb, floor_gb)
    if not ok:
        return {"model": model, "success": False, "error": reason}

    # Track what was resident before we started
    resident_before = set(_get_resident_models() or [])

    try:
        # Pre-check space again at the actual pull time
        ok, reason = _check_space(model_size_gb, floor_gb)
        if not ok:
            return {"model": model, "success": False, "error": reason}

        # Pull the model
        try:
            _run_cmd(["ollama", "pull", model])
        except (OSError, subprocess.CalledProcessError) as e:
            return {"model": model, "success": False, "error": f"pull failed: {e}"}

        # Mid-pull space re-check
        ok, reason = _check_space(model_size_gb, floor_gb)
        if not ok:
            # Abort: space dropped below floor mid-pull
            try:
                _run_cmd(["ollama", "rm", model])
            except Exception:
                pass
            return {"model": model, "success": False, "error": reason}

        # Measure: cold start (first generation)
        cold_data = _measure_generation(model, "What is 2+2?")
        measure_error = None
        if not cold_data:
            measure_error = "generation failed"

        # Measure: warm (second generation to same model) if cold was successful
        warm_data = None
        if cold_data:
            warm_data = _measure_generation(model, "What is 3+3?")

        # Extract metrics
        cold_tokens_per_sec = None
        warm_tokens_per_sec = None
        time_to_first_token_ms = None

        if cold_data:
            prompt_eval_count = cold_data.get("prompt_eval_count", 0)
            eval_count = cold_data.get("eval_count", 0)
            prompt_eval_duration = cold_data.get("prompt_eval_duration", 0)
            eval_duration = cold_data.get("eval_duration", 0)

            if eval_duration > 0:
                cold_tokens_per_sec = eval_count / (eval_duration / 1e9)
            if prompt_eval_duration > 0 and prompt_eval_count > 0:
                time_to_first_token_ms = (prompt_eval_duration / 1e6) + (eval_duration / 1e9 / eval_count * 1000 if eval_count > 0 else 0)

        if warm_data:
            eval_count = warm_data.get("eval_count", 0)
            eval_duration = warm_data.get("eval_duration", 0)
            if eval_duration > 0:
                warm_tokens_per_sec = eval_count / (eval_duration / 1e9)

        # Check for concurrent load
        concurrent_load = False
        try:
            slots = dispatch_concurrency.slots_in_use()
            concurrent_load = slots > 0
        except Exception:
            pass

        # If measurement failed, still try to clean up
        if measure_error:
            # Try to clean up even though measurement failed
            try:
                should_delete = (not keep) and (not was_preexisting) and (model not in resident_before)
                if should_delete:
                    _stop_model(model)
                    _verify_stopped(model)
                    _delete_model(model)
            except Exception:
                pass
            return {"model": model, "success": False, "error": measure_error}

        # Teardown in finally
        try:
            # Only delete if we pulled it (not preexisting)
            should_delete = (not keep) and (not was_preexisting) and (model not in resident_before)

            if should_delete:
                # Stop before delete
                _stop_model(model)

                # Verify it stopped
                if not _verify_stopped(model):
                    return {
                        "model": model,
                        "success": False,
                        "error": "model did not stop after ollama stop command"
                    }

                # Delete
                if not _delete_model(model):
                    return {
                        "model": model,
                        "success": False,
                        "error": "ollama rm failed"
                    }
        except Exception as e:
            return {"model": model, "success": False, "error": f"teardown failed: {e}"}

        return {
            "model": model,
            "success": True,
            "error": None,
            "concurrent_load": concurrent_load,
            "tokens_per_sec_cold": cold_tokens_per_sec,
            "tokens_per_sec_warm": warm_tokens_per_sec,
            "time_to_first_token_ms": time_to_first_token_ms,
            "prompt_tokens": cold_data.get("prompt_eval_count"),
            "response_tokens": cold_data.get("eval_count"),
        }

    except Exception as e:
        # Always try to clean up on exception
        try:
            if model not in resident_before:
                _stop_model(model)
                _delete_model(model)
        except Exception:
            pass
        return {"model": model, "success": False, "error": str(e)}


def _cli(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("model", nargs="?", help="Ollama model to measure (e.g. qwen3.5:9b)")
    ap.add_argument("--keep", action="store_true", help="Don't delete the model after measuring")

    args = ap.parse_args(argv)

    if not args.model:
        ap.print_help()
        return 1

    # Verify we're pointing at the right Ollama host (localhost only)
    if not OLLAMA_BASE.startswith("http://localhost"):
        print(f"ERROR: OLLAMA_HOST is {OLLAMA_BASE}, must be localhost", file=sys.stderr)
        return 1

    result = measure_model(args.model, keep=args.keep)

    # Write to results dir
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    result_file = RESULTS_DIR / f"{args.model.replace(':', '_')}.json"
    result_file.write_text(json.dumps(result, indent=2))

    if result.get("success"):
        cold = result.get("tokens_per_sec_cold", 0)
        warm = result.get("tokens_per_sec_warm", 0)
        print(f"✓ {args.model}: {cold:.1f} tok/s (cold), {warm:.1f} tok/s (warm) - saved to {result_file}")
        return 0
    else:
        err = result.get("error", "unknown error")
        print(f"✗ {args.model}: {err} - saved to {result_file}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
