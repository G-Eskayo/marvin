#!/usr/bin/env python3
"""Attribution for MARVIN disk usage changes via sweep/sync logs.

Shared parser for the `## <ISO timestamp> ...` format common to mr-pipeline-sweep.md
and sync-log.md. Maps each marvin part to its real candidate source file(s) and keyword
patterns, returning attribution info for a given part on a given day."""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402

HOME = Path.home()
SWEEP_LOG = HOME / ".claude" / "logs" / "mr-pipeline-sweep.md"
SYNC_LOG = HOME / ".claude" / "logs" / "sync-log.md"

# Part → [keyword patterns] mapping for attribution (log files referenced dynamically)
ATTRIBUTION_PATTERNS = {
    "worktrees_clones": ["Removed worktree", "clone"],
    "transcripts": ["Compressed.*cold transcript"],
    "sync_repo": ["push", "pull"],
    "models_borrowed": ["moved:.*ollama"],
    "logs": ["Cleaned up logs"],
}

# Part → log file mapping
PART_LOG_FILE = {
    "worktrees_clones": "sweep",
    "transcripts": "sweep",
    "sync_repo": "sync",
    "models_borrowed": "sweep",
    "logs": "sweep",
}


def _dated_sections(path: Path) -> dict[str, list[str]]:
    """Parse `## <ISO date> <details>` sections from a markdown file.
    Returns {date_str: [lines]} (oldest first), where date_str is YYYY-MM-DD.
    Skips malformed headers."""
    sections: dict[str, list[str]] = {}
    current_date = None

    if not path.exists():
        return sections

    try:
        content = path.read_text()
    except OSError:
        return sections

    for line in content.splitlines():
        # Match `## <ISO timestamp or date>` (timestamp is expanded to date, e.g. 2026-01-01T12:34:56+00:00 → 2026-01-01)
        m = re.match(r"^##\s+(\d{4}-\d{2}-\d{2})", line)
        if m:
            current_date = m.group(1)
            if current_date not in sections:
                sections[current_date] = []
        elif current_date and line.strip():
            sections[current_date].append(line)

    return sections


def day_attribution(part: str, date: str, device: str | None = None) -> dict:
    """Find real candidate source file(s) and keyword patterns for a part on a given day.
    Returns {"job": <job_name>, "detail": <matched_lines>} or {"unattributed": True}.

    date: YYYY-MM-DD ISO date string.
    device: optional device ID for filtering (future: multi-device logs may need this)."""

    if part not in ATTRIBUTION_PATTERNS:
        return {"unattributed": True}

    patterns = ATTRIBUTION_PATTERNS[part]
    log_type = PART_LOG_FILE.get(part, "sweep")
    log_file = SWEEP_LOG if log_type == "sweep" else SYNC_LOG
    sections = _dated_sections(log_file)

    # Get the lines for this date
    day_lines = sections.get(date, [])
    if not day_lines:
        return {"unattributed": True}

    # Find matches
    matched_lines = []
    for pattern in patterns:
        for line in day_lines:
            if re.search(pattern, line, re.IGNORECASE):
                matched_lines.append(line.strip())

    if not matched_lines:
        return {"unattributed": True}

    # Return with job name from the log type
    job_name = "cleanup-sweep" if log_type == "sweep" else "code-sync"
    return {
        "job": job_name,
        "detail": matched_lines
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="MARVIN disk usage attribution")
    parser.add_argument("part", help="Part name (e.g., worktrees_clones, transcripts)")
    parser.add_argument("date", help="ISO date (YYYY-MM-DD)")
    parser.add_argument("--device", help="Device ID (optional)")

    args = parser.parse_args()

    result = day_attribution(args.part, args.date, args.device)
    print(json.dumps(result, indent=2))
