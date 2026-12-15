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


# ── connected-component chaining for planning ───────────────────────────────

def chain_edges(footprints: list[Footprint], existing: dict[int, set[int]] | None = None,
                rules: list[dict] | None = None) -> list[tuple[int, int]]:
    """Plan-order blocking edges via connected components on file overlap.

    Returns (blocked_idx, blocker_idx) pairs. Each known-footprint overlapping cluster forms
    one linear chain (index k+1 blocked by k). Unknown-footprint slices are chained after
    every component's tail. Existing edges guard against cycles.
    """
    if not footprints:
        return []

    existing = existing or {}

    # Build adjacency among known footprints: i < j and they overlap
    class UnionFind:
        def __init__(self, n):
            self.parent = list(range(n))

        def find(self, x):
            if self.parent[x] != x:
                self.parent[x] = self.find(self.parent[x])
            return self.parent[x]

        def union(self, x, y):
            px, py = self.find(x), self.find(y)
            if px != py:
                self.parent[px] = py

    n = len(footprints)
    uf = UnionFind(n)
    known_indices = []

    # Find all known footprints
    for i, fp_i in enumerate(footprints):
        if not fp_i.unknown:
            known_indices.append(i)

    # Union overlapping pairs (only among known footprints)
    for i, idx_i in enumerate(known_indices):
        for idx_j in known_indices[i+1:]:
            if overlap(footprints[idx_i], footprints[idx_j], rules):
                uf.union(idx_i, idx_j)

    # Group indices by component
    components: dict[int, list[int]] = {}
    for idx in known_indices:
        root = uf.find(idx)
        if root not in components:
            components[root] = []
        components[root].append(idx)

    # Sort each component by plan order and emit linear chains
    edges: list[tuple[int, int]] = []
    component_tails: list[int] = []

    for component_indices in components.values():
        component_indices.sort()  # Already sorted by plan order (indices)
        component_tails.append(component_indices[-1])  # Tail of this component
        # Emit linear chain: each index blocked by its predecessor
        for i in range(1, len(component_indices)):
            edges.append((component_indices[i], component_indices[i-1]))

    # Chain unknowns after every component tail
    unknown_indices = [i for i in range(n) if footprints[i].unknown]
    for unknown_idx in unknown_indices:
        for tail_idx in component_tails:
            edges.append((unknown_idx, tail_idx))

    # Guard against cycles: check reachability in existing + accepted edges
    def reachable(src: int, dst: int, existing_edges: dict[int, set[int]], accepted: list[tuple[int, int]]) -> bool:
        """Is dst reachable from src via the blocked-by graph?
        existing_edges[idx] = {blockers}: idx is blocked by these indices.
        A path from src to dst means: src -> (blocked by) -> ... -> dst.
        """
        visited = set()
        stack = [src]
        # Build reverse adjacency: if idx is blocked by blocker, then blocker -> idx
        reverse_adj: dict[int, set[int]] = {i: set() for i in range(n)}
        for idx, blockers in existing_edges.items():
            for blocker in blockers:
                reverse_adj[blocker].add(idx)
        # Also add accepted edges (b, k) means b is blocked by k, so k -> b
        for b, k in accepted:
            reverse_adj[k].add(b)

        while stack:
            node = stack.pop()
            if node == dst:
                return True
            if node in visited:
                continue
            visited.add(node)
            stack.extend(reverse_adj.get(node, []))
        return False

    # Filter out edges that would create cycles or already exist
    filtered_edges = []
    for b, k in edges:
        # Skip if edge already exists in existing
        if b in existing and k in existing[b]:
            continue
        # Skip if adding this edge would create a cycle
        if reachable(k, b, existing, filtered_edges):
            continue
        filtered_edges.append((b, k))

    return filtered_edges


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


