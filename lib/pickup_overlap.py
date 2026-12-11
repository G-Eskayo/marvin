#!/usr/bin/env python3
"""Pickup hold: a ready-for-agent ticket overlaps open work (PRD #1676, marvin#1677).

Prevents two tickets from converging on the same files: a ready ticket is held until
the overlapping open PR merges or the overlapping claimed ticket completes. Planned
tickets already prevent this (planning chains siblings), but pickup covers work in flight.

    pickup_overlap.py holds <ready-ticket#> <repo> [--repo owner/repo] [--verbose]
    report(repo)   CLI entry point for the dashboard (like ticket_evidence.py report)
    holds(ready, issues, facts, repo, clone, rules)   called by ticket_pipeline._unclaimed_ready_tickets
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

TIMEOUT = 60


def _branch_for(ticket_ref: str) -> str:
    """The git branch name for a ticket (matches sandbox_orchestration._branch_for)."""
    repo = ticket_ref.split("#")[0] if "#" in ticket_ref else ticket_ref
    n = ticket_ref.split("#")[1] if "#" in ticket_ref else ticket_ref
    return f"pipeline/{repo.lower()}#{n}".replace(":", "_").replace("/", "_")


def _gh(*args: str) -> str:
    """Run gh via the gate."""
    gh = str(Path.home() / ".agents" / "bin" / "gh")
    out = subprocess.run([gh, *args], capture_output=True, text=True, timeout=TIMEOUT)
    if out.returncode != 0:
        raise SystemExit(f"gh {' '.join(args[:3])} failed: {out.stderr.strip()[:200]}")
    return out.stdout


def holds(ready: list[dict], issues: list[dict] | None, facts: dict | None, repo: str,
          clone: str | None, rules: list[dict] | None = None) -> dict[int, dict]:
    """Per ready ticket not labelled main-red/owner-decisions: {number: {heldBy: {...}}} if it overlaps open work.

    facts is None → {} + logged reason. Returns {number: {heldBy}} for overlap-held tickets; non-held ready tickets
    are not included."""
    import footprint
    if facts is None:
        return {}
    out = {}
    if not ready:
        return out
    try:
        for ticket in ready:
            n = ticket.get("number")
            if not isinstance(n, int):
                continue
            try:
                fp_ticket = footprint.ticket_footprint(ticket.get("body", ""))
                if fp_ticket.unknown:
                    out[n] = {"heldBy": {"kind": "unknown-footprint"}}
                    continue
            except Exception:
                out[n] = {"heldBy": {"kind": "unknown-footprint"}}
                continue
            held = _check_overlap(n, fp_ticket, issues, facts, repo, clone, rules)
            if held:
                out[n] = {"heldBy": held}
    except Exception:
        pass
    return out


def _check_overlap(ticket_n: int, ticket_fp: object, issues: list[dict] | None, facts: dict,
                   repo: str, clone: str | None, rules: list[dict] | None = None) -> dict | None:
    """The first (lowest-numbered) overlapping open PR or claimed ticket, or None."""
    import footprint
    pr_overlaps = []
    for pr in (facts.get("prs") or []):
        if not isinstance(pr, dict):
            continue
        try:
            pr_fp = footprint.pr_footprint(pr, clone=clone)
            overlap_files = footprint.overlap(ticket_fp, pr_fp, rules)
            if overlap_files:
                pr_overlaps.append({
                    "kind": "open-pr",
                    "number": pr.get("number"),
                    "files": overlap_files[:3]
                })
        except Exception:
            pass
    claimed_overlaps = []
    branches_in_facts = {b.split("#", 1)[1] if "#" in b else b
                         for b in (facts.get("branches") or []) if isinstance(b, str)}
    if issues:
        import ticket_pipeline as tp
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            issue_n = issue.get("number")
            if not isinstance(issue_n, int) or issue_n == ticket_n:
                continue
            labels = {l.get("name") for l in issue.get("labels", []) if isinstance(l, dict)}
            if not any(l.startswith("claimed:") for l in labels):
                continue
            if str(issue_n) not in branches_in_facts:
                continue
            try:
                branch = f"origin/pipeline/{repo.lower()}#{issue_n}"
                claimed_fp = footprint.git_footprint(clone or "", "origin/main", branch)
                overlap_files = footprint.overlap(ticket_fp, claimed_fp, rules)
                if overlap_files:
                    claimed_overlaps.append({
                        "kind": "claimed-ticket",
                        "number": issue_n,
                        "files": overlap_files[:3]
                    })
            except Exception:
                pass
    held = pr_overlaps + claimed_overlaps
    if not held:
        return None
    held.sort(key=lambda x: x.get("number", 999_999))
    return held[0]


def report(repo: str) -> dict:
    """What the dashboard reads: {number: {heldBy}} for overlap-held tickets."""
    import ticket_pipeline as tp
    issues = tp._open_issues(repo)
    if not issues:
        return {}
    ready = [i for i in issues if _is_ready_for_overlap_check(i)]
    if not ready:
        return {}
    facts = tp._evidence_facts(repo)
    if not facts:
        return {}
    clone = tp._clone_for(repo)
    try:
        import generated_paths
        rules = generated_paths.rules_for(repo)
    except Exception:
        rules = None
    return holds(ready, issues, facts, repo, clone, rules)


def _is_ready_for_overlap_check(issue: dict) -> bool:
    """A ticket ready for agent and not held by other causes."""
    import ticket_policy as tp_policy
    names = set(tp_policy.label_names(issue))
    HOLD_LABELS = frozenset({"pinned", "hold", "held"})
    return ("ready-for-agent" in names and not names & HOLD_LABELS
            and not tp_policy.needs_person(names)
            and not any(n.startswith("claimed:") for n in names))


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="pickup_overlap.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("holds")
    s.add_argument("ticket", type=int)
    s.add_argument("repo_hint", nargs="?", default=None)
    s.add_argument("--repo", default=None)
    s.add_argument("--verbose", action="store_true")
    r = sub.add_parser("report")
    r.add_argument("repo")
    args = p.parse_args(argv)
    if args.cmd == "report":
        result = report(args.repo)
        print(json.dumps(result))
    elif args.cmd == "holds":
        import ticket_pipeline as tp
        repo = args.repo or args.repo_hint or tp.REPO
        issues = tp._open_issues(repo)
        if not issues:
            print(json.dumps({"number": args.ticket, "heldBy": None}))
            return
        ticket = next((i for i in issues if i.get("number") == args.ticket), None)
        if not ticket:
            print(json.dumps({"number": args.ticket, "heldBy": None}))
            return
        facts = tp._evidence_facts(repo)
        if not facts:
            print(json.dumps({"number": args.ticket, "heldBy": None}))
            return
        clone = tp._clone_for(repo)
        try:
            import generated_paths
            rules = generated_paths.rules_for(repo)
        except Exception:
            rules = None
        held = holds([ticket], issues, facts, repo, clone, rules)
        result = held.get(args.ticket, {})
        if args.verbose and "heldBy" in result:
            print(f"Ticket #{args.ticket} held: {result['heldBy']}", file=sys.stderr)
        print(json.dumps({"number": args.ticket, "heldBy": result.get("heldBy")}))


if __name__ == "__main__":
    main()
