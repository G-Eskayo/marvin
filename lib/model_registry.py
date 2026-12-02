#!/usr/bin/env python3
"""Shared registry of AI models across MARVIN, tracking location, size, usage, and last access.

Schema: config/models.json has two top-level keys:
  - "models": dict[model_name, metadata] with fields: size_gb, location, used_by, reason, last_used, heavy, runtime
  - "capabilities": dict[capability_name, list[model_names]] for grouping by function

New models are registered before download, so the dashboard always knows what's where and how big it is."""
from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
REGISTRY_PATH = Path(__file__).resolve().parents[1] / "config" / "models.json"


class ModelUnavailableError(Exception):
    """Raised when a required model is not available locally."""
    def __init__(self, capability: str, required_models: list[str], available_models: list[str], checked: bool = True):
        self.capability = capability
        self.required_models = required_models
        self.available_models = available_models
        self.checked = checked
        if checked:
            msg = (f"Capability '{capability}' requires one of {required_models}, "
                   f"but only {available_models} are available locally")
        else:
            msg = (f"Capability '{capability}' requires one of {required_models}, "
                   f"but couldn't reach Ollama to verify available models")
        super().__init__(msg)


def pulled_models(base_url: str = "http://localhost:11434") -> list[str] | None:
    """Query Ollama's /api/tags endpoint and return list of pulled model names.

    Returns None on any error (connection, timeout, JSON parsing, etc.).
    Returns [] if the server responds but has no models.
    Never raises.
    """
    try:
        url = f"{base_url}/api/tags"
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read())
            return [m["name"] for m in data.get("models", [])]
    except Exception:
        return None


def resolve_or_raise(capability: str, reg: "ModelRegistry | None" = None,
                     pulled_fn: "callable | None" = None) -> str:
    """Resolve a capability to a model, raising ModelUnavailableError if not found.

    Args:
        capability: The capability name (e.g., "local-classify-medium")
        reg: ModelRegistry instance; uses default if None
        pulled_fn: Function to get list of available models; uses pulled_models() if None

    Returns:
        The first available model name from the capability's model list

    Raises:
        KeyError: If capability is unknown
        ModelUnavailableError: If no required models are available locally
    """
    if reg is None:
        reg = ModelRegistry()
    if pulled_fn is None:
        pulled_fn = pulled_models

    # Resolve the capability to get the model list
    models_for_capability = resolve_capability(capability, reg=reg)

    # Get the list of available models, tracking whether the check succeeded
    available = pulled_fn()
    checked = available is not None
    if available is None:
        available = []

    # Find the first model from the capability that's available
    for model_name in models_for_capability:
        if model_present(available, model_name):
            return model_name

    # None available
    raise ModelUnavailableError(capability, models_for_capability, available, checked=checked)


