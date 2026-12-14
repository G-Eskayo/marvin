#!/usr/bin/env python3
# marvin: pack: core | summary: List marvin's commands and check their declarations
# side-effects: false
"""marvin-commands: marvin's commands and what each declares about itself (marvin#1196).

    marvin-commands                  list every command: name, pack, path
    marvin-commands --json           the same, as JSON (summary, pack, path, requires-sudo, side-effects, ...)
    marvin-commands check            unknown packs, two commands declaring one name, imports across packs
    marvin-commands generate <file>  print a suggested `# marvin:` line for a file
    --repo <dir>                     another checkout (default: the one this file is in)

A command is a Python file in lib/ or skills/*/scripts/ (tests left out), or any file in bin/. It declares itself in
its leading comment block, after any shebang:

    # marvin: pack: core | name: foo | summary: Does things
    # requires-sudo
    # side-effects: false

The catalog only reads files: it never imports or runs a command. A file with no block is still listed, with no pack.
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Any

PACKS = ("core", "pipeline", "fleet", "website", "research", "career")
PACK_ORDER = {p: i for i, p in enumerate(PACKS)}
KEYS = ("pack", "name", "summary", "requires-sudo", "side-effects", "arguments")
FLAGS = ("requires-sudo", "side-effects")  # true/false values; a bare key means true
REPO = Path(__file__).resolve().parents[1]
_KEY_RE = re.compile(r"^(%s)(?:\s*:\s*(.*))?$" % "|".join(re.escape(k) for k in KEYS))


def discover(repo: Path) -> list[Path]:
    """lib/*.py, skills/*/scripts/*.py and every file in bin/, tests left out."""
    repo = Path(repo)
    out = sorted((repo / "lib").glob("*.py")) if (repo / "lib").is_dir() else []
    for scripts in sorted((repo / "skills").glob("*/scripts")) if (repo / "skills").is_dir() else []:
        out += sorted(scripts.glob("*.py"))
    if (repo / "bin").is_dir():
        out += sorted(p for p in (repo / "bin").iterdir() if p.is_file())
    return out


def _value(key: str, raw: str | None) -> Any:
    if key in FLAGS:
        return raw is None or raw.strip().lower() not in ("false", "no", "0")
    if key == "arguments" and raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [str(a) for a in parsed]
        except ValueError:
            pass
        return [a.strip() for a in raw.split(",") if a.strip()]
    return (raw or "").strip()


def _pairs(content: str) -> list[tuple[str, str | None]] | None:
    """The `key: value` pairs in one line of the block, or None if any part isn't a known key."""
    out = []
    for part in content.split("|"):
        m = _KEY_RE.match(part.strip())
        if not m:
            return None
        out.append((m.group(1), m.group(2)))
    return out


def parse_declaration(path: Path) -> dict[str, Any] | None:
    """The leading `# marvin:` block as typed values, or None. Ends at the first line that isn't a known key."""
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return None
    out: dict[str, Any] = {}
    started = False
    for line in lines:
        s = line.strip()
        if s.startswith("#!") and not started:
            continue
        if not s.startswith("#"):
            break  # code, or a blank line: the leading comments are over
        content = s[1:].strip()
        if not started:
            if not re.match(r"^marvin:\s", content + " "):
                continue
            started = True
            content = content[len("marvin:"):].strip()
            if not content:
                continue
        pairs = _pairs(content)
        if pairs is None:
            break
        for key, raw in pairs:
            out[key] = _value(key, raw)
    return out if started else None


def _summary(path: Path) -> str | None:
    """The first line of a Python file's docstring, or of a bin script's first comment after the shebang."""
    try:
        text = path.read_text(errors="replace")
    except OSError:
        return None
    if path.suffix == ".py":
        try:
            doc = ast.get_docstring(ast.parse(text))
        except SyntaxError:
            return None
        return doc.strip().splitlines()[0].strip() if doc and doc.strip() else None
    for line in text.splitlines()[1:6]:
        s = line.strip()
        if s.startswith("#") and len(s) > 1:
            return s.lstrip("#").strip() or None
    return None


def _entries(repo: Path) -> list[dict[str, Any]]:
    repo = Path(repo)
    out = []
    for path in discover(repo):
        decl = parse_declaration(path)
        rel = str(path.relative_to(repo))
        entry = {"name": path.stem, "pack": None, "path": rel, "summary": _summary(path),
                 "requires-sudo": False, "side-effects": True, "declared": decl is not None}
        entry.update(decl or {})
        if decl and decl.get("name"):
            entry["declared_name"] = decl["name"]
        out.append(entry)
    return out


def build_catalog(repo: Path) -> dict[str, dict[str, Any]]:
    """Every command, by name. A name two files share is kept under each file's path (no suffix), never dropped."""
    entries = _entries(repo)
    counts: dict[str, int] = {}
    for e in entries:
        counts[e["name"]] = counts.get(e["name"], 0) + 1
    catalog = {}
    for e in entries:
        key = e["name"] if counts[e["name"]] == 1 else str(Path(e["path"]).with_suffix(""))
        catalog[key] = e
    return catalog


