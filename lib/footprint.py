#!/usr/bin/env python3
"""footprint.py — which files a ticket expects to change, which a PR changes, and whether two overlap (marvin#1677).

The foundation of PRD #1676 (stop conflicts at the source): planning chains sibling tickets that share files, and
pickup holds or stacks a ticket that overlaps open work. Both need this one answer.

    footprint.py ticket <n> [--repo owner/name]        # {"paths", "unknown", "refused"}
    footprint.py pr <n> [--repo owner/name]
    footprint.py overlap ticket:<n>|pr:<n> ticket:<n>|pr:<n> [--repo owner/name]

- A ticket's footprint is its `## Files` section (one path, folder/ or glob per line), plus the files its build's
  design doc names. No section, an empty one or only prose is **unknown**, never "touches nothing".
- A PR's footprint is its file list from PR data already fetched (`files`), else git against its base: renames count
  on both sides, deletions count.
- `overlap` leaves out the shared ignore list (config/footprint-ignore.json, also read by the merge gate's
  sharedFiles) and the project's own generated paths (generated_paths.rules_for).
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
IGNORE_FILE = HERE.parent / "config" / "footprint-ignore.json"
_EVERYTHING = {"*", "**", "**/*", "/", "./", "."}
_WILD = re.compile(r"[*?\[]")


@dataclass
class Footprint:
    paths: set[str] = field(default_factory=set)
    unknown: bool = False
    refused: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"paths": sorted(self.paths), "unknown": self.unknown, "refused": self.refused}


# ── the shared ignore list ──────────────────────────────────────────────────

def _ignore_patterns() -> list[str]:
    try:
        return list(json.loads(IGNORE_FILE.read_text()).get("patterns") or [])
    except (OSError, ValueError, AttributeError):
        return []


def _matches(path: str, pattern: str) -> bool:
    if pattern.endswith("/"):
        return path.startswith(pattern)
    if "/" not in pattern:
        return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern)
    return fnmatch.fnmatchcase(path, pattern)


def is_ignored(path: str, rules: list[dict] | None = None) -> bool:
    if any(_matches(path, p) for p in _ignore_patterns()):
        return True
    if rules:
        import generated_paths
        return generated_paths.is_generated(path, rules)
    return False


# ── reading paths ───────────────────────────────────────────────────────────

def _normalise(raw: str) -> tuple[str | None, str | None]:
    """(path, None), (None, refused raw) or (None, None) for a line that isn't a path."""
    raw = raw.strip()
    if not raw:
        return None, None
    tick = re.search(r"`([^`]+)`", raw)
    token = tick.group(1).strip() if tick else raw.split()[0]
    token = re.sub(r":\d+(-\d+)?$", "", token).strip(",;")
    if token in _EVERYTHING:
        return None, "*"
    if token.startswith(("/", "~")) or ".." in token.split("/"):
        return None, token
    while token.startswith("./"):
        token = token[2:]
    if not token or not re.fullmatch(r"[\w.\-/*?\[\]{} @+]+", token) or not re.search(r"[/.*]", token):
        return None, None
    if token in _EVERYTHING:
        return None, "*"
    return token, None


def files_section(body: str) -> str | None:
    m = re.search(r"^##\s+Files\b[^\n]*\n(.*?)(?=^#{1,2}\s|\Z)", body or "", re.S | re.M)
    return m.group(1) if m else None


def _paths_from_lines(text: str) -> tuple[set[str], list[str], bool]:
    paths, refused, everything = set(), [], False
    for line in text.splitlines():
        line = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", line)
        path, bad = _normalise(line)
        if bad == "*":
            everything = True
        elif bad:
            refused.append(bad)
        elif path:
            paths.add(path)
    return paths, refused, everything


def design_doc_paths(text: str) -> set[str]:
    """Repo paths a design doc names in backticks (`lib/x.py`, `lib/x.py:10-20`); dotted names and calls are not."""
    out = set()
    for tok in re.findall(r"`([^`\n]+)`", text or ""):
        path, _ = _normalise(f"`{tok}`")
        if path and "/" in path and not path.endswith(")") and re.search(r"\.\w+$|/$", path):
            out.add(path)
    return out


