#!/usr/bin/env python3
"""OpenAI-compatible /v1 client for local inference engines (marvin#1212).

Wraps Ollama, vLLM-metal, and llama-server behind a unified OpenAI-compatible
interface, handling streaming, token counts, and engine-specific quirks.

Each engine exposes /v1/chat/completions and /v1/embeddings. This client:
  - Streams chat responses to measure time-to-first-token
  - Parses usage fields with "unknown" (never 0) fallback
  - Flags Qwen 3.5 thinking mode responses even if the flag was set off
  - Never raises exceptions; always returns structured error rows
"""
from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass, asdict
from typing import Any, Iterator, Optional


@dataclass
class RequestMetrics:
    """Per-request metrics captured during /v1 call."""
    request_id: str
    model: str
    total_duration_ms: float
    input_tokens: int | str = "unknown"  # int or "unknown"
    output_tokens: int | str = "unknown"
    total_tokens: int | str = "unknown"
    time_to_first_token_ms: float | None = None
    is_warm: bool = False  # True if model was already loaded
    thinking_flag_set: bool = False
    thinking_detected_in_response: bool = False
    error: str | None = None
    response_text: str = ""  # Raw response text for classification

    def to_dict(self) -> dict:
        return asdict(self)


class V1Client:
    """OpenAI-compatible /v1 client for local LLM engines."""

    def __init__(self, base_url: str, timeout: float = 300.0):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _post_json(self, path: str, payload: dict, timeout: Optional[float] = None) -> Optional[dict]:
        """POST JSON, return parsed response or None on error."""
        try:
            url = f"{self.base_url}{path}"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read())
        except (OSError, json.JSONDecodeError, urllib.error.HTTPError) as e:
            return None

    def _stream_chat(
        self,
        model: str,
        messages: list[dict],
        temperature: float = 0.0,
        extra_params: Optional[dict] = None,
    ) -> tuple[Iterator[str], Optional[str]]:
        """Stream chat completion line-by-line. Each line is a complete JSON object.

        Returns:
            (iterator of JSON lines, error message if any)
        """
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "stream": True,
        }
        if extra_params:
            payload.update(extra_params)

        try:
            url = f"{self.base_url}/v1/chat/completions"
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                lines = []
                for line in resp:
                    line = line.decode().strip()
                    if line.startswith("data: "):
                        lines.append(line[6:])  # Strip "data: " prefix
                    elif line:
                        lines.append(line)
                return iter(lines), None
        except (OSError, urllib.error.HTTPError) as e:
            return iter([]), str(e)

    def chat_completions(
        self,
        model: str,
        messages: list[dict],
        temperature: float = 0.0,
        request_id: str = "",
        is_warm: bool = False,
        **kwargs,
    ) -> RequestMetrics:
        """Call /v1/chat/completions, return metrics and error info."""
        # Check if Qwen3.5 and set thinking flag accordingly
        thinking_flag_set = "qwen3" in model.lower() and "o1" not in model.lower()
        extra_params = {}
        if thinking_flag_set:
            # Qwen 3.5 thinking mode flag
            extra_params["thinking"] = {"type": "disabled"}
        # Request usage in stream to avoid double-call
        extra_params["stream_options"] = {"include_usage": True}

        t0 = time.time()
        ttft = None
        output_text = ""
        usage = {}
        thinking_in_response = False
        stream_error = None

        # Stream for TTFT measurement
        first_chunk = True
        lines, stream_error = self._stream_chat(model, messages, temperature, extra_params)
        for line in lines:
            if not line or line == "[DONE]":
                continue

            try:
                chunk = json.loads(line)
            except json.JSONDecodeError:
                continue

            if first_chunk and "choices" in chunk:
                ttft = time.time() - t0
                first_chunk = False

            # Collect response text
            if "choices" in chunk and len(chunk["choices"]) > 0:
                delta = chunk["choices"][0].get("delta", {})
                if "content" in delta:
                    output_text += delta["content"]

                # Check for thinking in response (despite thinking_mode off)
                if "thinking" in delta:
                    thinking_in_response = True

            # Capture final usage if present in stream
            if "usage" in chunk:
                usage = chunk["usage"]

        total_ms = (time.time() - t0) * 1000

        # Parse token counts with "unknown" fallback
        input_tokens = usage.get("prompt_tokens", "unknown")
        if input_tokens == 0:
            input_tokens = "unknown"
        output_tokens = usage.get("completion_tokens", "unknown")
        if output_tokens == 0:
            output_tokens = "unknown"
        total_tokens = usage.get("total_tokens", "unknown")
        if total_tokens == 0:
            total_tokens = "unknown"

        return RequestMetrics(
            request_id=request_id,
            model=model,
            total_duration_ms=total_ms,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            time_to_first_token_ms=ttft * 1000 if ttft else None,
            is_warm=is_warm,
            thinking_flag_set=thinking_flag_set,
            thinking_detected_in_response=thinking_in_response,
            error=stream_error,
            response_text=output_text,
        )

    def embeddings(
        self,
        model: str,
        input_texts: list[str] | str,
        request_id: str = "",
        is_warm: bool = False,
    ) -> tuple[list[list[float]], RequestMetrics]:
        """Call /v1/embeddings, return embeddings and metrics."""
        if isinstance(input_texts, str):
            input_texts = [input_texts]

        t0 = time.time()
        error = None
        resp = self._post_json(
            "/v1/embeddings",
            {
                "model": model,
                "input": input_texts,
            },
            timeout=self.timeout,
        )
        total_ms = (time.time() - t0) * 1000

        embeddings = []
        usage = {}
        if resp is None:
            error = "Embedding request failed"
        else:
            embeddings = resp.get("data", [])
            # Extract embeddings from response format
            if isinstance(embeddings, list) and len(embeddings) > 0:
                if isinstance(embeddings[0], dict) and "embedding" in embeddings[0]:
                    embeddings = [e["embedding"] for e in embeddings]
            usage = resp.get("usage", {})

        # Parse token counts
        input_tokens = usage.get("prompt_tokens", "unknown")
        if input_tokens == 0:
            input_tokens = "unknown"
        total_tokens = usage.get("total_tokens", "unknown")
        if total_tokens == 0:
            total_tokens = "unknown"

        metrics = RequestMetrics(
            request_id=request_id,
            model=model,
            total_duration_ms=total_ms,
            input_tokens=input_tokens,
            output_tokens="unknown",  # Embeddings don't have output tokens
            total_tokens=total_tokens,
            time_to_first_token_ms=None,  # Not applicable for embeddings
            is_warm=is_warm,
            error=error,
        )

        return embeddings, metrics

    def health_check(self) -> bool:
        """Check if the server is reachable. Works with Ollama, vLLM, and llama-server."""
        # Try multiple endpoints for different engine types
        endpoints = [
            "/api/tags",        # Ollama
            "/health",          # vLLM, llama-server
            "/v1/models",       # OpenAI-compatible fallback
        ]

        for endpoint in endpoints:
            try:
                url = f"{self.base_url}{endpoint}"
                with urllib.request.urlopen(url, timeout=5) as resp:
                    data = json.loads(resp.read())
                    return True
            except (OSError, json.JSONDecodeError, urllib.error.HTTPError):
                continue

        return False


def tokens_per_second(total_tokens: int | str, duration_ms: float) -> float | str:
    """Calculate tokens per second, return 'unknown' if tokens are unknown."""
    if isinstance(total_tokens, str) or total_tokens == 0:
        return "unknown"
    if duration_ms <= 0:
        return "unknown"
    return round(total_tokens / (duration_ms / 1000), 1)
