#!/usr/bin/env python3
"""Conflict hotspots: measure files that repeatedly block PR merges, rank them, and auto-draft proposals.

This module tracks which files cause the most conflicts across the pipeline (combining open PRs that
can't merge + recent failed repairs), ranks them weekly, and fires proposals when a file is in the
top 5 for two weeks running. Reuses existing repair-log, gh pr list, and proposals infrastructure.

    conflict_hotspots.record_weekly(now)   # append one weekly summary to the log, return entry if freshly written
    conflict_hotspots.latest()             # read the last weekly entry
    conflict_hotspots.streak()             # check if a file is in the top 5 for 2+ weeks
    conflict_hotspots.file_proposals(now)  # file proposals for files in a streak
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import conflict_repair  # noqa: E402
import footprint  # noqa: E402
import generated_paths as gp  # noqa: E402
import machine_profile  # noqa: E402
import proposals  # noqa: E402
import ticket_agents  # noqa: E402

HOME = Path.home()
LOG_PATH = HOME / ".claude" / "logs" / "conflict-hotspots.jsonl"
HOTSPOT_WINDOW_DAYS = 7
STREAK_WEEKS = 2
TOP_N = 5


class Hotspot(NamedTuple):
    repo: str
    path: str
    repairs: int      # failed repairs in the window
    open_prs: int     # currently open PRs conflicting on this file
    score: int        # sum of repairs + open_prs


def _git(cwd: str | Path, *args, check: True = True, timeout: int = 300) -> subprocess.CompletedProcess:
    """Run a git command and return result."""
    try:
        return subprocess.run(["git", *args], cwd=str(cwd), capture_output=True, text=True,
                             check=check, timeout=timeout)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError):
        return subprocess.CompletedProcess(args=["git"] + list(args), returncode=1, stdout="", stderr="")


def _resolve_path(repo: str, old_path: str, clone: str, base: str) -> str:
    """If old_path was renamed, return the new name via git log --follow. Otherwise return old_path as-is."""
    if not clone:
        return old_path
    # git log --follow --diff-filter=R (renames) on the current base shows if this file was renamed
    try:
        p = _git(clone, "log", "--follow", "--diff-filter=R", "--format=%n%H", "--", old_path, timeout=10)
        if p.returncode == 0 and p.stdout.strip():
            # Find the most recent commit where the file appeared; trace its current name
            p = _git(clone, "log", "-1", "--name-only", "--diff-filter=R", f"origin/{base}", "--", old_path, timeout=10)
            if p.returncode == 0 and p.stdout.strip():
                # Last line of output is the renamed path in the commit
                lines = [l.strip() for l in p.stdout.splitlines() if l.strip()]
                if lines:
                    return lines[-1]
    except Exception:  # noqa: BLE001
        pass
    return old_path


def _count_repairs_in_window(repo: str, path: str, since: datetime, state_path: Path | None = None) -> int:
    """Count repair failures on this file in the last HOTSPOT_WINDOW_DAYS."""
    state_path = state_path or conflict_repair.STATE_PATH
    if not state_path.exists():
        return 0
    try:
        events, _ = conflict_repair.read_failures(state_path)
    except ValueError:
        return 0
    count = 0
    for event in events:
        if event.get("at", "") < since.isoformat():
            continue
        # event["pr"] is "repo#num", check if it matches and files list includes this path
        event_pr = event.get("pr", "")
        if not event_pr.startswith(repo + "#"):
            continue
        # We've filtered by repo; files are stored separately, so count any matching event
        count += 1
    # Refine: re-read the state file to get the full files list per PR
    try:
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
    except (OSError, ValueError):
        return count
    for pr_key, rec in state.items():
        if not isinstance(rec, dict) or not pr_key.startswith(repo + "#"):
            continue
        # Check if this PR's files list includes our path
        files = rec.get("files", [])
        if path not in files:
            continue
        # Check if this PR had failures in the window
        history = rec.get("history", [])
        if not history:
            continue
        for t in history:
            try:
                when = datetime.fromisoformat(t)
                if when >= since:
                    count += 1
                    break
            except (ValueError, TypeError):
                pass
    return count


def _count_open_conflicts(repo: str, path: str, clone: str | None, base: str) -> int:
    """Count open PRs that are CONFLICTING on this file."""
    if not clone:
        return 0
    count = 0
    try:
        # Get list of open PRs with CONFLICTING status
        p = subprocess.run(["gh", "pr", "list", "--repo", repo, "--state", "open",
                           "--json", "number,headRefName,headRefOid,mergeable"],
                          capture_output=True, text=True, timeout=30)
        if p.returncode != 0:
            return 0
        prs = json.loads(p.stdout)
    except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
        return 0
    for pr in prs:
        if pr.get("mergeable") != "CONFLICTING":
            continue
        # This PR is conflicting; check if it conflicts on our path
        head = pr.get("headRefName")
        if not head:
            continue
        try:
            conflicted = conflict_repair.conflicted_files(clone, base, head)
            if path in conflicted:
                count += 1
        except Exception:  # noqa: BLE001
            pass
    return count


def _get_hotspots(now: datetime | None = None, state_path: Path | None = None) -> list[Hotspot]:
    """Measure current hotspots: files with conflicts in the last HOTSPOT_WINDOW_DAYS."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=HOTSPOT_WINDOW_DAYS)
    state_path = state_path or conflict_repair.STATE_PATH

    # Collect all files with repair failures in this window
    hotspots_by_key: dict[tuple[str, str], dict] = {}
    try:
        events, _ = conflict_repair.read_failures(state_path)
    except ValueError:
        events = []

    # Read the full state to get files lists
    try:
        state = json.loads(state_path.read_text()) if state_path.exists() else {}
    except (OSError, ValueError):
        state = {}

    for pr_key, rec in state.items():
        if not isinstance(rec, dict):
            continue
        # pr_key is "repo#num"
        parts = pr_key.rsplit("#", 1)
        if len(parts) != 2:
            continue
        repo = parts[0]

        # Check if this PR had failures in the window
        history = rec.get("history", [])
        if not history:
            continue
        has_recent = False
        for t in history:
            try:
                when = datetime.fromisoformat(t)
                if when >= since:
                    has_recent = True
                    break
            except (ValueError, TypeError):
                pass
        if not has_recent:
            continue

        # This PR has recent failures; count per file
        files = rec.get("files", [])
        for path in files:
            key = (repo, path)
            if key not in hotspots_by_key:
                hotspots_by_key[key] = {"repo": repo, "path": path, "repairs": 0}
            hotspots_by_key[key]["repairs"] += 1

    # Add open conflict counts for each hotspot repo+path
    for repo in ticket_agents.board_repos():
        clone, base = conflict_repair.where(repo)
        # Collect files with open conflicts in this repo
        try:
            p = subprocess.run(["gh", "pr", "list", "--repo", repo, "--state", "open",
                               "--json", "number,headRefName,headRefOid,mergeable"],
                              capture_output=True, text=True, timeout=30)
            if p.returncode != 0:
                continue
            prs = json.loads(p.stdout)
        except (subprocess.TimeoutExpired, OSError, json.JSONDecodeError):
            continue

        for pr in prs:
            if pr.get("mergeable") != "CONFLICTING":
                continue
            head = pr.get("headRefName")
            if not head or not clone:
                continue
            try:
                conflicted = conflict_repair.conflicted_files(clone, base, head)
                for path in conflicted:
                    key = (repo, path)
                    if key not in hotspots_by_key:
                        hotspots_by_key[key] = {"repo": repo, "path": path, "repairs": 0}
                    if "open_prs" not in hotspots_by_key[key]:
                        hotspots_by_key[key]["open_prs"] = 0
                    hotspots_by_key[key]["open_prs"] += 1
            except Exception:  # noqa: BLE001
                pass

    # Apply ignore list and generate rules
    result = []
    for (repo, path), data in hotspots_by_key.items():
        # Check if ignored
        try:
            rules = gp.rules_for(repo)
            if footprint.is_ignored(path, rules):
                continue
        except Exception:  # noqa: BLE001
            pass

        repairs = data.get("repairs", 0)
        open_prs = data.get("open_prs", 0)
        score = repairs + open_prs
        result.append(Hotspot(repo, path, repairs, open_prs, score))

    # Sort by score (descending), then by (repo, path) for stable ordering
    result.sort(key=lambda h: (-h.score, h.repo, h.path))
    return result


