#!/usr/bin/env python3
"""Outside dependencies: rented infrastructure MARVIN relies on (marvin#875).

Tracks GitHub, Tailscale, ngrok, hosting, and Apple developer account usage and dependents.

    outside_dependencies.py list                                 all dependencies with usage
    outside_dependencies.py daily                                record today's dependents count
    outside_dependencies.py report [--days 30]                   trend over time
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import socket
import subprocess
import sys
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Callable

HOME = Path.home()
LEDGER_PATH = HOME / ".claude" / "logs" / "outside-deps-ledger.jsonl"


@dataclass
class Dependency:
    id: str
    label: str
    hosts: list[str] = field(default_factory=list)
    clis: list[str] = field(default_factory=list)
    cost: str = ""
    fallback: str = ""


DEPENDENCIES = [
    Dependency(
        id="github",
        label="GitHub",
        hosts=["github.com"],
        clis=["gh "],
        cost="$0 (free public, $4/mo private repos)",
        fallback="No fallback; GitHub is non-negotiable for the engine repo",
    ),
    Dependency(
        id="tailscale",
        label="Tailscale",
        hosts=["tailscale.com"],
        clis=["tailscale"],
        cost="$0 (free personal)",
        fallback="Manual SSH tunnels; costly setup and maintenance",
    ),
    Dependency(
        id="ngrok",
        label="ngrok",
        hosts=["ngrok.com", "ngrok.io"],
        clis=["ngrok"],
        cost="$5/month (tunnel limit removed)",
        fallback="Self-host a tunnel service; costly infrastructure",
    ),
    Dependency(
        id="hosting",
        label="Hosting",
        hosts=["github.io"],
        clis=[],
        cost="$0 (free GitHub Pages)",
        fallback="Self-host on a home machine; unreliable internet",
    ),
    Dependency(
        id="apple-developer-account",
        label="Apple Developer Account",
        hosts=["developer.apple.com"],
        clis=[],
        cost="$99/year",
        fallback="AltStore + AltServer free sideload (ADR 0004 path; signature expires in 7 days offline)",
    ),
]


def _git_grep(strings: list[str], run: Callable = subprocess.run) -> list[str]:
    """Files matching any literal string via git grep, excluding common exclusions."""
    if not strings:
        return []

    args = ["git", "grep", "-l", "-F"]
    for s in strings:
        args.extend(["-e", s])

    # Pathspec exclusions (git grep doesn't have --exclude-dir)
    args.extend([
        ":(exclude)lib/tests/",
        ":(exclude)dashboard/test/",
        ":(exclude)node_modules/",
        ":(exclude).git/",
    ])

    repo_root = Path(__file__).resolve().parent.parent
    try:
        result = run(args, capture_output=True, text=True, timeout=30, cwd=str(repo_root))
        if result.returncode == 0:
            return sorted(set(result.stdout.strip().split("\n")))
        return []
    except (subprocess.TimeoutExpired, FileNotFoundError, Exception):
        return []


def _catalog_jobs(dep: Dependency) -> list[dict]:
    """Find job_catalog entries mentioning this dependency by label/hosts/clis."""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import job_catalog
    except ImportError:
        return []

    def term_matches(text: str, term: str) -> bool:
        """Match term in text with word boundaries for clis, exact for hosts."""
        term_lower = term.lower()
        text_lower = text.lower()
        # For hosts (domains): exact substring match
        if "." in term or term.startswith("developer."):
            return term_lower in text_lower
        # For clis and labels: word-boundary match
        pattern = r"\b" + re.escape(term_lower) + r"\b"
        return bool(re.search(pattern, text_lower))

    search_terms = [dep.label] + dep.hosts + dep.clis
    jobs = []

    for job_name, job_spec in job_catalog.JOBS.items():
        job_text = json.dumps(job_spec)
        if any(term_matches(job_text, term) for term in search_terms):
            jobs.append({"job": job_name, "machine": job_spec.get("machine", "?")})

    return jobs


def dependents(dep: Dependency) -> dict:
    """Return union of files and jobs mentioning this dependency, sorted and deduped."""
    search_terms = [dep.label] + dep.hosts + dep.clis
    files = _git_grep(search_terms)
    jobs = _catalog_jobs(dep)

    return {
        "files": sorted(set(files)),
        "jobs": sorted(jobs, key=lambda j: (j["job"], j["machine"])),
    }


def usage(dep: Dependency) -> dict:
    """Return usage stats for this dependency."""
    if dep.id == "github":
        try:
            import github_usage
            report = github_usage.report()
            calls = sum(h["total"] for h in report.get("hours", []))
            refused = sum(h["refused"] for h in report.get("hours", []))
            # If no calls recorded yet, say so rather than fabricating zero
            if calls == 0 and refused == 0:
                return {"calls": "not enough data yet"}
            return {
                "calls_30d": calls,
                "refused_30d": refused,
                "budget_remaining": report.get("latest_budget", {}).get("graphql"),
            }
        except (ImportError, Exception):
            pass

    return {"calls": "not enough data yet"}


def catalog() -> list[dict]:
    """Return all dependencies with their info: id, label, cost, fallback, dependents, usage."""
    result = []
    for dep in DEPENDENCIES:
        result.append({
            "id": dep.id,
            "label": dep.label,
            "cost": dep.cost,
            "fallback": dep.fallback,
            "dependents": dependents(dep),
            "usage": usage(dep),
        })
    return result


def record_day(date: str | None = None, path: Path = LEDGER_PATH, prune_days: int = 90, cat: list[dict] | None = None) -> None:
    """Write today's dependents count: same-day overwrite, different-day append.

    Prunes rows older than prune_days (default 90) to prevent unbounded growth.
    """
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    path.parent.mkdir(parents=True, exist_ok=True)

    if cat is None:
        cat = catalog()

    by_dep = {dep["id"]: len(dep["dependents"]["files"]) + len(dep["dependents"]["jobs"])
              for dep in cat}
    entry = {
        "date": date,
        "count": sum(by_dep.values()),
        "by_dependency": by_dep,
    }

    with open(path.with_suffix(".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        except (OSError, ValueError):
            rows = []

        # Remove same-day entry and prune old entries
        cutoff = (datetime.now(timezone.utc) - timedelta(days=prune_days)).strftime("%Y-%m-%d")
        rows = [r for r in rows if r.get("date") != date and r.get("date", "") >= cutoff]
        rows.append(entry)

        tmp = path.with_stem(f".{path.stem}.{os.getpid()}")
        tmp.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        tmp.replace(path)


def _load_rows(path: Path = LEDGER_PATH) -> list[dict]:
    """Load all ledger rows, skipping malformed ones."""
    try:
        rows = []
        for line in path.read_text().splitlines():
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
        return rows
    except OSError:
        return []


def trend(days: int = 30, path: Path = LEDGER_PATH) -> dict:
    """Trend over the last N days: total and per-dependency."""
    rows = _load_rows(path)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = [r for r in rows if r.get("date", "") >= cutoff]

    result = {
        "days": days,
        "total": sum(r.get("count", 0) for r in rows) / max(len(rows), 1) if rows else 0,
        "by_dependency": defaultdict(list),
    }

    for row in rows:
        for dep_id, count in row.get("by_dependency", {}).items():
            result["by_dependency"][dep_id].append({"date": row.get("date"), "count": count})

    return {k: (dict(v) if isinstance(v, defaultdict) else v) for k, v in result.items()}


def main(argv: list[str]) -> int:
    if not argv:
        argv = ["list"]

    cmd = argv[0]

    if cmd == "list":
        for dep in catalog():
            print(f"{dep['label']} ({dep['id']})")
            print(f"  Cost: {dep['cost']}")
            print(f"  Files: {len(dep['dependents']['files'])}")
            print(f"  Jobs: {len(dep['dependents']['jobs'])}")
            print()
        return 0

    elif cmd == "daily":
        import job_events
        with job_events.job_run("outside-deps-ledger") as run:
            cat = catalog()
            record_day(cat=cat)
            run.step("Recorded", f"{len(cat)} dependencies")
            run.summary(f"Today's dependents recorded")
        return 0

    elif cmd == "report":
        import argparse
        parser = argparse.ArgumentParser(prog="outside_dependencies.py")
        parser.add_argument("--days", type=int, default=30)
        try:
            args, _ = parser.parse_known_args(argv[1:])
        except SystemExit:
            return 1

        t = trend(days=args.days)
        print(json.dumps(t, indent=2))
        return 0

    else:
        sys.stderr.write(f"unknown command: {cmd}\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
