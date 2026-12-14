"""Where a sent-back ticket stands, so its PR card never just says "a new version is coming".

A PR whose ticket was sent back for rework (label `needs-reengagement`) waits for the pipeline to rebuild it. From the
outside that looks identical whether it is running right now, third in a queue, paused by the circuit breaker, held by
a person, or out of attempts (2026-10-07: two PRs sat "sent back" for hours with no way to tell which). `status_for` is
pure over what the pipeline already knows; `collect` gathers it; `python rework_status.py report` prints JSON that the
dashboard reads: {"<repo>#<n>": {state, headline, detail, ...}}.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402  (mark_background under __main__, marvin#1463)
import ticket_policy  # noqa: E402

# Hold lookups cost two paginated gh calls per ticket. rework_status runs as a CLI, so the in-memory dict alone never
# hit across runs (#1627 review): found results are also kept in a per-machine file, keyed by the ticket and the hold
# labels it carries now, so a re-hold or label change refetches. Failed lookups stay in memory only, so the next run
# retries them. The memory layer still saves repeat lookups within one process.
_HOLD_INFO_CACHE: dict[tuple[str, int], tuple[dict | None, float]] = {}  # (result, timestamp)
_HOLD_INFO_CACHE_TTL_SEC = 300  # memory layer
_HOLD_INFO_FILE_TTL_SEC = 3600  # file layer: a hold's label, date and actor don't change while its labels don't
_HOLD_INFO_CACHE_PATH = Path(__file__).resolve().parent.parent / "var" / "rework-hold-info.json"  # gitignored, per machine


def _hold_file_key(repo: str, number: int, labels) -> str:
    return f"{repo}#{number}|{','.join(sorted(labels or ()))}"


def _hold_file_read() -> dict:
    try:
        data = json.loads(_HOLD_INFO_CACHE_PATH.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _hold_file_write(key: str, result: dict, now: float) -> None:
    data = {k: v for k, v in _hold_file_read().items()
            if isinstance(v, dict) and now - v.get("at", 0) < _HOLD_INFO_FILE_TTL_SEC}   # drop expired entries
    data[key] = {"at": now, "result": result}
    try:
        _HOLD_INFO_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _HOLD_INFO_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(_HOLD_INFO_CACHE_PATH)
    except OSError:
        pass  # a cache that can't be written only costs the next run a lookup


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _names(ticket: dict) -> set[str]:
    return {l["name"] if isinstance(l, dict) else l for l in ticket.get("labels", [])}


def _minutes(since: datetime | None, now: datetime) -> str:
    if since is None:
        return "a while"
    m = max(0, int((now - since).total_seconds() // 60))
    return f"{m} min" if m < 120 else f"{m // 60} h"


def _hold_info(repo: str, number: int, gh=None, labels=None) -> dict | None:
    """Fetch hold label episode and nearest comment for a held ticket. Returns {label, date, actor, comment} or None.

    labels: the ticket's current hold labels, part of the file-cache key (see _HOLD_INFO_CACHE_PATH)."""
    cache_key = (repo, number)
    now = time.time()
    if cache_key in _HOLD_INFO_CACHE:
        cached_result, timestamp = _HOLD_INFO_CACHE[cache_key]
        if now - timestamp < _HOLD_INFO_CACHE_TTL_SEC:
            return cached_result
        del _HOLD_INFO_CACHE[cache_key]
    file_key = _hold_file_key(repo, number, labels)
    entry = _hold_file_read().get(file_key)
    if isinstance(entry, dict) and isinstance(entry.get("result"), dict) and now - entry.get("at", 0) < _HOLD_INFO_FILE_TTL_SEC:
        _HOLD_INFO_CACHE[cache_key] = (entry["result"], now)
        return entry["result"]

    try:
        import ticket_agents
        if gh is None:
            gh = ticket_agents._gh
        # Fetch events to find the hold label episode
        events_proc = gh("api", f"repos/{repo}/issues/{number}/events", "--paginate", "--slurp", check=False)
        if events_proc.returncode != 0:
            _HOLD_INFO_CACHE[cache_key] = (None, now)
            return None
        events = json.loads(events_proc.stdout) if events_proc.stdout else []
        # Flatten paginated response: --slurp returns [[page1], [page2], ...]
        if isinstance(events, list) and len(events) > 0 and isinstance(events[0], list):
            events = [e for page in events for e in page]
        # Find the most recent hold label (pinned/hold/held)
        hold_event = None
        for event in reversed(events if isinstance(events, list) else []):
            if event.get("event") == "labeled" and event.get("label", {}).get("name") in ticket_policy.HOLD_LABELS:
                hold_event = event
                break
        if not hold_event:
            _HOLD_INFO_CACHE[cache_key] = (None, now)
            return None
        label = hold_event.get("label", {}).get("name")
        date = hold_event.get("created_at")
        actor = hold_event.get("actor", {}).get("login", "unknown")
        # Fetch comments to find nearest one after the hold label
        comments_proc = gh("api", f"repos/{repo}/issues/{number}/comments", "--paginate", "--slurp", check=False)
        if comments_proc.returncode != 0:
            _HOLD_INFO_CACHE[cache_key] = (None, now)
            return None
        comments = json.loads(comments_proc.stdout) if comments_proc.stdout else []
        # Flatten paginated response: --slurp returns [[page1], [page2], ...]
        if isinstance(comments, list) and len(comments) > 0 and isinstance(comments[0], list):
            comments = [c for page in comments for c in page]
        nearest_comment = None
        if date:
            hold_time = datetime.fromisoformat(date.replace("Z", "+00:00")) if isinstance(date, str) else None
            if hold_time:
                for comment in (comments if isinstance(comments, list) else []):
                    created = comment.get("createdAt") or comment.get("created_at")
                    comment_time = datetime.fromisoformat(created.replace("Z", "+00:00")) if isinstance(created, str) else None
                    if comment_time and abs((comment_time - hold_time).total_seconds()) < 3600:  # within 1 hour
                        body = comment.get("body", "")
                        if not ticket_policy.automated_comment(body):
                            nearest_comment = body[:200]  # truncate
                            break
        result = {"label": label, "date": date, "actor": actor, "comment": nearest_comment}
        _HOLD_INFO_CACHE[cache_key] = (result, now)
        _hold_file_write(file_key, result, now)
        return result
    except Exception:
        _HOLD_INFO_CACHE[cache_key] = (None, now)
        return None


