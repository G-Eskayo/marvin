#!/usr/bin/env python3
"""Tool coverage monitoring: declare which tools tests require, report which are missing per Mac.

Scans test_*.py files for @pytest.mark.requires_tool(...) decorators, then reports
which declared tools are found/missing on each registered machine.
"""
from __future__ import annotations
import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import machine_profile  # noqa: E402
import purpose_metrics  # noqa: E402


def declared_tools(root: Path | None = None) -> dict[str, list[str]]:
    """
    AST-walk all test_*.py files under root, returning {tool_name: [file:line, ...]}
    for every @pytest.mark.requires_tool(...) or pytestmark declaration found.

    Handles:
    - Direct decorators: @pytest.mark.requires_tool("rg")
    - Module-level assignment: pytestmark = pytest.mark.requires_tool("node")
    - Indirection: needs_node = pytest.mark.requires_tool("node"); @needs_node decorator

    Never raises; silently skips malformed or unreadable files.
    """
    if root is None:
        root = Path(__file__).resolve().parents[1]

    tools: dict[str, set[str]] = {}

    # Find all test_*.py files
    for test_file in root.glob("**/test_*.py"):
        # Skip node_modules, .git, and other build directories
        if any(part in test_file.parts for part in ("node_modules", ".git", ".build", "venv", ".venv")):
            continue

        try:
            content = test_file.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(content, filename=str(test_file))
        except (SyntaxError, OSError):
            continue

        # First pass: collect name bindings (e.g., needs_node = pytest.mark.requires_tool("node"))
        name_bindings: dict[str, str] = {}  # name -> tool_name
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        tool = _extract_requires_tool_call(node.value)
                        if tool:
                            name_bindings[target.id] = tool

        # Second pass: collect decorators and pytestmark
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) or isinstance(node, ast.ClassDef):
                # Function/class decorators
                for dec in node.decorator_list:
                    tool = _extract_requires_tool_call(dec)
                    if tool:
                        loc = f"{test_file.relative_to(root)}:{dec.lineno}"
                        tools.setdefault(tool, set()).add(loc)
                    # Also check if it's a name reference to a binding
                    elif isinstance(dec, ast.Name) and dec.id in name_bindings:
                        tool = name_bindings[dec.id]
                        loc = f"{test_file.relative_to(root)}:{dec.lineno}"
                        tools.setdefault(tool, set()).add(loc)

            # Module-level pytestmark
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and target.id == "pytestmark":
                        # pytestmark = pytest.mark.requires_tool(...) or [..., pytest.mark.requires_tool(...), ...]
                        if isinstance(node.value, ast.List):
                            for elt in node.value.elts:
                                tool = _extract_requires_tool_call(elt)
                                if tool:
                                    loc = f"{test_file.relative_to(root)}:{node.lineno}"
                                    tools.setdefault(tool, set()).add(loc)
                        else:
                            tool = _extract_requires_tool_call(node.value)
                            if tool:
                                loc = f"{test_file.relative_to(root)}:{node.lineno}"
                                tools.setdefault(tool, set()).add(loc)

    # Convert sets to sorted lists
    return {name: sorted(locs) for name, locs in tools.items()}


def _extract_requires_tool_call(node: ast.expr) -> str | None:
    """Extract tool name from a pytest.mark.requires_tool(...) call. Returns None if not a match."""
    if not isinstance(node, ast.Call):
        return None

    # Check if it's pytest.mark.requires_tool or similar
    func = node.func
    if isinstance(func, ast.Attribute):
        if func.attr != "requires_tool":
            return None
        # Could be pytest.mark.requires_tool or similar
    else:
        return None

    # First positional arg is the tool name
    if not node.args:
        return None

    tool_arg = node.args[0]
    if isinstance(tool_arg, ast.Constant) and isinstance(tool_arg.value, str):
        return tool_arg.value
    # Handle ast.Str for older Python versions
    elif isinstance(tool_arg, ast.Str):
        return tool_arg.s

    return None


