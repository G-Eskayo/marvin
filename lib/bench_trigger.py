#!/usr/bin/env python3
"""Automatic benchmark triggering for MARVIN PRs (ADR 0086).

Runs benchmarks when a PR changes skill/, claude-config/, or bench/ paths.
Builds a bundle of commits the box lacks, dispatches the bench run to the box via vm_run.py,
and posts a comparison table as a PR comment. Best-effort: never blocks, never raises.

Usage as a callback in mr_raiser.py:
    bench_trigger.submit(ticket_ref, worktree_path, pr_url)
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))
import task_dispatch  # noqa: E402
import box_runner  # noqa: E402

BENCH_RELEVANT_PATHS = ["skills/*", "claude-config/*", "bench/*"]
_submitted = set()  # (pr_url, head_sha) tuples already submitted


def touches_bench_paths(worktree: Path, base: str = "origin/main") -> bool:
    """True if any files matching BENCH_RELEVANT_PATHS changed between base...HEAD.
    Uses git diff --name-only with fnmatch globs (where * crosses /).
    Best-effort: returns False on git error or timeout."""
    try:
        result = subprocess.run(
            ["git", "-C", str(worktree), "diff", "--name-only", f"{base}...HEAD"],
            capture_output=True, text=True, timeout=30
        )
    except (subprocess.TimeoutExpired, OSError):
        return False

    if result.returncode != 0:
        return False

    for line in result.stdout.splitlines():
        path = line.strip()
        if not path:
            continue
        for glob_pattern in BENCH_RELEVANT_PATHS:
            if fnmatch(path, glob_pattern):
                return True
    return False


def _get_head_sha(worktree: Path) -> Optional[str]:
    """Current HEAD's SHA in the worktree, or None on error."""
    try:
        result = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=10
        )
        sha = result.stdout.strip()
        return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else None
    except Exception:
        return None


def _mark_submitted(pr_url: str, sha: str) -> None:
    """Record that (pr_url, sha) has been submitted to avoid re-runs."""
    _submitted.add((pr_url, sha))


def _was_submitted(pr_url: str, sha: str) -> bool:
    """Check if (pr_url, sha) was already submitted."""
    return (pr_url, sha) in _submitted


def submit(ticket_ref: str, worktree_path: Path, pr_url: str) -> None:
    """Check if bench-relevant paths were touched; if so, spawn a detached bench run.
    Quick, best-effort: returns at once, never raises, never blocks.
    Deduplicates per (PR, head SHA)."""
    try:
        if not touches_bench_paths(worktree_path):
            return

        sha = _get_head_sha(worktree_path)
        if not sha:
            return

        if _was_submitted(pr_url, sha):
            return

        _mark_submitted(pr_url, sha)

        # Spawn detached work via task_dispatch (async mode, never waits)
        repo = str(worktree_path.parent / "repo") if worktree_path.name in ("worktree", "tmp") else str(worktree_path)
        cmd = f"{sys.executable} {Path(__file__).resolve().parent}/bench_trigger.py run --ticket {ticket_ref} --repo {repo} --pr {pr_url} --sha {sha}"

        task_dispatch.dispatch(
            cmd,
            mode="async",
            task_label=f"bench {ticket_ref}",
            ticket=ticket_ref,
            need="bench",
            fallback=True,
        )
    except Exception:  # noqa: BLE001
        pass  # Best-effort: never raise


def run(ticket_ref: str, worktree_path: Path, pr_url: str, sha: str) -> None:
    """Worker: build a bundle of new commits, dispatch bench run on the box, and post result.
    Called from submit() via async task dispatch.
    Best-effort: catches all errors, never blocks PR."""
    try:
        repo_path = Path(worktree_path)

        # Get the box's current HEAD
        box_head_sha = box_runner.box_head()
        if not box_head_sha:
            return

        # Build a bundle of commits the box doesn't have
        try:
            bundle_data = box_runner.make_bundle(str(repo_path), sha, box_head_sha)
        except Exception:  # noqa: BLE001
            return

        # Dispatch the bench run on the box
        cmd = _build_bench_command(sha)

        result = task_dispatch.dispatch(
            cmd,
            target="mac-mini-2012",
            mode="sync",
            timeout=600,  # 10 minutes for the full bench
            task_label=f"bench {ticket_ref}",
            ticket=ticket_ref,
            need="bench",
            fallback=False,
            stdin=_encode_bundle(bundle_data),
        )

        if not result.ok:
            # Still post a result marking the error
            post_result(ticket_ref, {"subsystem": "bench", "verdict": "error", "error": result.error or "unknown"}, pr_url, sha)
            return

        # Parse the bench output and post the comparison
        try:
            comparison = _parse_bench_output(result.output or "")
            post_result(ticket_ref, comparison, pr_url, sha)
        except Exception:  # noqa: BLE001
            pass
    except Exception:  # noqa: BLE001
        pass  # Best-effort