def _module_packs(entries: list[dict[str, Any]]) -> dict[str, str]:
    """Importable module name -> pack, for declared Python files whose stem is unambiguous."""
    seen: dict[str, list[dict]] = {}
    for e in entries:
        if e["path"].endswith(".py"):
            seen.setdefault(Path(e["path"]).stem, []).append(e)
    return {stem: es[0]["pack"] for stem, es in seen.items()
            if len(es) == 1 and es[0]["declared"] and es[0]["pack"] in PACK_ORDER}


def pack_violations(repo: Path) -> list[str]:
    """A declared file importing a module whose declared pack is higher than its own."""
    repo = Path(repo)
    entries = _entries(repo)
    packs = _module_packs(entries)
    out = []
    for e in entries:
        if not (e["declared"] and e["pack"] in PACK_ORDER and e["path"].endswith(".py")):
            continue
        try:
            tree = ast.parse((repo / e["path"]).read_text(errors="replace"))
        except (OSError, SyntaxError):
            continue
        names = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names += [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                names.append(node.module.split(".")[0])
        for name in dict.fromkeys(names):
            theirs = packs.get(name)
            if theirs and PACK_ORDER[e["pack"]] < PACK_ORDER[theirs]:
                out.append(f"{e['path']}: {e['pack']} pack imports {theirs} pack module '{name}'")
    return out


def problems(repo: Path) -> list[str]:
    """Unknown packs, one name declared by two files, and imports across packs."""
    entries = _entries(repo)
    out = [f"{e['path']}: unknown pack '{e['pack']}' (one of: {', '.join(PACKS)})"
           for e in entries if e["declared"] and e["pack"] not in PACK_ORDER]
    by_name: dict[str, list[str]] = {}
    for e in entries:
        if e.get("declared_name"):
            by_name.setdefault(e["declared_name"], []).append(e["path"])
    out += [f"name '{n}' is declared by {' and '.join(paths)}" for n, paths in by_name.items() if len(paths) > 1]
    return out + pack_violations(repo)


def guard(argv: list[str], usage: str, *, flags: tuple[str, ...] = (), positional: bool = False) -> None:
    """For a script without argparse, first thing under `if __name__ == "__main__":`. On -h/--help it prints the
    usage and exits 0; on a flag not in `flags`, or an argument when `positional` is False, it exits 2. Either way
    the script's real work never starts. Otherwise it returns."""
    if any(a in ("-h", "--help") for a in argv):
        print(usage)
        sys.exit(0)
    for a in argv:
        if a.startswith("-") and a not in flags:
            sys.stderr.write(f"error: unknown option {a}\n{usage}\n")
            sys.exit(2)
        if not a.startswith("-") and not positional:
            sys.stderr.write(f"error: unexpected argument {a}\n{usage}\n")
            sys.exit(2)


def _arguments(tree: ast.AST) -> list[str]:
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "add_argument":
            out += [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)
                    and a.value.startswith("-")]
    return out


def generate(path: Path) -> dict[str, Any]:
    """A suggested declaration, read from the file alone (it is never run): pack from where it lives, summary from
    its docstring, arguments from its add_argument calls, requires-sudo if it mentions sudo. Check before using."""
    path = Path(path)
    out: dict[str, Any] = {"pack": "pipeline" if "skills" in path.parts else "core"}
    summary = _summary(path)
    if summary:
        out["summary"] = summary
    text = path.read_text(errors="replace")
    if path.suffix == ".py":
        try:
            args = _arguments(ast.parse(text))
        except SyntaxError:
            args = []
        if args:
            out["arguments"] = args
    if re.search(r"\bsudo\b", text):
        out["requires-sudo"] = True
    return out


def declaration_line(fields: dict[str, Any]) -> str:
    parts = []
    for key, value in fields.items():
        if value is True:
            parts.append(key)
        elif value is False:
            parts.append(f"{key}: false")
        elif isinstance(value, list):
            parts.append(f"{key}: {json.dumps(value)}")
        else:
            parts.append(f"{key}: {str(value).replace('|', '/')}")
    return "# marvin: " + " | ".join(parts)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    repo = REPO
    if "--repo" in argv:
        i = argv.index("--repo")
        if i + 1 >= len(argv):
            print("error: --repo needs a folder", file=sys.stderr)
            return 2
        repo = Path(argv[i + 1]).resolve()
        del argv[i:i + 2]
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    if any(a in ("-h", "--help") for a in argv):
        print(__doc__)
        return 0
    cmd = argv[0] if argv else "list"

    if cmd == "list" and len(argv) <= 1:
        catalog = build_catalog(repo)
        if as_json:
            print(json.dumps(catalog, indent=2))
        else:
            for name in sorted(catalog):
                e = catalog[name]
                print(f"{name:40} {e['pack'] or '-':9} {e['path']}")
        return 0
    if cmd == "check" and len(argv) == 1:
        found = problems(repo)
        for p in found:
            print(p)
        if not found:
            print("catalog is valid")
        return 1 if found else 0
    if cmd == "generate":
        if len(argv) != 2 or not Path(argv[1]).is_file():
            print("usage: marvin-commands generate <file>", file=sys.stderr)
            return 2
        print(declaration_line(generate(Path(argv[1]))))
        return 0
    print(f"unknown command: {' '.join(argv)}\n{__doc__}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
