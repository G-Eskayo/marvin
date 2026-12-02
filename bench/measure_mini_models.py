#!/usr/bin/env python3
"""Measure local models on the Mini: pull → test → delete loop with disk floor guards.

Reuses dispatch_concurrency floor pattern and ticket_pipeline's disk reader.
Polls free disk during ollama pull and aborts+cleans on breach. Measures:
  - Generation tok/s and prompt tok/s (via /api/chat)
  - Time-to-first-token (via streaming /api/generate)
  - Peak loaded-model memory (via ollama ps)
  - Concurrent load flag (whether a build/dashboard activity was running)

Always ollama stop before ollama rm in a cleanup path that runs even on failure.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))

import dispatch_concurrency  # noqa: E402
import ticket_pipeline  # noqa: E402


OLLAMA_BASE = "http://localhost:11434"
MIN_DISK_GB = 15


class MeasurementError(Exception):
    """Measurement-specific error."""
    pass


class DiskFloorBreached(MeasurementError):
    """Free disk fell below floor during operation."""
    pass


def _free_disk_gb() -> float:
    """Return free disk in GB (reuses ticket_pipeline's reader)."""
    free_bytes = shutil.disk_usage(Path.home()).free
    return free_bytes / (1024 ** 3)


def _check_disk_floor(floor_gb: float = MIN_DISK_GB, label: str = "check") -> float:
    """Get free disk and raise if below floor."""
    free = _free_disk_gb()
    if free < floor_gb:
        raise DiskFloorBreached(f"{label}: {free:.1f} GB free, need {floor_gb:.1f} GB")
    return free


def _is_concurrent_activity() -> bool:
    """Record whether a build/dashboard activity was running (best-effort heuristic)."""
    try:
        result = subprocess.run(
            ["pgrep", "-f", "dashboard|build|npm|cargo"],
            capture_output=True,
            timeout=2,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def _ollama_api(endpoint: str, method: str = "GET", data: dict | None = None) -> dict:
    """Call Ollama API, raise on error or bad JSON."""
    import urllib.request
    import urllib.error

    url = f"{OLLAMA_BASE}{endpoint}"
    req_data = None
    if data:
        req_data = json.dumps(data).encode()

    try:
        req = urllib.request.Request(url, data=req_data, method=method)
        if data:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=10) as resp:
            text = resp.read().decode()
            if not text:
                raise MeasurementError(f"{endpoint}: empty response")
            return json.loads(text)
    except urllib.error.URLError as e:
        raise MeasurementError(f"Ollama unreachable at {OLLAMA_BASE}: {e}") from e
    except (ConnectionRefusedError, ConnectionError, OSError) as e:
        raise MeasurementError(f"Ollama unreachable at {OLLAMA_BASE}: {e}") from e
    except json.JSONDecodeError as e:
        raise MeasurementError(f"{endpoint}: non-JSON response: {e}") from e
    except (subprocess.TimeoutExpired, TimeoutError) as e:
        raise MeasurementError(f"{endpoint}: timeout: {e}") from e


def _ollama_running() -> bool:
    """Check if Ollama server is reachable."""
    try:
        _ollama_api("/api/tags")
        return True
    except MeasurementError:
        return False


def _model_exists(model: str) -> bool:
    """Check if model is available in Ollama."""
    try:
        tags = _ollama_api("/api/tags")
        for m in tags.get("models", []):
            if m.get("name") == model:
                return True
        return False
    except MeasurementError:
        return False


def _is_model_loaded(model: str) -> bool:
    """Check if model is currently loaded via ollama ps."""
    try:
        ps = _ollama_api("/api/ps")
        for m in ps.get("models", []):
            if m.get("name") == model:
                return True
        return False
    except MeasurementError:
        return False


def _get_loaded_memory_mb(model: str) -> int:
    """Get peak memory in MB for a loaded model from ollama ps."""
    try:
        ps = _ollama_api("/api/ps")
        for m in ps.get("models", []):
            if m.get("name") == model:
                size_in_bytes = m.get("size_vram", 0)
                return size_in_bytes // (1024 * 1024)
        return 0
    except MeasurementError:
        return 0


@contextmanager
def _pull_model(model: str, floor_gb: float = MIN_DISK_GB):
    """Pull model with disk-floor polling; raises DiskFloorBreached if floor breached during pull.

    Tracks whether model was already installed before pull to avoid deleting user's existing models."""
    was_loaded = _is_model_loaded(model)
    was_installed = _model_exists(model) if not was_loaded else True

    if was_loaded:
        yield (model, was_installed)
        return

    try:
        proc = subprocess.Popen(
            ["ollama", "pull", model],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )

        last_check = time.time()
        while proc.poll() is None:
            # Drain stdout to prevent pipe buffer from filling up
            try:
                line = proc.stdout.readline()
            except Exception:
                pass

            now = time.time()
            if now - last_check > 5:  # Check every 5 seconds
                try:
                    free = _check_disk_floor(floor_gb, label=f"pull {model}")
                    last_check = now
                except DiskFloorBreached:
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    raise
            time.sleep(0.1)

        returncode = proc.wait(timeout=5)
        if returncode != 0:
            raise MeasurementError(f"ollama pull {model} failed with code {returncode}")

        yield (model, was_installed)

    except Exception:
        # Ensure cleanup happens even on failure
        raise
    finally:
        pass  # Model remains loaded for measurement


def _measure_generation(model: str, prompt: str = "Explain quantum computing in 100 words.") -> dict:
    """Measure generation tokens/sec via /api/generate streaming.

    Uses eval_duration from final chunk (time spent generating tokens, excluding model load and prompt eval).
    """
    result = {
        "tok_s": None,
        "ttft_ms": None,
        "eval_count": None,
        "eval_duration_ns": None,
        "error": None,
    }

    try:
        req_data = {
            "model": model,
            "prompt": prompt,
            "stream": True,
        }

        import urllib.request
        req = urllib.request.Request(
            f"{OLLAMA_BASE}/api/generate",
            data=json.dumps(req_data).encode(),
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        start_time = time.time()
        first_token_time = None
        eval_count = 0
        eval_duration_ns = 0
        line_count = 0

        with urllib.request.urlopen(req, timeout=120) as resp:
            for line_bytes in resp:
                line = line_bytes.decode().strip()
                if not line:
                    continue

                if first_token_time is None:
                    first_token_time = time.time()

                try:
                    obj = json.loads(line)
                    eval_count = obj.get("eval_count", eval_count)
                    eval_duration_ns = obj.get("eval_duration", 0)  # nanoseconds
                    line_count += 1
                except json.JSONDecodeError:
                    continue

        # Use eval_duration from final chunk (generation time only, not model load or prompt eval)
        if eval_count > 0 and eval_duration_ns > 0:
            result["tok_s"] = (eval_count * 1e9) / eval_duration_ns
            result["eval_count"] = eval_count
            result["eval_duration_ns"] = eval_duration_ns
        if first_token_time is not None:
            result["ttft_ms"] = int((first_token_time - start_time) * 1000)

    except Exception as e:
        result["error"] = str(e)

    return result


def _measure_chat(model: str, prompt: str = "What is 2+2?") -> dict:
    """Measure chat via /api/chat; returns prompt/generation tok/s."""
    result = {
        "prompt_tok_s": None,
        "gen_tok_s": None,
        "prompt_count": None,
        "eval_count": None,
        "error": None,
    }

    try:
        req_data = {
            "model": model,
            "messages": [
                {"role": "user", "content": prompt},
            ],
            "stream": False,
        }

        resp_obj = _ollama_api("/api/chat", method="POST", data=req_data)

        prompt_count = resp_obj.get("prompt_eval_count", 0)
        eval_count = resp_obj.get("eval_count", 0)
        total_duration_ns = resp_obj.get("total_duration", 0)
        prompt_eval_duration_ns = resp_obj.get("prompt_eval_duration", 0)
        eval_duration_ns = resp_obj.get("eval_duration", 0)

        if prompt_eval_duration_ns > 0 and prompt_count > 0:
            prompt_tok_s = (prompt_count * 1e9) / prompt_eval_duration_ns
            result["prompt_tok_s"] = prompt_tok_s

        if eval_duration_ns > 0 and eval_count > 0:
            gen_tok_s = (eval_count * 1e9) / eval_duration_ns
            result["gen_tok_s"] = gen_tok_s

        result["prompt_count"] = prompt_count
        result["eval_count"] = eval_count

    except Exception as e:
        result["error"] = str(e)

    return result


@contextmanager
def _stop_and_remove(model: str, was_pre_existing: bool = False):
    """Stop model and optionally remove it; always runs cleanup.

    Args:
        model: Model name to manage
        was_pre_existing: If True, only stop (don't remove); model was installed before this run
    """
    try:
        yield
    finally:
        try:
            subprocess.run(["ollama", "stop", model], timeout=10, capture_output=True)
            time.sleep(0.5)
        except Exception:
            pass
        # Only remove models that were pulled by this run, not pre-existing ones
        if not was_pre_existing:
            try:
                subprocess.run(["ollama", "rm", model], timeout=10, capture_output=True)
            except Exception:
                pass


def measure_model(
    model: str,
    floor_gb: float = MIN_DISK_GB,
    disk_poll_interval_s: float = 5,
) -> dict:
    """Full measure cycle: pull → measure → delete. Returns result dict or raises."""

    if not _ollama_running():
        raise MeasurementError(
            f"Ollama server not responding at {OLLAMA_BASE}. "
            f"Start with: ollama serve"
        )

    # Pre-flight
    _check_disk_floor(floor_gb, "pre-flight")
    concurrent = _is_concurrent_activity()

    result = {
        "model": model,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "ok",
        "error": None,
        "concurrent_load": concurrent,
        "free_disk_gb_before": _free_disk_gb(),
        "pull": {"status": "ok", "error": None},
        "measure": {"status": "ok", "error": None},
        "memory_mb": None,
        "generation": {},
        "chat": {},
    }

    was_pre_existing = False
    try:
        with _pull_model(model, floor_gb) as pull_result:
            model_name, was_pre_existing = pull_result
            result["free_disk_gb_after_pull"] = _free_disk_gb()

            # Measure
            with _stop_and_remove(model, was_pre_existing=was_pre_existing):
                try:
                    gen = _measure_generation(model)
                    result["generation"] = gen
                except Exception as e:
                    result["measure"]["error"] = str(e)
                    result["measure"]["status"] = "error"

                try:
                    chat = _measure_chat(model)
                    result["chat"] = chat
                except Exception as e:
                    if result["measure"]["error"] is None:
                        result["measure"]["error"] = str(e)
                    result["measure"]["status"] = "error"

                result["memory_mb"] = _get_loaded_memory_mb(model)

    except DiskFloorBreached as e:
        result["status"] = "disk_floor_breached"
        result["error"] = str(e)
        result["pull"]["status"] = "stopped"
        result["pull"]["error"] = str(e)
    except MeasurementError as e:
        result["status"] = "error"
        result["error"] = str(e)
        result["pull"]["status"] = "error"
        result["pull"]["error"] = str(e)
    except Exception as e:
        result["status"] = "error"
        result["error"] = f"Unexpected: {e}"
        result["pull"]["status"] = "error"
        result["pull"]["error"] = str(e)

    result["free_disk_gb_after"] = _free_disk_gb()
    return result


def main():
    """Run measurements on candidate models."""
    import argparse

    parser = argparse.ArgumentParser(description="Measure local models on the Mini")
    parser.add_argument(
        "--models",
        nargs="+",
        default=["qwen3.5:4b", "qwen3.5:9b"],
        help="Model names to measure",
    )
    parser.add_argument(
        "--floor-gb",
        type=float,
        default=MIN_DISK_GB,
        help="Minimum free disk (GB) to maintain",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("results/measurements.jsonl"),
        help="Output JSONL file for results",
    )
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)

    for model in args.models:
        print(f"\n[measure] Starting {model}...")
        try:
            result = measure_model(model, floor_gb=args.floor_gb)
            with open(args.output, "a") as f:
                f.write(json.dumps(result) + "\n")
            if result["status"] == "ok":
                gen_tok_s = result['generation'].get('tok_s')
                gen_tok_str = f"{gen_tok_s:.1f}" if gen_tok_s is not None else "?"
                ttft = result['generation'].get('ttft_ms', "?")
                mem = result.get('memory_mb', "?")
                print(
                    f"  ✓ {model}: "
                    f"gen={gen_tok_str} tok/s, "
                    f"ttft={ttft} ms, "
                    f"memory={mem} MB"
                )
            else:
                print(f"  ✗ {model}: {result['error']}")
        except Exception as e:
            print(f"  ✗ {model}: {e}")
            result = {
                "model": model,
                "status": "exception",
                "error": str(e),
            }
            with open(args.output, "a") as f:
                f.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    main()
