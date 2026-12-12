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
    args = p.parse_args(argv)
    if not args.repo:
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
    else:
        f = _resolve(f"{args.cmd}:{args.number}", args.repo)
        print(json.dumps(f.as_dict()))


if __name__ == "__main__":
    main()
