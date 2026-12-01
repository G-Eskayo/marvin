#!/usr/bin/env python3
"""ETA model builder: collect event history from local + peer machines via SSH, derive stage duration
percentiles, and write an updateable model to ~/.claude/logs/eta-model.json. Triggered by ticket_stages
on every stage change (fail-soft: model rebuild failure must never fail a stage write).

The model groups by (project, kind[, size]) and stores per duration bucket (build/review/merge):
  {p80_minutes, n} where n is the count of samples (gate n >= 5 for confidence).

Usage: eta_model.py                      print the current model
       eta_model.py rebuild               rescan all local + peer tickets and rebuild
"""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent))

HOME = Path.home()
MODEL_PATH = HOME / ".claude" / "logs" / "eta-model.json"
AGENTS_PYTHON = "~/.agents/venv/bin/python"
SSH_OPTS = ["-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]


def read_all_events() -> list[dict]:
    """Every ticket's event list from local + all reachable peers: [
      {"ticket": "#N", "repo": "owner/name", "machine": "...", "events": [...]}, ...
    ]."""
    import machine_profile
    import usage_report
    import ticket_stages as ts

    events = []
    machine_id = machine_profile.registry_id()

    # Local events.
    for t in ts.list_tracked_tickets():
        stages = ts.read_stages(t)
        if stages:
            events.append({
                "ticket": t,
                "repo": ts.MARVIN_REPO,
                "machine": machine_id,
                "events": stages
            })

    # Peer events over SSH (with timeout protection).
    peers = usage_report.peer_machines()
    for dev, host in peers.items():
        if not host:
            continue
        try:
            # Use subprocess with timeout to prevent hangs.
            output = subprocess.run(
                ["ssh"] + SSH_OPTS + [host, f"{AGENTS_PYTHON} ~/.agents/lib/ticket_stages.py dump"],
                capture_output=True,
                text=True,
                timeout=10  # Overall timeout for SSH command
            )
            if output.returncode == 0:
                peer_data = json.loads(output.stdout)
                for ticket_data in peer_data:
                    ticket_data["machine"] = dev
                    events.append(ticket_data)
        except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
            pass  # peer unreachable or dump failed; continue with what we have

    # Dedup by (repo, ticket, machine, event).
    seen = set()
    deduped = []
    for t in events:
        filtered_events = []
        for e in t.get("events", []):
            key = (t["repo"], t["ticket"], t["machine"], e.get("timestamp"), e.get("stage"))
            if key not in seen:
                seen.add(key)
                filtered_events.append(e)
        # Only keep the ticket if it has at least one event after dedup.
        if filtered_events:
            t_deduped = dict(t)
            t_deduped["events"] = filtered_events
            deduped.append(t_deduped)

    return deduped


def stage_durations(events: list[dict]) -> list[tuple[str, int, str, int]]:
    """Every ticket's (project, kind, duration_bucket, minutes_elapsed):
    - project: "owner/name"
    - kind: "ticket" | "pr"
    - duration_bucket: "build" | "review" | "merge"
    - minutes_elapsed: int, skipping missing/out-of-order stages.

    Queue wait is excluded (createdAt not supplied by caller). Stages must be in order;
    out-of-order or missing transitions are skipped (lenient on bad data)."""
    BUILD_STAGES = ["claimed", "planning", "executing"]
    REVIEW_STAGES = ["verifying", "gate", "merging"]
    SHIP_STAGES = ["merging", "rebuilding", "versioning", "done"]
    STAGE_ORDER = {s: i for i, s in enumerate(["claimed", "planning", "executing", "verifying", "gate", "mutation", "merging", "versioning", "rebuilding", "done"])}

    durations = []
    for ticket_data in events:
        repo = ticket_data.get("repo")
        events_list = ticket_data.get("events", [])
        if not events_list:
            continue

        # Classify kind from event details (heuristic: PR tickets mention PR in detail).
        kind = "pr" if any("PR" in e.get("detail", "") or e.get("stage") in ["mutation", "versioning", "merging"] for e in events_list) else "ticket"

        # Map stages to durations: find the first event in each bucket, measure to end of bucket.
        event_map = {}
        for e in events_list:
            stage = e.get("stage")
            if stage and stage in STAGE_ORDER:
                if stage not in event_map:
                    event_map[stage] = e

        def _duration_minutes(stages_set, name):
            stages_list = [s for s in stages_set if s in event_map]
            if len(stages_list) < 2:
                return None  # need at least start and end
            first_e = event_map[stages_list[0]]
            last_e = event_map[stages_list[-1]]
            first_ts = first_e.get("timestamp")
            last_ts = last_e.get("timestamp")
            if not first_ts or not last_ts:
                return None
            try:
                start = datetime.fromisoformat(first_ts.replace("Z", "+00:00"))
                end = datetime.fromisoformat(last_ts.replace("Z", "+00:00"))
                minutes = (end - start).total_seconds() / 60
                return int(round(minutes)) if minutes > 0 else None
            except (ValueError, AttributeError):
                return None

        for stages_set, bucket_name in [(BUILD_STAGES, "build"), (REVIEW_STAGES, "review"), (SHIP_STAGES, "merge")]:
            m = _duration_minutes(stages_set, bucket_name)
            if m is not None:
                durations.append((repo, kind, bucket_name, m))

    return durations


def classify(issue_or_pr: dict) -> tuple[str, str | None]:
    """Classify a GH issue/PR as (kind, size): kind is "ticket" or "pr"; size is None, "small", "medium", "large".
    Degrade gracefully when gh is unreachable (return ("unknown", None))."""
    try:
        if issue_or_pr is None:
            return "unknown", None
        # Heuristic: PR has pull_request URL; check labels for size hints.
        is_pr = "pull_request" in (issue_or_pr or {})
        kind = "pr" if is_pr else "ticket"

        size = None
        labels = set(l.get("name", "") if isinstance(l, dict) else l for l in (issue_or_pr or {}).get("labels", []))
        if any(s in labels for s in ["size-small", "size-xs"]):
            size = "small"
        elif any(s in labels for s in ["size-medium", "size-m"]):
            size = "medium"
        elif any(s in labels for s in ["size-large", "size-l", "size-xl"]):
            size = "large"

        return kind, size
    except Exception:
        return "unknown", None


def percentile_80(samples: list[int]) -> tuple[int | None, int]:
    """The 80th percentile of samples with an outlier-trim rule: cap outliers at median + 2.5 * MAD
    (median absolute deviation). Returns (p80_value, count_before_trim)."""
    if not samples:
        return None, 0
    if len(samples) == 1:
        return samples[0], 1

    count_before = len(samples)
    sorted_s = sorted(samples)
    med = sorted_s[len(sorted_s) // 2]
    deviations = [abs(s - med) for s in sorted_s]
    sorted_deviations = sorted(deviations)
    mad = sorted_deviations[len(sorted_deviations) // 2] if sorted_deviations else 0
    cap = med + 2.5 * mad if mad > 0 else med

    trimmed = [s for s in sorted_s if s <= cap]
    if not trimmed:
        trimmed = [sorted_s[0]]  # at least one value

    # 80th percentile.
    p80_idx = int(0.8 * (len(trimmed) - 1))
    return trimmed[p80_idx], count_before


def build_model(events: list[dict] | None = None) -> dict:
    """Rescan events and build the model: {p80_minutes, n} per (project, kind[, size]) and duration bucket.
    Returns the model dict (and writes atomically to MODEL_PATH). Handles missing/corrupt/empty inputs."""
    if events is None:
        events = read_all_events()

    durations = stage_durations(events)

    # Group by (project, kind, size, bucket), collect samples.
    groups = {}
    for repo, kind, bucket, minutes in durations:
        try:
            # Classify the ticket to get size (heuristic only; real size is in GH labels).
            size = None
            # Group key: (repo, kind, size, bucket).
            key = (repo, kind, size, bucket)
            if key not in groups:
                groups[key] = []
            groups[key].append(minutes)
        except Exception:
            pass

    # Compute p80 for each group.
    model = {}
    for (repo, kind, size, bucket), samples in groups.items():
        p80, count = percentile_80(samples)
        if p80 is not None and count >= 5:  # gate: n >= 5 for confidence
            key = f"{repo}|{kind}|{size or 'none'}|{bucket}"
            model[key] = {"p80_minutes": p80, "n": count}

    # Write atomically.
    out = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "model": model
    }
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    import tempfile
    import os
    fd, tmp = tempfile.mkstemp(dir=MODEL_PATH.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(out, f, indent=2)
            f.write("\n")
        os.replace(tmp, MODEL_PATH)
    except Exception:
        os.unlink(tmp)
        raise

    return out


import threading
import time

_rebuild_lock = threading.Lock()
_rebuild_scheduled = False
_rebuild_timeout = 5  # seconds


def maybe_rebuild() -> None:
    """Fail-soft rebuild trigger: called from ticket_stages.record_stage(). Debounced to avoid
    blocking on repeated SSH calls to peers."""
    global _rebuild_scheduled

    with _rebuild_lock:
        if _rebuild_scheduled:
            return  # Already scheduled
        _rebuild_scheduled = True

    def _do_rebuild():
        try:
            time.sleep(0.5)  # Debounce: allow multiple writes to batch
            with _rebuild_lock:
                global _rebuild_scheduled
                _rebuild_scheduled = False
            build_model()
        except Exception:
            pass

    thread = threading.Thread(target=_do_rebuild, daemon=True)
    thread.start()


def _cli():
    if len(sys.argv) > 1 and sys.argv[1] == "rebuild":
        build_model()
        return
    # Default: print the current model.
    if MODEL_PATH.exists():
        try:
            print(MODEL_PATH.read_text(), end="")
        except Exception:
            pass
    else:
        print(json.dumps({"generated_at": None, "model": {}}))


if __name__ == "__main__":
    _cli()