def ticket_footprint(body: str, design_doc: str | None = None) -> Footprint:
    section = files_section(body)
    paths, refused, everything = _paths_from_lines(section) if section is not None else (set(), [], False)
    paths |= design_doc_paths(design_doc) if design_doc else set()
    return Footprint(paths, unknown=everything or not paths, refused=refused)


def pr_footprint(pr: dict, clone: str | Path | None = None, base: str = "main") -> Footprint:
    files = pr.get("files")
    if isinstance(files, list):
        return Footprint({f["path"] if isinstance(f, dict) else str(f) for f in files
                          if (f.get("path") if isinstance(f, dict) else f)})
    if clone and pr.get("headRefName"):
        return git_footprint(clone, f"origin/{base}", f"origin/{pr['headRefName']}")
    return Footprint(unknown=True)


def git_footprint(clone: str | Path, base: str, head: str) -> Footprint:
    """The PR's own changes since it left base (three-dot): both sides of a rename, deletions included."""
    try:
        out = subprocess.run(["git", "diff", "--name-only", "--no-renames", f"{base}...{head}"], cwd=clone,
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return Footprint(unknown=True)
    if out.returncode != 0:
        return Footprint(unknown=True)
    return Footprint({p for p in out.stdout.splitlines() if p})


# ── overlap ─────────────────────────────────────────────────────────────────

def _prefix(pattern: str) -> str:
    m = _WILD.search(pattern)
    return pattern[:m.start()] if m else pattern


def _pair(a: str, b: str) -> str | None:
    """The shared path when a and b can name the same file, else None. Folders end in '/'."""
    if a == b:
        return a
    for x, y in ((a, b), (b, a)):
        if x.endswith("/") and not _WILD.search(x) and y.startswith(x):
            return y
        if _WILD.search(x) and not _WILD.search(y) and not y.endswith("/") and _matches(y, x):
            return y
    if _WILD.search(a) and _WILD.search(b):
        pa, pb = _prefix(a), _prefix(b)
        if pa.startswith(pb) or pb.startswith(pa):
            return min(a, b)
    if (a.endswith("/") and _WILD.search(b) and _prefix(b).startswith(a)) or \
       (b.endswith("/") and _WILD.search(a) and _prefix(a).startswith(b)):
        return min(a, b)
    return None


def overlap(a: Footprint, b: Footprint, rules: list[dict] | None = None) -> list[str]:
    keep = lambda paths: [p for p in paths if not is_ignored(p, rules)]  # noqa: E731
    shared = {s for x in keep(a.paths) for y in keep(b.paths) if (s := _pair(x, y))}
    return sorted(shared)


# ── chains: union-find over overlaps ───────────────────────────────────────

class _UnionFind:
    def __init__(self, items):
        self.parent = {item: item for item in items}
        self.rank = {item: 0 for item in items}

    def find(self, x):
        if self.parent[x] != x:
            self.parent[x] = self.find(self.parent[x])
        return self.parent[x]

    def union(self, x, y):
        px, py = self.find(x), self.find(y)
        if px == py:
            return
        if self.rank[px] < self.rank[py]:
            px, py = py, px
        self.parent[py] = px
        if self.rank[px] == self.rank[py]:
            self.rank[px] += 1

    def components(self) -> dict[str, set]:
        out = {}
        for item in self.parent:
            root = self.find(item)
            if root not in out:
                out[root] = set()
            out[root].add(item)
        return out


def _has_path_avoiding_cycle(graph: dict[str, set[str]], start: str, end: str, visited: set[str] | None = None) -> bool:
    """DFS to detect if end is reachable from start in the existing-blocker graph, avoiding revisiting nodes."""
    if visited is None:
        visited = set()
    if start in visited or start not in graph:
        return False
    if start == end:
        return True
    visited.add(start)
    for neighbor in graph[start]:
        if _has_path_avoiding_cycle(graph, neighbor, end, visited):
            return True
    return False


def compute_chains(tickets: dict[str, dict], existing: dict[str, set[int]] | None = None, rules: list[dict] | None = None) -> dict[str, list[tuple[int, int]]]:
    """Compute blocking edges (dependency chains) for sibling tickets that share files.

    Args:
        tickets: {str(ticket_key): {"repo": "owner/repo", "body": "...", "footprint": Footprint}}
        existing: {str(ticket_key): set(blocked_by_numbers)} from parse_blocked_by; used to avoid cycles
        rules: generated_paths rules for overlap detection

    Returns:
        {"proposed": [(dependent, blocker), ...], "existing": {ticket_key: list(blocker_numbers)}}
        Each proposed edge (d, b) means ticket d should be blocked by ticket b.
        Existing edges are listed for reference; proposed edges are only new, still-valid chains.
    """
    if not tickets:
        return {"proposed": [], "existing": {}}

    existing = existing or {}
    proposed = []
    proposed_edges: set[tuple[int, int]] = set()

    # Build union-find: tickets that have unknown footprints conservatively assume overlap
    all_tickets = list(tickets.keys())
    uf = _UnionFind(all_tickets)

    for i, t1_key in enumerate(all_tickets):
        for t2_key in all_tickets[i + 1:]:
            t1, t2 = tickets[t1_key], tickets[t2_key]
            fp1, fp2 = t1.get("footprint"), t2.get("footprint")

            # Exclude cross-repo pairs (same path in different repos doesn't chain them)
            repo1 = t1.get("repo", "")
            repo2 = t2.get("repo", "")
            if repo1 and repo2 and repo1 != repo2:
                continue

            # Unknown footprints conservatively overlap with everything
            if (not fp1 or fp1.unknown) or (not fp2 or fp2.unknown):
                uf.union(t1_key, t2_key)
                continue

            # Check actual overlap
            if overlap(fp1, fp2, rules):
                uf.union(t1_key, t2_key)

    # For each component, build a nearest-predecessor chain (not a star)
    components = uf.components()
    for component in components.values():
        if len(component) < 2:
            continue

        # Sort tickets by number within this component
        tickets_in_component = sorted(component, key=lambda k: int(k.split("#")[-1]))

        # Build existing-blocker graph keyed by full ticket key for cycle detection
        existing_graph: dict[str, set[str]] = {}
        for key, blockers in existing.items():
            existing_graph[key] = {f"{key.split('#')[0]}#{b}" for b in blockers}
        # Add proposed edges to the graph for this run's cycle detection
        for dep_num, blocker_num in proposed_edges:
            for ticket_key in tickets_in_component:
                repo = ticket_key.rsplit("#", 1)[0]
                if int(ticket_key.split("#")[-1]) == dep_num:
                    existing_graph.setdefault(ticket_key, set()).add(f"{repo}#{blocker_num}")

        # Chain: each ticket (except first) blocks on its predecessor in sorted order
        for i in range(1, len(tickets_in_component)):
            dependent_key = tickets_in_component[i]
            predecessor_key = tickets_in_component[i - 1]
            dep_num = int(dependent_key.split("#")[-1])
            pred_num = int(predecessor_key.split("#")[-1])

            # Avoid proposing an edge that would create a cycle
            if _has_path_avoiding_cycle(existing_graph, predecessor_key, dependent_key):
                continue

            # Avoid re-proposing edges that already exist
            if (dep_num, pred_num) in proposed_edges or pred_num in existing.get(dependent_key, set()):
                continue

            proposed.append((dep_num, pred_num))
            proposed_edges.add((dep_num, pred_num))

    # Convert sets in existing to sorted lists for JSON serialization
    existing_serializable = {k: sorted(v) for k, v in existing.items()}
    return {"proposed": proposed, "existing": existing_serializable}


# ── CLI ─────────────────────────────────────────────────────────────────────

def _gh(*args: str) -> str:
    gh = str(Path.home() / ".agents" / "bin" / "gh")
    out = subprocess.run([gh, *args], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        raise SystemExit(f"gh {' '.join(args[:3])} failed: {out.stderr.strip()[:200]}")
    return out.stdout


def _issue_body(repo: str, n: int) -> str:
    return _gh("issue", "view", str(n), "-R", repo, "--json", "body", "-q", ".body")


def _pr_files(repo: str, n: int) -> list[str]:
    return [line for line in _gh("pr", "view", str(n), "-R", repo, "--json", "files", "-q", ".files[].path").splitlines()
            if line]


def _resolve(ref: str, repo: str) -> Footprint:
    m = re.fullmatch(r"(ticket|pr):(\d+)", ref)
    if not m:
        raise SystemExit(f"not a ref: {ref!r} (use ticket:<n> or pr:<n>)")
    kind, n = m.group(1), int(m.group(2))
    return ticket_footprint(_issue_body(repo, n)) if kind == "ticket" else Footprint(set(_pr_files(repo, n)))


def _list_open_issues(repo: str) -> list[dict]:
    """Fetch all open issues with full body, labels, and state."""
    out = _gh("issue", "list", "-R", repo, "--json", "number,title,body,labels,state", "-L", "9999")
    return json.loads(out)


def _has_parent_ref(body: str, prd_number: int) -> bool:
    """Check if body has a '## Parent' section referencing prd_number."""
    m = re.search(r"^##\s+Parent\b[^\n]*\n(.*?)(?=^#{1,2}\s|\Z)", body or "", re.S | re.M)
    if not m:
        return False
    section = m.group(1)
    return bool(re.search(rf"\b#?{re.escape(str(prd_number))}\b", section))


def _claimed_or_pr_referenced(issue: dict, repo: str, pr_refs_cache: dict[int, bool] | None = None) -> bool:
    """True if issue is claimed or referenced by an open PR.

    Args:
        issue: issue dict from gh issue list
        repo: "owner/repo"
        pr_refs_cache: dict[issue_number, is_referenced] to avoid N PR list fetches
    """
    # Check if claimed
    labels = issue.get("labels", [])
    for label in labels:
        label_name = label.get("name", "") if isinstance(label, dict) else str(label)
        if label_name.startswith("claimed:"):
            return True

    # Check if referenced by an open PR (using cache to avoid N fetches)
    if pr_refs_cache is not None:
        return pr_refs_cache.get(issue.get("number"), False)

    return False


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="footprint.py", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("ticket", "pr"):
        s = sub.add_parser(name)
        s.add_argument("number", type=int)
        s.add_argument("--repo", default=None)
    o = sub.add_parser("overlap")
    o.add_argument("a")
    o.add_argument("b")
    o.add_argument("--repo", default=None)
    plan = sub.add_parser("plan")
    plan.add_argument("--prd", type=int, default=None)
    plan.add_argument("--apply", action="store_true")
    plan.add_argument("--repo", default=None)
    args = p.parse_args(argv)
    if not args.repo:
        import instance
        args.repo = instance.engine_repo()

    if args.cmd == "plan":
        import generated_paths
        try:
            rules = generated_paths.rules_for(args.repo)
        except Exception:  # noqa: BLE001
            rules = []

        if args.prd:
            # Scan mode: fetch open issues, filter by parent reference
            issues = _list_open_issues(args.repo)

            # Build PR refs cache once to avoid N fetches
            pr_refs_cache = {}
            try:
                import pr_ticket_check
                prs_json = _gh("pr", "list", "-R", args.repo, "--json", "body", "-L", "9999")
                for pr in json.loads(prs_json):
                    refs = pr_ticket_check.ticket_refs(pr.get("body"), args.repo)
                    for _, n, _ in refs:
                        pr_refs_cache[n] = True
            except Exception:  # noqa: BLE001
                pass

            candidates = []
            for issue in issues:
                if issue.get("state", "").upper() != "OPEN":
                    continue
                if not _has_parent_ref(issue.get("body", ""), args.prd):
                    continue
                if _claimed_or_pr_referenced(issue, args.repo, pr_refs_cache):
                    continue
                candidates.append(issue)

            # Build tickets dict with footprints and existing blockers
            import ticket_policy
            tickets_dict = {}
            existing_blockers = {}
            footprints = {}
            for issue in candidates:
                ticket_key = f"{args.repo}#{issue['number']}"
                fp = ticket_footprint(issue.get("body", ""))
                tickets_dict[ticket_key] = {
                    "repo": args.repo,
                    "body": issue.get("body", ""),
                    "footprint": fp
                }
                existing_blockers[ticket_key] = ticket_policy.parse_blocked_by(issue.get("body", ""))
                footprints[str(issue['number'])] = fp.as_dict()

            # Compute chains
            chains = compute_chains(tickets_dict, existing_blockers, rules)

            if args.apply:
                # Apply mode: write proposed edges to tickets
                for dep_num, blocker_num in chains["proposed"]:
                    _apply_blocker(args.repo, dep_num, blocker_num)
                print(json.dumps({"applied": len(chains["proposed"])}))
            else:
                # Proposal mode: print proposed edges in the same format as draft mode
                chains_list = []
                for issue in candidates:
                    issue_num = issue['number']
                    blocked_by = []
                    for dep_num, blocker_num in chains["proposed"]:
                        if dep_num == issue_num:
                            blocked_by.append(blocker_num)
                    chains_list.append({"id": str(issue_num), "blocked_by": blocked_by})
                print(json.dumps({"footprints": footprints, "chains": chains_list}))
        else:
            # Draft mode: read from stdin
            draft = json.loads(sys.stdin.read())
            tickets_dict = {}
            footprints = {}
            for ticket_data in draft.get("tickets", []):
                ticket_id = ticket_data.get("id", ticket_data.get("number"))
                ticket_key = f"{ticket_data.get('repo', args.repo)}#{ticket_data['number']}"
                fp = ticket_footprint(ticket_data.get("body", ""))
                tickets_dict[ticket_key] = {
                    "repo": ticket_data.get("repo", args.repo),
                    "body": ticket_data.get("body", ""),
                    "footprint": fp
                }
                footprints[str(ticket_id)] = fp.as_dict()

            result = compute_chains(tickets_dict, {}, rules)
            # Convert proposed edges to chains format with id and blocked_by lists
            chains = []
            for ticket_data in draft.get("tickets", []):
                ticket_id = ticket_data.get("id", ticket_data.get("number"))
                ticket_num = ticket_data.get("number")
                blocked_by = []
                for dep_num, blocker_num in result["proposed"]:
                    if dep_num == ticket_num:
                        blocked_by.append(blocker_num)
                chains.append({"id": str(ticket_id), "blocked_by": blocked_by})

            print(json.dumps({"footprints": footprints, "chains": chains}))
    elif args.cmd == "overlap":
        a, b = _resolve(args.a, args.repo), _resolve(args.b, args.repo)
        import generated_paths
        try:
            rules = generated_paths.rules_for(args.repo)
        except Exception:  # noqa: BLE001 -- the project profile is a nicety here; the shared list still applies
            rules = []
        print(json.dumps({"a": a.as_dict(), "b": b.as_dict(), "overlap": overlap(a, b, rules)}))
    else:
        f = _resolve(f"{args.cmd}:{args.number}", args.repo)
        print(json.dumps(f.as_dict()))


def _apply_blocker(repo: str, dependent: int, blocker: int) -> None:
    """Add blocker to dependent's '## Blocked by' section, idempotent."""
    body = _issue_body(repo, dependent)

    # Parse existing blocked-by
    import ticket_policy
    existing_blockers = ticket_policy.parse_blocked_by(body)
    if blocker in existing_blockers:
        return  # Already blocked

    # Find or create "## Blocked by" section
    m = re.search(r"^(##\s+Blocked by\b[^\n]*\n)(.*?)(?=^#{1,2}\s|\Z)", body, re.S | re.M)
    if m:
        # Section exists: add to it
        section_start = m.start(1)
        section_end = m.end(2)
        prefix = body[:section_start + len(m.group(1))]
        old_items = m.group(2).rstrip()
        suffix = body[section_end:]

        # Replace the template text "None - can start immediately" with the first blocker
        if old_items.strip() in ("None", "None - can start immediately"):
            new_items = f"- #{blocker}"
        else:
            new_items = old_items + f"\n- #{blocker}"

        new_body = prefix + new_items + "\n" + suffix
    else:
        # Section doesn't exist: create it after "## Docs" or "## Acceptance criteria"
        for heading in ("## Docs\n", "## Acceptance criteria\n"):
            idx = body.rfind(heading)
            if idx >= 0:
                # Insert before this heading
                insertion_point = idx
                new_body = body[:insertion_point] + f"## Blocked by\n- #{blocker}\n\n" + body[insertion_point:]
                break
        else:
            # No common heading: append at end
            new_body = body.rstrip() + f"\n\n## Blocked by\n- #{blocker}\n"

    # Update the issue via gh issue edit, passing body on stdin
    _gh_issue_edit_body(repo, dependent, new_body)


def _gh_issue_edit_body(repo: str, number: int, body: str) -> None:
    """Update an issue's body using gh issue edit."""
    gh = str(Path.home() / ".agents" / "bin" / "gh")
    proc = subprocess.run([gh, "issue", "edit", str(number), "-R", repo, "--body-file", "-"],
                         input=body, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise SystemExit(f"gh issue edit {number} failed: {proc.stderr.strip()[:200]}")


if __name__ == "__main__":
    main()
