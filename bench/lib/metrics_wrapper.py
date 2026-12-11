#!/usr/bin/env python3
"""Metrics wrapper for benchmarking runs (marvin#1212).

Wraps the /v1 client to add:
  - Warm/cold cache tagging (first call vs. subsequent)
  - Memory sampling (peak RSS, compressed pages)
  - Per-request attribution (concurrent-safe)
  - Batch aggregation (tokens/s, TTFT percentiles)
"""
from __future__ import annotations

import sys
import os
import re
import subprocess
import time
import threading
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

from v1_client import V1Client, RequestMetrics, tokens_per_second  # noqa: E402

# Import test_slot from repo root lib directory
_repo_root = ROOT.parent
sys.path.insert(0, str(_repo_root / "lib"))
try:
    from test_slot import free_memory, parse_vm_stat  # noqa: E402
except ImportError:
    # Fallback if test_slot doesn't have these functions
    def free_memory() -> int:
        """Stub free_memory if not available."""
        return 0

    def parse_vm_stat() -> dict:
        """Stub parse_vm_stat if not available."""
        return {}


@dataclass
class MemorySample:
    """Single memory sample during a run."""
    timestamp_ms: float
    rss_mb: int
    compressed_mb: int


@dataclass
class BatchMetrics:
    """Aggregated metrics for a batch of requests."""
    model: str
    num_requests: int
    cache_state: str  # "cold" or "warm" or "mixed"

    # Token metrics
    total_input_tokens: int | str
    total_output_tokens: int | str
    tokens_per_second: float | str

    # Latency metrics
    ttft_ms_min: float | None
    ttft_ms_p50: float | None
    ttft_ms_p95: float | None
    total_duration_ms: float

    # Memory metrics
    peak_rss_mb: int
    max_compressed_mb: int

    # Raw data
    errors: list[str] = field(default_factory=list)
    individual_metrics: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


