"""Does work for a ticket already exist? Deterministic, checked BEFORE the pipeline claims it.

Labels are what people and agents *said*; git is what happened. A ticket can sit `ready-for-agent`
long after a commit, an open PR, a pipeline branch or a rescue ref exists for it. Dispatching it
anyway burns a model run to rediscover (or duplicate) that work. `evidence_for` is pure over facts
gathered once per repo by `gather`; `verdict` folds the evidence into one of:

  in-flight   an open PR, pipeline branch or rescue ref exists  -> never dispatch; a human reviews it
  looks-done  commits on the base branch mention it, or a merged PR claims it -> never dispatch; a human closes it
  clear       nothing found                                     -> safe to dispatch

The same evidence feeds the Activity boards (dashboard/electron/main/board.js) so cards show it.
"""
from __future__ import annotations

import json
import re
import subprocess

TIMEOUT = 60


def _mentions(text: str, n: int) -> bool:
    return bool(re.search(rf"#{n}(?!\d)", text or ""))


# A merged PR is done-evidence only when it says it did the work. A bare mention ("Implemented by
# #9", "Follow-on filed: #68") points forward, and a design PR full of those blocked the very
# tickets it unblocked (clarity-captions PR #70).
_WORK = r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?|references|implements|addresses)"


def _claims(text: str, n: int) -> bool:
    return bool(re.search(rf"\b{_WORK}\b\s*:?\s*#{n}(?!\d)", text or "", re.I))


def _commit_claims(subject: str, n: int) -> bool:
    """A commit is done-evidence when its subject says it did the ticket: a work verb (closes/fixes/implements #n),
    "Implement ... #n", or the repo's trailing "(#n)" / "(#n, #m; ADR ...)". A subject that only lists it ("tickets
    #259-#263 for the rest", "revisit #213") is not: #213 and #259 sat undispatched behind such commits (2026-10-09)."""
    s = subject or ""
    if re.match(r"^(docs|plan|chore)\b", s, re.I) and not _claims(s, n):
        return False  # a docs/plan commit naming an open ticket wrote about it; it didn't build it (#213)
    if _claims(s, n) or re.match(rf"^Implement\b.*#{n}(?!\d)", s):
        return True
    tail = re.search(r"\(([^()]*)\)\s*$", s)
    return bool(tail and re.search(rf"(?:^|[\s,;])#{n}(?![\d-])", tail.group(1)))


def _named(ref: str, n: int) -> bool:
    return bool(re.search(rf"[/-]{n}(?![\d])", ref))


def _pipeline_branch(repo: str | None, n: int) -> str | None:
    """The branch the pipeline builds ticket n on (sandbox_orchestration._branch_for), or None without a repo."""
    return f"pipeline/{repo.lower()}#{n}" if repo else None


def shipped_by(n: int, facts: dict | None) -> dict | None:
    """{number, mergedAt} of a merged PR on ticket n's own pipeline branch, or None (marvin#1702). That branch builds
    the whole ticket by construction, so its merge ships the ticket even when the body still says "Part of" (a
    review-held draft finished by hand). A hand-made branch saying "Part of" is partial work and never counts."""
    branch = _pipeline_branch((facts or {}).get("repo"), n)
    for pr in (facts or {}).get("merged", []) if branch else []:
        if isinstance(pr, dict) and pr.get("headRefName") == branch:
            return {"number": pr.get("number"), "mergedAt": pr.get("mergedAt")}
    return None


# A person's call stays a person's: held/pinned tickets, and a regression the incident ladder reopened on purpose.
_LEAVE_OPEN = {"held", "pinned", "regression"}


def shipped_tickets(issues: list[dict], facts: dict | None) -> list[tuple[int, int]]:
    """(ticket, PR) for open tickets that shipped from their pipeline branch and should be closed. A ticket closed again
    after that merge and reopened (closedAt at or after mergedAt) was reopened by a person on purpose: left open."""
    if not facts:
        return []
    out = []
    for i in issues or []:
        n = i.get("number")
        names = {l.get("name") for l in i.get("labels") or [] if isinstance(l, dict)}
        if not isinstance(n, int) or names & _LEAVE_OPEN:
            continue
        pr = shipped_by(n, facts)
        if not pr:
            continue
        closed, merged = i.get("closedAt") or "", pr.get("mergedAt") or ""
        if closed and (not merged or closed >= merged):     # ISO-8601 UTC strings compare in time order
            continue
        out.append((n, pr["number"]))
    return out


