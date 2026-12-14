#!/usr/bin/env python3
"""Model usage and cost analysis: which models are used for each work kind, their cost vs. quality tradeoff.

Reads session_usage.py's already-aggregated rows (day × kind × model), measures quality per kind via
independence.py, and flags candidate model moves when a cheaper option holds the bar. Bridges the
ownership decision in marvin#1177 about which layout to use in the Models view.

    model_usage.py report [--days 30] [--min-sample 20] [--text]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


# A dated snapshot of a full major-minor ID: claude-<family>-<major>-<minor>-YYYYMMDD.
_SNAPSHOT = re.compile(r"^(claude-[a-z]+-\d+-\d+)-\d{8}$")


def canonical_model(model_id: str | None) -> str:
    """Pure function: the model a usage row belongs to.

    Only a dated snapshot folds into its model (claude-sonnet-5-5-20261001 -> claude-sonnet-5-5). A bare or
    major-only name (claude-haiku, claude-haiku-4, claude-sonnet-5) doesn't say which generation it was, so it
    stays as written rather than being credited to a guessed one; distinct generations are never merged.
    """
    if not model_id or model_id == "?":
        return "unknown"
    s = str(model_id)
    m = _SNAPSHOT.match(s)
    return m.group(1) if m else s


def usage_by_model(rows: list[dict], days: int = 30, end: str | None = None) -> dict:
    """Aggregate session_usage rows (already grouped by day × kind × model) into a usage report.

    Returns:
        {
            "kind": {
                "model": {"output": N, "messages": N, "share": 0-1},
                ...
            },
            ...
        }

    `share` = this model's output / this kind's total output.
    `messages` = count of messages for this model in this kind.
    """
    if days <= 0:
        raise ValueError(f"days must be > 0, got {days}")
    if days > 36500:
        raise ValueError(f"days must be <= 36500 (100 years), got {days}")

    from datetime import datetime as dt
    if end is None:
        end = dt.now(timezone.utc).date().isoformat()
    end_date = dt.fromisoformat(end).date()
    start_date = end_date - timedelta(days=days - 1)

    by_kind = {}
    for row in rows:
        day = row.get("day")
        if not day or day < start_date.isoformat() or day > end_date.isoformat():
            continue
        kind = row.get("kind")
        model = canonical_model(row.get("model"))
        try:
            output = int(row.get("output", 0))
            messages = int(row.get("messages", 0))
        except (TypeError, ValueError):
            continue
        if output < 0 or messages < 0:
            continue
        if kind not in by_kind:
            by_kind[kind] = {}
        if model not in by_kind[kind]:
            by_kind[kind][model] = {"output": 0, "messages": 0}
        by_kind[kind][model]["output"] += output
        by_kind[kind][model]["messages"] += messages

    for kind in by_kind:
        total_output = sum(m["output"] for m in by_kind[kind].values())
        for model in by_kind[kind]:
            by_kind[kind][model]["share"] = by_kind[kind][model]["output"] / total_output if total_output > 0 else 0

    return by_kind


def quality_for_kind(kind: str, independence_report: dict | None = None) -> dict:
    """Thin adapter over independence.report(kind): returns quality signal or "not measured".

    Returns:
        {
            "baseline": "ok" | "no_baseline",
            "share": numeric (0-100) | "no_runs" | "no_baseline",
            "quality_p50": float | None,
            "latency_p50": float | None
        }

    When baseline is not "ok", returns "not measured" (baseline must exist and pass for the
    quality signal to be valid). No per-model dimension is included — the independence ledger
    only records quality at the kind level, not broken down by model.

    Limitation documented: quality signals are kind-level only, never per-model.
    """
    import independence
    if kind not in independence.KINDS:
        return {"baseline": "unknown", "share": "not measured"}
    report = independence_report or independence.report(kind)
    if not isinstance(report, dict):
        return {"baseline": "unknown", "share": "not measured"}
    baseline_ok = report.get("baseline") == "ok"
    quality_dict = report.get("quality")
    latency_dict = report.get("latency_s")
    return {
        "baseline": report.get("baseline", "no_baseline"),
        "share": report.get("share") if baseline_ok else "not measured",
        "quality_p50": quality_dict.get("p50") if isinstance(quality_dict, dict) else None,
        "latency_p50": latency_dict.get("p50") if isinstance(latency_dict, dict) else None,
    }


def join(usage: dict, quality: dict, min_sample: int = 20) -> list[dict]:
    """Combine usage and quality data into cells: one per (kind, model).

    Each cell includes usage (output, messages, share), sample size (messages), and
    the kind's quality signal attached verbatim (never per-model, since no source
    provides that), plus "not measured" where either side is missing.

    Returns:
        [
            {
                "kind": "coding",
                "model": "claude-sonnet-5-5",
                "output": 1000000,
                "messages": 42,
                "share": 0.5,
                "quality_baseline": "ok",
                "quality_share": 95,
                "sample_sufficient": True
            },
            ...
        ]
    """
    cells = []
    for kind, models in usage.items():
        q = quality.get(kind, {})
        q_baseline = q.get("baseline", "unknown")
        q_share = q.get("share")
        for model, usage_data in models.items():
            cells.append({
                "kind": kind,
                "model": model,
                "output": usage_data.get("output", 0),
                "messages": usage_data.get("messages", 0),
                "share": usage_data.get("share", 0),
                "quality_baseline": q_baseline,
                "quality_share": q_share,
                "sample_sufficient": usage_data.get("messages", 0) >= min_sample,
            })
    return cells


def candidate_moves(cells: list[dict], min_sample: int = 20) -> list[dict]:
    """Identify cheaper models for each kind when both quality and cost permit.

    For a kind with ≥2 models, both with model-attributed quality (currently never true,
    since independence.py only provides kind-level quality, not per-model) and both with
    sample ≥ min_sample, flags the cheaper one if quality holds.

    Currently returns [] because no source provides per-model quality: the hook is ready
    for when #875's adapters or a future bench adapter add it.

    Returns:
        [
            {
                "kind": "coding",
                "model": "claude-haiku-4-5",
                "saves_vs": "claude-sonnet-5-5",
                "cost_ratio": 0.27,
                "quality_pass": True
            },
            ...
        ]
    """
    # No source attributes quality to a model yet (independence measures per kind only), so no move can be
    # shown to hold the bar: the honest answer is none. Fill this in when per-model quality exists.
    return []


def report(days: int = 30, min_sample: int = 20, usage_report: dict | None = None,
           end: str | None = None) -> dict:
    """Tie it together: aggregate usage, fetch quality, join, and identify candidate moves.

    Reads usage_report.py's already-cross-machine-merged report, builds cells for all
    independence.KINDS, and runs candidate_moves.

    Returns:
        {
            "generated_at": "2026-12-14T12:00:00+00:00",
            "days": 30,
            "min_sample": 20,
            "usage": {...},
            "quality": {...},
            "cells": [...],
            "candidate_moves": [...]
        }
    """
    if min_sample <= 0:
        raise ValueError(f"min_sample must be > 0, got {min_sample}")

    import independence
    import usage_report as ur

    now = datetime.now(timezone.utc)
    if end is None:
        end = now.date().isoformat()

    # Get the merged usage report from each machine
    if usage_report is None:
        usage_report = ur.report(now=now)

    # Extract session_usage rows from all machines
    all_rows = []
    for machine in usage_report.get("machines", []):
        tokens = machine.get("tokens")
        if tokens and isinstance(tokens.get("rows"), list):
            all_rows.extend(tokens["rows"])

    usage = usage_by_model(all_rows, days=days, end=end)
    quality = {kind: quality_for_kind(kind) for kind in independence.KINDS}
    cells = join(usage, quality, min_sample=min_sample)
    moves = candidate_moves(cells, min_sample=min_sample)

    return {
        "generated_at": now.isoformat(),
        "days": days,
        "min_sample": min_sample,
        "usage": usage,
        "quality": quality,
        "cells": cells,
        "candidate_moves": moves,
    }


def _cli() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=30, help="Days to include (default: 30)")
    ap.add_argument("--min-sample", type=int, default=20, help="Minimum message sample per model (default: 20)")
    ap.add_argument("--text", action="store_true", help="Human-readable output")
    a = ap.parse_args()

    result = report(days=a.days, min_sample=a.min_sample)

    if a.text:
        print(f"Model usage report (last {a.days} days)")
        print(f"Generated: {result['generated_at']}")
        print(f"Min sample: {a.min_sample} messages\n")
        for kind, models in result["usage"].items():
            print(f"{kind}:")
            for model, data in models.items():
                q = result["quality"].get(kind, {})
                qual = f" quality: {q.get('share', 'not measured')}"
                print(f"  {model}: {data['output']:,} output / {data['messages']:,} msgs "
                      f"({data['share']*100:.0f}%){qual}")
        if result["candidate_moves"]:
            print(f"\nCandidate moves ({len(result['candidate_moves'])}):")
            for move in result["candidate_moves"]:
                print(f"  {move['kind']}: switch to {move['model']} (saves {move['cost_ratio']*100:.0f}%)")
        else:
            print("\nNo candidate moves (either not enough samples or no per-model quality data).")
    else:
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    _cli()