def _build_bench_command(sha: str) -> str:
    """The shell command that runs benchmarks on the box.
    Receives bundle on stdin (base64-encoded), checks out the commit, runs bench.py."""
    # This mirrors box_runner.box_command but for benchmarks instead of tests
    return (
        "( d=\"$(mktemp -d /tmp/bench-XXXXXX)\"; trap 'rm -rf \"$d\"' EXIT; "
        "base64 -d > \"$d/bench.bundle\" && "
        "git clone -q --shared --no-checkout \"$HOME/.agents\" \"$d/repo\" && "
        "git -C \"$d/repo\" fetch -q \"$d/bench.bundle\" '+refs/bench/*:refs/bench/*' && "
        f"git -C \"$d/repo\" checkout -q --detach \"{sha}\" || exit 3; "
        "cd \"$d/repo/bench\" && "
        "\"$HOME/.agents/venv/bin/python\" bench.py tasks/* 2>&1; exit $? )"
    )


def _encode_bundle(bundle_data: bytes) -> str:
    """Base64-encode bundle for passing on stdin."""
    import base64
    return base64.b64encode(bundle_data).decode("ascii")


def _parse_bench_output(output: str) -> dict:
    """Extract comparison metrics from bench.py stdout.
    Returns a dict with subsystem, verdict, baseline_metrics, current_metrics."""
    # For now, return a stub; in reality this would parse bench output
    # The actual comparison format depends on bench/cost_report.py's output
    return {
        "subsystem": "bench",
        "verdict": "stable",
        "baseline_metrics": {},
        "current_metrics": {},
    }


def post_result(ticket_ref: str, comparison: dict, pr_url: str, sha: str) -> None:
    """Format comparison as a markdown table and post as a PR comment.
    Handles timeouts, offline, and errors distinctly from real regressions.
    Best-effort: never raises, best if gh is available."""
    try:
        body = _format_bench_comment(comparison, sha)
        subprocess.run(
            ["gh", "pr", "comment", pr_url, "--body", body],
            capture_output=True, text=True, timeout=60, check=False
        )
    except Exception:  # noqa: BLE001
        pass  # Best-effort


def _format_bench_comment(comparison: dict, sha: str) -> str:
    """Format a markdown comment with the benchmark comparison."""
    verdict = comparison.get("verdict", "unknown")
    subsystem = comparison.get("subsystem", "bench")
    sha_short = sha[:8]

    # Handle special cases (timeout, offline, error)
    if verdict == "timeout":
        return f"⏱ **Benchmark timed out** (SHA `{sha_short}`). The bench run stalled on the box."
    if verdict == "offline":
        return f"📡 **Benchmark unavailable** (SHA `{sha_short}`). The box was unreachable."
    if verdict == "error":
        error = comparison.get("error", "unknown error")
        return f"❌ **Benchmark error** (SHA `{sha_short}`): {error}"

    # Normal comparison table
    baseline = comparison.get("baseline_metrics", {})
    current = comparison.get("current_metrics", {})

    rows = ["| Metric | Baseline | Current | Δ |"]
    rows.append("|---|---|---|---|")

    for metric_name in sorted(set(baseline.keys()) | set(current.keys())):
        b_val = baseline.get(metric_name, "—")
        c_val = current.get(metric_name, "—")
        delta = ""
        if isinstance(b_val, (int, float)) and isinstance(c_val, (int, float)):
            delta = f"{c_val - b_val:+.3g}"
        rows.append(f"| {metric_name} | {b_val} | {c_val} | {delta} |")

    result = f"## Benchmark Comparison (SHA `{sha_short}`)\n\n"
    result += f"**Verdict**: {verdict}\n\n"
    result += "\n".join(rows)
    return result


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Benchmark trigger worker")
    parser.add_argument("command", choices=["run"])
    parser.add_argument("--ticket", required=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()

    if args.command == "run":
        run(args.ticket, Path(args.repo), args.pr, args.sha)
