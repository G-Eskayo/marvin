#!/usr/bin/env python3
"""North-star fit checks on a PR (marvin#276; glossary: north-star fit, fit checks).

A ticket states its north-star fit when it's created (what it reuses, why it's the simplest sufficient approach,
where it saves or spends tokens). At review time this module sets facts code can measure next to that claim,
each marked ✅ or ⚠️: whether a fit was stated, new source files, net lines added, whether tests changed with
the code, what the ticket's model runs cost, and (for a fix) whether it carries an outcome check. Only when something is flagged does a Judge (clean, no MARVIN
context) read the fit and the facts and say whether the flag is explained. "B always, C only when B flags."

    fit_check.py <owner/repo#N> <worktree> <pr-url>   # posts the report as a PR comment
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

MAX_NEW_SOURCE_FILES = 2      # composability: reuse before adding; every new file is a maintenance cost
MAX_NET_LINES = 400           # elegant sufficiency
MAX_TICKET_COST_USD = 3.0     # north star 1: tokens


def fit_section(body: str | None) -> str | None:
    m = re.search(r"^##\s*North-star fit\s*$([\s\S]*?)(?=^##\s|\Z)", body or "", re.I | re.M)
    text = m.group(1).strip() if m else ""
    return text or None


_FIX_TITLE = re.compile(r"^\s*fix(\(|:|\b)", re.I)


def outcome_check(body: str | None, title: str = "", labels: list[str] | None = None) -> dict | None:
    """Every fix gets an outcome check (decided 2026-10-26): a `bug` ticket, or a `fix:` title, must carry a Purpose
    metric or a Recurrence check (lib/purpose_metrics.py), so the daily outcome check later proves the fix held.
    A warning, not a block: hard-blocking is parked as outcome_check_block (config/parked.json, marvin#1252). A malformed one is flagged on any ticket.
    None when there is nothing to check (not a fix, and no outcome section)."""
    import purpose_metrics as pm
    labels = [l for l in (labels or []) if isinstance(l, str)]
    is_fix = pm.BUG_LABEL in labels or bool(_FIX_TITLE.match(title or ""))
    gap = pm.outcome_gap(body)
    if gap and gap.startswith("no outcome check"):
        return _check("Outcome check", False, f"a fix with {gap} (a warning, not a block)") if is_fix else None
    if gap:
        return _check("Outcome check", False, f"{gap} (a warning, not a block)")
    if not {pm.LABEL, pm.BUG_LABEL} & set(labels):
        return _check("Outcome check", False, f"valid, but the daily check only reads tickets labelled "
                                              f"`{pm.LABEL}` or `{pm.BUG_LABEL}`: add `{pm.LABEL}`")
    spec = pm.parse(body)
    return _check("Outcome check", True, f"{spec['measure']} on {spec['check_on'][:10]}")


def incident_record_check(body: str | None, labels: list[str] | None = None) -> dict | None:
    """Solved stays solved (lib/incident_ladder.py): a `bug` ticket with a Recurrence check should also carry
    '## Watch' (re-measured daily after its check date, with the `watch` label) and '## First aid' (registered steps
    MARVIN tries before reopening it). A suggestion, never a block. None when it doesn't apply."""
    import purpose_metrics as pm
    if pm.BUG_LABEL not in [l for l in (labels or []) if isinstance(l, str)] or pm._section(body, "Recurrence check") is None:
        return None
    text = body or ""
    missing = [h for h in ("Watch", "First aid") if not re.search(rf"^##\s*{h}\s*$", text, re.I | re.M)]
    if not missing:
        return _check("Incident record", True, "Watch and First aid sections present")
    return _check("Incident record", False, "a fix with a Recurrence check but no " + " or ".join(f"'## {h}'" for h in missing)
                  + ": add them so a regression is watched daily and first aid runs before it's reopened (a suggestion)")


def new_dependency_check(worktree: Path, base: str = "origin/main", body: str | None = None) -> dict | None:
    """If this PR adds a new outside dependency, check that the fit section names it.
    Returns None if no new dependency was added, or a check dict."""
    import ast

    def git(cmd: str) -> str:
        result = subprocess.run(["git", "-C", str(worktree), *cmd.split()],
                               capture_output=True, text=True, timeout=30, check=True)
        return result.stdout

    try:
        old_content = git(f"show {base}:lib/outside_dependencies.py")
        new_content = Path(worktree / "lib" / "outside_dependencies.py").read_text()
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError):
        return None

    def extract_id_label_map(content: str) -> dict[str, str]:
        try:
            tree = ast.parse(content)
            id_to_label = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        if isinstance(target, ast.Name) and target.id == "DEPENDENCIES":
                            if isinstance(node.value, ast.List):
                                for elt in node.value.elts:
                                    for field in ast.walk(elt):
                                        if isinstance(field, ast.Call) and isinstance(field.func, ast.Name):
                                            if field.func.id == "Dependency":
                                                dep_id = None
                                                dep_label = None
                                                for kw in field.keywords:
                                                    if kw.arg == "id" and isinstance(kw.value, ast.Constant):
                                                        dep_id = kw.value.value
                                                    elif kw.arg == "label" and isinstance(kw.value, ast.Constant):
                                                        dep_label = kw.value.value
                                                if dep_id and dep_label:
                                                    id_to_label[dep_id] = dep_label
            return id_to_label
        except (SyntaxError, AttributeError):
            return {}

    old_id_map = extract_id_label_map(old_content)
    new_id_map = extract_id_label_map(new_content)
    old_ids = set(old_id_map.keys())
    new_ids = set(new_id_map.keys())
    added = new_ids - old_ids

    if not added:
        return None

    fit = fit_section(body) if body else None
    fit_lower = (fit or "").lower()

    # Check if fit section names each new dependency by id or label (case-insensitive)
    names_all = True
    for dep_id in added:
        # Match by id (case-insensitive substring)
        match_found = dep_id.lower() in fit_lower
        if not match_found and dep_id in new_id_map:
            # Also check by label (case-insensitive word-boundary match)
            label_lower = new_id_map[dep_id].lower()
            match_found = bool(re.search(rf"\b{re.escape(label_lower)}\b", fit_lower, re.IGNORECASE))
        if not match_found:
            names_all = False
            break

    if names_all:
        return _check("New outside dependency", True, f"fit section names: {', '.join(sorted(added))}")
    return _check("New outside dependency", False, f"fit section doesn't name new dependency/dependencies: {', '.join(sorted(added))}")