def local(declared: dict[str, list[str]] | None = None) -> dict:
    """Check which declared tools are present on this machine (shutil.which)."""
    if declared is None:
        declared = declared_tools()

    tools = {}
    for tool_name in sorted(declared.keys()):
        try:
            found = shutil.which(tool_name) is not None
            tools[tool_name] = {"found": found}
        except Exception:
            tools[tool_name] = {"found": False, "error": "check failed"}

    return {
        "machine": machine_profile.registry_id(),
        "tools": tools,
    }


def _remote(host: str) -> str:
    """SSH to a remote machine and get its tool coverage as JSON."""
    # Fixed SSH command, never shell-interpolated, using SSH config from purpose_metrics
    cmd = [
        "ssh", "-o", "ConnectTimeout=5", "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=accept-new",
        host,
        f"cd ~/.agents && PYTHONPATH=~/.agents/lib ~/.agents/venv/bin/python -c \"import tool_coverage; import json; "
        f"print(json.dumps(tool_coverage.local()))\"",
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        pass

    return None


def _macs() -> list[dict]:
    """Get list of registered machines from purpose_metrics."""
    try:
        return purpose_metrics._macs() or []
    except Exception:
        return []


def everywhere(macs: list[str] | None = None, remote=None, local_fn=None, reachability: dict[str, str] | None = None) -> list[dict]:
    """
    Get tool coverage from every registered machine (local + remote).

    Returns list of dicts, one per machine, with shape:
    {"machine": "...", "known": True/False, "tools": {...}, "error": "..."}

    If reachability is provided, skips machines that are not "green" or local.
    Unreachable machines are marked with "known": False and an error message.
    """
    if macs is None:
        try:
            macs_list = _macs()
            macs = [m["id"] for m in macs_list] if macs_list else []
        except Exception:
            macs = []

    if remote is None:
        remote = _remote

    if local_fn is None:
        local_fn = local

    result = []

    def _is_reachable(dev: str) -> bool:
        """Check if a device is reachable. None reachability = try all; otherwise only green."""
        return reachability is None or reachability.get(f"machine:{dev}") == "green"

    # Local machine
    try:
        local_result = local_fn()
        result.append({**local_result, "known": True})
    except Exception as e:
        result.append({"machine": machine_profile.registry_id(), "known": False, "error": str(e)[:200]})

    # Remote machines
    for mac in macs:
        if mac == machine_profile.registry_id():
            continue  # Already did local

        if not _is_reachable(mac):
            result.append({"machine": mac, "known": False, "error": "machine asleep or unreachable"})
            continue

        try:
            remote_json = remote(mac)
            if remote_json:
                data = json.loads(remote_json)
                result.append({**data, "known": True})
            else:
                result.append({"machine": mac, "known": False, "error": "SSH failed or no output"})
        except (json.JSONDecodeError, subprocess.SubprocessError, OSError) as e:
            result.append({"machine": mac, "known": False, "error": str(e)[:200]})

    return result


def rows(per: list[dict]) -> list[dict]:
    """Convert per-machine tool coverage into Health-card-shaped rows."""
    declared = declared_tools()

    rows_list = []
    for machine_data in per:
        machine_id = machine_data.get("machine", "unknown")

        if not machine_data.get("known"):
            rows_list.append({
                "id": f"tools:coverage:{machine_id}",
                "label": f"Declared tools on {machine_id}",
                "severity": "yellow",
                "detail": machine_data.get("error", "unreachable"),
                "value": None,
            })
            continue

        tools = machine_data.get("tools", {})
        missing = [name for name in declared if not tools.get(name, {}).get("found")]

        if not declared:
            severity = "green"
            detail = "No tools declared"
        elif not missing:
            severity = "green"
            detail = f"All {len(declared)} declared tools found"
        else:
            severity = "yellow"
            detail = f"{len(missing)}/{len(declared)} missing: {', '.join(sorted(missing)[:5])}"
            if len(missing) > 5:
                detail += f" (+{len(missing) - 5} more)"

        rows_list.append({
            "id": f"tools:coverage:{machine_id}",
            "label": f"Declared tools on {machine_id}",
            "severity": severity,
            "detail": detail,
            "value": {"total": len(declared), "missing": len(missing)},
        })

    return rows_list
