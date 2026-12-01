"""The ticket scanner's queue, for the dashboard's Activity tab ("Next up", ADR 0053).

Built from ticket_pipeline's own `_unclaimed_ready_tickets` and `_order_key`, so what the strip shows is what the
scanner will dispatch, in that order. Each ticket appears once (deduplicated by (repo, number)). `python ticket_queue.py` prints the rows as JSON.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


def _priority(issue: dict):
    import ticket_policy
    rank = ticket_policy.priority_rank(issue)
    return None if rank is None else f"p{rank}"


def build_queue(repos, ready, machines, eta_fn=None) -> list[dict]:
    """Every project's ready tickets merged into one list in dispatch order. `ready(repo)` and `machines(repo)` are
    injected so the order logic is testable without GitHub; a project that cannot be read is skipped, not fatal.
    Each (repo, ticket_number) pair appears at most once, keeping the first occurrence. eta_fn(repo, number) can be
    provided to attach ETA data."""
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
    out = []
    for i, (repo, t) in enumerate(deduped, 1):
        row = {"position": i, "repo": repo, "project": repo.split("/")[-1], "number": t["number"], "title": t["title"],
               "priority": _priority(t), "score": t.get("_score", 0.0), "machines": list(machines(repo)),
               "createdAt": t["createdAt"]}
        if eta_fn:
            try:
                row["eta"] = eta_fn(repo, t["number"])
            except Exception:
                pass
        out.append(row)
    return out


def running_tickets(processes, fetch, eta_fn=None, model: dict | None = None) -> list[dict]:
    """The tickets being worked on now (live run_ticket processes, see running_tickets.py), each with its title from
    `fetch(repo)` (that project's open issues, injected for tests). A claim label is NOT used: it outlives the run.
    eta_fn(repo, number) can be provided to attach ETA data. model dict reduces ETA lookups."""
    import eta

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
        row = {"repo": repo, "project": repo.split("/")[-1], "number": p["number"],
               "title": titles[repo].get(p["number"], f"#{p['number']}"), "machine": p["machine"]}
        if eta_fn:
            try:
                # For running tickets, use _eta_running (remaining time), not queue_eta (queue position).
                row["eta"] = eta._eta_running(repo, p["number"], model)
            except Exception:
                pass
        out.append(row)
    return out


def _fetch_open(repo: str) -> list[dict]:
    import subprocess
    p = subprocess.run(["gh", "issue", "list", "--repo", repo, "--state", "open", "--limit", "200", "--json", "number,title,labels"],
                       capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[:200])
    return json.loads(p.stdout)


def current_queue() -> list[dict]:
    import eta
    import project_profile as pp
    import ticket_pipeline as tp
    repos = list(dict.fromkeys([tp.REPO, *pp.dispatchable_repos()]))
    # Build queue WITHOUT eta_fn to avoid circular call (queue_eta rebuilds queue for each row).
    queue = build_queue(
        repos,
        ready=lambda r: tp._unclaimed_ready_tickets(r),
        machines=lambda r: list(tp.MARVIN_MACHINES) if r == tp.REPO else pp.load_profile(r).get("machines", []),
        eta_fn=None)
    # Attach ETAs with the full queue context (no recursion).
    _attach_etas(queue)
    return queue


def _attach_etas(queue: list[dict]) -> None:
    """Attach ETA to each queued row using the full queue context (avoid recursion)."""
    import eta
    import eta_model

    # Load model once.
    model_path = eta_model.MODEL_PATH
    model = {}
    if model_path.exists():
        try:
            model_data = json.loads(model_path.read_text())
            model = model_data.get("model", {})
        except (OSError, json.JSONDecodeError):
            pass

    # Attach ETA to each row using queue context.
    for item in queue:
        try:
            item["eta"] = eta.queue_eta(item["repo"], item["number"], queue=queue, model=model)
        except Exception:
            pass  # If ETA calc fails, leave eta missing


def current() -> dict:
    """What the dashboard shows: the tickets running now and the queue behind them."""
    import eta_model
    import running_tickets as rt

    # Load model once for both running and queued tickets.
    model_path = eta_model.MODEL_PATH
    model = {}
    if model_path.exists():
        try:
            model_data = json.loads(model_path.read_text())
            model = model_data.get("model", {})
        except (OSError, json.JSONDecodeError):
            pass

    return {
        "running": running_tickets(rt.current(), _fetch_open, eta_fn=True, model=model),
        "queue": current_queue()
    }


if __name__ == "__main__":
    print(json.dumps(current()))