def is_test(path: str) -> bool:
    name = Path(path).name
    return bool(re.search(r"(^|/)(tests?|Tests)/", path) or name.startswith("test_")
                or re.search(r"(\.test\.[jt]sx?|_test\.py|Tests\.swift)$", name))


def diff_facts(worktree: Path, base: str = "origin/main") -> dict:
    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True).stdout
    added = lines_removed = 0
    source = tests = 0
    for line in git("diff", "--numstat", f"{base}...HEAD").splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        a, r, path = parts
        added += int(a) if a.isdigit() else 0
        lines_removed += int(r) if r.isdigit() else 0
        if is_test(path):
            tests += 1
        else:
            source += 1
    new = [l.split("\t", 1)[1] for l in git("diff", "--name-status", "--diff-filter=A", f"{base}...HEAD").splitlines()
           if "\t" in l]
    return {"new_files": new, "new_source_files": [p for p in new if not is_test(p)], "lines_added": added,
            "lines_removed": lines_removed, "source_files_changed": source, "test_files_changed": tests}


def ticket_cost(ticket_ref: str, log: Path | None = None) -> float:
    import marvin_launcher
    log = log or marvin_launcher.LAUNCH_LOG
    total = 0.0
    for line in (log.read_text().splitlines() if log.exists() else []):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("ticket") == ticket_ref:
            total += rec.get("cost_usd") or 0.0
    return round(total, 2)


def _check(name: str, ok: bool, detail: str) -> dict:
    return {"name": name, "ok": ok, "detail": detail}


