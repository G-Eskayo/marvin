#!/usr/bin/env python3
"""footprint.py — which files a ticket expects to change, which a PR changes, and whether two overlap (marvin#1677).

The foundation of PRD #1676 (stop conflicts at the source): planning chains sibling tickets that share files, and
pickup holds or stacks a ticket that overlaps open work. Both need this one answer.

    footprint.py ticket <n> [--repo owner/name]        # {"paths", "unknown", "refused"}
    footprint.py pr <n> [--repo owner/name]
    footprint.py overlap ticket:<n>|pr:<n> ticket:<n>|pr:<n> [--repo owner/name]
    footprint.py plan stdin [--repo owner/name]        # Read JSON array of {id, repo, files_section}
    footprint.py plan --prd <n> [--apply] [--repo owner/name]  # Chain PRD #n's open siblings

- A ticket's footprint is its `## Files` section (one path, folder/ or glob per line), plus the files its build's
  design doc names. No section, an empty one or only prose is **unknown**, never "touches nothing".
- A PR's footprint is its file list from PR data already fetched (`files`), else git against its base: renames count
  on both sides, deletions count.
- `overlap` leaves out the shared ignore list (config/footprint-ignore.json, also read by the merge gate's
  sharedFiles) and the project's own generated paths (generated_paths.rules_for).
- `plan stdin` reads a JSON array and returns chains of same-repo overlapping items as dependency edges.
- `plan --prd <n>` lists open siblings of PRD #n and proposes chains; `--apply` edits their bodies with blocked-by edges.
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


# ── chain_plan: merging overlapping same-repo items ──────────────────────────

def chain_plan(items: list[tuple[int, str, Footprint]], existing_edges: set[tuple[int, int]] | None = None,
               rules: list[dict] | None = None) -> list[dict]:
    """Process (id, repo, Footprint) triples, merge same-repo overlapping items into clusters via per-cluster tail pointer.
    Returns one new edge ({blocked_by, shared_paths}) per newly-joined item, skipping any pair already connected."""
    existing_edges = existing_edges or set()
    edges = []
    clusters: dict[str, list[int]] = {}  # repo -> [id, id, ...] with tail at end
    tails: dict[str, int] = {}  # repo -> last id in cluster
    item_map = {(item_id, repo): footprint for item_id, repo, footprint in items}

    for item_id, repo, footprint in items:
        if repo not in clusters:
            clusters[repo] = [item_id]
            tails[repo] = item_id
            continue

        tail_id = tails[repo]
        tail_fp = item_map.get((tail_id, repo))

        if tail_fp is None:
            # Can't find tail, skip
            clusters[repo].append(item_id)
            tails[repo] = item_id
            continue

        # Check if either footprint is unknown (should merge with everything)
        # or if they have overlapping paths
        has_overlap = tail_fp.unknown or footprint.unknown or overlap(tail_fp, footprint, rules)

        if has_overlap and (tail_id, item_id) not in existing_edges and (item_id, tail_id) not in existing_edges:
            # Create edge from tail to this item
            shared = overlap(tail_fp, footprint, rules) if not (tail_fp.unknown or footprint.unknown) else []
            edges.append({
                "id": item_id,
                "blocked_by": tail_id,
                "shared_paths": shared if shared else ["(unknown files)"],
            })
            clusters[repo].append(item_id)
            tails[repo] = item_id
        else:
            # No overlap or already connected, add to cluster but don't create edge
            clusters[repo].append(item_id)

    return edges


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


# ── CLI ─────────────────────────────────────────────────────────────────────

def _insert_blocked_by(body: str, blocker_ref: str, reason: str) -> str:
    """Replace 'None' placeholder, append to existing section, or create section in issue body."""
    body = body or ""
    blocker_line = f"- #{blocker_ref} ({reason})" if reason else f"- #{blocker_ref}"

    # Check if blocker ref already exists (look for #N not followed by a digit)
    if re.search(rf"#{blocker_ref}(?!\d)", body):
        return body  # Already present, don't duplicate

    # Find the Blocked by section
    sec_match = re.search(r"(^##\s*Blocked by\s*\n)(.*?)(?=\n##\s|\Z)", body, re.I | re.M | re.S)

    if sec_match:
        # Section exists
        section_start = sec_match.start(1)
        section_end = sec_match.end(2)
        section_content = sec_match.group(2)

        # Check if it's the "None - can start immediately" placeholder
        if "None - can start immediately" in section_content or section_content.strip() == "None":
            # Replace the placeholder
            new_body = body[:section_start] + sec_match.group(1) + f"\n{blocker_line}\n" + body[section_end:]
            return new_body
        else:
            # Append to existing list
            new_body = body[:section_end] + f"\n{blocker_line}" + body[section_end:]
            return new_body
    else:
        # Create new section at the end
        return body + f"\n## Blocked by\n\n{blocker_line}\n"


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


def _prd_siblings(repo: str, prd_number: int) -> list[dict]:
    """List open issues with ## Parent referencing #prd_number, filtered to claim_of is None."""
    out = subprocess.run([
        str(Path.home() / ".agents" / "bin" / "gh"),
        "issue", "list", "-R", repo,
        "--json", "number,title,body",
        "--state", "open",
        "-q", ".[]"
    ], capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        return []

    issues = []
    for line in out.stdout.splitlines():
        try:
            issue = json.loads(line)
            body = issue.get("body", "")
            # Check if it has ## Parent referencing the prd_number
            if re.search(rf"##\s+Parent\s*\n.*?#{prd_number}\b", body, re.I | re.S):
                issues.append(issue)
        except (ValueError, KeyError):
            pass

    return issues


def _issue_edit(repo: str, issue_number: int, body: str) -> None:
    """Edit an issue body via gh issue edit --body-file."""
    # Write body to temp file for gh to read
    import tempfile
    with tempfile.NamedTemporaryFile(mode='w', suffix='.md', delete=False) as f:
        f.write(body)
        temp_path = f.name

    try:
        gh = str(Path.home() / ".agents" / "bin" / "gh")
        out = subprocess.run([gh, "issue", "edit", str(issue_number), "-R", repo, "--body-file", temp_path],
                           capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            raise SystemExit(f"gh issue edit #{issue_number} failed: {out.stderr.strip()[:200]}")
    finally:
        import os
        try:
            os.unlink(temp_path)
        except OSError:
            pass


def _resolve(ref: str, repo: str) -> Footprint:
    m = re.fullmatch(r"(ticket|pr):(\d+)", ref)
    if not m:
        raise SystemExit(f"not a ref: {ref!r} (use ticket:<n> or pr:<n>)")
    kind, n = m.group(1), int(m.group(2))
    return ticket_footprint(_issue_body(repo, n)) if kind == "ticket" else Footprint(set(_pr_files(repo, n)))


def main(argv: list[str] | None = None, input_lines: list[str] | None = None) -> None:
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
    plan_p = sub.add_parser("plan")
    plan_p.add_argument("mode", nargs="?", default=None)
    plan_p.add_argument("--repo", default=None)
    plan_p.add_argument("--prd", type=int, default=None)
    plan_p.add_argument("--apply", action="store_true")

    args = p.parse_args(argv)
    if not args.repo:
        import instance
        args.repo = instance.engine_repo()

    if args.cmd == "overlap":
        a, b = _resolve(args.a, args.repo), _resolve(args.b, args.repo)
        import generated_paths
        try:
            rules = generated_paths.rules_for(args.repo)
        except Exception:  # noqa: BLE001
            rules = []
        print(json.dumps({"a": a.as_dict(), "b": b.as_dict(), "overlap": overlap(a, b, rules)}))
    elif args.cmd == "plan":
        import generated_paths
        try:
            rules = generated_paths.rules_for(args.repo)
        except Exception:
            rules = []

        if args.mode == "stdin" or (input_lines and not args.prd):
            # Stdin mode: read JSON array of {id, repo, files_section, existing_blocked_by?}
            input_text = '\n'.join(input_lines) if input_lines else sys.stdin.read()
            data = json.loads(input_text)
            items = []
            for item in data:
                item_id = item["id"]
                item_repo = item.get("repo", args.repo)
                files_text = item.get("files_section", "")
                body_text = item.get("existing_blocked_by", "")
                paths, _, everything = _paths_from_lines(files_text)
                fp = Footprint(paths, unknown=everything or not paths)
                items.append((item_id, item_repo, fp))

            edges = chain_plan(items, rules=rules)
            print(json.dumps({"edges": edges}))
        elif args.prd:
            # PRD mode: list siblings and propose chains
            siblings = _prd_siblings(args.repo, args.prd)
            items = []
            existing_edges = set()

            for sibling in siblings:
                sibling_id = sibling["number"]
                body = sibling.get("body", "")
                # Parse blocked_by from body
                import ticket_policy
                blocked_by_set = ticket_policy.parse_blocked_by(body)
                for blocker in blocked_by_set:
                    existing_edges.add((blocker, sibling_id))

                fp = ticket_footprint(body)
                items.append((sibling_id, args.repo, fp))

            edges = chain_plan(items, existing_edges=existing_edges, rules=rules)

            if args.apply:
                # Apply edges to issues: update each target's body with its blocker
                for edge in edges:
                    target_id = edge["id"]
                    blocker_id = edge["blocked_by"]
                    target_body = _issue_body(args.repo, target_id)
                    reason = f"shared: {', '.join(edge['shared_paths'][:3])}"
                    new_body = _insert_blocked_by(target_body, str(blocker_id), reason)
                    _issue_edit(args.repo, target_id, new_body)

            print(json.dumps({"prd_number": args.prd, "edges": edges}))
        else:
            raise SystemExit("plan requires either 'stdin' mode or --prd option")
    else:
        f = _resolve(f"{args.cmd}:{args.number}", args.repo)
        print(json.dumps(f.as_dict()))


if __name__ == "__main__":
    main()
