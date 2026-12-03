"""The ticket scanner's queue, for the dashboard's Activity tab ("Next up", ADR 0053).

Built from ticket_pipeline's own `_unclaimed_ready_tickets` and `_order_key`, so what the strip shows is what the
scanner will dispatch, in that order. Each ticket appears once (deduplicated by (repo, number)). `python ticket_queue.py` prints the rows as JSON.

The lists come from the shared GitHub state (shared_github_state, marvin#1499), not from GitHub: the dashboard asks for
this every minute on both Macs, and the primary has already read them. A project that can't be read is named under
"unreadable" (the queue is unknown there, not empty); when none can be read the command fails, so the dashboard says it
couldn't read the queue instead of showing nothing next.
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


def build_queue(repos, ready, machines, unreadable: dict | None = None) -> list[dict]:
    """Every project's ready tickets merged into one list in dispatch order. `ready(repo)` and `machines(repo)` are
    injected so the order logic is testable without GitHub; a project that cannot be read is skipped, not fatal, and
    recorded in `unreadable` (repo -> why) when the caller passes one. Each (repo, ticket_number) pair appears at most
    once, keeping the first occurrence."""
    import ticket_pipeline as tp
    pairs = []
    for repo in repos:
        try:
            tickets = ready(repo)
        except Exception as exc:  # noqa: BLE001
            print(f"[ticket-queue] {repo} unreadable: {exc}", file=sys.stderr)
            if unreadable is not None:
                unreadable[repo] = str(exc)[:300]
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
    """Open tickets for the running list's titles. Raises (SharedStateError) when unreadable, never returns []."""
    import shared_github_state
    return shared_github_state.open_issues(repo)


def _ready(repo: str) -> list[dict]:
    """The scanner's own selection and order (ticket_pipeline), fed from the shared state. Raises when unreadable."""
    import shared_github_state
    import ticket_pipeline as tp
    return tp._unclaimed_ready_tickets(repo, issues=shared_github_state.open_issues(repo), list_prs=shared_github_state.prs)


def _repos() -> list[str]:
    import project_profile as pp
    import ticket_pipeline as tp
    return list(dict.fromkeys([tp.REPO, *pp.dispatchable_repos()]))


def _machines(repo: str) -> list:
    import project_profile as pp
    import ticket_pipeline as tp
    return list(tp.MARVIN_MACHINES) if repo == tp.REPO else (pp.load_profile(repo) or {}).get("machines", [])


def current_queue(repos: list[str] | None = None, unreadable: dict | None = None) -> list[dict]:
    return build_queue(repos if repos is not None else _repos(), ready=_ready, machines=_machines, unreadable=unreadable)


def current(repos: list[str] | None = None) -> dict:
    """What the dashboard shows: the tickets running now, the queue behind them, and the projects that couldn't be read."""
    import running_tickets as rt
    unreadable: dict[str, str] = {}
    queue = current_queue(repos, unreadable)
    return {"running": running_tickets(rt.current(), _fetch_open), "queue": queue, "unreadable": unreadable}


def main() -> None:
    repos = _repos()
    out = current(repos)
    if repos and set(out["unreadable"]) >= set(repos):
        why = next(iter(out["unreadable"].values()), "")
        sys.exit(f"[ticket-queue] couldn't read any project's tickets, so the queue is unknown: {why[:200]}")
    print(json.dumps(out))


if __name__ == "__main__":
    gh_env.mark_background()  # this run's gh calls are background for the gate unless the caller chose (marvin#1463)
    main()
