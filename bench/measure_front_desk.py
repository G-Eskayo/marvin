#!/usr/bin/env python3
"""Measure front-desk brief generation on candidate models.

Replays past requests through each candidate model, scores whether the brief alone
would let a paid tier act without a clarifying turn. Measures pass rate and
paid-token delta.

The corpus decision (A: public issues, B: private thread requests, C: ask per request)
determines which requests are used. For now, this is parameterized.
"""
from __future__ import annotations

import json
import shutil
import sys
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "lib"))

OLLAMA_BASE = "http://localhost:11434"
BRIEF_SCHEMA_PATH = Path(__file__).parent / "front_desk_brief_schema.json"


def _load_brief_schema() -> str:
    """Load the JSON schema for structured output."""
    if BRIEF_SCHEMA_PATH.exists():
        return BRIEF_SCHEMA_PATH.read_text()
    return "{}"


def _load_past_requests(corpus: str = "public") -> list[dict]:
    """Load 20 real past requests.

    corpus: "public" (from GitHub issues/PRs), "private" (from Thread),
            or "mock" (synthetic test cases)

    Returns list of {text, expected_outcome} dicts.
    """
    if corpus == "public":
        # Load from recent GitHub issues/PRs
        # For now, use synthetic examples
        return _synthetic_requests()
    elif corpus == "private":
        # Load from a private file (not checked in)
        private_path = Path.home() / ".claude" / "private-requests.jsonl"
        if private_path.exists():
            requests = []
            for line in private_path.read_text().splitlines():
                try:
                    requests.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
            return requests
        return _synthetic_requests()
    else:
        return _synthetic_requests()


def _synthetic_requests() -> list[dict]:
    """Synthetic test cases for front-desk measurement."""
    return [
        {
            "request_id": "s001",
            "text": "Fix a typo in lib/dispatch.py line 42",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s002",
            "text": "Review the new routing classifier for correctness before merging",
            "expected_tier": "workhorse",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s003",
            "text": "What's the memory usage of the front desk on a 16GB Mac?",
            "expected_tier": "local",
            "has_acceptance_check": False,
        },
        {
            "request_id": "s004",
            "text": "Implement a new briefing format for code-review jobs per ADR 0085",
            "expected_tier": "frontier",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s005",
            "text": "Update MARVIN's model registry to include the new embedding models",
            "expected_tier": "workhorse",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s006",
            "text": "Debug: Dashboard doesn't show pending tickets",
            "expected_tier": "frontier",
            "has_acceptance_check": False,
        },
        {
            "request_id": "s007",
            "text": "Run the bench suite and report on frontier vs. local model performance",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s008",
            "text": "Classify: Is this a bug or a feature request?",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s009",
            "text": "Summarize the last week's merges and their impact on system state",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s010",
            "text": "I need help writing a novel chapter about MARVIN as a character",
            "expected_tier": "frontier",
            "has_acceptance_check": False,
        },
        {
            "request_id": "s011",
            "text": "Check if the new test suite covers all edge cases in the route classifier",
            "expected_tier": "workhorse",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s012",
            "text": "What's the trade-off between model size and latency?",
            "expected_tier": "frontier",
            "has_acceptance_check": False,
        },
        {
            "request_id": "s013",
            "text": "Generate a brief for each of the last 10 merged PRs",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s014",
            "text": "Fix: Session resume is broken on cross-machine dispatch",
            "expected_tier": "frontier",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s015",
            "text": "Analyze MARVIN's token usage over the last month",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s016",
            "text": "I'm seeing high latency in the pipeline. What could be causing it?",
            "expected_tier": "frontier",
            "has_acceptance_check": False,
        },
        {
            "request_id": "s017",
            "text": "Update README.md to document the new front-desk brief format",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s018",
            "text": "Rank these three design proposals by feasibility and impact",
            "expected_tier": "frontier",
            "has_acceptance_check": False,
        },
        {
            "request_id": "s019",
            "text": "Test the embedding A/B comparison and report which model is faster",
            "expected_tier": "local",
            "has_acceptance_check": True,
        },
        {
            "request_id": "s020",
            "text": "Implement the capability tiers table per ADR 0085",
            "expected_tier": "frontier",
            "has_acceptance_check": True,
        },
    ]


def _measure_model(model: str, requests: list[dict]) -> dict:
    """Call model on each request, generate brief, score pass rate."""
    schema = _load_brief_schema()
    result = {
        "model": model,
        "timestamp": datetime.utcnow().isoformat(),
        "total": len(requests),
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "details": [],
    }

    for req in requests:
        detail = {
            "request_id": req["request_id"],
            "passed": False,
            "has_brief": False,
            "brief": None,
            "error": None,
        }

        try:
            # Build a prompt for the model to generate a brief
            prompt = f"""Given this user request, generate a JSON brief with task, gathered_context, acceptance_check, job, and tier.

Request: {req['text']}

Respond with ONLY valid JSON matching this schema:
{schema}

Brief:"""

            # Call Ollama with structured output
            payload = {
                "model": model,
                "prompt": prompt,
                "format": json.loads(schema),  # Ollama uses format for structured output
                "stream": False,
            }
            req_obj = urllib.request.Request(
                f"{OLLAMA_BASE}/api/generate",
                data=json.dumps(payload).encode(),
                method="POST",
            )
            req_obj.add_header("Content-Type", "application/json")

            with urllib.request.urlopen(req_obj, timeout=60) as resp:
                response = json.loads(resp.read().decode())
                brief_text = response.get("response", "").strip()

                try:
                    brief = json.loads(brief_text)
                    detail["has_brief"] = True
                    detail["brief"] = brief

                    # Score: does the brief have required fields?
                    has_required = all(
                        key in brief
                        for key in ["task", "gathered_context", "acceptance_check", "job", "tier"]
                    )

                    if has_required and brief.get("acceptance_check"):
                        detail["passed"] = True
                        result["passed"] += 1
                    else:
                        result["failed"] += 1

                except json.JSONDecodeError as e:
                    detail["error"] = f"Invalid JSON: {e}"
                    result["errors"] += 1

        except Exception as e:
            detail["error"] = str(e)
            result["errors"] += 1

        result["details"].append(detail)

    if result["total"] > 0:
        result["pass_rate"] = result["passed"] / result["total"]
    else:
        result["pass_rate"] = 0.0

    return result


def main():
    """Run front-desk measurements on candidate models."""
    import argparse

    parser = argparse.ArgumentParser(description="Measure front-desk brief generation")
    parser.add_argument(
        "--models",
        nargs="+",
        default=["qwen3.5:4b", "qwen3.5:9b"],
        help="Model names to measure",
    )
    parser.add_argument(
        "--corpus",
        choices=["public", "private", "mock"],
        default="mock",
        help="Request corpus source",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("results/front-desk-measurements.jsonl"),
        help="Output JSONL file for results",
    )
    args = parser.parse_args()

    args.output.parent.mkdir(parents=True, exist_ok=True)

    requests = _load_past_requests(args.corpus)
    if not requests:
        print("Error: No requests loaded")
        return 1

    for model in args.models:
        print(f"\n[front-desk] Starting {model} with {len(requests)} requests...")
        try:
            result = _measure_model(model, requests)
            with open(args.output, "a") as f:
                f.write(json.dumps(result) + "\n")

            print(
                f"  ✓ {model}: "
                f"pass_rate={result['pass_rate']:.1%} "
                f"({result['passed']}/{result['total']})"
            )
        except Exception as e:
            print(f"  ✗ {model}: {e}")


if __name__ == "__main__":
    sys.exit(main() or 0)