def evidence_for(n: int, facts: dict) -> list[dict]:
    ev: list[dict] = []
    for pr in facts.get("prs", []):
        if _mentions(pr.get("body"), n) or _named(pr.get("headRefName", ""), n):
            ev.append({"kind": "open-pr", "ref": f"PR #{pr['number']}", "detail": "open pull request", "branch": pr.get("headRefName")})
    for b in facts.get("branches", []):
        if _named(b, n):
            ev.append({"kind": "branch", "ref": b, "detail": "pipeline branch exists"})
    for r in facts.get("rescue", []):
        if _named(r.rsplit("/", 1)[0], n):
            ev.append({"kind": "rescue-ref", "ref": r, "detail": "a prior run's work was preserved"})
    for pr in facts.get("merged", []):
        if (_claims(pr.get("body"), n) or _named(pr.get("headRefName", ""), n)
                or pr.get("headRefName") == _pipeline_branch(facts.get("repo"), n)):
            ev.append({"kind": "merged-pr", "ref": f"PR #{pr['number']}", "detail": "merged pull request"})
    for sha, subject in facts.get("commits", []):
        if _commit_claims(subject, n) and not re.search(r"\brevert", subject, re.I):
            ev.append({"kind": "commit", "ref": sha, "detail": subject})
    return ev


def verdict(evidence: list[dict]) -> str:
    kinds = {e["kind"] for e in evidence}
    if kinds & {"open-pr", "branch", "rescue-ref"}:
        return "in-flight"
    return "looks-done" if kinds & {"commit", "merged-pr"} else "clear"


def _sh(args, cwd=None) -> str:
    p = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT)
    return p.stdout if p.returncode == 0 else ""


def gather(repo: str, clone: str | None, base: str = "origin/main", list_prs=None) -> dict | None:
    """Facts for one repo, or None when they can't be read (callers then fall back to dispatching
    as before rather than stalling the whole pipeline on a gh/git hiccup). `list_prs(repo, state)` answers the two PR
    lists instead of gh (the queue and the rework checker pass shared_github_state.prs, marvin#1499); it raises when it
    can't, which reads the same as a failed gh call."""
    if list_prs is not None:
        try:
            open_prs = list_prs(repo, "open")
        except Exception:  # noqa: BLE001
            return None
        try:
            merged = list_prs(repo, "merged")
        except Exception:  # noqa: BLE001
            merged = []
    else:
        prs_raw = _sh(["gh", "pr", "list", "-R", repo, "--state", "open", "--limit", "200",
                       "--json", "number,body,headRefName"])
        if not prs_raw:
            return None
        merged_raw = _sh(["gh", "pr", "list", "-R", repo, "--state", "merged", "--limit", "200",
                          "--json", "number,body,headRefName,mergedAt"])
        open_prs, merged = json.loads(prs_raw), json.loads(merged_raw or "[]")
    facts: dict = {"repo": repo, "prs": open_prs, "merged": merged, "branches": [], "rescue": [], "commits": []}
    if clone:
        subprocess.run(["git", "fetch", "-q", "origin"], cwd=clone, capture_output=True, timeout=TIMEOUT)
        facts["branches"] = [b.strip() for b in _sh(["git", "branch", "-r", "--list", "origin/pipeline/*"], clone).splitlines()]
        facts["rescue"] = [l.split("\t")[1] for l in _sh(["git", "ls-remote", "origin", "refs/rescue/*"], clone).splitlines() if "\t" in l]
        facts["commits"] = [tuple(l.split(" ", 1)) for l in _sh(["git", "log", base, "--format=%h %s", "-n", "2000"], clone).splitlines() if " " in l]
    return facts


def report(numbers, facts: dict) -> dict:
    """{"<n>": {"verdict", "evidence"}} for the tickets that have any; what the dashboard reads."""
    out = {}
    for n in numbers:
        ev = evidence_for(n, facts)
        if ev:
            out[str(n)] = {"verdict": verdict(ev), "evidence": ev[:4]}
    return out


if __name__ == "__main__":  # python3 ticket_evidence.py report <owner/repo>  -> JSON on stdout
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import ticket_pipeline as tp
    if len(sys.argv) != 3 or sys.argv[1] != "report":
        sys.exit("usage: ticket_evidence.py report <owner/repo>")
    repo = sys.argv[2]
    facts = tp._evidence_facts(repo)
    nums = [i["number"] for i in json.loads(_sh(["gh", "issue", "list", "--repo", repo, "--state", "open",
                                                  "--limit", "1000", "--json", "number"]) or "[]")]
    print(json.dumps(report(nums, facts) if facts else {}))