def _read_diagnosis(ticket_number: int, repo: str) -> dict | None:
    """Read the latest diagnosis for a ticket from denial_diagnosis.jsonl."""
    try:
        import denial_diagnosis as dd
        # repo can be either "marvin" or "G-Eskayo/marvin"; match both
        full_repo = repo if "/" in repo else f"G-Eskayo/{repo}"
        recs = [r for r in dd._read() if r.get("ticket") == ticket_number and r.get("project") == full_repo]
        if recs:
            latest = max(recs, key=lambda r: r.get("_t", datetime.min(timezone.utc)))
            return {"kind": latest.get("diagnosis_kind"), "route": latest.get("route")}
    except (ImportError, Exception):
        pass
    return None


def status_for(ticket: dict, ctx: dict) -> dict:
    """One of: running, held, needs-person, paused, blocked, queued, not-queued. `ctx`: queue (identifiers, in dispatch
    order), key (this ticket's identifier, default its number), attempts (PRs already raised), max_attempts,
    claim_started, paused (breaker text or None), blockers, running (what is running now), project, machines, now."""
    names = _names(ticket)
    me = ctx.get("key", ticket["number"])
    attempts, cap = ctx.get("attempts", 0), ctx.get("max_attempts", 3)
    now = ctx.get("now") or datetime.now(timezone.utc)
    project = ctx.get("project", "G-Eskayo/marvin")

    result = {}

    claim = next((n[len("claimed:"):] for n in names if n.startswith("claimed:")), None)
    if claim:
        result = {"state": "running", "headline": "Being rebuilt right now",
                "detail": f"Running on {claim} for {_minutes(ctx.get('claim_started'), now)} (attempt {attempts + 1} of {cap}). It updates this same PR when it finishes."}
    elif ticket_policy.is_held(names):
        detail = "A person asked the pipeline not to touch this ticket, so it will not be rebuilt until that label is removed."
        hold_info = ctx.get("hold_info")
        if hold_info and hold_info.get("actor"):
            detail = f"{hold_info['actor']} put this on hold ({hold_info.get('label', 'hold')})"
            if hold_info.get("comment"):
                detail += f": {hold_info['comment']}"
            detail += ". It will not be rebuilt until that label is removed."
        result = {"state": "held", "headline": "On hold", "detail": detail}
    elif attempts >= cap:
        result = {"state": "needs-person", "headline": "Needs you",
                "detail": f"It has been rebuilt {attempts} times and still does not pass, so the pipeline stopped. Look at the denial comments on its ticket."}
    elif "ready-for-agent" not in names:
        result = {"state": "needs-person", "headline": "Parked: the pipeline stopped trying",
                "detail": "It failed its automated attempts, so the pipeline took off ready-for-agent (and the claim) to stop retrying. "
                          "Read the latest comment on the ticket for why, fix that, then add ready-for-agent back and it is rebuilt."}
    elif ctx.get("paused"):
        result = {"state": "paused", "headline": f"Paused: {ctx.get('project', 'this project')} is not being dispatched",
                "detail": f"The circuit breaker stopped dispatch after {ctx['paused']}. Nothing starts until that is fixed or cleared."}
    elif ctx.get("blockers"):
        result = {"state": "blocked", "headline": "Waiting on another ticket",
                "detail": "It cannot start until " + ", ".join(f"#{b}" for b in ctx["blockers"]) + " is closed."}
    else:
        queue = ctx.get("queue", [])
        if me in queue:
            pos, total = queue.index(me) + 1, len(queue)
            running = ctx.get("running") or []
            now_running = f"Running now: {'; '.join(running)}." if running else "Nothing is running right now, so it starts at the next scan (after any merge, or on the hour)."
            result = {"state": "queued", "headline": f"Queued: {ordinal(pos)} of {total} waiting", "position": pos, "of": total,
                    "detail": f"Tickets run one at a time per machine, ordered by priority, deadline and age. {now_running}"}
        else:
            result = {"state": "not-queued", "headline": "Not queued",
                    "detail": "It is not in the dispatch queue and nothing explains why (no hold, pause or blocker). Check its labels and the scan log."}

    # Add diagnosis if available
    diagnosis = _read_diagnosis(ticket["number"], project)
    if diagnosis:
        result["diagnosis"] = diagnosis

    return result


