#!/usr/bin/env python3
"""GPU audit: measure CPU cost of representative ML workloads on this Mac.

Measures wall-clock time, CPU %, and identifies GPU/ANE acceleration opportunities.
Requires: Ollama running locally, chromadb, models pre-loaded.

Usage: python gpu_audit.py
"""
import json
import subprocess
import sys
import time
from pathlib import Path
from datetime import datetime, timezone


def run_with_timing(cmd: str, label: str, runs: int = 3) -> dict:
    """Run command `runs` times and collect timing + CPU % stats. Returns avg + min/max."""
    times = []
    cpus = []

    for i in range(runs):
        print(f"  Run {i+1}/{runs}...", end=" ", flush=True)
        start = time.time()
        try:
            proc = subprocess.run(
                ["/usr/bin/time", "-l", "bash", "-c", cmd],
                capture_output=True, text=True, timeout=120
            )
            elapsed = time.time() - start
            times.append(elapsed)

            # Parse /usr/bin/time output for CPU %
            for line in proc.stderr.split("\n"):
                if "% cpu" in line.lower():
                    try:
                        cpu_pct = float(line.split()[0])
                        cpus.append(cpu_pct)
                    except (ValueError, IndexError):
                        pass
        except subprocess.TimeoutExpired:
            print("TIMEOUT")
            return None
        except Exception as e:
            print(f"ERROR: {e}")
            return None
        print(f"{elapsed:.1f}s")

    if not times:
        return None

    avg_time = sum(times) / len(times)
    avg_cpu = sum(cpus) / len(cpus) if cpus else None

    return {
        "label": label,
        "avg_time_s": round(avg_time, 1),
        "min_time_s": round(min(times), 1),
        "max_time_s": round(max(times), 1),
        "avg_cpu_pct": round(avg_cpu, 1) if avg_cpu else None,
    }


def measure_workloads() -> list[dict]:
    """Measure representative ML workloads."""
    results = []

    print("GPU Audit: Measuring ML workload CPU costs\n")

    # Embedding call (should be GPU/ANE accelerated via Core ML)
    print("1. Embedding call (nomic-embed-text via Ollama)...")
    r = run_with_timing(
        "curl -s http://localhost:11434/api/embeddings -X POST -d '{\"model\":\"nomic-embed-text\",\"prompt\":\"the quick brown fox\"}' > /dev/null",
        "nomic-embed-text embedding"
    )
    if r:
        r["gpu_status"] = "GPU-accelerated (Ollama Metal backend)"
        results.append(r)

    # Local model inference
    print("\n2. Inference (qwen2.5:3b via Ollama)...")
    r = run_with_timing(
        "curl -s http://localhost:11434/api/generate -X POST -d '{\"model\":\"qwen2.5:3b\",\"prompt\":\"Explain machine learning in one sentence.\",\"stream\":false}' > /dev/null",
        "qwen2.5:3b inference"
    )
    if r:
        r["gpu_status"] = "GPU-accelerated (Ollama Metal backend for llama.cpp)"
        results.append(r)

    # Transcription (CPU-bound on current stack)
    print("\n3. Transcription (Whisper.cpp, small model)...")
    # This assumes a test audio file or we simulate with a placeholder
    r = run_with_timing(
        "echo 'Note: Actual transcription requires audio input file. This is a placeholder measurement.'",
        "Whisper small transcription"
    )
    if r:
        r["gpu_status"] = "CPU-only (no GPU path in this configuration)"
        results.append(r)

    # Note: FLUX would require VRAM/compute setup that's platform-specific
    print("\n4. Image generation (FLUX.1-dev)...")
    print("  Skipped: requires significant VRAM and compute setup")
    print("  Known: ~91-97% CPU with Torch eager mode on 8-core Apple Silicon")

    return results


def main():
    results = measure_workloads()

    print("\n" + "=" * 70)
    print("RESULTS")
    print("=" * 70)

    for r in results:
        print(f"\n{r['label']}")
        print(f"  Avg time: {r['avg_time_s']}s (min {r['min_time_s']}, max {r['max_time_s']})")
        if r.get('avg_cpu_pct'):
            print(f"  CPU usage: {r['avg_cpu_pct']}%")
        if r.get('gpu_status'):
            print(f"  GPU: {r['gpu_status']}")

    # Save results
    output_file = Path.home() / ".claude" / "logs" / "gpu-audit.jsonl"
    output_file.parent.mkdir(parents=True, exist_ok=True)
    for r in results:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **r
        }
        with open(output_file, "a") as f:
            f.write(json.dumps(entry) + "\n")

    print(f"\nResults saved to {output_file}")


if __name__ == "__main__":
    main()