def record_weekly(now: datetime | None = None, state_path: Path | None = None) -> dict | None:
    """Record this week's hotspots to the log. Only the primary Mac runs this.

    Returns the newly written entry, or None if it's a no-op (already recorded in this window).
    """
    now = now or datetime.now(timezone.utc)
    state_path = state_path or conflict_repair.STATE_PATH

    # Primary Mac only
    try:
        import scanner_role
        if not scanner_role.is_primary(machine_profile.registry_id()):
            return None
    except Exception:  # noqa: BLE001
        return None

    # Read existing log to check if we already recorded this week
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    existing_entries = []
    if LOG_PATH.exists():
        try:
            for line in LOG_PATH.read_text().splitlines():
                if line.strip():
                    existing_entries.append(json.loads(line))
        except (OSError, ValueError):
            pass

    # Check if we have an entry within the last ~7 days
    window_start = now - timedelta(days=HOTSPOT_WINDOW_DAYS + 1)
    for entry in existing_entries:
        try:
            at = datetime.fromisoformat(entry.get("at", ""))
            if at >= window_start:
                return None  # Already recorded this week
        except (ValueError, TypeError):
            pass

    # Measure hotspots and write new entry
    hotspots = _get_hotspots(now, state_path)
    top = [{"repo": h.repo, "path": h.path, "repairs": h.repairs, "open_prs": h.open_prs}
           for h in hotspots[:TOP_N]]

    entry = {
        "at": now.isoformat(),
        "top": top
    }

    try:
        with open(LOG_PATH, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        return None

    return entry


def latest(log_path: Path | None = None) -> dict | None:
    """Read the most recent weekly entry."""
    log_path = log_path or LOG_PATH
    if not log_path.exists():
        return None
    try:
        lines = log_path.read_text().splitlines()
        for line in reversed(lines):
            if line.strip():
                return json.loads(line)
    except (OSError, ValueError):
        pass
    return None


def streak(log_path: Path | None = None) -> list[tuple[str, str]]:
    """Files in the top 5 for STREAK_WEEKS consecutive weekly rankings.

    Returns list of (repo, path) tuples.
    """
    log_path = log_path or LOG_PATH
    if not log_path.exists():
        return []

    try:
        entries = []
        for line in log_path.read_text().splitlines():
            if line.strip():
                entries.append(json.loads(line))
    except (OSError, ValueError):
        return []

    if len(entries) < STREAK_WEEKS:
        return []

    # Get the last STREAK_WEEKS entries
    recent = entries[-STREAK_WEEKS:]

    # Find files in top 5 of all recent entries
    files_by_week = []
    for entry in recent:
        top = entry.get("top", [])
        week_files = {(f["repo"], f["path"]) for f in top[:TOP_N]}
        files_by_week.append(week_files)

    # Files that appear in top 5 for all weeks
    if not files_by_week:
        return []
    result = files_by_week[0]
    for week_files in files_by_week[1:]:
        result = result & week_files

    return sorted(list(result))


def file_proposals(now: datetime | None = None, log_path: Path | None = None) -> None:
    """File proposals for files in a streak, if not already proposed."""
    now = now or datetime.now(timezone.utc)
    log_path = log_path or LOG_PATH

    # Primary Mac only
    try:
        import scanner_role
        if not scanner_role.is_primary(machine_profile.registry_id()):
            return
    except Exception:  # noqa: BLE001
        return

    streaking = streak(log_path)
    if not streaking:
        return

    # Get current proposals to check for duplicates
    all_proposals = []
    try:
        all_proposals = proposals.load_all()
    except Exception:  # noqa: BLE001
        pass

    # Check which streaking files already have open proposals
    existing_markers = set()
    for prop in all_proposals:
        if prop.get("status", {}).get("state") != "open":
            continue
        technical = prop.get("technical", "")
        # Look for "Hotspot file: repo path" marker
        for line in technical.splitlines():
            if line.startswith("Hotspot file:"):
                existing_markers.add(line[len("Hotspot file:"):].strip())

    # Get the latest weekly entry to find PR numbers
    latest_entry = latest(log_path)
    pr_map = {}  # (repo, path) -> [(number, title), ...]
    if latest_entry:
        # We need to find the PR numbers that conflicted on each file
        # For now, we'll just reference the file without specific PRs
        pass

    # File proposals for each streaking file not already proposed
    for repo, path in streaking:
        marker = f"{repo} {path}"
        if marker in existing_markers:
            continue

        try:
            prop_data = {
                "title": f"Resolve recurring conflicts in {path}",
                "problem": f"The file `{path}` in {repo} has been in the top 5 conflicting files for {STREAK_WEEKS} weeks.",
                "fix": f"Refactor the code or coordinate changes to reduce conflicts on `{path}`.",
                "why": "Reducing conflicts frees pipeline capacity (north star 5) and improves developer experience.",
                "north_star": 4,
                "size": "Medium",
                "area": "architecture",
                "source": "conflict-hotspots",
                "technical": f"Hotspot file: {marker}\n\nAuto-filed when a file appears in top {TOP_N} conflicting files for {STREAK_WEEKS} weeks running."
            }
            proposals.add(proposals.default_root(), prop_data, now.date())
        except Exception as e:  # noqa: BLE001
            # Log but don't fail the whole sweep
            pass