def _add_blocked_by_edge(body: str, blocker_num: int) -> str | None:
    """Add a '- #N' line to the '## Blocked by' section, replacing 'None' placeholder if present.
    Returns updated body or None if the body has no parseable Blocked by section."""
    body = body or ""

    # Find or create the Blocked by section
    m = re.search(r"^(##\s*Blocked by\b[^\n]*)\n(.*?)(?=\n##\s|\Z)", body, re.I | re.M | re.S)
    if not m:
        # No section found, can't add edge
        return None

    section_start, section_content = m.group(1), m.group(2)
    section_start_pos = m.start(1)
    section_end_pos = m.end()

    # Check if section is just "None - can start immediately"
    if re.match(r"^\s*(?:[-*+]|\d+\.)\s+None\s*[-–—]?\s*can\s+start\s+immediately\s*$", section_content.strip(), re.I):
        # Replace with just the new edge
        new_section_content = f"- #{blocker_num}"
    else:
        # Add to existing content (remove trailing whitespace, add new line)
        section_content = section_content.rstrip()
        new_section_content = section_content + f"\n- #{blocker_num}"

    # Reconstruct the body
    before = body[:section_start_pos]
    after = body[section_end_pos:]
    new_body = before + section_start + "\n" + new_section_content + after

    return new_body


