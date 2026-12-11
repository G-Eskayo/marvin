"""The ticket scanner's queue, for the dashboard's Activity tab ("Next up", ADR 0053).

Built from ticket_pipeline's own `_unclaimed_ready_tickets` and `_order_key`, so what the strip shows is what the
scanner will dispatch, in that order. Each ticket appears once (deduplicated by (repo, number)). `python ticket_queue.py` prints the rows as JSON.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh_env  # noqa: E402  (mark_background under __main__, marvin#1463)


def _priority(issue: dict):
    import ticket_policy
    rank = ticket_policy.priority_rank(issue)
    return None if rank is None else f"p{rank}"


def build_queue(repos, ready, machines) -> list[dict]:
    """Every project's ready tickets merged into one list in dispatch order. `ready(repo)` and `machines(repo)` are
    injected so the order logic is testable without GitHub; a project that cannot be read is skipped, not fatal.
    Each (repo, ticket_number) pair appears at most once, keeping the first occurrence."""
    import ticket_pipeline as tp
    pairs = []
    for repo in repos:
        try:
            tickets = ready(repo)
        except Exception as exc:  # noqa: BLE001
            print(f"[ticket-queue] {repo} unreadable: {exc}", file=sys.stderr)
            continue
        pairs.extend((repo, t) for t in tickets)
    pairs.sort(key=lambda p: tp._order_key(p[1]))
    seen = set()
    deduped = []
    for repo, t in pairs:
        key = (repo, t["number"])
        if key not in seen:
            seen.add(key)
            deduped.append((repo, t))
    return [{"position": i, "repo": repo, "project": repo.split("/")[-1], "number": t["number"], "title": t["title"],
             "priority": _priority(t), "score": t.get("_score", 0.0), "machines": list(machines(repo)),
             "createdAt": t["createdAt"]}
            for i, (repo, t) in enumerate(deduped, 1)]


def held_queue(repos, held) -> list[dict]:
    """Tickets held by overlap from the queue scan, structured like build_queue output for consistency.
    `held(repo)` returns the list of held tickets for each repo; a project that cannot be read is skipped."""
    import ticket_pipeline as tp
    out = []
    for repo in repos:
        try:
            tickets = held(repo)
        except Exception as exc:  # noqa: BLE001
            print(f"[ticket-queue] {repo} held read failed: {exc}", file=sys.stderr)
            continue
        for i, ticket in enumerate(tickets, 1):
            out.append({"position": i, "repo": repo, "project": repo.split("/")[-1], "number": ticket["number"],
                       "title": ticket.get("title", f"#{ticket['number']}"), "waits_for": ticket.get("waits_for", {}),
                       "createdAt": ticket.get("createdAt")})
    return out


def running_tickets(processes, fetch) -> list[dict]:
    """The tickets being worked on now (live run_ticket processes, see running_tickets.py), each with its title from
    `fetch(repo)` (that project's open issues, injected for tests). A claim label is NOT used: it outlives the run."""
    titles: dict[str, dict[int, str]] = {}
    out = []
    for p in processes:
        repo = p["repo"]
        if repo not in titles:
            try:
                titles[repo] = {i["number"]: i["title"] for i in fetch(repo)}
            except Exception as exc:  # noqa: BLE001
                print(f"[ticket-queue] {repo} unreadable: {exc}", file=sys.stderr)
                titles[repo] = {}
        out.append({"repo": repo, "project": repo.split("/")[-1], "number": p["number"],
                    "title": titles[repo].get(p["number"], f"#{p['number']}"), "machine": p["machine"]})
    return out


def _fetch_open(repo: str) -> list[dict]:
    import gh_etag_cache
    return gh_etag_cache.cached_issue_list(repo, state="open", limit=200)


def current_queue() -> list[dict]:
    import project_profile as pp
    import ticket_pipeline as tp
    repos = list(dict.fromkeys([tp.REPO, *pp.dispatchable_repos()]))
    return build_queue(
        repos,
        ready=lambda r: tp._unclaimed_ready_tickets(r),
        machines=lambda r: list(tp.MARVIN_MACHINES) if r == tp.REPO else pp.load_profile(r).get("machines", []))


def current() -> dict:
    """What the dashboard shows: the tickets running now, the queue behind them, and held tickets."""
    import project_profile as pp
    import running_tickets as rt
    import ticket_pipeline as tp
    repos = list(dict.fromkeys([tp.REPO, *pp.dispatchable_repos()]))
    return {
        "running": running_tickets(rt.current(), _fetch_open),
        "queue": current_queue(),
        "held": held_queue(repos, lambda r: tp.held_tickets(r))
    }


if __name__ == "__main__":
    gh_env.mark_background()  # this run's gh calls are background for the gate unless the caller chose (marvin#1463)
    print(json.dumps(current()))