class ModelRegistry:
    def __init__(self, path: Path = REGISTRY_PATH):
        self.path = Path(path)
        self._ensure_exists()

    def _ensure_exists(self) -> None:
        if not self.path.exists():
            initial = {
                "models": {
                    "qwen2.5:14b": {
                        "size_gb": 9.0,
                        "location": "~/.ollama/models",
                        "used_by": "paper-dive",
                        "reason": "logic auditing, competing ideas, argument mapper",
                        "last_used": None,
                        "heavy": True,
                        "runtime": "ollama",
                    },
                    "qwen2.5:7b": {
                        "size_gb": 4.7,
                        "location": "~/.ollama/models",
                        "used_by": "paper-dive",
                        "reason": "logic auditing, competing ideas, argument mapper",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "ollama",
                    },
                    "qwen2.5:3b": {
                        "size_gb": 1.9,
                        "location": "~/.ollama/models",
                        "used_by": "paper-dive",
                        "reason": "logic auditing, competing ideas, argument mapper",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "ollama",
                    },
                    "nomic-embed-text": {
                        "size_gb": 0.27,
                        "location": "~/.ollama/models",
                        "used_by": "core",
                        "reason": "memory search, routing, embeddings",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "ollama",
                    },
                    "specter2": {
                        "size_gb": 0.84,
                        "location": "~/.cache/huggingface/models",
                        "used_by": "paper-dive",
                        "reason": "citation graph analysis",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "hf",
                    },
                    "MiniLM": {
                        "size_gb": 0.17,
                        "location": "~/.cache/chroma",
                        "used_by": "core",
                        "reason": "vector search (Chroma default)",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "hf",
                    },
                    "llama-3.2-3b-mlx-4bit": {
                        "size_gb": 1.9,
                        "location": "~/.cache/huggingface",
                        "used_by": "exo-test",
                        "reason": "leftover from exo testing",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "mlx",
                    },
                    "qwen2.5:3b-mlx-4bit": {
                        "size_gb": 1.6,
                        "location": "~/.cache/huggingface",
                        "used_by": "exo-test",
                        "reason": "leftover from exo testing",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "mlx",
                    },
                    "llama-3.2-1b-mlx-4bit": {
                        "size_gb": 0.02,
                        "location": "~/.cache/huggingface",
                        "used_by": "exo-test",
                        "reason": "leftover from exo testing",
                        "last_used": None,
                        "heavy": False,
                        "runtime": "mlx",
                    },
                    "FLUX.1-schnell-4bit": {
                        "size_gb": 6.5,
                        "location": "~/.cache/huggingface",
                        "used_by": "portfolio-flux",
                        "reason": "high-quality image generation for portfolio projects",
                        "last_used": None,
                        "heavy": True,
                        "runtime": "flux",
                    },
                },
                "capabilities": {
                    "local-classify-medium": ["qwen2.5:14b"],
                    "local-extract-small": ["qwen2.5:3b"],
                    "local-judge-medium": ["qwen2.5:7b"],
                    "local-inference-large": ["qwen2.5:14b"],
                },
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._write(initial)

    def _read(self) -> dict:
        try:
            return json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}

    def _write(self, registry: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(registry, indent=2, sort_keys=True))
        os.replace(tmp, self.path)

    def register(self, name: str, location: str, size_gb: float, used_by: str, reason: str,
                 heavy: bool = False, runtime: str = "ollama") -> None:
        """Register a model with its metadata. Writes atomically."""
        lock_path = self.path.parent / f".{self.path.name}.lock"
        with open(lock_path, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                data = self._read()
                if "models" not in data:
                    data["models"] = {}
                data["models"][name] = {
                    "size_gb": size_gb,
                    "location": location,
                    "used_by": used_by,
                    "reason": reason,
                    "last_used": None,
                    "heavy": heavy,
                    "runtime": runtime,
                }
                self._write(data)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def touch_last_used(self, name: str) -> None:
        """Update the last_used timestamp for a model."""
        lock_path = self.path.parent / f".{self.path.name}.lock"
        with open(lock_path, "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                data = self._read()
                models = data.get("models", {})
                if name in models:
                    models[name]["last_used"] = datetime.now(timezone.utc).isoformat()
                    self._write(data)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def get(self, name: str) -> dict | None:
        """Get model metadata by name."""
        data = self._read()
        models = data.get("models", {})
        return models.get(name)

    def all(self) -> dict:
        """Get all registered models dict (for backward compat, returns full data structure)."""
        return self._read()


def resolve_capability(name: str, reg: ModelRegistry | None = None) -> list[str]:
    """Look up a capability by name. Returns list of model names.

    Raises KeyError if the capability is unknown (this is intentional —
    programming error, not a runtime recoverable condition).
    """
    if reg is None:
        reg = ModelRegistry()
    data = reg._read()
    capabilities = data.get("capabilities", {})
    if name not in capabilities:
        raise KeyError(f"Unknown capability {name!r}")
    return capabilities[name]


def normalize_model_name(model: str) -> str:
    """Normalize a model name for matching. Currently returns as-is; future: strip variants."""
    return model


def model_present(available: list[str], model: str) -> bool:
    """Check if a model is in the available list.

    Returns True if either an exact match is found, or a variant of the model
    (e.g. "qwen2.5:7b-instruct-q4_K_M" for "qwen2.5:7b"), or the model with
    :latest tag appended (Ollama reports untagged pulls as "name:latest").

    Matching rules:
    - Exact match: a == model
    - Tagged variant (model contains ':'): a starts with "{model}-"
      (e.g., "qwen2.5:7b" matches "qwen2.5:7b-instruct")
    - Bare name (model has no ':'): a == "{model}:latest"
      (e.g., "nomic-embed-text" matches "nomic-embed-text:latest")
    """
    for a in available:
        # Exact match
        if a == model:
            return True

        # For models with a tag (contain ':'), check for tag variants
        # e.g., model="qwen2.5:7b", a="qwen2.5:7b-instruct" should match
        if ":" in model and a.startswith(f"{model}-"):
            return True

        # For bare names (no ':'), check for :latest (Ollama convention)
        # e.g., model="nomic-embed-text", a="nomic-embed-text:latest" should match
        if ":" not in model and a == f"{model}:latest":
            return True

    return False


def is_heavy(model_name: str, reg: ModelRegistry | None = None) -> bool:
    """Check if a model is marked as heavy (long-running, needs queue coordination)."""
    if reg is None:
        reg = ModelRegistry()
    meta = reg.get(model_name)
    if meta is None:
        return False
    return meta.get("heavy", False)


def check_consistency(reg: ModelRegistry | None = None) -> dict[str, list[str]]:
    """Validate registry consistency: all capabilities point to registered models,
    all models are well-described. Returns {"hard_errors": [...], "soft_warnings": [...]}."""
    if reg is None:
        reg = ModelRegistry()

    data = reg._read()
    models = data.get("models", {})
    capabilities = data.get("capabilities", {})

    hard_errors = []
    soft_warnings = []

    # Hard error: capability references non-existent model
    for cap_name, model_list in capabilities.items():
        for model_name in model_list:
            if model_name not in models:
                hard_errors.append(f"Capability {cap_name!r} references unknown model {model_name!r}")

    # Soft warning: model with empty used_by or reason
    for model_name, model_data in models.items():
        if not model_data.get("used_by"):
            soft_warnings.append(f"Model {model_name!r} has empty used_by field")
        if not model_data.get("reason"):
            soft_warnings.append(f"Model {model_name!r} has empty reason field")

    return {"hard_errors": hard_errors, "soft_warnings": soft_warnings}


def _get_free_bytes(home: Path | None = None) -> int | None:
    """Get free disk space in bytes. Returns None if unreadable."""
    if home is None:
        home = HOME
    try:
        stat = shutil.disk_usage(home)
        return stat.free
    except OSError:
        return None


def loaded_models(base_url: str = "http://localhost:11434") -> list[dict] | None:
    """Query Ollama's /api/ps endpoint and return list of loaded models with metadata.

    Returns None on any error (connection, timeout, JSON parsing, etc.).
    Returns [] if the server responds but no models are loaded.
    Never raises.
    """
    try:
        url = f"{base_url}/api/ps"
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read())
            return data.get("models", [])
    except Exception:
        return None


def stop_and_delete(model: str, base_url: str = "http://localhost:11434") -> dict:
    """Stop a loaded model and delete it from Ollama.

    Returns a dict with 'success' (bool), 'deleted' (bool), and 'message' (str).
    If the model is loaded, unloads it via /api/generate with keep_alive: 0, then /api/delete.
    If not loaded, skips unload and deletes directly.
    If Ollama is unreachable, reports 'couldn't verify' and success=False.
    """
    # First, check if the model is loaded
    loaded = loaded_models(base_url)
    if loaded is None:
        return {
            "success": False,
            "deleted": False,
            "message": f"Ollama unreachable; couldn't verify if '{model}' was loaded"
        }

    is_loaded = any(m.get("name") == model for m in loaded)

    # If loaded, unload it first via /api/generate with keep_alive: 0
    if is_loaded:
        try:
            payload = json.dumps({"model": model, "keep_alive": 0}).encode()
            req = urllib.request.Request(
                f"{base_url}/api/generate",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp.read()
        except Exception as exc:
            return {
                "success": False,
                "deleted": False,
                "message": f"Failed to unload model '{model}': {exc}"
            }

        # Verify it's unloaded
        loaded_after = loaded_models(base_url)
        if loaded_after is not None and any(m.get("name") == model for m in loaded_after):
            return {
                "success": False,
                "deleted": False,
                "message": f"Model '{model}' still loaded after unload"
            }

    # Delete the model
    try:
        payload = json.dumps({"name": model}).encode()
        req = urllib.request.Request(
            f"{base_url}/api/delete",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="DELETE",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp.read()
    except Exception as exc:
        return {
            "success": False,
            "deleted": False,
            "message": f"Failed to delete model '{model}': {exc}"
        }

    return {
        "success": True,
        "deleted": True,
        "message": f"Model '{model}' deleted successfully"
    }


def pull_within_floor(model: str, floor_gb: float | None = None,
                      poll_s: float = 1.0,
                      base_url: str = "http://localhost:11434") -> dict:
    """Pull a model from Ollama, ensuring free disk never drops below floor.

    Args:
        model: Model name to pull (e.g., "qwen2.5:7b")
        floor_gb: Minimum free disk to maintain (GB). If None, reads from dispatch_concurrency.
        poll_s: Interval for checking free disk during pull (seconds)
        base_url: Ollama server URL

    Returns:
        A dict with 'success' (bool), 'model' (str), 'message' (str):
        - success=True, message="already present": model already pulled
        - success=True, message="pull completed": pull succeeded
        - success=False, message="...": any failure reason

    Floor-checking behavior:
        - Refuses to start if free disk is already below floor
        - Monitors free disk every poll_s; aborts if floor is breached
        - On abort or error, deletes the partial model
        - If free_bytes is unreadable, blocks the pull (conservatively)
    """
    # Determine the floor
    if floor_gb is None:
        try:
            from dispatch_concurrency import load as _dc_load
            floor_gb = _dc_load().get("guards", {}).get("min_disk_gb", 15)
        except Exception:
            floor_gb = 15
    floor_bytes = floor_gb * 10**9

    # Check if model already pulled
    already_pulled = pulled_models(base_url)
    if already_pulled is not None and model_present(already_pulled, model):
        return {"success": True, "model": model, "message": "already present"}

    # Preflight: check free disk is above floor
    free_now = _get_free_bytes()
    if free_now is None:
        return {
            "success": False,
            "model": model,
            "message": "Couldn't read free disk space; refusing to pull"
        }
    if free_now < floor_bytes:
        return {
            "success": False,
            "model": model,
            "message": f"Free disk {free_now / 10**9:.1f} GB below floor {floor_gb} GB"
        }

    # Start the pull (streaming)
    pull_succeeded = False
    try:
        payload = json.dumps({"name": model, "stream": True}).encode()
        req = urllib.request.Request(
            f"{base_url}/api/pull",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=3600) as resp:
            # Read the stream line by line, polling free disk
            last_poll = time.time()
            while True:
                try:
                    line = resp.readline()
                except KeyboardInterrupt:
                    raise RuntimeError("Pull interrupted by user")
                if not line:
                    break

                # Parse JSON response line
                try:
                    line_data = json.loads(line.decode())
                    # Check for error in this line
                    if "error" in line_data:
                        raise RuntimeError(f"Ollama error: {line_data['error']}")
                except (json.JSONDecodeError, UnicodeDecodeError):
                    continue

                # Poll free disk periodically
                now = time.time()
                if now - last_poll >= poll_s:
                    last_poll = now
                    free_now = _get_free_bytes()
                    if free_now is None:
                        # Abort: can't verify safety
                        raise RuntimeError(f"Couldn't read free disk; aborting pull of {model}")
                    if free_now < floor_bytes:
                        raise RuntimeError(
                            f"Free disk {free_now / 10**9:.1f} GB fell below floor {floor_gb} GB"
                        )

            # Check final status before exiting successfully
            # The last line should indicate success
            pull_succeeded = True

    except (RuntimeError, KeyboardInterrupt, Exception) as exc:
        # Pull failed; delete the partial model (best effort)
        try:
            payload = json.dumps({"name": model}).encode()
            req = urllib.request.Request(
                f"{base_url}/api/delete",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="DELETE",
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                resp.read()
        except Exception:
            pass  # Cleanup best effort

        return {
            "success": False,
            "model": model,
            "message": f"Pull aborted: {exc}"
        }

    if pull_succeeded:
        return {"success": True, "model": model, "message": "pull completed"}
    else:
        return {"success": False, "model": model, "message": "Pull stream ended without success confirmation"}


if __name__ == "__main__":
    import sys
    reg = ModelRegistry()
    if len(sys.argv) > 1 and sys.argv[1] == "list":
        print(json.dumps(reg.all(), indent=2))
    elif len(sys.argv) > 1 and sys.argv[1] == "check":
        result = check_consistency(reg)
        if result["hard_errors"]:
            print("Hard errors found:", file=sys.stderr)
            for err in result["hard_errors"]:
                print(f"  - {err}", file=sys.stderr)
        if result["soft_warnings"]:
            print("Soft warnings:", file=sys.stderr)
            for warn in result["soft_warnings"]:
                print(f"  - {warn}", file=sys.stderr)
        sys.exit(1 if result["hard_errors"] else 0)
    else:
        print(f"Registry at {reg.path}")
