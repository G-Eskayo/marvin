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
        """Get the appropriate base URL for each engine on this machine.

        Uses environment variables for remote machine hostnames:
        - BENCH_MINI_HOST: hostname/IP for mac-mini-2012 (default: mini.local)
        - BENCH_BOX_HOST: hostname/IP for Linux box (default: box.local)
        """
        import os

        if self.machine_type == "mini":
            # mac-mini-2012: only llama-server, CPU-based
            if "llama" in engine.lower():
                host = os.getenv("BENCH_MINI_HOST", "mini.local")
                return f"http://{host}:8080"
        elif self.machine_type == "box":
            # Linux box: Ollama only (CPU-based)
            if "ollama" in engine.lower():
                host = os.getenv("BENCH_BOX_HOST", "box.local")
                return f"http://{host}:11434"
        # else: local (M-series Mac)
        # Defaults for local machine
        if "vllm" in engine.lower():
            return "http://localhost:8000"
        elif "llama" in engine.lower():
            return "http://localhost:8080"
        # Ollama default
        return "http://localhost:11434"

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
                messages=[{"role": "user", "content": inp_text}],
                request_id=f"{model}-classify-{idx}",
            )
            # Extract classification from model response
            # In a real benchmark, this would use a proper extraction/routing classifier
            # For now, use the response text as the prediction
            predicted = metrics.response_text.strip() if metrics.response_text else "unknown"
            return {
                "input": inp_text,
                "expected": expected,
                "predicted": predicted,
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

        # Set up memory gating based on machine type
        def get_memory_gate_fn():
            if self.machine_type == "local":
                # Use memory_guard for local macOS
                try:
                    from memory_guard import check
                    return check
                except ImportError:
                    # Fallback: always allow
                    return lambda: True
            else:
                # Use test_slot.free_memory for remote machines
                try:
                    from test_slot import free_memory
                    # Wrapper to convert free_memory to boolean gate
                    def gate():
                        # Allow if at least 500MB free
                        return free_memory() > 500 * 1024 * 1024
                    return gate
                except ImportError:
                    # Fallback: always allow
                    return lambda: True

        memory_gate_fn = get_memory_gate_fn()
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
                    fixture_indices=list(range(10)),
                    concurrency=run.concurrency,
                )
            else:
                results = self.run_embed_task(
                    model=run.model,
                    base_url=arm.base_url,
                    fixture_indices=list(range(10)),
                    concurrency=run.concurrency,
                )

            all_results.append({
                "run": run.__dict__,
                "results": results,
            })

        # Evaluate accuracy gates and aggregate results
        gate = AccuracyGate()
        arm_results = []

        for arm_config in available_arms:
            arm_name = arm_config.name
            arm_runs = [r for r in all_results if r["run"]["arm"] == arm_name]

            if not arm_runs:
                continue

            # Separate classify and embed runs
            classify_runs = [r for r in arm_runs if r["run"]["task_type"] == "classify"]
            embed_runs = [r for r in arm_runs if r["run"]["task_type"] == "embed"]

            # Aggregate metrics across all runs for this arm
            all_metrics = []
            classify_predictions_dict = {}  # input -> predicted, to handle out-of-order results
            for run_data in classify_runs:
                for result in run_data["results"]:
                    if "metrics" in result:
                        all_metrics.append(result["metrics"])
                        # Collect predictions for accuracy gate, keyed by input
                        if "predicted" in result:
                            inp = result.get("input", "")
                            classify_predictions_dict[inp] = result["predicted"]

            # Compute aggregates
            tokens_per_second = "unknown"
            ttft_p50 = None
            ttft_p95 = None
            peak_rss_mb = 0
            max_compressed_mb = 0
            overall_accuracy = 0.0
            adopted = False
            reason = ""

            if all_metrics:
                # Calculate tokens per second from individual metrics
                tps_values = []
                for m in all_metrics:
                    if "total_tokens" in m and isinstance(m["total_tokens"], int):
                        total_tokens = m["total_tokens"]
                        total_ms = m.get("total_duration_ms", 0)
                        if total_tokens > 0 and total_ms > 0:
                            tps = total_tokens / (total_ms / 1000)
                            tps_values.append(tps)

                if tps_values:
                    tokens_per_second = round(sum(tps_values) / len(tps_values), 1)

                # TTFT percentiles
                ttfts = [m.get("time_to_first_token_ms") for m in all_metrics if m.get("time_to_first_token_ms")]
                if ttfts:
                    sorted_ttfts = sorted(ttfts)
                    ttft_p50 = sorted_ttfts[len(sorted_ttfts)//2]
                    if len(sorted_ttfts) >= 20:
                        ttft_p95 = sorted_ttfts[int(len(sorted_ttfts)*0.95)]

                # Memory metrics
                peak_rss_mb = max((m.get("rss_mb", 0) for m in all_metrics if isinstance(m.get("rss_mb"), int)), default=0)
                max_compressed_mb = max((m.get("compressed_mb", 0) for m in all_metrics if isinstance(m.get("compressed_mb"), int)), default=0)

            # Run accuracy gate on classify results
            if classify_predictions_dict:
                from tasks.fixtures import CLASSIFY_FIXTURE
                # Reconstruct predictions in fixture order for consistent evaluation
                classify_predictions = []
                for inp, label in CLASSIFY_FIXTURE:
                    predicted = classify_predictions_dict.get(inp, "unknown")
                    classify_predictions.append((inp, predicted))

                # Use subset of fixture as expected results
                expected = [(inp, label) for inp, label in CLASSIFY_FIXTURE[:len(classify_predictions)]]
                gate_result = gate.evaluate_classification(
                    model_name=arm_name,
                    classify_results=classify_predictions,
                    expected_results=expected,
                )
                overall_accuracy = gate_result.accuracy or 0.0
                adopted = gate_result.passed
                if not adopted:
                    reason = "; ".join(gate_result.errors[:2])

            arm_results.append(ArmResult(
                arm=arm_name,
                model=",".join(set(r["run"]["model"] for r in arm_runs)),
                accuracy=overall_accuracy if overall_accuracy > 0 else None,
                tokens_per_second=tokens_per_second,
                ttft_p50_ms=ttft_p50,
                ttft_p95_ms=ttft_p95,
                peak_rss_mb=peak_rss_mb,
                max_compressed_mb=max_compressed_mb,
                num_runs=len(arm_runs),
                errors=[],
                adopted=adopted,
                reason=reason,
            ))

        # Write results
        for arm_config in available_arms:
            arm_name = arm_config.name
            arm_runs = [r for r in all_results if r["run"]["arm"] == arm_name]
            writer.write_raw_runs(arm_name, arm_runs)

        writer.write_summary_table(arm_results)

        return {
            "timestamp": writer.timestamp,
            "machine": self.machine_type,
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
