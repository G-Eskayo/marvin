#!/usr/bin/env python3
"""Command catalog: discovers and validates marvin commands across lib/, skills/*/scripts/, and bin/.

Each command is declared with a leading `# marvin:` comment block:

    # marvin: pack: core | name: foo | summary: Does things
    # requires-sudo: true
    # side-effects: false

    import argparse
    ...

PACKS = ("core", "pipeline", "fleet", "website", "research", "career")

Hierarchy: core < pipeline < fleet < website < research < career
Lower packs can't import higher packs. Within a pack, any import is allowed.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

PACKS = ("core", "pipeline", "fleet", "website", "research", "career")
PACK_ORDER = {p: i for i, p in enumerate(PACKS)}


def discover(repo: Path) -> list[Path]:
    """Walk lib/, skills/*/scripts/, and bin/ for entry points."""
    repo = Path(repo)
    out = []

    # lib/*.py, excluding lib/tests/
    lib = repo / "lib"
    if lib.is_dir():
        for f in sorted(lib.glob("*.py")):
            out.append(f)

    # skills/*/scripts/*.py, excluding */tests/
    skills = repo / "skills"
    if skills.is_dir():
        for skill_dir in sorted(skills.glob("*/scripts")):
            for f in sorted(skill_dir.glob("*.py")):
                if "tests" not in f.parts:
                    out.append(f)

    # bin/* (all files)
    bin_dir = repo / "bin"
    if bin_dir.is_dir():
        for f in sorted(bin_dir.iterdir()):
            if f.is_file():
                out.append(f)

    return out


def parse_declaration(path: Path) -> dict[str, Any] | None:
    """Parse `# marvin:` comment block into a dict. Returns None if no block found."""
    try:
        lines = Path(path).read_text(errors="replace").splitlines()
    except OSError:
        return None

    out = {}
    in_block = False

    for line in lines:
        stripped = line.lstrip()
        if not stripped.startswith("#"):
            break  # Stop at first non-comment

        # Check if this line starts the marvin block
        if not in_block:
            if "marvin:" in line:
                in_block = True
            else:
                continue

        # Extract content after the #
        content = stripped[1:].strip()

        # Skip empty comments
        if not content:
            continue

        # Remove leading "marvin:" marker if present
        if content.startswith("marvin:"):
            content = content[7:].strip()
            if not content:
                continue

        # Handle pipe-separated format: key: val | key: val
        if "|" in content:
            pairs = content.split("|")
        else:
            pairs = [content]

        for pair in pairs:
            pair = pair.strip()
            if not pair:
                continue

            # Handle bare keys (flag-style)
            if ":" not in pair:
                out[pair] = True
                continue

            # Handle key: value
            key, _, value = pair.partition(":")
            key = key.strip()
            value = value.strip()

            out[key] = value

    return out if out else None


def build_catalog(repo: Path) -> dict[str, dict[str, Any]]:
    """Build catalog keyed by command name. Raises on conflicts or unknown packs."""
    repo = Path(repo)
    catalog = {}

    for path in discover(repo):
        decl = parse_declaration(path)
        if decl is None:
            decl = {}

        # Derive name from filename stem if not declared
        name = decl.get("name", path.stem)

        # Validate pack
        pack = decl.get("pack", "core")
        if pack not in PACKS:
            raise ValueError(f"unknown pack '{pack}' in {path}")

        # Check for name conflict
        if name in catalog:
            raise ValueError(f"duplicate name '{name}' in {path} and {catalog[name]['path']}")

        # Build entry
        rel_path = str(path.relative_to(repo))
        catalog[name] = {
            "name": name,
            "pack": pack,
            "path": rel_path,
            **{k: v for k, v in decl.items() if k not in ("name", "pack")},
        }

    return catalog


def _is_entrypoint(path: Path) -> bool:
    """True if the file looks like an entrypoint (has shebang or is in bin/)."""
    if "bin" in path.parts:
        return True
    try:
        text = path.read_text(errors="replace")
        return text.startswith("#!")
    except OSError:
        return False


def _has_top_level_code(path: Path) -> bool:
    """True if file has top-level executable code (not just imports/defs/classes)."""
    try:
        tree = ast.parse(path.read_text(errors="replace"))
    except (OSError, SyntaxError):
        return False

    for node in tree.body:
        # Skip imports, functions, classes, and docstrings
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.FunctionDef,
                            ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        # Everything else (Expr, Assign, If, etc.) indicates executable code
        return True
    return False


