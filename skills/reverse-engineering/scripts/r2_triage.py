#!/usr/bin/env python3
"""
Radare2/Rizin static binary triage wrapper.

Wraps r2pipe to provide structured triage output: functions, strings, imports.
Requires authorization via the gate before analyzing any target.

Output format matches Ghidra wrapper for consistency.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Any, List, Optional

from authorization import AuthorizationGate, AuthorizationError


class R2TriageError(Exception):
    """Errors during radare2 triage."""
    pass


class R2Triage:
    """Radare2 static binary analysis wrapper."""

    def __init__(self, r2_path: Optional[str] = None, max_file_size: int = 500 * 1024 * 1024):
        """
        Initialize radare2 triage wrapper.

        Args:
            r2_path: Path to r2/rz binary (auto-detected if None)
            max_file_size: Maximum file size to analyze (default 500MB)
        """
        self.r2_path = r2_path or self._find_r2()
        self.max_file_size = max_file_size
        self._verify_r2()

    def _find_r2(self) -> str:
        """Find r2 or rz binary in PATH."""
        for name in ["rz", "r2"]:
            path = shutil.which(name)
            if path:
                return path
        raise R2TriageError("Neither r2 nor rz found in PATH")

    def _verify_r2(self) -> None:
        """Verify r2 is available and executable."""
        if not Path(self.r2_path).exists():
            raise R2TriageError(f"r2 binary not found: {self.r2_path}")

    def _validate_input(self, target_path: str) -> None:
        """Validate input file before analysis."""
        path = Path(target_path)

        if not path.exists():
            raise R2TriageError(f"File not found: {target_path}")

        if not path.is_file():
            raise R2TriageError(f"Not a file: {target_path}")

        try:
            size = path.stat().st_size
        except OSError as e:
            raise R2TriageError(f"Cannot stat file: {e}")

        if size == 0:
            raise R2TriageError("File is empty")

        if size > self.max_file_size:
            raise R2TriageError(
                f"File too large: {size} bytes (max {self.max_file_size})"
            )

        # Check readability
        try:
            with open(target_path, 'rb') as f:
                f.read(1)
        except PermissionError:
            raise R2TriageError(f"Permission denied reading file: {target_path}")
        except IOError as e:
            raise R2TriageError(f"Cannot read file: {e}")

    def _run_r2(self, target_path: str) -> Dict[str, Any]:
        """
        Run r2 in JSON mode and parse output.

        Returns:
            Structured analysis result
        """
        try:
            # Run r2 with JSON output
            result = subprocess.run(
                [self.r2_path, "-j", "-q", "-c", "aaa", target_path],
                capture_output=True,
                text=True,
                timeout=30
            )

            if result.returncode != 0:
                raise R2TriageError(f"r2 analysis failed: {result.stderr}")

            try:
                data = json.loads(result.stdout)
            except json.JSONDecodeError as e:
                raise R2TriageError(f"r2 output is not valid JSON: {e}")

            return data

        except subprocess.TimeoutExpired:
            raise R2TriageError("r2 analysis timed out")
        except Exception as e:
            raise R2TriageError(f"r2 execution failed: {e}")

    def _extract_triage_data(self, r2_output: Dict[str, Any]) -> Dict[str, Any]:
        """
        Extract structured triage data from r2 JSON output.

        Returns:
            Dict with keys: functions, strings, imports
        """
        result = {
            "functions": [],
            "strings": [],
            "imports": []
        }

        # Extract functions
        if "functions" in r2_output:
            for func in r2_output["functions"]:
                result["functions"].append({
                    "name": func.get("name", "unknown"),
                    "addr": func.get("offset", 0),
                    "size": func.get("size", 0)
                })

        # Extract strings
        if "strings" in r2_output:
            for string in r2_output["strings"]:
                result["strings"].append({
                    "string": string.get("string", ""),
                    "addr": string.get("vaddr", string.get("offset", 0)),
                    "size": string.get("size", 0)
                })

        # Extract imports (might be in imports or symbols section)
        imports_set = set()
        if "imports" in r2_output:
            for imp in r2_output["imports"]:
                imports_set.add(imp.get("name", ""))

        if "symbols" in r2_output:
            for sym in r2_output["symbols"]:
                if sym.get("bind") in ["GLOBAL", "WEAK"]:
                    imports_set.add(sym.get("name", ""))

        result["imports"] = sorted(list(imports_set))

        return result

    def analyze(self, target_path: str) -> Dict[str, Any]:
        """
        Analyze a binary via radare2.

        Args:
            target_path: Path to binary to analyze

        Returns:
            Structured analysis result
        """
        # Validate input
        self._validate_input(target_path)

        # Run analysis
        try:
            r2_output = self._run_r2(target_path)
        except R2TriageError:
            raise

        # Extract structured data
        result = self._extract_triage_data(r2_output)

        return result

    def _get_temp_dir(self) -> str:
        """Get a unique temporary directory for this run."""
        tmpdir = tempfile.mkdtemp(prefix="r2_triage_")
        return tmpdir


def main():
    """CLI interface for r2 triage."""
    if len(sys.argv) < 3:
        print(f"Usage: {sys.argv[0]} <allowlist> <target_binary>")
        sys.exit(1)

    allowlist_path = sys.argv[1]
    target_path = sys.argv[2]

    try:
        # Authorize target
        gate = AuthorizationGate(allowlist_path)
        gate.authorize(target_path)

        # Analyze
        triage = R2Triage()
        result = triage.analyze(target_path)

        print(json.dumps(result, indent=2))
        sys.exit(0)

    except AuthorizationError as e:
        print(f"DENIED: {e}", file=sys.stderr)
        sys.exit(1)
    except R2TriageError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
