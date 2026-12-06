#!/usr/bin/env python3
"""zizmor_check.py — GitHub Actions workflow security scanning (marvin#1507).

Wraps zizmor (https://github.com/woodruffw/zizmor) to scan .github/workflows/*.yml and
onboarding templates in config/onboarding/*/ci.yml. Output is passed through; failed scans
raise loudly (never silent "clean" on a missing or crashed tool). Pure gate function accepts
a list of findings and returns exit code 0 (clean), 1 (high/medium findings), or 3 (tool
missing/crashed).

    zizmor_check.py ci [paths...]     CI entry point: scan paths, return exit code
    zizmor_check.py --help            show docstring
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

__version__ = "1.0.0"

EXIT_CLEAN = 0
EXIT_FINDINGS = 1
EXIT_TOOL_MISSING = 3


def find_zizmor() -> str | None:
    """Return the path to zizmor, or None if not found."""
    return shutil.which("zizmor")


def run_zizmor(tool: str, paths: list[str]) -> dict:
    """Run zizmor on paths, return parsed JSON findings.

    Args:
        tool: path to the zizmor binary
        paths: list of paths or globs to scan

    Returns:
        dict with 'findings' key (list of finding dicts) and 'metadata' key

    Raises:
        RuntimeError: if zizmor isn't installed, crashes, or returns unparseable JSON
    """
    if not tool or not Path(tool).is_file():
        raise RuntimeError(f"zizmor not found or not a file: {tool}")

    cmd = [tool, "--format", "json", *paths]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError as e:
        raise RuntimeError(f"zizmor failed to run: {e}") from e
    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"zizmor timed out after 300s") from e

    if p.returncode == 3:
        raise RuntimeError(f"zizmor tool missing or configuration error")

    try:
        output = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"zizmor returned unparseable JSON: {e}\nstdout: {p.stdout[:500]}") from e

    return output


def _severity(finding: dict) -> str | None:
    """Extract severity level from a zizmor finding."""
    # zizmor's JSON schema: { "determinations": { "severity": "HIGH" | "MEDIUM" | "LOW" } }
    # or top-level "severity" field
    if "severity" in finding:
        return finding.get("severity", "").upper()
    determinations = finding.get("determinations", {})
    if isinstance(determinations, dict):
        return determinations.get("severity", "").upper()
    return None


def gate(findings: list[dict]) -> tuple[int, str]:
    """Judge findings and return (exit_code, report).

    High and medium findings fail (exit 1); low and informational pass (exit 0).

    Args:
        findings: list of finding dicts from zizmor

    Returns:
        (exit_code, report_text) where exit_code is 0 (clean), 1 (findings), or 3 (error)
    """
    if not findings:
        return EXIT_CLEAN, "zizmor: no findings"

    high = []
    medium = []
    low = []

    for f in findings:
        severity = _severity(f)
        if severity == "HIGH":
            high.append(f)
        elif severity == "MEDIUM":
            medium.append(f)
        elif severity == "LOW":
            low.append(f)

    report_lines = []
    if high:
        report_lines.append(f"zizmor: {len(high)} high severity findings")
        for f in high:
            path = f.get("path", "?")
            check = f.get("check_name", "?")
            message = f.get("message", "")
            report_lines.append(f"  {path}: {check} — {message}")

    if medium:
        report_lines.append(f"zizmor: {len(medium)} medium severity findings")
        for f in medium:
            path = f.get("path", "?")
            check = f.get("check_name", "?")
            message = f.get("message", "")
            report_lines.append(f"  {path}: {check} — {message}")

    if low:
        report_lines.append(f"zizmor: {len(low)} low severity findings (non-blocking)")

    report = "\n".join(report_lines)
    exit_code = EXIT_FINDINGS if (high or medium) else EXIT_CLEAN
    return exit_code, report


def ci(repo: Path = Path.cwd(), paths: list[str] | None = None) -> int:
    """CI entry point: scan paths and return exit code.

    Args:
        repo: repository root (unused, runs from cwd)
        paths: list of paths to scan; if None, scan default locations

    Returns:
        exit code: 0 (clean), 1 (findings), 3 (tool missing/error)
    """
    if paths is None:
        paths = [".github/workflows", "config/onboarding"]

    tool = find_zizmor()
    if not tool:
        print("zizmor_check: zizmor not installed; refusing to report clean without it", file=sys.stderr)
        return EXIT_TOOL_MISSING

    try:
        output = run_zizmor(tool, paths)
    except RuntimeError as e:
        print(f"zizmor_check: {e}", file=sys.stderr)
        return EXIT_TOOL_MISSING

    findings = output.get("findings", [])
    exit_code, report = gate(findings)
    print(report)
    return exit_code


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "--help":
        print(__doc__)
        return 0
    if argv[0] == "ci":
        paths = argv[1:] if len(argv) > 1 else None
        return ci(paths=paths)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