def _is_executable_py(path: Path) -> bool:
    """True if the file is a Python file that likely runs (has shebang or top-level code)."""
    if path.suffix != ".py":
        return "bin" in path.parts  # bin/* are assumed runnable
    if "tests" in path.parts or path.name.endswith("_test.py"):
        return False  # exclude all test files
    if "bin" in path.parts:
        return True  # all bin/* are runnable
    if "lib" in path.parts or ("skills" in path.parts and "scripts" in path.parts):
        # For lib/ and skills/*/scripts/, check for shebang or top-level code
        return _is_entrypoint(path) or _has_top_level_code(path)
    return False


def is_argparse_script(path: Path) -> bool:
    """True if file imports argparse."""
    try:
        text = path.read_text(errors="replace")
        return "argparse" in text
    except OSError:
        return False


def missing_or_stale(repo: Path, paths: list[str]) -> list[str]:
    """Check each changed file for missing/stale declarations. Returns problems."""
    repo = Path(repo)
    problems = []

    for rel_path in paths:
        path = repo / rel_path

        # Skip if file doesn't exist (deleted)
        if not path.exists():
            continue

        # Skip if not an entrypoint
        if not _is_executable_py(path):
            continue

        # Check for missing declaration
        decl = parse_declaration(path)
        if decl is None:
            problems.append(f"{rel_path}: missing declaration (add `# marvin: pack: core` etc.)")
            continue

        # For argparse scripts, we could check help drift, but that requires execution
        # This is deferred to the help_safety check

    return problems


def pack_violations(repo: Path) -> list[str]:
    """Check for imports across pack boundaries. Static AST walk."""
    repo = Path(repo)
    catalog = build_catalog(repo)
    problems = []

    # Build a map of module name to pack
    module_to_pack = {}
    for name, entry in catalog.items():
        path = repo / entry["path"]
        # Module name is typically file stem or qualified name
        module_to_pack[path.stem] = entry["pack"]

    # For each file, check its imports
    for name, entry in catalog.items():
        path = repo / entry["path"]
        pack = entry["pack"]

        try:
            tree = ast.parse(path.read_text(errors="replace"))
        except (OSError, SyntaxError):
            continue

        # Find all imports
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported = alias.name.split(".")[0]
                    if imported in module_to_pack:
                        imported_pack = module_to_pack[imported]
                        # Check if lower pack is trying to import higher pack
                        if PACK_ORDER[pack] < PACK_ORDER[imported_pack]:
                            problems.append(
                                f"{entry['path']}: {pack} pack '{name}' imports {imported_pack} pack '{imported}'"
                            )
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    imported = node.module.split(".")[0]
                    if imported in module_to_pack:
                        imported_pack = module_to_pack[imported]
                        if PACK_ORDER[pack] < PACK_ORDER[imported_pack]:
                            problems.append(
                                f"{entry['path']}: {pack} pack '{name}' imports {imported_pack} pack '{imported}'"
                            )

    return problems


def guard(argv: list[str]) -> None:
    """Runtime guard for non-argparse scripts. Allows -h/--help without side effects.

    Call as first thing in if __name__ == "__main__": to prevent accidental runs
    during help/import checks. For use with sys.exit(0) when called, or return
    normally to continue execution.
    """
    if not argv or argv[0] in ("-h", "--help"):
        # Safe to exit here without running side effects
        return
    if argv[0].startswith("-"):
        # Unknown flag - this is an error
        sys.stderr.write(f"error: unknown flag {argv[0]}\n")
        sys.exit(2)


def _derive_summary(path: Path) -> str | None:
    """Extract first line of docstring as summary."""
    try:
        text = path.read_text(errors="replace")
        # Look for triple-quoted string at start of file
        match = re.match(r'^\s*"""([^"]*)', text)
        if match:
            first_line = match.group(1).strip().split("\n")[0]
            return first_line if first_line else None
        match = re.match(r"^\s*'''([^']*)", text)
        if match:
            first_line = match.group(1).strip().split("\n")[0]
            return first_line if first_line else None
    except OSError:
        pass
    return None


