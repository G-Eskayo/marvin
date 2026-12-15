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
NOT_ENOUGH_DATA = "not enough data yet"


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
        clis=["gh"],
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


REPO_ROOT = Path(__file__).resolve().parent.parent

# Where a mention is not a dependent: this catalog itself (it names every host and CLI), tests, docs and other
# prose (*.md anywhere), and vendored code.
EXCLUDE = [
    ":(exclude)lib/outside_dependencies.py",
    ":(exclude)lib/tests/",
    ":(exclude)dashboard/test/",
    ":(exclude)docs/",
    ":(exclude)*.md",
    ":(exclude)node_modules/",
]


def _grep(flags: list[str], strings: list[str], run: Callable, root: Path) -> set[str]:
    if not strings:
        return set()
    args = ["git", "grep", "-l", "-F", *flags]
    for s in strings:
        args.extend(["-e", s])
    try:
        result = run([*args, "--", *EXCLUDE], capture_output=True, text=True, timeout=30, cwd=str(root))
    except (subprocess.TimeoutExpired, OSError):
        return set()
    if result.returncode != 0:
        return set()
    return {line for line in result.stdout.splitlines() if line}


def _git_grep(hosts: list[str], clis: list[str], run: Callable = subprocess.run, root: Path = REPO_ROOT) -> list[str]:
    """Code files naming one of the hosts (a literal substring) or CLIs (a whole word, so `gh` is not
    'through' or 'high'). Labels are not searched: 'GitHub' and 'Hosting' are prose words."""
    return sorted(_grep([], hosts, run, root) | _grep(["-w"], clis, run, root))


def _mentions(text: str, dep: Dependency) -> bool:
    text = text.lower()
    return (any(h.lower() in text for h in dep.hosts)
            or any(re.search(rf"(?<![\w-]){re.escape(c.strip().lower())}(?![\w-])", text) for c in dep.clis))


def _catalog_jobs(dep: Dependency, jobs: dict | None = None) -> list[dict]:
    """job_catalog entries whose spec names this dependency's host or CLI (not its label, for the same reason)."""
    if jobs is None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        try:
            import job_catalog
        except ImportError:
            return []
        jobs = job_catalog.JOBS
    return [{"job": name, "machine": spec.get("machine", "?")}
            for name, spec in jobs.items() if _mentions(json.dumps(spec), dep)]


def dependents(dep: Dependency, grep: Callable = _git_grep, jobs: dict | None = None) -> dict:
    """Return union of files and jobs mentioning this dependency, sorted and deduped."""
    return {
        "files": sorted(set(grep(dep.hosts, dep.clis))),
        "jobs": sorted(_catalog_jobs(dep, jobs), key=lambda j: (j["job"], j["machine"])),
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
                return {"calls": NOT_ENOUGH_DATA}
            return {
                "calls_30d": calls,
                "refused_30d": refused,
                "budget_remaining": report.get("latest_budget", {}).get("graphql"),
            }
        except (ImportError, Exception):
            pass

    return {"calls": NOT_ENOUGH_DATA}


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


def record_day(date: str | None = None, path: Path = LEDGER_PATH, prune_days: int = 90, cat: list[dict] | None = None,
               now: datetime | None = None) -> None:
    """Write today's dependents count: same-day overwrite, different-day append.

    Prunes rows older than prune_days (default 90) to prevent unbounded growth.
    """
    now = now or datetime.now(timezone.utc)
    date = date or now.strftime("%Y-%m-%d")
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
        cutoff = (now - timedelta(days=prune_days)).strftime("%Y-%m-%d")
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


def trend(days: int = 30, path: Path = LEDGER_PATH, now: datetime | None = None) -> dict:
    """Trend over the last N days: the average dependents count per recorded day, and each dependency's series.
    With no rows in the window it says so, never a made-up zero."""
    now = now or datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)).strftime("%Y-%m-%d")
    rows = [r for r in _load_rows(path) if r.get("date", "") >= cutoff]
    by_dependency: dict[str, list] = defaultdict(list)
    for row in rows:
        for dep_id, count in row.get("by_dependency", {}).items():
            by_dependency[dep_id].append({"date": row.get("date"), "count": count})
    return {
        "days": days,
        "recorded_days": len(rows),
        "daily_average": sum(r.get("count", 0) for r in rows) / len(rows) if rows else NOT_ENOUGH_DATA,
        "by_dependency": dict(by_dependency),
    }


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
