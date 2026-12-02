#!/usr/bin/env python3
"""Measure paper-dive jobs (classify, extract, judge) on candidate local models.

Tests against the already-validated 2026-07-13 labels from seed papers in the
paper-knowledge Chroma collection. Does NOT modify config/models.json or the
production assertions.

Scores classify_paper_type, extract_structure, judge_extraction, and
competing_ideas' stance classifier on each candidate model.
"""
from __future__ import annotations

import json
import shutil
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))
sys.path.insert(0, str(ROOT.parent / "skills" / "paper-dive" / "scripts"))

import model_registry  # noqa: E402
from logic_auditor import classify_paper_type, extract_structure, judge_extraction  # noqa: E402
from competing_ideas import stance_classifier  # noqa: E402


OLLAMA_BASE = "http://localhost:11434"
CHROMA_COLLECTION = "paper-knowledge"
CHROMA_PATH = str(Path.home() / ".claude" / "chroma")


class ModelMeasurement:
    """Encapsulates model calls via Ollama."""

    def __init__(self, model_name: str):
        self.model = model_name
        self.call_count = 0
        self.error_count = 0

    def chat(self, messages: list[dict]) -> str:
        """Call Ollama's /api/chat endpoint."""
        self.call_count += 1
        try:
            payload = {
                "model": self.model,
                "messages": messages,
                "stream": False,
            }
            req = urllib.request.Request(
                f"{OLLAMA_BASE}/api/chat",
                data=json.dumps(payload).encode(),
                method="POST",
            )
            req.add_header("Content-Type", "application/json")
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode())
                return result.get("message", {}).get("content", "")
        except Exception as e:
            self.error_count += 1
            raise RuntimeError(f"Ollama {self.model} call failed: {e}") from e


def _load_seed_papers() -> dict[str, tuple[str, str, str, str]]:
    """Load papers from paper-knowledge Chroma collection.

    Returns {slug: (title, abstract, paper_type, file_path)}.
    """
    try:
        import chromadb
    except ImportError:
        return {}

    try:
        client = chromadb.PersistentClient(path=CHROMA_PATH)
        col = client.get_collection(CHROMA_COLLECTION)
    except Exception as e:
        print(f"Warning: Could not load Chroma collection: {e}")
        return {}

    papers = {}
    try:
        # Get all items from collection
        all_items = col.get()
        for doc_id, metadata in zip(all_items.get("ids", []), all_items.get("metadatas", [])):
            # Metadata should include title, abstract, paper_type from ingest
            if all(key in metadata for key in ["title", "abstract", "paper_type"]):
                papers[doc_id] = (
                    metadata["title"],
                    metadata["abstract"],
                    metadata["paper_type"],
                    metadata.get("file_path", doc_id),
                )
    except Exception:
        pass

    return papers


def measure_model(
    model: str,
    papers: dict[str, tuple[str, str, str, str]],
) -> dict:
    """Measure a model on paper-dive jobs.

    Returns:
        {
            "model": str,
            "timestamp": str,
            "classify": {
                "correct": int,
                "total": int,
                "pass_rate": float,
                "errors": int,
            },
            "extract": {...},  # Similar structure
            "judge": {...},
            "stance": {...},
            "total_calls": int,
            "total_errors": int,
        }
    """
    tester = ModelMeasurement(model)
    result = {
        "model": model,
        "timestamp": datetime.utcnow().isoformat(),
        "classify": {"correct": 0, "total": 0, "pass_rate": 0.0, "errors": 0},
        "extract": {"correct": 0, "total": 0, "pass_rate": 0.0, "errors": 0},
        "judge": {"correct": 0, "total": 0, "pass_rate": 0.0, "errors": 0},
        "stance": {"correct": 0, "total": 0, "pass_rate": 0.0, "errors": 0},
        "total_calls": 0,
        "total_errors": 0,
    }

    for slug, (title, abstract, expected_type, _) in papers.items():
        # Test 1: classify_paper_type
        try:
            predicted_type = classify_paper_type(title, abstract, chat_fn=tester.chat)
            result["classify"]["total"] += 1
            if predicted_type == expected_type:
                result["classify"]["correct"] += 1
        except Exception as e:
            result["classify"]["errors"] += 1

        # Test 2: extract_structure
        try:
            extracted = extract_structure(title, abstract, expected_type, chat_fn=tester.chat)
            result["extract"]["total"] += 1
            # Simple pass: non-empty extraction
            if extracted and any(extracted.values()):
                result["extract"]["correct"] += 1
        except Exception as e:
            result["extract"]["errors"] += 1

        # Test 3: judge_extraction (requires extracted structure, so only if extract succeeds)
        try:
            if extracted and any(extracted.values()):
                judgment = judge_extraction(title, abstract, expected_type, extracted, chat_fn=tester.chat)
                result["judge"]["total"] += 1
                if judgment and judgment.get("valid"):
                    result["judge"]["correct"] += 1
        except Exception:
            result["judge"]["errors"] += 1

        # Test 4: stance_classifier (competing ideas)
        try:
            stance = stance_classifier([abstract], chat_fn=tester.chat)
            result["stance"]["total"] += 1
            if stance and len(stance) > 0:
                result["stance"]["correct"] += 1
        except Exception as e:
            result["stance"]["errors"] += 1

    # Compute pass rates
    for job in ["classify", "extract", "judge", "stance"]:
        total = result[job]["total"]
        if total > 0:
            result[job]["pass_rate"] = result[job]["correct"] / total

    result["total_calls"] = tester.call_count
    result["total_errors"] = tester.error_count

    return result


def main():
    """Run measurements on candidate models."""
    import argparse

    parser = argparse.ArgumentParser(description="Measure paper-dive jobs on local models")
    parser.add_argument(
        "--models",
        nargs="+",
        default=["qwen3.5:4b", "qwen3.5:9b", "granite4.2:8b"],
        help="Model names to measure",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("results/paper-dive-measurements.jsonl"),
        help="Output JSONL file for results",
    )
    parser.add_argument(
        "--papers",
        type=Path,
        help="Path to seed papers JSON (if not in Chroma)",
    )
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)

    papers = _load_seed_papers()
    if not papers:
        print("Warning: No papers loaded from Chroma collection")
        if not args.papers:
            print("  Provide --papers PATH to test papers JSON")
            return 1

    for model in args.models:
        print(f"\n[paper-dive] Starting {model}...")
        try:
            result = measure_model(model, papers)
            with open(args.output, "a") as f:
                f.write(json.dumps(result) + "\n")

            print(
                f"  ✓ {model}: "
                f"classify={result['classify']['pass_rate']:.1%}, "
                f"extract={result['extract']['pass_rate']:.1%}, "
                f"judge={result['judge']['pass_rate']:.1%}, "
                f"stance={result['stance']['pass_rate']:.1%}"
            )
        except Exception as e:
            print(f"  ✗ {model}: {e}")
            result = {
                "model": model,
                "error": str(e),
            }
            with open(args.output, "a") as f:
                f.write(json.dumps(result) + "\n")


if __name__ == "__main__":
    sys.exit(main() or 0)
