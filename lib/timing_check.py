"""Detect bare sleep/setTimeout/hard-coded wall-clock in test files.

Checks for timing anti-patterns:
- Bare time.sleep() / asyncio.sleep() (not in loops; use wait_until instead)
- Bare setTimeout() in JS (use waitUntil instead)
- Hard-coded home paths (~/.cache, ~/.claude)
- Wall-clock time reads (time.time() // 60, datetime.now().minute)

Scoped to test files only: test_*.py, *_test.py, *.test.js, *.test.jsx.
Respects # timing-ok: and // timing-ok: markers to exempt specific lines.
"""
import ast
import re
from pathlib import Path


def is_test_file(path: str) -> bool:
    """Check if path is a test file."""
    name = Path(path).name
    if name.endswith((".test.js", ".test.jsx")):
        return True
    if (name.startswith("test_") and name.endswith(".py")) or (name.endswith("_test.py")):
        return True
    return False


def has_timing_ok_marker(code_line: str) -> bool:
    """Check if line has # timing-ok: or // timing-ok: marker."""
    return "timing-ok:" in code_line


def check_python_code(code: str, path: str, read_file=None) -> list[str]:
    """Check Python test file for timing anti-patterns."""
    if not is_test_file(path):
        return []

    hits = []

    if not code or code.isspace():
        return hits

    # Try to parse the AST
    try:
        tree = ast.parse(code)
    except SyntaxError:
        # Fail gracefully: can't parse this file
        return hits

    lines = code.splitlines()

    # Collect all names bound to time.sleep, asyncio.sleep
    sleep_names = _find_sleep_imports(tree)

    # Find bare sleep calls (not in loops)
    hits.extend(_find_bare_sleeps(tree, sleep_names, lines))

    # Find wall-clock reads
    hits.extend(_find_wallclock_reads(tree, lines))

    # Find home literals (via regex since Path.home() / ".cache" is dynamic)
    hits.extend(_find_home_literals_regex(lines))

    return hits


def _find_sleep_imports(tree: ast.AST) -> dict:
    """Map local names bound to time.sleep or asyncio.sleep."""
    names = {}

    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            # from time import sleep [as nap]
            if node.module in ("time", "asyncio"):
                for alias in node.names:
                    if alias.name == "sleep":
                        local_name = alias.asname if alias.asname else alias.name
                        names[local_name] = node.module
        elif isinstance(node, ast.Import):
            # import time, import asyncio
            for alias in node.names:
                if alias.name in ("time", "asyncio"):
                    local_name = alias.asname if alias.asname else alias.name
                    names[local_name] = alias.name

    return names


def _find_bare_sleeps(tree: ast.AST, sleep_names: dict, lines: list) -> list[str]:
    """Find bare sleep() calls (not in loops)."""
    hits = []

    # Build a map of all nodes that are in loop bodies
    loop_contained = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.While, ast.For)):
            for body_node in ast.walk(node):
                loop_contained.add(id(body_node))

    for node in ast.walk(tree):
        # Bare time.sleep(LITERAL) or await asyncio.sleep(LITERAL)
        call_node = None

        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            # Bare statement: time.sleep(...)
            call_node = node.value
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Await):
            # Bare await: await asyncio.sleep(...)
            if isinstance(node.value.value, ast.Call):
                call_node = node.value.value

        if not call_node:
            continue

        # Check if it's a sleep call
        func_name = None
        if isinstance(call_node.func, ast.Name):
            func_name = call_node.func.id
        elif isinstance(call_node.func, ast.Attribute):
            # time.sleep, asyncio.sleep
            if isinstance(call_node.func.value, ast.Name):
                module = call_node.func.value.id
                attr = call_node.func.attr
                if attr == "sleep" and module in ("time", "asyncio"):
                    func_name = module + ".sleep"

        if not func_name:
            continue

        # Check if it's one of our sleep functions (or has a binding to one)
        is_sleep = func_name in ("time.sleep", "asyncio.sleep")
        if not is_sleep and func_name in sleep_names:
            is_sleep = True

        if not is_sleep:
            continue

        # Check if the argument is a literal (not a variable)
        if call_node.args and not _is_literal_argument(call_node.args[0]):
            continue  # Variable argument, not flagged

        # Check if it's inside a loop - check if the Expr node is in a loop body
        if id(node) in loop_contained:
            continue  # It's a polling loop, exempt

        # Check for timing-ok marker
        lineno = node.lineno - 1
        if lineno < len(lines) and has_timing_ok_marker(lines[lineno]):
            continue  # Marked as OK

        hits.append(f"{lineno + 1}: bare {func_name}() statement (use wait_until)")

    return hits


def _is_literal_argument(arg: ast.expr) -> bool:
    """Check if argument is a literal (number, not a variable)."""
    return isinstance(arg, (ast.Constant, ast.Num))


def _find_wallclock_reads(tree: ast.AST, lines: list) -> list[str]:
    """Find time.time() // 60 or datetime.now().minute patterns."""
    hits = []

    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", None)
        if not lineno:
            continue
        lineno_idx = lineno - 1
        if lineno_idx >= len(lines):
            continue

        line = lines[lineno_idx]
        if has_timing_ok_marker(line):
            continue

        # Pattern 1: time.time() // 60
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.FloorDiv):
            if isinstance(node.left, ast.Call):
                call = node.left
                if isinstance(call.func, ast.Attribute) and call.func.attr == "time":
                    if isinstance(call.func.value, ast.Name) and call.func.value.id == "time":
                        hits.append(f"{lineno}: time.time() // 60 (use injected clock, like test_gh_budget.py)")

        # Pattern 2: datetime.now().minute or .second
        if isinstance(node, ast.Attribute) and node.attr in ("minute", "second"):
            if isinstance(node.value, ast.Call):
                call = node.value
                if isinstance(call.func, ast.Attribute) and call.func.attr == "now":
                    if isinstance(call.func.value, ast.Name) and call.func.value.id == "datetime":
                        hits.append(f"{lineno}: datetime.now().{node.attr} (use injected clock)")

    return hits


# The real home's caches, not any ".claude" string: `Path.home() / ".claude"` and a "~/.cache..." literal are the real
# home; `tmp_path / ".claude"` is the injected temp home this rule asks for, and must never be flagged.
_REAL_HOME = re.compile(r"""Path\.home\(\)\s*/\s*["']\.(?:cache|claude)\b|["']~/\.(?:cache|claude)\b""")


def _find_home_literals_regex(lines: list) -> list[str]:
    """Find hard-coded ~/.cache or ~/.claude paths via regex."""
    hits = []

    for i, line in enumerate(lines):
        if has_timing_ok_marker(line):
            continue

        if _REAL_HOME.search(line):
            hits.append(f"{i + 1}: hard-coded home path (use injected temp home)")

    return hits


def check_javascript_code(code: str, path: str) -> list[str]:
    """Check JavaScript test file for timing anti-patterns."""
    if not is_test_file(path):
        return []

    hits = []
    lines = code.splitlines()

    # Find setTimeout/setInterval patterns
    for i, line in enumerate(lines):
        if has_timing_ok_marker(line):
            continue

        # Match setTimeout( or setInterval(
        if re.search(r'\b(setTimeout|setInterval)\s*\(', line):
            match = re.search(r'(setTimeout|setInterval)', line)
            hits.append(f"{i + 1}: {match.group(1)} (use waitUntil)")

    return hits
