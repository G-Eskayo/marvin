#!/usr/bin/env python3
"""
Ghidra headless analysis wrapper.

Wraps analyzeHeadless to provide structured triage output matching r2_triage format.
Uses a temporary project directory per run to avoid state leaks.
Requires authorization via the gate before analyzing any target.

Output format matches r2_triage for consistency: functions, strings, imports.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, Any, Optional

from authorization import AuthorizationGate, AuthorizationError


class GhidraAnalyzerError(Exception):
    """Errors during Ghidra analysis."""
    pass


class GhidraAnalyzer:
    """Ghidra headless analysis wrapper."""

    def __init__(
        self,
        ghidra_home: Optional[str] = None,
        ghidra_headless_path: Optional[str] = None,
        max_file_size: int = 500 * 1024 * 1024
    ):
        """
        Initialize Ghidra analyzer.

        Args:
            ghidra_home: Path to Ghidra installation home
            ghidra_headless_path: Path to analyzeHeadless script
            max_file_size: Maximum file size to analyze (default 500MB)
        """
        self.ghidra_home = Path(ghidra_home or self._find_ghidra_home())
        self.ghidra_headless_path = ghidra_headless_path or self._find_analyzeheadless()
        self.max_file_size = max_file_size
        self._verify_ghidra()

    def _find_ghidra_home(self) -> str:
        """Find Ghidra installation."""
        # Check environment variable
        if ghidra_home := os.environ.get('GHIDRA_HOME'):
            return ghidra_home

        # Check common install locations
        common_paths = [
            Path.home() / '.ghidra' / 'ghidra_latest',
            Path('/opt/ghidra'),
            Path('/usr/local/ghidra'),
        ]

        for path in common_paths:
            if path.exists():
                return str(path)

        raise GhidraAnalyzerError("Ghidra installation not found")

    def _find_analyzeheadless(self) -> str:
        """Find analyzeHeadless script."""
        script = self.ghidra_home / 'support' / 'analyzeHeadless'
        if script.exists():
            return str(script)

        script_bat = self.ghidra_home / 'support' / 'analyzeHeadless.bat'
        if script_bat.exists():
            return str(script_bat)

        raise GhidraAnalyzerError(
            f"analyzeHeadless not found in {self.ghidra_home}/support"
        )

    def _verify_ghidra(self) -> None:
        """Verify Ghidra is available."""
        if not Path(self.ghidra_headless_path).exists():
            raise GhidraAnalyzerError(
                f"analyzeHeadless not found: {self.ghidra_headless_path}"
            )

    def _validate_input(self, target_path: str) -> None:
        """Validate input file before analysis."""
        path = Path(target_path)

        if not path.exists():
            raise GhidraAnalyzerError(f"File not found: {target_path}")

        if not path.is_file():
            raise GhidraAnalyzerError(f"Not a file: {target_path}")

        try:
            size = path.stat().st_size
        except OSError as e:
            raise GhidraAnalyzerError(f"Cannot stat file: {e}")

        if size == 0:
            raise GhidraAnalyzerError("File is empty")

        if size > self.max_file_size:
            raise GhidraAnalyzerError(
                f"File too large: {size} bytes (max {self.max_file_size})"
            )

        try:
            with open(target_path, 'rb') as f:
                f.read(1)
        except PermissionError:
            raise GhidraAnalyzerError(f"Permission denied reading file: {target_path}")
        except IOError as e:
            raise GhidraAnalyzerError(f"Cannot read file: {e}")

    def _get_project_dir(self) -> str:
        """Get a unique temporary project directory."""
        tmpdir = tempfile.mkdtemp(prefix="ghidra_project_")
        return tmpdir

    def _cleanup_project_dir(self, project_dir: str) -> None:
        """Clean up Ghidra project directory."""
        try:
            shutil.rmtree(project_dir)
        except Exception as e:
            # Log but don't fail if cleanup has issues
            pass

    def _run_ghidra_headless(self, project_dir: str, target_path: str) -> Dict[str, Any]:
        """
        Run analyzeHeadless and collect results.

        Returns:
            Structured analysis result
        """
        project_name = Path(project_dir).name

        try:
            # Run analyzeHeadless with post-analysis script
            cmd = [
                self.ghidra_headless_path,
                project_dir,
                project_name,
                "-import", target_path,
                "-postScript", "ExportTriage.py",
                "-scriptPath", str(Path(__file__).parent / "ghidra_scripts"),
            ]

            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=120
            )

            if result.returncode != 0:
                raise GhidraAnalyzerError(f"analyzeHeadless failed: {result.stderr}")

            # Parse output (ExportTriage.py writes JSON to stdout)
            try:
                data = json.loads(result.stdout)
            except json.JSONDecodeError as e:
                raise GhidraAnalyzerError(f"Ghidra output is not valid JSON: {e}")

            return data

        except subprocess.TimeoutExpired:
            raise GhidraAnalyzerError("Ghidra analysis timed out")
        except Exception as e:
            raise GhidraAnalyzerError(f"Ghidra execution failed: {e}")

    def analyze(self, target_path: str) -> Dict[str, Any]:
        """
        Analyze a binary via Ghidra headless.

        Args:
            target_path: Path to binary to analyze

        Returns:
            Structured analysis result
        """
        # Validate input
        self._validate_input(target_path)

        # Create temporary project directory
        project_dir = self._get_project_dir()

        try:
            # Run analysis
            result = self._run_ghidra_headless(project_dir, target_path)
            return result
        finally:
            # Always clean up project directory
            self._cleanup_project_dir(project_dir)


def main():
    """CLI interface for Ghidra triage."""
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
        analyzer = GhidraAnalyzer()
        result = analyzer.analyze(target_path)

        print(json.dumps(result, indent=2))
        sys.exit(0)

    except AuthorizationError as e:
        print(f"DENIED: {e}", file=sys.stderr)
        sys.exit(1)
    except GhidraAnalyzerError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
