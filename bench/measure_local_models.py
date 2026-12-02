#!/usr/bin/env python3
"""Orchestration CLI for measuring local model performance on the Mac Mini.

Subcommands:
  speed MODEL              — Pull, measure generation speed/TTFT, then delete MODEL
  embed-ab                 — Compare two embedding models on retrieval questions
  front-desk-replay FILE   — Replay recorded requests and score brief quality

Output: JSON-lines to bench/results/local-models-mini-*.jsonl and markdown rows.

Usage:
    python3 measure_local_models.py speed qwen3.5:4b
    python3 measure_local_models.py speed qwen3.5:9b
    python3 measure_local_models.py embed-ab
    python3 measure_local_models.py front-desk-replay --requests bench/requests.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))
sys.path.insert(0, str(ROOT / "lib"))

import model_registry  # noqa: E402
import bench  # noqa: E402
import retrieval_eval  # noqa: E402
import host_os  # noqa: E402
try:
    import front_desk_brief  # noqa: E402
except ImportError:
    front_desk_brief = None

RESULTS_DIR = ROOT / "results"


def _ensure_results_dir():
    """Create results directory if it doesn't exist."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)


def _timestamp_suffix() -> str:
    """Return a timestamp suffix for result files."""
    return datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


def measure_speed(model: str, task_count: int = 3, floor_gb: float = 15.0) -> dict:
    """Pull a model, measure speed on representative tasks, then delete it.

    Args:
        model: Model name (e.g., "qwen3.5:4b")
        task_count: Number of tasks to benchmark on
        floor_gb: Minimum free disk to maintain during pull

    Returns:
        Dict with speed measurements or error info
    """
    _ensure_results_dir()

    # Pull the model
    pull_result = model_registry.pull_within_floor(model, floor_gb=floor_gb)
    if not pull_result["success"]:
        return {"success": False, "model": model, "error": pull_result["message"]}

    # Track whether we pulled this model (so we don't delete one the user already had)
    was_already_present = pull_result["message"] == "already present"

    results = []
    try:
        # Measure on representative tasks
        for task_id in [1, 2, 11]:  # Three diverse task IDs
            task_dir = ROOT / "tasks" / f"task-{task_id:03d}-*"
            # Find matching task directory (simplified; real version would use glob)
            matching_tasks = list(ROOT.glob(f"tasks/task-{task_id:03d}-*"))
            if not matching_tasks:
                continue

            task = bench.load_task(matching_tasks[0])
            result = bench.run_once_ollama(task, "clean", model)
            if result:
                augmented = bench.measurement_row(result)
                results.append(augmented)
                # Print progress
                speed = bench.ollama_speed_stats(result).get("gen_tok_per_s", "?")
                print(f"  {model} on task-{task_id:03d}: {speed} tok/s", flush=True)

    finally:
        # Only delete the model if we pulled it in this run
        if not was_already_present:
            delete_result = model_registry.stop_and_delete(model)
            if not delete_result["success"]:
                print(f"Warning: failed to delete {model}: {delete_result['message']}", file=sys.stderr)

    # Write results (open file once and append all rows)
    _ensure_results_dir()
    suffix = _timestamp_suffix()
    output_file = RESULTS_DIR / f"local-models-mini-{suffix}.jsonl"
    with open(output_file, "a") as f:
        for r in results:
            f.write(json.dumps(r) + "\n")

    return {
        "success": True,
        "model": model,
        "tasks_measured": len(results),
        "output_file": str(output_file),
    }


