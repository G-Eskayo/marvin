#!/usr/bin/env python3
"""Result writer for local model benchmarking (marvin#1212).

Writes benchmark results in three places:
  1. Raw runs: bench/results/sweep-TIMESTAMP-arm-*.json (one per arm)
  2. Summary table: bench/RESULTS.md (new run appended)
  3. Per-arm tables: rendered in GitHub PR description

Keeps raw runs for auditing; aggregates for readability.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class ArmResult:
    """Results for one arm."""
    arm: str
    model: str
    accuracy: float | None
    tokens_per_second: float | str
    ttft_p50_ms: float | None
    ttft_p95_ms: float | None
    peak_rss_mb: int
    max_compressed_mb: int
    num_runs: int
    errors: list[str]
    adopted: bool
    reason: str


class ResultWriter:
    """Write benchmark results to files and generate reports."""

    def __init__(self, results_dir: Path = None):
        self.results_dir = results_dir or Path(ROOT) / "results"
        self.results_dir.mkdir(exist_ok=True)
        self.timestamp = time.strftime("%Y%m%d-%H%M%S")

    def write_raw_runs(self, arm: str, runs: list[dict]) -> Path:
        """Write raw run data for one arm.

        Args:
            arm: Arm identifier (A, B, C, D)
            runs: List of raw run results

        Returns:
            Path to written file
        """
        filepath = self.results_dir / f"sweep-{self.timestamp}-arm-{arm}.json"
        with open(filepath, "w") as f:
            json.dump({
                "timestamp": self.timestamp,
                "arm": arm,
                "runs": runs,
            }, f, indent=2)
        return filepath

    def write_summary_table(self, results: list[ArmResult]) -> None:
        """Append summary table to bench/RESULTS.md.

        Each run adds a new section with per-arm results and verdicts.
        """
        results_md = Path(ROOT) / "RESULTS.md"

        # Build markdown table
        lines = [
            "",
            f"## Run {self.timestamp}",
            "",
            "### Results by Arm",
            "",
            "| Arm | Model | Accuracy | Tokens/s | TTFT p50 | TTFT p95 | Peak RSS | Status |",
            "|-----|-------|----------|----------|----------|----------|----------|--------|",
        ]

        for result in results:
            accuracy_str = f"{result.accuracy:.0%}" if result.accuracy is not None else "N/A"
            tps_str = str(result.tokens_per_second)
            ttft_p50_str = f"{result.ttft_p50_ms:.0f}ms" if result.ttft_p50_ms else "N/A"
            ttft_p95_str = f"{result.ttft_p95_ms:.0f}ms" if result.ttft_p95_ms else "N/A"
            rss_str = f"{result.peak_rss_mb}MB"
            status = "✅ Adopted" if result.adopted else f"❌ Skipped: {result.reason}"

            lines.append(
                f"| {result.arm} | {result.model} | {accuracy_str} | {tps_str} | "
                f"{ttft_p50_str} | {ttft_p95_str} | {rss_str} | {status} |"
            )

        lines.append("")

        # Append to file
        if results_md.exists():
            existing = results_md.read_text()
            results_md.write_text(existing + "\n".join(lines))
        else:
            header = "# MARVIN Benchmark Results\n\nLocal model engine evaluation (marvin#1212)\n"
            results_md.write_text(header + "\n".join(lines))

    def generate_pr_description(self, results: list[ArmResult]) -> str:
        """Generate description for GitHub PR with results.

        Returns:
            Markdown text suitable for PR description
        """
        lines = [
            "## Local Model Benchmark Summary",
            "",
            "Benchmark run: `" + self.timestamp + "`",
            "",
            "### Results",
            "",
        ]

        adopted_arms = [r for r in results if r.adopted]
        skipped_arms = [r for r in results if not r.adopted]

        if adopted_arms:
            lines.append("#### ✅ Adopted Engines")
            lines.append("")
            for result in adopted_arms:
                lines.append(f"- **Arm {result.arm}** ({result.model})")
                lines.append(f"  - Accuracy: {result.accuracy:.0%}" if result.accuracy else "")
                lines.append(f"  - Throughput: {result.tokens_per_second} tok/s")
                if result.ttft_p50_ms:
                    lines.append(f"  - TTFT p50: {result.ttft_p50_ms:.0f}ms")
                lines.append("")

        if skipped_arms:
            lines.append("#### ❌ Rejected Engines")
            lines.append("")
            for result in skipped_arms:
                lines.append(f"- **Arm {result.arm}** ({result.model}): {result.reason}")
                for error in result.errors[:3]:  # Show up to 3 errors
                    lines.append(f"  - {error}")
                lines.append("")

        # Recommendation
        if adopted_arms:
            lines.append("### Recommendation")
            lines.append("")
            if len(adopted_arms) == 1:
                lines.append(
                    f"Use **Arm {adopted_arms[0].arm}** as default. "
                    "Single-arm adoption recommended for simplicity."
                )
            else:
                lines.append("Multiple arms passed. Consider:")
                for result in adopted_arms:
                    lines.append(f"- Arm {result.arm}: {result.tokens_per_second} tok/s")
        else:
            lines.append("### Recommendation")
            lines.append("All arms failed accuracy gate. Debug issues before adoption.")

        lines.append("")
        lines.append("See `bench/results/` for raw run data.")

        return "\n".join(lines)
