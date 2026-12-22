#!/usr/bin/env python3
"""
Authorization gate for reverse-engineering tools.

Prevents execution of tools (Ghidra, radare2, Frida) on unauthorized targets.
Uses path + content hash matching from an allowlist file.

Gate mechanism: B (path + content hash)
- Ensures the binary hasn't changed since authorization
- Prevents analyzing modified or unexpected binaries
- Rejects shell metacharacters in target strings
"""

import json
import hashlib
import sys
from pathlib import Path
from typing import Dict, Any


class AuthorizationError(Exception):
    """Raised when a target is not authorized."""
    pass


class AuthorizationGate:
    """Authorization gate for RE tool targets."""

    HASH_ALGORITHM = "sha256"
    CHUNK_SIZE = 65536

    def __init__(self, allowlist_path: str):
        """Initialize gate with an allowlist file path."""
        self.allowlist_path = Path(allowlist_path)
        self._allowlist = None

    def _load_allowlist(self) -> Dict[str, Any]:
        """Load and parse the allowlist file. Fails closed on any error."""
        if not self.allowlist_path.exists():
            raise AuthorizationError(
                f"Allowlist file not found: {self.allowlist_path}"
            )

        if self.allowlist_path.stat().st_size == 0:
            raise AuthorizationError(
                f"Allowlist file is empty: {self.allowlist_path}"
            )

        try:
            with open(self.allowlist_path, 'r') as f:
                data = json.load(f)
            if not data:
                raise AuthorizationError("Allowlist is empty")
            return data
        except json.JSONDecodeError as e:
            raise AuthorizationError(
                f"Allowlist JSON parse error: {e}"
            )

    @property
    def allowlist(self) -> Dict[str, Any]:
        """Lazy-load the allowlist."""
        if self._allowlist is None:
            self._allowlist = self._load_allowlist()
        return self._allowlist

    def _has_shell_metacharacters(self, target: str) -> bool:
        """Check if target contains shell metacharacters."""
        dangerous_chars = [';', '|', '&', '$', '`', '(', ')', '<', '>', '\n', '\r']
        return any(char in target for char in dangerous_chars)

    def _get_file_hash(self, path: str) -> str:
        """Compute hash of a file."""
        path_obj = Path(path)
        if not path_obj.exists():
            raise AuthorizationError(f"File not found: {path}")
        if not path_obj.is_file():
            raise AuthorizationError(f"Not a file: {path}")

        hash_obj = hashlib.new(self.HASH_ALGORITHM)
        try:
            with open(path_obj, 'rb') as f:
                while chunk := f.read(self.CHUNK_SIZE):
                    hash_obj.update(chunk)
        except (IOError, OSError) as e:
            raise AuthorizationError(f"Cannot read file {path}: {e}")

        return hash_obj.hexdigest()

    def authorize(self, target: str) -> bool:
        """
        Check if a target is authorized.

        Args:
            target: Path or process ID to authorize

        Returns:
            True if authorized, raises AuthorizationError otherwise

        Raises:
            AuthorizationError: If target is not authorized, file is missing,
                               hash doesn't match, or target contains shell metacharacters
        """
        # Reject shell metacharacters
        if self._has_shell_metacharacters(target):
            raise AuthorizationError(
                f"Target contains shell metacharacters: {target}"
            )

        # Resolve to real path (follows symlinks, normalizes ..)
        try:
            real_path = Path(target).resolve()
            normalized_target = str(real_path)
        except (ValueError, RuntimeError) as e:
            raise AuthorizationError(
                f"Cannot resolve target path {target}: {e}"
            )

        # Check if resolved path is in allowlist
        allowlist = self.allowlist

        if normalized_target not in allowlist:
            raise AuthorizationError(
                f"Target not in authorization allowlist: {normalized_target}"
            )

        entry = allowlist[normalized_target]

        # Verify hash matches
        try:
            current_hash = self._get_file_hash(normalized_target)
        except AuthorizationError:
            raise

        expected_hash = entry.get("hash")
        if not expected_hash:
            raise AuthorizationError(
                f"Allowlist entry missing hash for {normalized_target}"
            )

        if current_hash != expected_hash:
            raise AuthorizationError(
                f"Hash mismatch for {normalized_target}. "
                f"Expected {expected_hash}, got {current_hash}. "
                f"Binary may have been modified."
            )

        return True


def main():
    """CLI interface for authorization gate testing."""
    if len(sys.argv) < 3:
        print(f"Usage: {sys.argv[0]} <allowlist_path> <target_path>")
        sys.exit(1)

    allowlist_path = sys.argv[1]
    target_path = sys.argv[2]

    try:
        gate = AuthorizationGate(allowlist_path)
        gate.authorize(target_path)
        print(f"AUTHORIZED: {target_path}")
        sys.exit(0)
    except AuthorizationError as e:
        print(f"DENIED: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
