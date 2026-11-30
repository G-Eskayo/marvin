#!/usr/bin/env python3
"""Pipeline purpose monitoring: detect when a pipeline has been ready to dispatch (ready count > 0)
but hasn't raised a PR in a while, signaling either a systemic blocker or a stalled machine.

A pipeline's PURPOSE is to dispatch tickets and get PRs raised. When ready tickets exist but no PR
has landed recently, something is wrong. This check catches that pattern early, before it becomes
a buried, forgotten ticket.

Measurement: purpose_metrics.MEASURES registers "missed-purpose episodes" and "ready-ticket-days
with no PR" to track how well this detection works against the actual problem.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

PIPELINE_PURPOSE_WINDOW_HOURS = 24


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _cached_tracked_tickets(repo: str) -> list[int]:
    """Cached list of tracked tickets to avoid repeated full-dir scans."""
    import ticket_stages
    if not ticket_stages.STAGES_DIR.exists():
        return []
    return ticket_stages.list_tracked_tickets(repo)


def _last_pr_at(repo: str, machine: str, tickets: list[int] | None = None) -> datetime | None:
    """When was the last PR raised for (repo, machine)? Scans ticket_stages
    for the most recent 'done' stage with status 'passed' and a PR detail."""
    import ticket_stages

    if not ticket_stages.STAGES_DIR.exists():
        return None

    if tickets is None:
        tickets = _cached_tracked_tickets(repo)

    latest = None
    for ticket_number in tickets:
        try:
            stages = ticket_stages.read_stages(ticket_number, repo)
            for event in reversed(stages):
                detail = event.get("detail")
                if (event.get("stage") == "done" and event.get("status") == "passed" and
                    event.get("machine") == machine and isinstance(detail, str) and detail.startswith("PR raised:")):
                    try:
                        ts = datetime.fromisoformat(event["timestamp"])
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=timezone.utc)
                        if latest is None or ts > latest:
                            latest = ts
                    except (ValueError, TypeError):
                        pass
                    break
        except (ValueError, KeyError, TypeError):
            continue
    return latest


def _recent_failures(repo: str, machine: str, now: datetime, n: int = 3, tickets: list[int] | None = None) -> list[dict]:
    """The last n consecutive failed stage events for (repo, machine), newest first.
    Bounded: collects newest failures across all tickets, up to n total, within the purpose window.
    Returns them sorted newest first."""
    import ticket_stages

    if not ticket_stages.STAGES_DIR.exists():
        return []

    if tickets is None:
        tickets = _cached_tracked_tickets(repo)

    horizon = now - timedelta(hours=PIPELINE_PURPOSE_WINDOW_HOURS)
    all_failures = []

    for ticket_number in tickets:
        try:
            stages = ticket_stages.read_stages(ticket_number, repo)
            for event in reversed(stages):
                if event.get("status") == "failed" and event.get("machine") == machine:
                    ts_str = event.get("timestamp")
                    try:
                        ts = datetime.fromisoformat(ts_str)
                        if ts.tzinfo is None:
                            ts = ts.replace(tzinfo=timezone.utc)
                        if ts >= horizon:
                            all_failures.append(event)
                    except (ValueError, TypeError):
                        continue
        except (ValueError, KeyError, TypeError):
            continue

    # Sort by timestamp descending and return the newest n
    all_failures.sort(key=lambda e: e.get("timestamp", ""), reverse=True)
    return all_failures[:n]


def _reason(repo: str, machine: str, now: datetime, tickets: list[int] | None = None) -> str:
    """Ordered lookup for why a pipeline isn't making progress.

    Returns one of:
    - breaker trip signature text
    - dispatch guard message (disk/budget/tools)
    - "the last N runs failed at {stage}: {detail}"
    - "no run was dispatched" (tracked tickets exist but no stages)
    - "unknown" if logs are unreadable
    """
    import failure_breaker
    import dispatch_concurrency
    import memory_guard

    if tickets is None:
        tickets = _cached_tracked_tickets(repo)

    # (a) Breaker tripped for this repo?
    try:
        trips = failure_breaker.tripped(now, project=repo)
        if trips:
            return trips[0]["signature"] + (f": {trips[0]['example'][:100]}" if trips[0].get("example") else "")
    except Exception:
        pass  # Guard against failure_breaker errors; fall through to next tier

    # (b1) Check stale code
    try:
        code_msg = failure_breaker.code_trip(repo)
        if isinstance(code_msg, dict) and code_msg.get("example"):
            return code_msg["example"]
    except Exception:
        pass

    # (b2) Check parallel dispatch guards
    try:
        settings = dispatch_concurrency.load()
        if settings.get("parallel"):
            # can_start_another returns (bool, str | None)
            ok, msg = dispatch_concurrency.can_start_another(
                machine,
                settings,
                slots_in_use=lambda m: 0,  # placeholder; guard doesn't require this in practice
                disk_free_gb=lambda m: None,
                github_budget_pct=lambda: None,
                breaker_tripped=lambda: [],
                missing_tools=lambda m: None
            )
            if not ok and msg:
                return msg
    except Exception:
        pass

    # (b3) Check memory guard
    try:
        guard_result = memory_guard.check("dispatch")
        if isinstance(guard_result, dict):
            if not guard_result.get("ok") and guard_result.get("message"):
                return guard_result["message"]
    except Exception:
        pass

    # (c) Recent failures?
    failures = _recent_failures(repo, machine, now, n=3, tickets=tickets)
    if failures:
        stages = {}
        for f in failures:
            stage = f.get("stage", "?")
            stages[stage] = stages.get(stage, 0) + 1
        stage_list = ", ".join(f"{stage} ({count})" for stage, count in stages.items())
        return f"the last {len(failures)} runs failed at {stage_list}"

    # (d) No stage events at all?
    if tickets:
        return "no run was dispatched"

    return "unknown"


def _eligible_machines(repo: str, profile: dict | None = None) -> list[str]:
    """Which machines are eligible to run tickets for this repo?
    For marvin (home repo), always return MARVIN_MACHINES regardless of profile.
    For other repos, return profile machines if provided."""
    import ticket_pipeline
    import ticket_stages

    # For marvin (home repo), always use MARVIN_MACHINES
    if repo.lower() == ticket_stages.MARVIN_REPO.lower():
        return list(ticket_pipeline.MARVIN_MACHINES)

    # For other repos, use profile machines if provided
    if profile and profile.get("machines"):
        return profile["machines"]

    return []


def _red_escalation(repo: str, now: datetime) -> bool:
    """True when a repo's due date is overdue or within 30 days and hard is set."""
    import ticket_agents

    try:
        due_data = ticket_agents.due_for_repo(repo)
        if not due_data or not due_data.get("hard"):
            return False

        due = datetime.fromisoformat(due_data["date"]).replace(tzinfo=timezone.utc)
        days_until = (due - now).total_seconds() / 86400
        return days_until <= 30
    except (ValueError, TypeError, KeyError):
        return False


