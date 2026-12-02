#!/usr/bin/env python3
"""Compile measurement results into the research document format.

Reads JSONL result files from measure_mini_models.py, measure_paper_dive_models.py,
and measure_front_desk.py, produces a markdown section for docs/research/local-models-review-2026-11-11.md.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent


def _load_jsonl(path: Path) -> list[dict]:
    """Load JSONL file."""
    if not path.exists():
        return []
    results = []
    for line in path.read_text().splitlines():
        if line.strip():
            try:
                results.append(json.loads(line))
            except json.JSONDecodeError:
                pass
    return results


def compile_measurements(
    measurements_file: Path = Path("results/measurements.jsonl"),
    paper_dive_file: Path = Path("results/paper-dive-measurements.jsonl"),
    front_desk_file: Path = Path("results/front-desk-measurements.jsonl"),
) -> str:
    """Compile measurements into markdown section."""

    measurements = _load_jsonl(measurements_file)
    paper_dives = _load_jsonl(paper_dive_file)
    front_desks = _load_jsonl(front_desk_file)

    # Extract date from first measurement, or use today's date
    from datetime import datetime
    measurement_date = "2026-12-01"
    if measurements and measurements[0].get("timestamp"):
        try:
            dt = datetime.fromisoformat(measurements[0]["timestamp"])
            measurement_date = dt.strftime("%Y-%m-%d")
        except (ValueError, AttributeError):
            pass

    lines = [
        f"## Measured on the Mini ({measurement_date})",
        "",
        "### Model performance: generation speed, memory",
        "",
        "| Model | Gen tok/s | Prompt tok/s | TTFT (ms) | Memory (MB) | Concurrent | Status |",
        "|---|---|---|---|---|---|---|",
    ]

    for m in measurements:
        if m.get("status") == "ok":
            gen_tok = m.get("generation", {}).get("tok_s", "?")
            prompt_tok = m.get("chat", {}).get("prompt_tok_s", "?")
            ttft = m.get("generation", {}).get("ttft_ms", "?")
            mem = m.get("memory_mb", "?")
            concurrent = "yes" if m.get("concurrent_load") else "no"
            gen_tok_str = f"{gen_tok:.1f}" if isinstance(gen_tok, (int, float)) else "?"
            prompt_tok_str = f"{prompt_tok:.1f}" if isinstance(prompt_tok, (int, float)) else "?"
            lines.append(
                f"| {m['model']} | {gen_tok_str} | {prompt_tok_str} | {ttft} | {mem} | {concurrent} | ok |"
            )
        else:
            lines.append(f"| {m.get('model', '?')} | — | — | — | — | — | {m.get('status', 'unknown')} |")

    lines.extend(
        [
            "",
            "### Paper-dive job pass rates",
            "",
            "| Model | Classify | Extract | Judge | Stance | Total calls |",
            "|---|---|---|---|---|---|",
        ]
    )

    for m in paper_dives:
        if "classify" in m:
            classify_rate = f"{m['classify'].get('pass_rate', 0):.1%}"
            extract_rate = f"{m['extract'].get('pass_rate', 0):.1%}"
            judge_rate = f"{m['judge'].get('pass_rate', 0):.1%}"
            stance_rate = f"{m['stance'].get('pass_rate', 0):.1%}"
            calls = m.get("total_calls", "?")
            lines.append(f"| {m['model']} | {classify_rate} | {extract_rate} | {judge_rate} | {stance_rate} | {calls} |")
        else:
            lines.append(f"| {m.get('model', '?')} | error | — | — | — | — |")

    lines.extend(
        [
            "",
            "### Front-desk brief generation pass rate",
            "",
            "| Model | Pass rate | Passed | Total | Errors |",
            "|---|---|---|---|---|",
        ]
    )

    for m in front_desks:
        if "pass_rate" in m:
            pass_rate = f"{m['pass_rate']:.1%}"
            passed = m.get("passed", "?")
            total = m.get("total", "?")
            errors = m.get("errors", "?")
            lines.append(f"| {m['model']} | {pass_rate} | {passed} | {total} | {errors} |")
        else:
            lines.append(f"| {m.get('model', '?')} | error | — | — | — |")

    # Build implications section based on actual measurements
    implications = ["", "### Implications for ADR 0085 tier table", "", "Based on these measurements:"]

    # Analyze measurements to generate data-driven conclusions
    fast_models = []
    slow_models = []
    for m in measurements:
        if m.get("status") == "ok":
            tok_s = m.get("generation", {}).get("tok_s")
            if tok_s and isinstance(tok_s, (int, float)):
                if tok_s > 100:
                    fast_models.append((m['model'], tok_s))
                elif tok_s > 50:
                    slow_models.append((m['model'], tok_s))

    if fast_models:
        implications.append(f"- **Local tier (mini):** {', '.join(m[0] for m in fast_models)} meet generation speed > 100 tok/s. "
                          f"Use for tasks with strict latency requirements.")
    if slow_models or measurements:
        implications.append("- **Fast tier (pending):** Fallback tier for jobs that fail on local.")
    implications.extend([
        "- **Workhorse tier:** Current Haiku calls, to be measured against local on coding/review tasks.",
        "- **Frontier tier:** Claude Sonnet, for high-stakes or multi-step work.",
    ])

    lines.extend(implications)

    return "\n".join(lines)


def main():
    """Write compiled results."""
    import argparse

    parser = argparse.ArgumentParser(description="Compile Mini measurements into research doc")
    parser.add_argument(
        "--measurements",
        type=Path,
        default=Path("results/measurements.jsonl"),
        help="Measurements JSONL file",
    )
    parser.add_argument(
        "--paper-dive",
        type=Path,
        default=Path("results/paper-dive-measurements.jsonl"),
        help="Paper-dive measurements JSONL file",
    )
    parser.add_argument(
        "--front-desk",
        type=Path,
        default=Path("results/front-desk-measurements.jsonl"),
        help="Front-desk measurements JSONL file",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output markdown file (default: print to stdout)",
    )
    args = parser.parse_args()

    section = compile_measurements(args.measurements, args.paper_dive, args.front_desk)

    if args.output:
        args.output.write_text(section)
        print(f"Wrote measurements to {args.output}")
    else:
        print(section)


if __name__ == "__main__":
    sys.exit(main() or 0)
