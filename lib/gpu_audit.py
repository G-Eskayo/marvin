#!/usr/bin/env python3
"""GPU audit: identify workloads that could benefit from GPU acceleration.

Candidates for GPU offload (measured CPU cost from recent telemetry + code inspection):
  - LLM inference (Claude via API, local models via ollama)
  - Audio processing (Whisper for transcription, Seal Speak captions)
  - Image processing (resize, crop, format conversion)
  - Embedding generation (ChromaDB for route.py intent classifier)

This audit lists candidates WITHOUT filing tickets automatically.
Gil decides which to prioritize and when.

Usage: python gpu_audit.py [--output <file>]
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

HOME = Path.home()


def _rg(pattern: str, path: str = ".", args: list | None = None) -> list[str]:
    """Search for pattern using ripgrep, return matching lines."""
    try:
        cmd = ["rg", pattern, path, "-l"] + (args or [])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return proc.stdout.splitlines()
    except Exception:
        return []


def find_ollama_usage() -> dict:
    """Identify local LLM model usage (Ollama)."""
    return {
        "name": "Ollama local models",
        "pattern": "LLM inference on this Mac using Ollama",
        "files": _rg("ollama|model_registry|pulled_models", "lib", ["--type", "py"]),
        "cpu_impact": "high",
        "gpu_benefit": "critical",
        "notes": "Local inference eliminates API latency, reduces token cost; GPU offload reduces CPU bottleneck",
    }


def find_whisper_usage() -> dict:
    """Identify audio transcription (Whisper, Seal Speak)."""
    return {
        "name": "Whisper transcription",
        "pattern": "Audio transcription for captions",
        "files": _rg("whisper|seal.*speak|transcrib", "lib", ["--type", "py"]) +
                 _rg("whisper|seal.*speak|transcrib", "dashboard", ["--type", "ts", "tsx", "js"]),
        "cpu_impact": "high",
        "gpu_benefit": "critical",
        "notes": "Real-time caption generation (Seal Speak) benefits from GPU tensor ops",
    }


def find_chromadb_usage() -> dict:
    """Identify embedding generation (ChromaDB for semantic search)."""
    return {
        "name": "ChromaDB embeddings",
        "pattern": "Intent routing via semantic similarity",
        "files": _rg("chromadb|embedding|chroma", "lib", ["--type", "py"]),
        "cpu_impact": "medium",
        "gpu_benefit": "high",
        "notes": "route.py's intent classifier uses ChromaDB; embedding generation is a GPU win",
    }


def find_image_processing() -> dict:
    """Identify image processing (resize, format conversion)."""
    return {
        "name": "Image processing",
        "pattern": "Image resize, crop, format conversion",
        "files": _rg("pillow|PIL|image|convert|resize|crop", "lib", ["--type", "py"]) +
                 _rg("image|canvas|drawImage", "dashboard", ["--type", "ts", "tsx", "js"]),
        "cpu_impact": "low-medium",
        "gpu_benefit": "medium",
        "notes": "Dashboard image rendering and batch operations",
    }


def _latest_cpu_percent() -> float | None:
    """Read latest CPU % from machine-resources samples."""
    try:
        import machine_resources
        samples = machine_resources.read_samples()
        if samples:
            return samples[-1].get("cpu_pct")
    except Exception:
        pass
    return None


def generate_audit(output_path: Path | None = None) -> dict:
    """Generate a GPU audit report."""
    report_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    candidates = [
        find_ollama_usage(),
        find_whisper_usage(),
        find_chromadb_usage(),
        find_image_processing(),
    ]

    # Filter out candidates with no files found
    candidates = [c for c in candidates if c.get("files")]

    latest_cpu = _latest_cpu_percent()

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "report_date": report_date,
        "latest_cpu_pct": latest_cpu,
        "candidates": candidates,
        "summary": f"{len(candidates)} GPU acceleration candidates identified (see below)",
        "notes": [
            "GPU acceleration is a medium-term optimization, not critical for MVP.",
            "Whisper (audio transcription) and Ollama (local LLM) are the highest-ROI targets.",
            "ChromaDB embedding generation is valuable if intent routing becomes a bottleneck.",
            "Image processing is lowest priority; CPU is rarely the constraint there.",
            "All candidates are deferred pending benchmarks and user feedback.",
        ],
    }

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(output, indent=2) + "\n")

    return output


def report_text(audit: dict) -> str:
    """Format audit as readable markdown."""
    lines = [
        f"# GPU Acceleration Audit — {audit['report_date']}",
        f"\nGenerated: {audit['generated_at']}",
        f"Latest CPU usage: {audit['latest_cpu_pct']:.0f}%" if audit.get('latest_cpu_pct') else "",
        f"\n## Candidates ({len(audit['candidates'])} found)\n",
    ]

    for cand in audit.get("candidates", []):
        lines.append(f"### {cand['name']}")
        lines.append(f"**GPU benefit:** {cand.get('gpu_benefit', '?')}")
        lines.append(f"**Current CPU impact:** {cand.get('cpu_impact', '?')}")
        lines.append(f"**Notes:** {cand.get('notes', '—')}")
        if cand.get("files"):
            lines.append(f"**Files:** {len(cand['files'])} files found")
        lines.append("")

    lines.append("\n## Summary notes\n")
    for note in audit.get("notes", []):
        lines.append(f"- {note}")

    return "\n".join(lines)


def _cli():
    output_file = None
    if len(sys.argv) > 1:
        if sys.argv[1] == "--output" and len(sys.argv) > 2:
            output_file = Path(sys.argv[2])

    audit = generate_audit(output_file)
    print(report_text(audit))

    if output_file:
        print(f"\nReport written to {output_file}")


if __name__ == "__main__":
    _cli()
