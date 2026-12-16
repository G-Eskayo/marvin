#!/usr/bin/env python3
"""Arm scheduler for local model benchmarking (marvin#1212).

Runs the benchmark across four arms (A: Ollama, B: vLLM-metal, C: llama-server,
D: TBD) in an interleaved pattern to distribute thermal load evenly.

Each arm is tested:
  - 3 times (repeats)
  - At 2 concurrency levels (1 and 4)

Interleaving: A, B, C, D, A, B, C, D, A, B, C, D (12 total runs)

Memory gates before each run via memory_guard.check() (macOS) or
test_slot.free_memory() (Linux).
"""
from __future__ import annotations

import os
import sys
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@dataclass
class ArmConfig:
    """Configuration for a benchmark arm."""
    name: str  # "A", "B", "C", "D"
    engine: str  # "ollama", "vllm-metal", "llama-server", etc.
    base_url: str
    models: list[str]  # Models available on this arm
    max_concurrency: int = 4
    concurrent_capable: bool = True


@dataclass
class BenchmarkRun:
    """Single benchmark run to execute."""
    arm: str
    repeat_num: int  # 1, 2, or 3
    concurrency: int  # 1 or 4
    model: str
    task_type: str  # "classify" or "embed"
    task_id: str  # e.g., "classify-001"
    memory_gate_timed_out: bool = False  # ran anyway after waiting MEMORY_GATE_TIMEOUT_S for memory


MEMORY_GATE_TIMEOUT_S = 60


class ArmScheduler:
    """Generates benchmark runs in interleaved order."""

    def __init__(
        self,
        arms: list[ArmConfig],
        repeats: int = 3,
        concurrency_levels: list[int] = None,
        memory_gate_fn: Optional[Callable[[], bool]] = None,
    ):
        """Initialize scheduler.

        Args:
            arms: List of arm configurations (usually 4: A, B, C, D)
            repeats: How many times to repeat each arm (usually 3)
            concurrency_levels: List of concurrency levels to test (usually [1, 4])
            memory_gate_fn: Function that checks memory and returns True if ok to proceed
                           If None, no gating is performed
        """
        self.arms = {arm.name: arm for arm in arms}
        self.repeats = repeats
        self.concurrency_levels = concurrency_levels or [1, 4]
        self.memory_gate_fn = memory_gate_fn or (lambda: True)

    def generate_runs(
        self,
        classify_fixture_size: int = 100,
        embed_fixture_size: int = 500,
    ) -> Iterator[BenchmarkRun]:
        """Generate runs in interleaved order, waiting for memory availability.

        Pattern: Arm A (c=1,r=1), B (c=1,r=1), C (c=1,r=1), D (c=1,r=1),
                 A (c=1,r=2), B (c=1,r=2), C (c=1,r=2), D (c=1,r=2),
                 ...then repeat with c=4...

        Args:
            classify_fixture_size: Total classify inputs to distribute
            embed_fixture_size: Total embed inputs to distribute

        Yields:
            BenchmarkRun objects ready to execute
        """
        arm_names = sorted(self.arms.keys())
        if not arm_names:
            return

        for concurrency in self.concurrency_levels:
            for repeat_num in range(1, self.repeats + 1):
                for arm_name in arm_names:
                    arm = self.arms[arm_name]

                    # Classification tasks - only for chat models (exclude embedding models)
                    for model in arm.models:
                        # Skip pure embedding models for classification
                        if "embed" in model.lower():
                            continue

                        timed_out = not self._wait_for_memory(arm_name, model)

                        task_id = f"classify-{arm_name}-{model}-c{concurrency}-r{repeat_num}"
                        yield BenchmarkRun(
                            arm=arm_name,
                            repeat_num=repeat_num,
                            concurrency=concurrency,
                            model=model,
                            task_type="classify",
                            task_id=task_id,
                            memory_gate_timed_out=timed_out,
                        )

                    # Embedding tasks - only for embedding models
                    for model in arm.models:
                        if "embed" not in model.lower():  # Only embedding-capable models
                            continue

                        timed_out = not self._wait_for_memory(arm_name, model)

                        task_id = f"embed-{arm_name}-{model}-c{concurrency}-r{repeat_num}"
                        yield BenchmarkRun(
                            arm=arm_name,
                            repeat_num=repeat_num,
                            concurrency=concurrency,
                            model=model,
                            task_type="embed",
                            task_id=task_id,
                            memory_gate_timed_out=timed_out,
                        )

    def _wait_for_memory(self, arm_name: str, model: str, timeout: float = None, clock=time.monotonic,
                         sleep=time.sleep) -> bool:
        """Wait until the memory gate allows a run. False if it never did within the timeout: the run still goes ahead
        (a benchmark that waits forever is no better), but it is logged here and marked on the run, so its numbers are
        never trusted silently."""
        timeout = MEMORY_GATE_TIMEOUT_S if timeout is None else timeout
        start = clock()
        while not self.memory_gate_fn():
            if clock() - start >= timeout:
                print(f"memory gate: still short after {timeout:g}s before arm {arm_name} {model}; running anyway, "
                      "marked memory_gate_timed_out", file=sys.stderr)
                return False
            sleep(0.1)
        return True

    def estimated_run_count(self, num_arms: int = 4) -> int:
        """Estimate total number of runs: concurrency levels x repeats x arms x 2 task types."""
        return len(self.concurrency_levels) * self.repeats * num_arms * 2


# Each engine's own name for the same models (provisioning guide, docs/guides/provisioning-local-benchmark.md)
VLLM_MODELS = ["Qwen/Qwen2.5-3B-Instruct", "Qwen/Qwen2.5-7B-Instruct"]
LLAMA_SERVER_MODELS = ["qwen2.5-3b-q4_k_m"]


def build_default_arms() -> list[ArmConfig]:
    """Build default arm configurations from environment."""
    arms = []

    # Arm A: Ollama (all 3 models on both Macs, CPU on box)
    arms.append(ArmConfig(
        name="A",
        engine="ollama",
        base_url="http://localhost:11434",  # Will be overridden per machine
        models=["qwen2.5:3b", "qwen2.5:7b", "qwen2.5:14b", "nomic-embed-text"],
    ))

    # Arm B: vLLM-metal (M-series Macs only)
    arms.append(ArmConfig(
        name="B",
        engine="vllm-metal",
        base_url="http://localhost:8000",  # vLLM default
        # vLLM serves a model under its Hugging Face name (an Ollama tag would 404)
        models=VLLM_MODELS,
        concurrent_capable=True,
    ))

    # Arm C: llama-server (mac-mini-2012 CPU)
    arms.append(ArmConfig(
        name="C",
        engine="llama-server",
        base_url="http://localhost:8080",  # llama-server default
        models=LLAMA_SERVER_MODELS,
        max_concurrency=1,  # CPU-only, limit concurrency
        concurrent_capable=False,
    ))

    # Arm D: To be determined (placeholder)
    arms.append(ArmConfig(
        name="D",
        engine="reserved",
        base_url="http://localhost:9999",
        models=[],
    ))

    return arms