def embed_ab(embed_model_a: str = "nomic-embed-text",
            embed_model_b: str = "bge-small-en-v1.5") -> dict:
    """Compare two embedding models on memory retrieval questions.

    Args:
        embed_model_a: First embedding model
        embed_model_b: Second embedding model

    Returns:
        Dict with comparison results
    """
    _ensure_results_dir()

    # Load questions from bench/retrieval-questions.json
    questions_file = ROOT / "retrieval-questions.json"
    if not questions_file.exists():
        return {
            "success": False,
            "error": f"Questions file not found: {questions_file}"
        }

    questions = retrieval_eval.load_questions(questions_file)

    # Filter to memory questions only
    memory_questions = [q for q in questions if q.get("kind") == "memory"]
    if not memory_questions:
        return {"success": False, "error": "No memory questions found"}

    # Get the actual memory directory (use host_os.memory_dir() not lib folder)
    memory_dir = host_os.memory_dir()

    # Pull embedding models if needed
    models_to_delete = []
    for model in [embed_model_a, embed_model_b]:
        pull_result = model_registry.pull_within_floor(model, floor_gb=5)
        if pull_result["success"] and pull_result["message"] != "already present":
            models_to_delete.append(model)
        elif not pull_result["success"]:
            return {"success": False, "error": f"Failed to pull {model}: {pull_result['message']}"}

    try:
        # Run evaluation with both embedding models using the correct memory directory
        out_a = retrieval_eval.run(memory_questions, ROOT, memory_dir,
                                   embed_models=[embed_model_a])
        out_b = retrieval_eval.run(memory_questions, ROOT, memory_dir,
                                   embed_models=[embed_model_b])

        # Write results
        suffix = _timestamp_suffix()
        output_file = RESULTS_DIR / f"embed-ab-{suffix}.json"
        output_file.write_text(json.dumps({
            "embed_model_a": embed_model_a,
            "embed_model_b": embed_model_b,
            "results_a": out_a,
            "results_b": out_b,
        }, indent=2))

        return {
            "success": True,
            "models": [embed_model_a, embed_model_b],
            "output_file": str(output_file),
        }
    finally:
        # Clean up any models we pulled
        for model in models_to_delete:
            model_registry.stop_and_delete(model)


def front_desk_replay(requests_file: str, model: str = "qwen2.5:7b") -> dict:
    """Replay recorded requests and score brief quality.

    Args:
        requests_file: Path to JSON file with requests
        model: Ollama model for brief generation

    Returns:
        Dict with replay results and scoring
    """
    if not front_desk_brief:
        return {
            "success": False,
            "error": "front_desk_brief module not available"
        }

    _ensure_results_dir()

    try:
        requests_data = json.loads(Path(requests_file).read_text())
        if not isinstance(requests_data, list):
            requests_data = [requests_data]
    except Exception as exc:
        return {"success": False, "error": f"Failed to load requests: {exc}"}

    # Replay the requests
    briefs = front_desk_brief.replay(requests_data, model=model)

    # Score the briefs (simplified scoring)
    scores = []
    for i, brief in enumerate(briefs):
        score = {
            "request_id": requests_data[i].get("id", f"req_{i}"),
            "has_error": brief.error is not None,
            "task_quality": "good" if len(brief.task) > 20 else "short",
            "context_pointers_count": len(brief.context_pointers),
            "open_questions_count": len(brief.open_questions),
        }
        scores.append(score)

    # Write results
    suffix = _timestamp_suffix()
    output_file = RESULTS_DIR / f"front-desk-replay-{suffix}.json"
    output_file.write_text(json.dumps({
        "model": model,
        "request_count": len(briefs),
        "scores": scores,
    }, indent=2))

    return {
        "success": True,
        "requests_replayed": len(briefs),
        "output_file": str(output_file),
    }


def main(argv: list[str]) -> int:
    """CLI entry point."""
    ap = argparse.ArgumentParser(
        description="Measure local model performance on the Mac Mini",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    subparsers = ap.add_subparsers(dest="command", help="Measurement command")

    # speed subcommand
    sp_speed = subparsers.add_parser("speed", help="Measure generation speed")
    sp_speed.add_argument("model", help="Model name (e.g., qwen3.5:4b)")
    sp_speed.add_argument("--floor-gb", type=float, default=15.0,
                         help="Minimum free disk (GB)")

    # embed-ab subcommand
    sp_embed = subparsers.add_parser("embed-ab", help="Compare embedding models")
    sp_embed.add_argument("--model-a", default="nomic-embed-text",
                         help="First embedding model")
    sp_embed.add_argument("--model-b", default="bge-small-en-v1.5",
                         help="Second embedding model")

    # front-desk-replay subcommand
    sp_fd = subparsers.add_parser("front-desk-replay", help="Replay requests")
    sp_fd.add_argument("--requests", required=True, help="Requests JSON file")
    sp_fd.add_argument("--model", default="qwen2.5:7b", help="Ollama model")

    a = ap.parse_args(argv)
    if not a.command:
        ap.print_help()
        return 0

    if a.command == "speed":
        result = measure_speed(a.model, floor_gb=a.floor_gb)
    elif a.command == "embed-ab":
        result = embed_ab(a.model_a, a.model_b)
    elif a.command == "front-desk-replay":
        result = front_desk_replay(a.requests, model=a.model)
    else:
        print(f"Unknown command: {a.command}", file=sys.stderr)
        return 1

    # Print results
    if result.get("success"):
        print(json.dumps(result, indent=2))
        return 0
    else:
        print(json.dumps(result, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