def collect(repos: list[str] | None = None) -> dict:
    """{"<repo>#<n>": status} for every open ticket currently sent back, across the dispatchable projects."""
    import failure_breaker
    import project_profile as pp
    import ticket_pipeline as tp
    import ticket_policy
    import ticket_stages as ts

    import shared_github_state as sgs

    now = datetime.now(timezone.utc)
    repos = repos or _repos()
    # The same order the scan uses: every eligible ticket across projects, by priority, then urgency, then age.
    # One read of each project's open tickets answers both the queue and which tickets were sent back (#324), and it
    # comes from the shared GitHub state, not GitHub (marvin#1499). A project that can't be read is left out.
    open_by_repo = {}
    for r in repos:
        try:
            open_by_repo[r] = sgs.open_issues(r)
        except sgs.SharedStateError as e:
            print(f"[rework-status] {r} unreadable: {e}", file=sys.stderr)
            open_by_repo[r] = None
    if repos and all(v is None for v in open_by_repo.values()):
        raise sgs.SharedStateError(f"couldn't read any project's tickets ({', '.join(repos)})")
    eligible = []
    for r in repos:
        if open_by_repo[r] is None:
            continue
        for t in tp._unclaimed_ready_tickets(repo=r, issues=open_by_repo[r], list_prs=sgs.prs):
            eligible.append((r, t))
    eligible.sort(key=lambda rt: tp._order_key(rt[1]))
    queue = [f"{r}#{t['number']}" for r, t in eligible]

    running = []
    ps = subprocess.run(["ps", "-axo", "command"], capture_output=True, text=True).stdout
    for m in re.finditer(r"run_ticket\.py\s+(?:(\S+)#)?(\d+)", ps):
        running.append(f"{(m.group(1) or tp.REPO).split('/')[-1]} #{m.group(2)}")

    tripped = {t.get("project", tp.REPO): f"{t['signature']} failed across tickets {', '.join(map(str, t['tickets']))}" for t in failure_breaker.tripped()}
    out = {}
    for r in repos:
        if open_by_repo[r] is None:
            continue
        open_numbers = {i["number"] for i in open_by_repo[r]}
        for t in (i for i in open_by_repo[r] if "needs-reengagement" in _names(i)):
            n = t["number"]
            stages = ts.read_stages(n, None if r == tp.REPO else r)
            starts = [e["timestamp"] for e in stages if e.get("stage") == "claimed" and e.get("status") == "started"]
            started = datetime.fromisoformat(starts[-1].replace("Z", "+00:00")) if starts else None
            ctx = dict(
                queue=queue, key=f"{r}#{n}", attempts=tp._attempts(r, n), max_attempts=tp.MAX_REENGAGE_ATTEMPTS,
                claim_started=started, paused=tripped.get(r), blockers=ticket_policy.open_blockers(t, open_numbers),
                running=running, project=r.split("/")[-1], now=now)
            if ticket_policy.is_held(_names(t)):   # only sent-back held tickets reach here: the loop is on needs-reengagement
                ctx["hold_info"] = _hold_info(r, n, labels=_names(t) & set(ticket_policy.HOLD_LABELS))
            out[f"{r}#{n}"] = status_for(t, ctx)
    return out


def _repos() -> list[str]:
    import project_profile as pp
    import ticket_pipeline as tp
    return [tp.REPO, *pp.dispatchable_repos()]


def main() -> None:
    import shared_github_state as sgs
    if len(sys.argv) != 2 or sys.argv[1] != "report":
        sys.exit("usage: rework_status.py report")
    try:
        out = collect()
    except sgs.SharedStateError as e:  # unknown, not "nothing sent back"
        sys.exit(f"[rework-status] {e}")
    print(json.dumps(out))


if __name__ == "__main__":
    gh_env.mark_background()  # this run's gh calls are background for the gate unless the caller chose (marvin#1463)
    main()