def run_checks(facts: dict, fit: str | None, cost_usd: float, outcome: dict | None = None,
               new_dep: dict | None = None, incident: dict | None = None) -> list[dict]:
    new_src = facts["new_source_files"]
    net = facts["lines_added"] - facts["lines_removed"]
    checks = [*([outcome] if outcome else []),
        _check("North-star fit stated", bool(fit), "on the ticket" if fit else "the ticket has no North-star fit section"),
        _check("Reuse before adding", len(new_src) <= MAX_NEW_SOURCE_FILES,
               f"{len(new_src)} new source file(s)" + (f": {', '.join(new_src[:5])}" if new_src else "")),
        _check("Simplest sufficient", net <= MAX_NET_LINES,
               f"+{facts['lines_added']} / -{facts['lines_removed']} lines (net {net:+d})"),
        _check("Tested", facts["source_files_changed"] == 0 or facts["test_files_changed"] > 0,
               f"{facts['test_files_changed']} test file(s) changed with {facts['source_files_changed']} source file(s)"),
        _check("Token cost", cost_usd <= MAX_TICKET_COST_USD, f"${cost_usd:.2f} of model runs for this ticket"),
    ]
    if incident is not None:
        checks.insert(1 if checks and checks[0]["name"] == "Outcome check" else 0, incident)
    if new_dep is not None:
        checks.append(new_dep)
    return checks


def render(checks: list[dict], verdict: str | None = None) -> str:
    rows = "\n".join(f"| {'✅' if c['ok'] else '⚠️'} | {c['name']} | {c['detail']} |" for c in checks)
    text = f"## North-star fit check\n\n| | Check | Fact |\n|---|---|---|\n{rows}\n"
    if verdict:
        text += f"\n**Judge** (clean, read the fit and the facts because something was flagged):\n\n{verdict}\n"
    return text


_RUBRIC = """You are a Judge reviewing one pull request against the north-star fit its ticket claimed.
The north stars: do the job at equal or higher quality for fewer tokens; reuse before adding; the simplest
sufficient approach; tests with the code. Some deterministic checks were flagged (⚠️). For each flag, say in one
line whether the fit or the facts explain it (an acceptable reason) or not (a real concern). End with one line:
VERDICT: fits | VERDICT: concern: <the main one>. Be grounded, not agreeable."""


def _default_judge(prompt: str) -> str:
    import marvin_launcher
    result = marvin_launcher.launch("judge", prompt, model="claude-haiku-4-5-20251001", tools="",
                                    permission_mode=None, timeout=180)
    return result.text.strip() if result.exit_code == 0 else f"(Judge didn't answer: {result.stderr[:200]})"


def judge_if_flagged(checks: list[dict], fit: str | None, facts: dict,
                     judge: Callable[[str], str] = _default_judge) -> str | None:
    flags = [c for c in checks if not c["ok"]]
    if not flags:
        return None
    prompt = (f"{_RUBRIC}\n\nCLAIMED FIT:\n{fit or '(none stated)'}\n\nFLAGGED:\n"
              + "\n".join(f"- {c['name']}: {c['detail']}" for c in flags)
              + f"\n\nFACTS:\n{json.dumps(facts, indent=1)}")
    return judge(prompt)


def report(ticket_ref: str, worktree: Path, body: str | None, base: str = "origin/main",
           judge: Callable[[str], str] = _default_judge, title: str = "", labels: list[str] | None = None) -> str:
    facts = diff_facts(worktree, base)
    fit = fit_section(body)
    checks = run_checks(facts, fit, ticket_cost(ticket_ref),
                        outcome=outcome_check(body, title, labels),
                        new_dep=new_dependency_check(worktree, base, body),
                        incident=incident_record_check(body, labels))
    return render(checks, judge_if_flagged(checks, fit, facts, judge=judge))


def _ticket(ticket_ref: str) -> dict:
    """The ticket's body, title and label names, in the one gh call the fit check always made."""
    repo, number = ticket_ref.rsplit("#", 1)
    out = subprocess.run(["gh", "issue", "view", number, "--repo", repo, "--json", "body,title,labels"],
                         capture_output=True, text=True, timeout=60)
    try:
        data = json.loads(out.stdout) if out.returncode == 0 else {}
    except json.JSONDecodeError:
        data = {}
    data = data if isinstance(data, dict) else {}
    return {"body": data.get("body") or "", "title": data.get("title") or "",
            "labels": [l.get("name") for l in data.get("labels") or [] if isinstance(l, dict)]}


def post(ticket_ref: str, worktree: Path, pr_url: str) -> None:
    t = _ticket(ticket_ref)
    text = report(ticket_ref, worktree, t["body"], title=t["title"], labels=t["labels"])
    subprocess.run(["gh", "pr", "comment", pr_url, "--body", text], capture_output=True, text=True, timeout=60)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit("usage: fit_check.py <owner/repo#N> <worktree> <pr-url>")
    post(sys.argv[1], Path(sys.argv[2]), sys.argv[3])