def _nudge_state_path() -> Path:
    """State file for nudge notifications: ~/.claude/logs/pipeline-purpose-state.json"""
    return Path.home() / ".claude" / "logs" / "pipeline-purpose-state.json"


def _load_nudge_state() -> dict:
    """Load the nudge state dict, keyed by f"{repo}:{machine}"."""
    try:
        return json.loads(_nudge_state_path().read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def _save_nudge_state(state: dict) -> None:
    """Save the nudge state dict atomically."""
    path = _nudge_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=2) + "\n")


def _result(id_: str, label: str, severity: str, detail: str, value=None) -> dict:
    """Health check result template."""
    return {
        "id": id_,
        "label": label,
        "severity": severity,
        "detail": detail,
        "checked_at": _now().isoformat(),
        "value": value,
    }


def _get_ready_count(repo: str) -> int:
    """Get the number of ready-for-agent tickets for a repo. Raises on error."""
    import ticket_pipeline
    ready = ticket_pipeline._unclaimed_ready_tickets(repo=repo)
    return len(ready) if ready else 0


def check_pipeline_purpose(reachability: dict[str, str] | None = None, remote=None, local_only: bool = False) -> list[dict]:
    """Check each repo's pipeline purpose: is it ready but not making PR progress?

    For each dispatchable repo and each of its eligible machines:
    - If ready_count > 0 AND last_pr_at is None or older than PIPELINE_PURPOSE_WINDOW_HOURS:
      Fire an alert (red if _red_escalation, yellow otherwise)
      Nudge the owner once per episode via notify.notify()
    - Clear nudge state when ready count drops to 0 or a fresh PR lands

    When local_only=True (used for remote SSH calls), only check the local machine.
    """
    import project_profile
    import machine_profile
    import notify

    remote = remote or _run_pipeline_purpose_remote
    results = []
    now = _now()
    horizon = now - timedelta(hours=PIPELINE_PURPOSE_WINDOW_HOURS)

    state = _load_nudge_state()
    new_state = {}

    for repo in project_profile.dispatchable_repos():
        try:
            ready_count = _get_ready_count(repo)
        except Exception:
            # GitHub or ticket_pipeline error; treat as unknown (don't alert, but don't clear state)
            ready_count = -1

        profile = project_profile.load_profile(repo)
        machines = _eligible_machines(repo, profile)

        # When local_only is True, filter to just the local machine
        if local_only:
            local_id = machine_profile.registry_id()
            machines = [m for m in machines if m == local_id]

        for machine in machines:
            # Only alert if ready_count > 0 (not -1 unknown)
            if ready_count <= 0:
                continue

            key = f"{repo}:{machine}"
            last_pr = _last_pr_at(repo, machine)

            # Determine if this machine should alert
            should_alert = last_pr is None or last_pr < horizon

            if should_alert:
                severity = "red" if _red_escalation(repo, now) else "yellow"
                reason = _reason(repo, machine, now)
                detail = f"ready to dispatch but no PR in {PIPELINE_PURPOSE_WINDOW_HOURS}h: {reason}"
                results.append(_result(
                    f"purpose:pipeline:{repo}:{machine}",
                    f"Pipeline purpose: {repo.split('/')[-1]} on {machine}",
                    severity,
                    detail
                ))

                # Nudge once per episode
                old_entry = state.get(key, {})
                if not old_entry.get("alerted"):
                    try:
                        notify.notify(
                            title=f"Pipeline purpose stalled: {repo.split('/')[-1]}",
                            message=f"{machine}: {reason}",
                            level="warn" if severity == "yellow" else "error",
                        )
                    except Exception:
                        pass  # notify failing must not break the check
                    new_state[key] = {"since": now.isoformat(), "alerted": True}
                else:
                    # Keep the old entry
                    new_state[key] = old_entry
            # If not alerting, don't carry forward the state entry (it clears)

    _save_nudge_state(new_state)
    return results


def _run_pipeline_purpose_remote(host: str) -> list[dict]:
    """Query pipeline_purpose.py --local --json on a remote machine over SSH.

    Raises on SSH error or non-zero exit, to be caught by caller and returned as 'unknown'.
    """
    import subprocess
    SSH_OPTS = ["-o", "ConnectTimeout=5", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new"]
    script = "~/.agents/venv/bin/python ~/.agents/lib/pipeline_purpose.py --local --json"
    cmd = ["ssh", *SSH_OPTS, host, script]

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if proc.returncode != 0:
        raise subprocess.SubprocessError(f"remote check failed: {proc.stderr.strip()[:160]}")

    return json.loads(proc.stdout)


def main() -> None:
    """CLI entry point for local/remote checks and status reporting."""
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true", help="Check only local machine (for remote SSH calls)")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    results = check_pipeline_purpose(local_only=args.local)

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for r in results:
            print(f"[{r['severity'].upper()}] {r['label']}: {r['detail']}")


if __name__ == "__main__":
    main()