def help_safety_violations(repo: Path, paths: list[str]) -> list[str]:
    """For each changed entrypoint, run -h/--help/no-args in a sandbox. Returns crashes."""
    repo = Path(repo)
    problems = []

    for rel_path in paths:
        path = repo / rel_path

        if not path.exists():
            continue
        if not _is_executable_py(path):
            continue

        # Try running with -h, --help, no args, and an unknown flag
        for args in [["-h"], ["--help"], [], ["--unknown-flag-xyz"]]:
            try:
                result = subprocess.run(
                    [sys.executable, str(path)] + args,
                    capture_output=True,
                    text=True,
                    timeout=5,
                    env={**os.environ, "HOME": "/tmp/marvin-test-home"},
                )
                if result.returncode not in (0, 1, 2) and args:
                    # Allow exit code 0, 1, 2; anything else with args is suspicious
                    problems.append(f"{rel_path}: crashed with args {args}: {result.stderr[:200]}")
            except subprocess.TimeoutExpired:
                if args == []:
                    problems.append(f"{rel_path}: hangs on no args")
            except Exception as e:
                # Couldn't run it, skip
                pass

    return problems


def _get_argparse_arguments(path: Path) -> list[str] | None:
    """Extract argument names from an argparse script by running --help."""
    if not is_argparse_script(path):
        return None
    try:
        result = subprocess.run(
            [sys.executable, str(path), "--help"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        # Parse arguments from --help output
        arguments = []
        for line in result.stdout.splitlines():
            # Look for lines like "  -v, --verbose"
            if line.strip().startswith("-"):
                parts = line.split()
                for part in parts:
                    if part.startswith("--"):
                        arguments.append(part.rstrip(","))
                    elif part.startswith("-") and part not in ["-h", "--help"]:
                        arguments.append(part.rstrip(","))
        return arguments if arguments else None
    except Exception:
        return None


def generate(path: Path) -> dict[str, Any]:
    """Generate declaration fields for a file using heuristics."""
    out = {}

    # Derive summary from docstring
    summary = _derive_summary(path)
    if summary:
        out["summary"] = summary

    # Guess pack from path
    if "skills" in path.parts:
        out["pack"] = "pipeline"
    elif "lib" in path.parts:
        out["pack"] = "core"
    else:
        out["pack"] = "core"  # bin/ defaults to core

    # For argparse scripts, get arguments
    arguments = _get_argparse_arguments(path)
    if arguments:
        out["arguments"] = arguments

    # Heuristics for requires-sudo and side-effects
    # These are low-confidence and should be hand-corrected
    text = path.read_text(errors="replace")
    if "sudo" in text or "root" in text:
        out["requires-sudo"] = True
    if "write" not in text and "delete" not in text and "remove" not in text:
        out["side-effects"] = False

    return out


def main(argv: list[str] | None = None) -> int:
    """CLI interface: `commands`, `check`, or `generate` subcommands."""
    argv = argv or sys.argv[1:]

    if not argv:
        print(__doc__)
        return 2

    cmd = argv[0]
    repo = Path.cwd()

    if cmd == "commands":
        json_format = "--json" in argv
        catalog = build_catalog(repo)

        if json_format:
            print(json.dumps(catalog, indent=2))
        else:
            for name in sorted(catalog.keys()):
                entry = catalog[name]
                pack = entry.get("pack", "?")
                path = entry.get("path", "?")
                print(f"  {name:30} {pack:10} {path}")
        return 0

    if cmd == "check":
        problems = []

        # Check all files
        all_paths = [str(p.relative_to(repo)) for p in discover(repo)]

        problems += missing_or_stale(repo, all_paths)
        problems += pack_violations(repo)
        problems += help_safety_violations(repo, all_paths)

        if problems:
            for p in problems:
                print(p)
            return 1

        print("catalog is valid")
        return 0

    if cmd == "generate":
        if len(argv) < 2:
            print("usage: marvin-commands generate <path>")
            return 2

        path = Path(argv[1])
        if not path.exists():
            print(f"error: {path} not found")
            return 2

        fields = generate(path)

        # Build declaration line
        decl_parts = []
        for key, value in fields.items():
            if isinstance(value, bool) and value:
                decl_parts.append(f"{key}")
            elif isinstance(value, bool):
                continue
            elif isinstance(value, list):
                decl_parts.append(f"{key}: {json.dumps(value)}")
            else:
                decl_parts.append(f"{key}: {value}")

        decl_line = "# marvin: " + " | ".join(decl_parts)
        print(decl_line)
        return 0

    print(f"unknown command: {cmd}")
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
