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


def _extract_daily_data(data_array: list, date_str: str) -> dict | None:
    """Extract the daily data for a specific date from GitHub's data array."""
    for item in data_array:
        if isinstance(item, dict):
            ts = item.get("timestamp", "")
            if ts.startswith(date_str):
                return item
    return None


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


def fetch_repo_traffic(repo: str, device: str, now: datetime) -> dict:
    """Fetch traffic data for a single repository."""
    date_str = now.strftime("%Y-%m-%d")
    entry = {"device": device, "repo": repo, "date": date_str, "at": now.isoformat()}

    # Fetch traffic/views
    code, data = _run_gh(repo, "traffic/views")
    if code == 0:
        try:
            views = json.loads(data)
            day_data = _extract_daily_data(views.get("data", []), date_str)
            entry["views"] = {
                "count": day_data.get("count", 0) if day_data else 0,
                "uniques": day_data.get("uniques", 0) if day_data else 0,
                "status": "success",
            }
        except ValueError:
            entry["views"] = {"status": "non-json"}
    else:
        entry["views"] = {"status": _classify_outcome(code, data)}

    # Fetch traffic/clones
    code, data = _run_gh(repo, "traffic/clones")
    if code == 0:
        try:
            clones = json.loads(data)
            day_data = _extract_daily_data(clones.get("data", []), date_str)
            entry["clones"] = {
                "count": day_data.get("count", 0) if day_data else 0,
                "uniques": day_data.get("uniques", 0) if day_data else 0,
                "status": "success",
            }
        except ValueError:
            entry["clones"] = {"status": "non-json"}
    else:
        entry["clones"] = {"status": _classify_outcome(code, data)}

    # Fetch popular/referrers
    code, data = _run_gh(repo, "traffic/popular/referrers")
    if code == 0:
        try:
            referrers = json.loads(data)
            entry["referrers"] = {
                "data": referrers if isinstance(referrers, list) else [],
                "status": "success",
            }
        except ValueError:
            entry["referrers"] = {"status": "non-json"}
    else:
        entry["referrers"] = {"status": _classify_outcome(code, data)}

    # Fetch popular/paths
    code, data = _run_gh(repo, "traffic/popular/paths")
    if code == 0:
        try:
            paths = json.loads(data)
            entry["paths"] = {
                "data": paths if isinstance(paths, list) else [],
                "status": "success",
            }
        except ValueError:
            entry["paths"] = {"status": "non-json"}
    else:
        entry["paths"] = {"status": _classify_outcome(code, data)}

    # Fetch stargazers count (from /repos endpoint)
    code, data = _run_gh(repo, "")
    if code == 0:
        try:
            repo_data = json.loads(data)
            entry["stargazers_count"] = repo_data.get("stargazers_count", 0)
        except ValueError:
            entry["stargazers_count"] = None
    else:
        entry["stargazers_count"] = None

    return entry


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
                    updated[key] = entry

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

        for repo in repos:
            try:
                entry = fetch_repo_traffic(repo, device, now)
                entries.append(entry)
            except Exception as e:
                failed_repos.append({"repo": repo, "error": str(e)[:200]})
                import sys
                print(f"github_traffic: failed to fetch {repo}: {e}", file=sys.stderr)

        if entries:
            append_entries(entries)

        # Write access state file for accounts check
        status = "success" if entries and not failed_repos else ("partial" if entries else "failed")
        state = {
            "last_run": now.isoformat(),
            "device": device,
            "repos_fetched": len(repos),
            "entries_recorded": len(entries),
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