def _resolve(ref: str, repo: str) -> Footprint:
    m = re.fullmatch(r"(ticket|pr):(\d+)", ref)
    if not m:
        raise SystemExit(f"not a ref: {ref!r} (use ticket:<n> or pr:<n>)")
    kind, n = m.group(1), int(m.group(2))
    return ticket_footprint(_issue_body(repo, n)) if kind == "ticket" else Footprint(set(_pr_files(repo, n)))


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
    plan.add_argument("--repo", default=None)
    chain = sub.add_parser("chain")
    chain.add_argument("--prd", type=int, required=True)
    chain.add_argument("--repo", default=None)
    chain.add_argument("--apply", action="store_true")
    args = p.parse_args(argv)
    if not args.repo and args.cmd != "plan":
        import instance
        args.repo = instance.engine_repo()
    if args.cmd == "overlap":
        a, b = _resolve(args.a, args.repo), _resolve(args.b, args.repo)
        import generated_paths
        try:
            rules = generated_paths.rules_for(args.repo)
        except Exception:  # noqa: BLE001 -- the project profile is a nicety here; the shared list still applies
            rules = []
        print(json.dumps({"a": a.as_dict(), "b": b.as_dict(), "overlap": overlap(a, b, rules)}))
    elif args.cmd == "plan":
        # Read JSON array from stdin, partition by repo, compute chains
        try:
            slices = json.load(sys.stdin)
        except (json.JSONDecodeError, ValueError) as e:
            raise SystemExit(f"plan: invalid JSON input: {e}")
        if not isinstance(slices, list):
            raise SystemExit("plan: input must be a JSON array")

        import generated_paths
        # Partition by repo and compute chains per group
        by_repo: dict[str, list[tuple[int, Footprint]]] = {}
        all_footprints = []

        for idx, s in enumerate(slices):
            if not isinstance(s, dict):
                raise SystemExit(f"plan: slice {idx} is not a dict")
            files_text = s.get("files", "")
            if not isinstance(files_text, str):
                raise SystemExit(f"plan: slice {idx} has non-string 'files'")
            repo = s.get("repo") or args.repo
            if not repo:
                raise SystemExit(f"plan: slice {idx} has no repo (use --repo or per-slice 'repo' field)")

            # Parse the files section
            paths, refused, everything = _paths_from_lines(files_text)
            fp = Footprint(paths, unknown=everything or not paths, refused=refused)
            all_footprints.append((idx, fp))

            if repo not in by_repo:
                by_repo[repo] = []
            by_repo[repo].append((idx, fp))

        # Compute chains per repo
        edges = []
        per_slice_fp = {}
        for idx, fp in all_footprints:
            per_slice_fp[idx] = fp.as_dict()

        for repo, repo_slices in by_repo.items():
            try:
                rules = generated_paths.rules_for(repo)
            except Exception:
                rules = []

            # Create a mapping from local index to global index for this repo
            # and get footprints in order
            if repo_slices:
                min_idx = min(i for i, _ in repo_slices)
                fp_list = []
                idx_map = {}
                for local_i, (global_i, fp) in enumerate(sorted(repo_slices)):
                    fp_list.append(fp)
                    idx_map[local_i] = global_i

                # Compute edges for this repo's slices
                repo_edges = chain_edges(fp_list, rules=rules)
                # Map back to global indices and add shared paths info
                for local_b, local_k in repo_edges:
                    global_b = idx_map[local_b]
                    global_k = idx_map[local_k]
                    shared = overlap(fp_list[local_b], fp_list[local_k], rules)
                    edges.append({"blocked": global_b, "blocker": global_k, "shared": shared})

        # Output: edges + per-slice footprints
        output = {
            "edges": edges,
            "slices": per_slice_fp
        }
        print(json.dumps(output))
    elif args.cmd == "chain":
        # One-off backfill pass: find all open siblings of a PRD, compute chains
        import ticket_policy
        import generated_paths

        if not args.repo:
            import instance
            args.repo = instance.engine_repo()

        # List all open issues with their body and labels
        try:
            issues_json = _gh("issue", "list", "-R", args.repo, "--state", "open",
                             "--json", "number,body,labels", "-q", ".[]")
            issues = [json.loads(line) for line in issues_json.strip().split('\n') if line.strip()]
        except (OSError, subprocess.CalledProcessError) as e:
            raise SystemExit(f"chain: failed to list issues: {e}")

        # Filter to unstarted issues whose parent is the PRD
        siblings = []
        for issue in issues:
            if not isinstance(issue, dict):
                continue
            # Check parent PRD
            parent = ticket_policy.parent_number(issue.get("body", ""))
            if parent != args.prd:
                continue
            # Check if claimed (not unstarted)
            if ticket_policy.claim_of(issue):
                continue
            siblings.append(issue)

        # Sort by number (creation order, plan-order proxy)
        siblings.sort(key=lambda i: i.get("number", 0))

        # Compute footprints and existing blocked-by edges
        try:
            rules = generated_paths.rules_for(args.repo)
        except Exception:
            rules = []

        footprints = []
        existing_edges = {}
        for idx, issue in enumerate(siblings):
            fp = ticket_footprint(issue.get("body", ""))
            footprints.append(fp)
            existing_edges[idx] = ticket_policy.parse_blocked_by(issue.get("body", ""))

        # Compute new edges
        new_edges = chain_edges(footprints, existing=existing_edges, rules=rules)

        # Dry-run print or --apply write
        if args.apply:
            # For each proposed edge, re-fetch and write if conditions still met
            for blocked_idx, blocker_idx in new_edges:
                blocked_issue = siblings[blocked_idx]
                blocker_issue = siblings[blocker_idx]
                blocked_num = blocked_issue.get("number")
                blocker_num = blocker_issue.get("number")

                # Re-fetch to check claim status
                try:
                    current_body = _issue_body(args.repo, blocked_num)
                except (OSError, subprocess.CalledProcessError):
                    print(f"# #{blocked_num}: failed to re-fetch, skipped")
                    continue

                # Re-check claim
                if ticket_policy.claim_of({"body": current_body, "labels": []}):
                    print(f"# #{blocked_num}: now claimed, skipped")
                    continue

                # Splice the edge into the blocked-by section
                new_body = _add_blocked_by_edge(current_body, blocker_num)
                if new_body is None:
                    print(f"# #{blocked_num}: error updating blocked-by section, skipped")
                    continue

                # Write via gh issue edit
                try:
                    import tempfile
                    with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
                        f.write(new_body)
                        temp_path = f.name
                    _gh("issue", "edit", str(blocked_num), "-R", args.repo, f"--body-file={temp_path}")
                    Path(temp_path).unlink()
                    print(f"# #{blocked_num} blocked by #{blocker_num}")
                except (OSError, subprocess.CalledProcessError) as e:
                    print(f"# #{blocked_num}: write failed: {e}")
        else:
            # Dry-run: print proposed edges
            for blocked_idx, blocker_idx in new_edges:
                blocked_issue = siblings[blocked_idx]
                blocker_issue = siblings[blocker_idx]
                blocked_num = blocked_issue.get("number")
                blocker_num = blocker_issue.get("number")
                shared = overlap(footprints[blocked_idx], footprints[blocker_idx], rules)
                shared_str = ", ".join(shared) if shared else "(no overlap detail)"
                print(f"#{blocked_num} blocked by #{blocker_num} (shared: {shared_str})")
    else:
        f = _resolve(f"{args.cmd}:{args.number}", args.repo)
        print(json.dumps(f.as_dict()))


if __name__ == "__main__":
    main()
