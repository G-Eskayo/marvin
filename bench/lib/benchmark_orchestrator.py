#!/usr/bin/env python3
"""Orchestrator for local model benchmarking (marvin#1212).

Coordinates the full benchmark run:
  1. Verify provisioning (Ollama, vLLM, llama-server)
  2. Load fixtures
  3. Generate arm runs
  4. Execute with memory gating
  5. Evaluate accuracy gates
  6. Write results

Usage:
    python3 bench/lib/benchmark_orchestrator.py --machines [local,mini,box]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))

from v1_client import V1Client  # noqa: E402
from metrics_wrapper import MetricsWrapper  # noqa: E402
from arm_scheduler import ArmScheduler, build_default_arms  # noqa: E402
from accuracy_gate import AccuracyGate  # noqa: E402
from result_writer import ResultWriter, ArmResult  # noqa: E402
from tasks.fixtures import CLASSIFY_FIXTURE, EMBEDDINGS_FIXTURE  # noqa: E402

import re  # noqa: E402

LABELS = sorted({label for _, label in CLASSIFY_FIXTURE})
SAMPLE_SIZE = 10
# Each engine's default port; the host is the machine under test (localhost only for "local").
# ollama first: "ollama" contains "llama"
ENGINE_PORTS = {"ollama": 11434, "vllm": 8000, "llama": 8080}
REMOTE_HOST_ENV = {"mini": ("BENCH_MINI_HOST", "mini.local"), "box": ("BENCH_BOX_HOST", "box.local")}


def sample_indices(n: int = SAMPLE_SIZE, total: int | None = None) -> list[int]:
    """n rows spread evenly over the fixture, so every label is represented: the fixture is grouped by label, and its
    first 10 rows are all one label (a model answering that label for everything would score 100%)."""
    total = len(CLASSIFY_FIXTURE) if total is None else total
    n = max(1, min(n, total))
    return [i * total // n for i in range(n)]


def classify_messages(text: str, labels: list[str] | None = None) -> list[dict]:
    """Ask for exactly one of the labels: the raw input alone gets a chat reply, never a bare label."""
    labels = labels or LABELS
    return [
        {"role": "system", "content": "Classify the user's message into exactly one of these intents: "
         + ", ".join(labels) + ". Reply with the intent word only."},
        {"role": "user", "content": text},
    ]


def extract_label(reply: str | None, labels: list[str] | None = None) -> str:
    """The one label the reply names, as a whole word, case ignored; "unknown" if it names none or several."""
    labels = labels or LABELS
    words = set(re.findall(r"[a-z_]+", (reply or "").lower()))
    found = [label for label in labels if label in words]
    return found[0] if len(found) == 1 else "unknown"


def summarise_model(arm: str, model: str, runs: list[dict], gate) -> ArmResult:
    """One model's verdict on one arm, from that model's runs only. Accuracy is judged on the rows that were run
    (each result carries its own expected label), never on the whole fixture."""
    all_metrics = [r["metrics"] for run in runs for r in run["results"] if "metrics" in r]
    classified = [r for run in runs if run["run"]["task_type"] == "classify" for r in run["results"] if "predicted" in r]
    timed_out = sum(1 for run in runs if run["run"].get("memory_gate_timed_out"))

    tps_values = []
    for m in all_metrics:
        tokens, ms = m.get("total_tokens"), m.get("total_duration_ms", 0)
        if isinstance(tokens, int) and tokens > 0 and ms and ms > 0:
            tps_values.append(tokens / (ms / 1000))
    tokens_per_second = round(sum(tps_values) / len(tps_values), 1) if tps_values else "unknown"
    ttfts = sorted(m["time_to_first_token_ms"] for m in all_metrics if m.get("time_to_first_token_ms"))
    ttft_p50 = ttfts[len(ttfts) // 2] if ttfts else None
    ttft_p95 = ttfts[int(len(ttfts) * 0.95)] if len(ttfts) >= 20 else None
    peak_rss_mb = max((m["rss_mb"] for m in all_metrics if isinstance(m.get("rss_mb"), int)), default=0)
    max_compressed_mb = max((m["compressed_mb"] for m in all_metrics if isinstance(m.get("compressed_mb"), int)), default=0)

    accuracy, adopted, reason, errors = None, False, "", []
    if classified:
        result = gate.evaluate_classification(
            model_name=f"{arm}:{model}",
            classify_results=[(r["input"], r["predicted"]) for r in classified],
            expected_results=[(r["input"], r["expected"]) for r in classified],
        )
        accuracy, adopted = result.accuracy, result.passed
        if not adopted:
            reason = "; ".join(result.errors[:2])
    if timed_out:
        errors.append(f"memory gate timed out before {timed_out} run(s): results may be contaminated")
        adopted = False
        reason = "; ".join(x for x in (reason, errors[-1]) if x)

    return ArmResult(
        arm=arm, model=model, accuracy=accuracy, tokens_per_second=tokens_per_second,
        ttft_p50_ms=ttft_p50, ttft_p95_ms=ttft_p95, peak_rss_mb=peak_rss_mb, max_compressed_mb=max_compressed_mb,
        num_runs=len(runs), errors=errors, adopted=adopted, reason=reason,
    )


class BenchmarkOrchestrator:
    """Orchestrates a complete benchmark run."""

    def __init__(self, machine_type: str = "local"):
        """Initialize orchestrator.

        Args:
            machine_type: "local" (M-series Mac), "mini" (mac-mini-2012), or "box" (Linux)
        """
        self.machine_type = machine_type
        self.results_dir = Path(ROOT) / "results"
        self.results_dir.mkdir(exist_ok=True)

    def verify_provisioning(self) -> dict[str, bool]:
        """Verify all engines are available.

        Returns:
            dict of engine_name -> is_available
        """
        checks = {
            "ollama": self._check_ollama(),
            "vllm-metal": self._check_vllm() if self.machine_type == "local" else False,
            "llama-server": self._check_llama_server(),
        }
        return checks

    def _get_base_url(self, engine: str) -> str:
        """The URL of this engine on the machine under test: every engine on "mini" or "box" is on that host
        (BENCH_MINI_HOST / BENCH_BOX_HOST, default mini.local / box.local), never this machine's localhost."""
        import os

        name = engine.lower()
        port = next((p for key, p in ENGINE_PORTS.items() if key in name), ENGINE_PORTS["ollama"])
        if self.machine_type in REMOTE_HOST_ENV:
            var, default = REMOTE_HOST_ENV[self.machine_type]
            host = os.getenv(var, default)
        else:
            host = "localhost"
        return f"http://{host}:{port}"

    def memory_gate(self):
        """(gate function or None, note). Only this machine's memory can be read here: for a remote machine there is no
        gate, and the note says so, rather than a reading of the wrong machine's memory standing in for it."""
        if self.machine_type in REMOTE_HOST_ENV:
            return None, f"not applied: {self.machine_type} is remote and its memory can't be read from here"
        try:
            from memory_guard import check
            return check, "memory_guard.check on this machine"
        except ImportError:
            return None, "not applied: memory_guard unavailable"

    def _check_ollama(self) -> bool:
        """Check if Ollama is running."""
        url = self._get_base_url("ollama")
        client = V1Client(url)
        return client.health_check()

    def _check_vllm(self) -> bool:
        """Check if vLLM is running."""
        url = self._get_base_url("vllm")
        client = V1Client(url)
        return client.health_check()

    def _check_llama_server(self) -> bool:
        """Check if llama-server is running."""
        url = self._get_base_url("llama")
        client = V1Client(url)
        return client.health_check()

    def run_classify_task(
        self,
        model: str,
        base_url: str,
        fixture_indices: list[int],
        concurrency: int = 1,
    ) -> list[dict]:
        """Run classification on a subset of fixtures.

        Args:
            model: Model name
            base_url: Base URL for /v1 engine
            fixture_indices: Which classify fixture rows to use
            concurrency: Number of concurrent requests (1 or 4)

        Returns:
            List of result dicts
        """
        client = V1Client(base_url)
        wrapper = MetricsWrapper(client)
        results = []

        # Prepare classify inputs
        inputs = [(CLASSIFY_FIXTURE[i][0], CLASSIFY_FIXTURE[i][1]) for i in fixture_indices]

        # Run with concurrency
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def run_one(inp_text: str, expected: str, idx: int) -> dict:
            metrics, error = wrapper.chat_completions(
                model=model,
                messages=classify_messages(inp_text),
                request_id=f"{model}-classify-{idx}",
            )
            predicted = extract_label(metrics.response_text)
            return {
                "input": inp_text,
                "expected": expected,
                "predicted": predicted,
                "reply": metrics.response_text,
                "metrics": metrics.to_dict(),
                "error": error,
            }

        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [
                executor.submit(run_one, inp_text, expected, i)
                for i, (inp_text, expected) in enumerate(inputs)
            ]
            for future in as_completed(futures):
                try:
                    results.append(future.result())
                except Exception as e:
                    results.append({"error": str(e)})

        return results

    def run_embed_task(
        self,
        model: str,
        base_url: str,
        fixture_indices: list[int],
        concurrency: int = 1,
    ) -> list[dict]:
        """Run embeddings on a subset of fixtures.

        Args:
            model: Model name
            base_url: Base URL for /v1 engine
            fixture_indices: Which embedding fixture rows to use
            concurrency: Number of concurrent requests

        Returns:
            List of result dicts
        """
        client = V1Client(base_url)
        wrapper = MetricsWrapper(client)
        results = []

        # Prepare embedding inputs
        inputs = [EMBEDDINGS_FIXTURE[i] for i in fixture_indices]

        from concurrent.futures import ThreadPoolExecutor, as_completed

        def run_one(text: str, idx: int) -> dict:
            embeddings, metrics = wrapper.embeddings(
                model=model,
                input_texts=[text],
                request_id=f"{model}-embed-{idx}",
            )
            return {
                "input": text,
                "embedding": embeddings[0] if embeddings else None,
                "metrics": metrics.to_dict(),
            }

        with ThreadPoolExecutor(max_workers=concurrency) as executor:
            futures = [executor.submit(run_one, text, i) for i, text in enumerate(inputs)]
            for future in as_completed(futures):
                try:
                    results.append(future.result())
                except Exception as e:
                    results.append({"error": str(e)})

        return results

    def run_full_benchmark(self) -> dict:
        """Run complete benchmark and return verdict.

        Returns:
            dict with per-arm results and overall recommendation
        """
        print(f"Starting benchmark on {self.machine_type}")

        # Check provisioning
        checks = self.verify_provisioning()
        print(f"Provisioning checks: {checks}")

        available_engines = [name for name, ok in checks.items() if ok]
        if not available_engines:
            print("ERROR: No engines available")
            return {"error": "no_engines_available", "checks": checks}

        # Set up arms based on what's available
        arms = build_default_arms()
        # Filter to only available engines and update URLs for this machine
        available_arms = []
        for a in arms:
            if any(e in a.engine.lower() for e in available_engines):
                a.base_url = self._get_base_url(a.engine)
                available_arms.append(a)

        if not available_arms:
            print("ERROR: No arms configured")
            return {"error": "no_arms_available"}

        memory_gate_fn, memory_gate_note = self.memory_gate()
        scheduler = ArmScheduler(
            available_arms,
            repeats=1,
            concurrency_levels=[1],
            memory_gate_fn=memory_gate_fn,
        )

        print(f"Running benchmark across {len(available_arms)} arms")

        all_results = []
        writer = ResultWriter()

        for run in scheduler.generate_runs(
            classify_fixture_size=10,
            embed_fixture_size=10,
        ):
            print(f"Running {run.arm} - {run.model} - {run.task_type}")

            # Find the arm config
            arm = next((a for a in available_arms if a.name == run.arm), None)
            if not arm:
                continue

            if run.task_type == "classify":
                results = self.run_classify_task(
                    model=run.model,
                    base_url=arm.base_url,
                    fixture_indices=sample_indices(),
                    concurrency=run.concurrency,
                )
            else:
                results = self.run_embed_task(
                    model=run.model,
                    base_url=arm.base_url,
                    fixture_indices=list(range(SAMPLE_SIZE)),
                    concurrency=run.concurrency,
                )

            all_results.append({
                "run": run.__dict__,
                "results": results,
            })

        # One verdict per (arm, model): each model is a separate adoption decision
        gate = AccuracyGate()
        arm_results = []
        for arm_config in available_arms:
            arm_runs = [r for r in all_results if r["run"]["arm"] == arm_config.name]
            for model in dict.fromkeys(r["run"]["model"] for r in arm_runs):
                model_runs = [r for r in arm_runs if r["run"]["model"] == model]
                arm_results.append(summarise_model(arm_config.name, model, model_runs, gate))

        # Write results
        for arm_config in available_arms:
            arm_name = arm_config.name
            arm_runs = [r for r in all_results if r["run"]["arm"] == arm_name]
            writer.write_raw_runs(arm_name, arm_runs)

        writer.write_summary_table(arm_results)

        return {
            "timestamp": writer.timestamp,
            "machine": self.machine_type,
            "memory_gate": memory_gate_note,
            "arms_tested": len(available_arms),
            "results": [r.__dict__ for r in arm_results],
            "pr_description": writer.generate_pr_description(arm_results),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--machines",
        default="local",
        help="Comma-separated list: local, mini, box",
    )
    args = parser.parse_args()

    machines = args.machines.split(",")
    for machine in machines:
        orchestrator = BenchmarkOrchestrator(machine.strip())
        result = orchestrator.run_full_benchmark()
        print(json.dumps(result, indent=2))