class MetricsWrapper:
    """Wrapper around V1Client that adds metrics collection."""

    def __init__(self, client: V1Client):
        self.client = client
        self.memory_samples: list[MemorySample] = []
        self.request_metrics: dict[str, RequestMetrics] = {}  # request_id -> metrics
        self.model_cache_state: dict[str, bool] = {}  # model -> is_warm (after first use)
        self.requests_per_model: dict[str, list[RequestMetrics]] = {}
        self.state_lock = threading.Lock()  # Thread-safe state mutations

    def _sample_memory(self) -> None:
        """Sample current memory usage. On Linux, measures the benchmark client process.
        On macOS, measures system memory stats."""
        try:
            # Try to read from /proc/self/status (Linux)
            if Path("/proc/self/status").exists():
                # On Linux, measure the benchmark client's own RSS
                # (not the parent shell/launcher)
                try:
                    with open("/proc/self/status") as f:
                        rss_kb = 0
                        for line in f:
                            if line.startswith("VmRSS:"):
                                rss_kb = int(line.split()[1])
                                break
                        rss_mb = rss_kb // 1024
                except Exception:
                    rss_mb = 0

                self.memory_samples.append(MemorySample(
                    timestamp_ms=time.time() * 1000,
                    rss_mb=rss_mb,
                    compressed_mb=0,
                ))
            else:
                # macOS: use vm_stat pattern to get system memory stats
                vm_stat = parse_vm_stat()
                if vm_stat:
                    # Get actual used memory (not free)
                    used_mb = vm_stat.get("used_mb", 0)
                    if used_mb == 0:
                        # Fallback: estimate from free
                        free_mb = vm_stat.get("free_mb", 0)
                        total_mb = vm_stat.get("total_mb", 8192)
                        used_mb = max(0, total_mb - free_mb)

                    self.memory_samples.append(MemorySample(
                        timestamp_ms=time.time() * 1000,
                        rss_mb=used_mb,
                        compressed_mb=vm_stat.get("compressed_mb", 0),
                    ))
        except Exception:
            pass

    def chat_completions(
        self,
        model: str,
        messages: list[dict],
        request_id: str = "",
        **kwargs,
    ) -> tuple[RequestMetrics, str]:
        """Call chat with metrics. Returns (metrics, error_message).

        Thread-safe: each request atomically records if model was warm before this call,
        then marks it warm for subsequent requests.
        """
        self._sample_memory()

        # Atomically read current state and mark warm for future requests
        with self.state_lock:
            is_warm = self.model_cache_state.get(model, False)
            # Mark warm immediately so subsequent concurrent requests see it
            self.model_cache_state[model] = True

        metrics = self.client.chat_completions(
            model=model,
            messages=messages,
            request_id=request_id,
            is_warm=is_warm,
            **kwargs,
        )

        self._sample_memory()

        with self.state_lock:
            self.request_metrics[request_id] = metrics
            if model not in self.requests_per_model:
                self.requests_per_model[model] = []
            self.requests_per_model[model].append(metrics)

        return metrics, metrics.error or ""

    def embeddings(
        self,
        model: str,
        input_texts: list[str] | str,
        request_id: str = "",
    ) -> tuple[list[list[float]], RequestMetrics]:
        """Call embeddings with metrics. Returns (embeddings, metrics).

        Thread-safe: each request atomically records if model was warm before this call,
        then marks it warm for subsequent requests.
        """
        self._sample_memory()

        # Atomically read current state and mark warm for future requests
        with self.state_lock:
            is_warm = self.model_cache_state.get(model, False)
            # Mark warm immediately so subsequent concurrent requests see it
            self.model_cache_state[model] = True

        embeddings, metrics = self.client.embeddings(
            model=model,
            input_texts=input_texts,
            request_id=request_id,
            is_warm=is_warm,
        )

        self._sample_memory()

        with self.state_lock:
            self.request_metrics[request_id] = metrics
            if model not in self.requests_per_model:
                self.requests_per_model[model] = []
            self.requests_per_model[model].append(metrics)

        return embeddings, metrics

    def get_batch_metrics(self, model: str) -> Optional[BatchMetrics]:
        """Aggregate metrics for all requests on a model."""
        if model not in self.requests_per_model or not self.requests_per_model[model]:
            return None

        metrics_list = self.requests_per_model[model]

        # Collect metadata
        num_requests = len(metrics_list)
        cache_states = [m.is_warm for m in metrics_list]
        cache_state = "mixed" if any(cache_states) and not all(cache_states) else ("warm" if any(cache_states) else "cold")

        # Token metrics
        total_input_tokens = "unknown"
        total_output_tokens = "unknown"
        total_tokens_int = 0
        total_duration_ms = 0

        if all(isinstance(m.input_tokens, int) for m in metrics_list):
            total_input_tokens = sum(m.input_tokens for m in metrics_list if isinstance(m.input_tokens, int))
        if all(isinstance(m.output_tokens, int) for m in metrics_list):
            total_output_tokens = sum(m.output_tokens for m in metrics_list if isinstance(m.output_tokens, int))
        if all(isinstance(m.total_tokens, int) for m in metrics_list):
            total_tokens_int = sum(m.total_tokens for m in metrics_list if isinstance(m.total_tokens, int))

        total_duration_ms = sum(m.total_duration_ms for m in metrics_list)

        tps = tokens_per_second(total_tokens_int, total_duration_ms)

        # TTFT metrics (p50, p95)
        ttfts = [m.time_to_first_token_ms for m in metrics_list if m.time_to_first_token_ms is not None]
        ttft_min = min(ttfts) if ttfts else None
        ttft_p50 = None
        ttft_p95 = None
        if len(ttfts) >= 2:
            sorted_ttfts = sorted(ttfts)
            ttft_p50 = sorted_ttfts[len(sorted_ttfts) // 2]
            ttft_p95 = sorted_ttfts[int(len(sorted_ttfts) * 0.95)]

        # Memory metrics
        peak_rss_mb = max((m.rss_mb for m in self.memory_samples), default=0)
        max_compressed_mb = max((m.compressed_mb for m in self.memory_samples), default=0)

        # Errors
        errors = [m.error for m in metrics_list if m.error]

        return BatchMetrics(
            model=model,
            num_requests=num_requests,
            cache_state=cache_state,
            total_input_tokens=total_input_tokens,
            total_output_tokens=total_output_tokens,
            tokens_per_second=tps,
            ttft_ms_min=ttft_min,
            ttft_ms_p50=ttft_p50,
            ttft_ms_p95=ttft_p95,
            total_duration_ms=total_duration_ms,
            peak_rss_mb=peak_rss_mb,
            max_compressed_mb=max_compressed_mb,
            errors=errors,
            individual_metrics=[m.to_dict() for m in metrics_list],
        )
