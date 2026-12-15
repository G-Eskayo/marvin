#!/usr/bin/env python3
"""github_traffic.py — repository traffic (views and clones) for the Metrics tab.

Fetches traffic data from GitHub's API and stores it as a daily ledger. Provides
views, clones, referrers, and popular paths data per repository. Marks gaps
beyond the 14-day GitHub retention window honestly.

    run_daily_traffic()   single-flight entry point; fetches and stores data
    report()              summary for the dashboard (time series + launch moments)
"""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import instance  # noqa: E402
import machine_profile  # noqa: E402

LOGS = Path.home() / ".claude" / "logs"
LEDGER_PATH = LOGS / "github-traffic.jsonl"
STATE_PATH = LOGS / "github-traffic-state.json"


def _load_config() -> dict:
    try:
        path = instance.path("config", "traffic.json")
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return {}


def _get_repos() -> list[str]:
    config = _load_config()
    repos = config.get("repos", [])
    return repos if isinstance(repos, list) else []


def _get_launch_moments() -> list[dict]:
    config = _load_config()
    moments = config.get("launch_moments", [])
    return moments if isinstance(moments, list) else []


def _run_gh(repo: str, path: str) -> tuple[int, str]:
    try:
        gh_bin = Path(__file__).resolve().parents[1] / "bin" / "gh"
        result = subprocess.run(
            [str(gh_bin), "api", f"repos/{repo}/{path}"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        return result.returncode, result.stdout
    except (OSError, subprocess.TimeoutExpired):
        return -1, ""


def _daily_buckets(payload, before: str) -> dict[str, dict]:
    """GitHub's daily buckets ({timestamp, count, uniques}) for complete days (dates before `before`), by date.
    Today's bucket is partial and never kept; odd shapes are skipped, never fatal."""
    data = payload.get("data") if isinstance(payload, dict) else None
    out = {}
    for item in data if isinstance(data, list) else []:
        ts = item.get("timestamp") if isinstance(item, dict) else None
        if not isinstance(ts, str) or len(ts) < 10 or ts[:10] >= before:
            continue
        out[ts[:10]] = {"count": item.get("count", 0), "uniques": item.get("uniques", 0), "status": "success"}
    return out


def _classify_outcome(returncode: int, data: str) -> str:
    if returncode == 0:
        try:
            json.loads(data)
            return "success"
        except ValueError:
            return "non-json"
    if returncode == 75:
        return "deferred"
    if returncode == 1:
        try:
            error_obj = json.loads(data)
            status = error_obj.get("status")
            if status == 403:
                return "forbidden"
            if status == 404:
                return "not-found"
            if status == 429:
                return "rate-limited"
        except (ValueError, AttributeError, TypeError):
            pass
    return f"error-{returncode}"


def _fetch_json(repo: str, path: str) -> tuple[object, str]:
    code, data = _run_gh(repo, path)
    outcome = _classify_outcome(code, data)
    return (json.loads(data) if outcome == "success" else None), outcome


def fetch_repo_traffic(repo: str, device: str, now: datetime) -> dict:
    """One repo's traffic as {entries, problems}.

    entries: one per complete UTC day GitHub still holds (it keeps 14), so each run backfills the days it missed;
    today's partial bucket is never stored. A day with no bucket gets no views/clones field: a gap, never a zero.
    The 14-day snapshot (referrers, popular paths, stars) goes on the last complete day.
    problems: "<endpoint>: <outcome>" for every endpoint that failed (403 = the token has no push access)."""
    today = now.astimezone(timezone.utc).strftime("%Y-%m-%d")
    yesterday = (now.astimezone(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    problems: list[str] = []
    days: dict[str, dict] = {}

    def day(date: str) -> dict:
        return days.setdefault(date, {"device": device, "repo": repo, "date": date})

    for field, path in (("views", "traffic/views"), ("clones", "traffic/clones")):
        payload, outcome = _fetch_json(repo, path)
        if outcome != "success":
            problems.append(f"{field}: {outcome}")
            continue
        for date, numbers in _daily_buckets(payload, today).items():
            day(date)[field] = numbers

    snapshot = day(yesterday)
    snapshot["at"] = now.isoformat()
    for field, path in (("referrers", "traffic/popular/referrers"), ("paths", "traffic/popular/paths")):
        payload, outcome = _fetch_json(repo, path)
        if outcome != "success":
            problems.append(f"{field}: {outcome}")
            snapshot[field] = {"status": outcome}
        else:
            snapshot[field] = {"data": payload if isinstance(payload, list) else [], "status": "success"}
    payload, outcome = _fetch_json(repo, "")
    snapshot["stargazers_count"] = payload.get("stargazers_count") if isinstance(payload, dict) else None

    return {"entries": [days[d] for d in sorted(days)], "problems": problems}


def _merge(old: dict, new: dict) -> dict:
    """A later fetch of the same day adds what it has, but a failed endpoint never replaces a recorded success."""
    merged = {**old, **new}
    for field in ("views", "clones", "referrers", "paths"):
        o, n = old.get(field), new.get(field)
        if isinstance(o, dict) and o.get("status") == "success" and not (isinstance(n, dict) and n.get("status") == "success"):
            merged[field] = o
    if new.get("stargazers_count") is None and old.get("stargazers_count") is not None:
        merged["stargazers_count"] = old["stargazers_count"]
    return merged


def append_entries(entries: list[dict]) -> None:
    """Append entries to the JSONL ledger, overwriting by-day entries idempotently."""
    LOGS.mkdir(parents=True, exist_ok=True)
    lock_path = LEDGER_PATH.with_suffix(".lock")

    with open(lock_path, "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            existing = []
            if LEDGER_PATH.exists():
                try:
                    for line in LEDGER_PATH.read_text().splitlines():
                        if line.strip():
                            try:
                                existing.append(json.loads(line))
                            except ValueError:
                                pass
                except OSError:
                    pass

            # Build a map of (device, repo, date) -> entry for idempotent overwrite
            updated = {}
            for e in existing:
                key = (e.get("device"), e.get("repo"), e.get("date"))
                if key[0] and key[1] and key[2]:
                    updated[key] = e

            for entry in entries:
                key = (entry.get("device"), entry.get("repo"), entry.get("date"))
                if key[0] and key[1] and key[2]:
                    updated[key] = _merge(updated.get(key, {}), entry)

            # Write back as JSONL
            tmp = LEDGER_PATH.with_name(f".{LEDGER_PATH.name}.{os.getpid()}.tmp")
            lines = [json.dumps(e) for e in updated.values()]
            tmp.write_text("\n".join(lines) + ("\n" if lines else ""))
            os.replace(tmp, LEDGER_PATH)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def run_daily_traffic() -> None:
    """Single-flight daily traffic fetch: per-repo isolation, one repo failure never blocks another."""
    LOGS.mkdir(parents=True, exist_ok=True)
    lock_path = STATE_PATH.with_suffix(".lock")

    # Non-blocking check: if already running, exit quietly
    try:
        lock = open(lock_path, "a")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError):
        return

    try:
        now = datetime.now(timezone.utc)
        device = machine_profile.registry_id()
        repos = _get_repos()
        entries = []
        failed_repos = []

        ok_repos = 0
        for repo in repos:
            try:
                result = fetch_repo_traffic(repo, device, now)
            except Exception as e:  # noqa: BLE001 -- one repo's failure never blocks another
                failed_repos.append({"repo": repo, "error": str(e)[:200]})
                print(f"github_traffic: failed to fetch {repo}: {e}", file=sys.stderr)
                continue
            entries += result["entries"]
            if result["problems"]:
                failed_repos.append({"repo": repo, "error": ", ".join(result["problems"])[:200]})
            else:
                ok_repos += 1

        if entries:
            append_entries(entries)

        # The Accounts check reads this: a repo counts only if every endpoint answered, so a token without push
        # access (403 on traffic) is reported, not hidden behind the snapshot rows it could still read.
        recorded = sum(1 for e in entries if any(e.get(f, {}).get("status") == "success" for f in ("views", "clones")))
        status = "success" if not failed_repos and repos else ("partial" if ok_repos else "failed")
        state = {
            "last_run": now.isoformat(),
            "device": device,
            "repos_fetched": len(repos),
            "entries_recorded": recorded,
            "failed_repos": len(failed_repos),
            "status": status,
        }
        if failed_repos:
            state["failed_details"] = failed_repos[:5]
        STATE_PATH.write_text(json.dumps(state))
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
            lock.close()
        except Exception:
            pass


def _read_ledger() -> list[dict]:
    """Read all entries from the ledger."""
    if not LEDGER_PATH.exists():
        return []
    entries = []
    try:
        for line in LEDGER_PATH.read_text().splitlines():
            if line.strip():
                try:
                    entries.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return entries


def report(now: datetime | None = None) -> dict:
    """Build report for the dashboard: per-repo time series + launch moments."""
    now = now or datetime.now(timezone.utc)
    entries = _read_ledger()

    # Group by repo
    by_repo = defaultdict(list)
    for entry in entries:
        repo = entry.get("repo")
        if repo:
            by_repo[repo].append(entry)

    # Build time series per repo (using daily values, not rolling totals)
    repos_data = {}
    for repo, repo_entries in by_repo.items():
        sorted_entries = sorted(repo_entries, key=lambda e: e.get("date", ""))
        time_series = []
        for entry in sorted_entries:
            views = entry.get("views", {})
            clones = entry.get("clones", {})
            ts_entry = {
                "date": entry.get("date"),
                "views_count": views.get("count") if views.get("status") == "success" else None,
                "views_uniques": views.get("uniques") if views.get("status") == "success" else None,
                "clones_count": clones.get("count") if clones.get("status") == "success" else None,
                "clones_uniques": clones.get("uniques") if clones.get("status") == "success" else None,
                "stargazers_count": entry.get("stargazers_count"),
            }
            time_series.append(ts_entry)

        repos_data[repo] = {
            "time_series": time_series,
            "latest": sorted_entries[-1] if sorted_entries else None,
        }

    # Get launch moments
    launch_moments = _get_launch_moments()

    return {
        "generated_at": now.isoformat(),
        "repos": repos_data,
        "launch_moments": launch_moments,
    }


def main(argv: list[str]) -> int:
    if len(argv) > 0 and argv[0] == "fetch":
        run_daily_traffic()
        return 0

    print(json.dumps(report()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
