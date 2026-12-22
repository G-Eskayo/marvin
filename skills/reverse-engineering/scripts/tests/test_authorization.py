import json
import hashlib
import tempfile
import subprocess
from pathlib import Path
import pytest
import sys
import os

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from authorization import AuthorizationGate, AuthorizationError


@pytest.fixture
def temp_allowlist():
    """Create a temporary allowlist file for testing."""
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
        # Test 1: Exact path match
        # Test 2: Content hash match
        allowlist = {
            "/path/to/authorized/binary": {
                "hash": "abc123def456",
                "reason": "my own app"
            },
            "/path/to/another/binary": {
                "hash": "xyz789",
                "reason": "pentest engagement"
            }
        }
        json.dump(allowlist, f)
        f.flush()
        path = f.name
    yield path
    os.unlink(path)


@pytest.fixture
def gate(temp_allowlist):
    """Create an authorization gate with temp allowlist."""
    return AuthorizationGate(temp_allowlist)


class TestAuthorizationGate:
    """Test 1-6, 15: Authorization gate tests."""

    def test_target_on_allowlist_passes(self, gate):
        """Test 1: Target on allowlist with correct hash passes."""
        # Mock the hash function to return the expected hash
        gate._get_file_hash = lambda p: "abc123def456"
        result = gate.authorize("/path/to/authorized/binary")
        assert result is True

    def test_target_not_on_allowlist_rejected(self, gate):
        """Test 1: Target not on allowlist is rejected."""
        with pytest.raises(AuthorizationError) as exc:
            gate.authorize("/path/to/unauthorized/binary")
        assert "not authorized" in str(exc.value).lower()

    def test_missing_allowlist_fails_closed(self, gate):
        """Test 2: Missing allowlist file denies all access."""
        gate_no_file = AuthorizationGate("/nonexistent/allowlist.json")
        with pytest.raises(AuthorizationError) as exc:
            gate_no_file.authorize("/any/path")
        assert "allowlist" in str(exc.value).lower()

    def test_empty_allowlist_fails_closed(self):
        """Test 2: Empty allowlist denies all access."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            json.dump({}, f)
            f.flush()
            path = f.name
        try:
            gate = AuthorizationGate(path)
            with pytest.raises(AuthorizationError):
                gate.authorize("/any/path")
        finally:
            os.unlink(path)

    def test_malformed_allowlist_fails_closed(self):
        """Test 3: Malformed JSON allowlist fails with parse error."""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
            f.write("{invalid json")
            f.flush()
            path = f.name
        try:
            gate = AuthorizationGate(path)
            with pytest.raises(AuthorizationError) as exc:
                gate.authorize("/any/path")
            assert "parse" in str(exc.value).lower() or "json" in str(exc.value).lower()
        finally:
            os.unlink(path)

    def test_symlink_resolution_resolves_to_real_path(self, gate):
        """Test 4: Symlinks are resolved to real path before checking."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create a real file
            real_file = Path(tmpdir) / "real_binary"
            real_file.write_text("binary content")

            # Create a symlink
            symlink = Path(tmpdir) / "symlink_to_binary"
            symlink.symlink_to(real_file)

            # Add the real path to allowlist
            allowlist_data = {
                str(real_file): {
                    "hash": "abc123",
                    "reason": "test"
                }
            }
            with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
                json.dump(allowlist_data, f)
                f.flush()
                allowlist_path = f.name

            try:
                gate = AuthorizationGate(allowlist_path)
                gate._get_file_hash = lambda p: "abc123"
                # Accessing via symlink should resolve to real path and pass
                result = gate.authorize(str(symlink))
                assert result is True
            finally:
                os.unlink(allowlist_path)

    def test_path_traversal_bypass_rejected(self, gate):
        """Test 4: Path traversal (../) attempts are rejected."""
        # Even if ../binary resolves to an authorized path,
        # accessing via path traversal should be rejected
        with pytest.raises(AuthorizationError):
            gate.authorize("/path/to/../../other/path")

    def test_prefix_substring_no_match(self, gate):
        """Test 5: Prefix/substring matches do not pass authorization."""
        # /path/to/authorized/binary/extra should NOT match /path/to/authorized/binary
        with pytest.raises(AuthorizationError):
            gate.authorize("/path/to/authorized/binary/extra")

    def test_similar_name_no_match(self, gate):
        """Test 5: Similar names do not match (typo prevention)."""
        # /path/to/authorized/binary2 should NOT match /path/to/authorized/binary
        with pytest.raises(AuthorizationError):
            gate.authorize("/path/to/authorized/binary2")

    def test_command_injection_via_target_rejected(self, gate):
        """Test 6: Shell metacharacters in target are rejected/escaped."""
        with pytest.raises(AuthorizationError):
            gate.authorize("/path/to/binary; rm -rf /")

        with pytest.raises(AuthorizationError):
            gate.authorize("/path/to/binary`whoami`")

    def test_hash_mismatch_rejected(self, gate):
        """Test 15: Stale authorization (hash mismatch) is rejected."""
        gate._get_file_hash = lambda p: "different_hash"
        with pytest.raises(AuthorizationError) as exc:
            gate.authorize("/path/to/authorized/binary")
        assert "hash" in str(exc.value).lower() or "mismatch" in str(exc.value).lower()


class TestAuthorizationGateIntegration:
    """Integration tests with real filesystem."""

    def test_real_file_authorization(self):
        """Integration test: authorize a real file and check it."""
        with tempfile.TemporaryDirectory() as tmpdir:
            test_binary = Path(tmpdir) / "test_binary"
            test_binary.write_bytes(b"test content")

            # Compute actual hash
            actual_hash = hashlib.sha256(test_binary.read_bytes()).hexdigest()

            # Create allowlist
            allowlist_data = {
                str(test_binary): {
                    "hash": actual_hash,
                    "reason": "test binary"
                }
            }
            allowlist_file = Path(tmpdir) / "allowlist.json"
            allowlist_file.write_text(json.dumps(allowlist_data))

            gate = AuthorizationGate(str(allowlist_file))
            result = gate.authorize(str(test_binary))
            assert result is True

    def test_modified_binary_rejected(self):
        """Integration test: modified binary is rejected."""
        with tempfile.TemporaryDirectory() as tmpdir:
            test_binary = Path(tmpdir) / "test_binary"
            test_binary.write_bytes(b"original content")

            # Compute hash of original
            original_hash = hashlib.sha256(test_binary.read_bytes()).hexdigest()

            # Create allowlist with original hash
            allowlist_data = {
                str(test_binary): {
                    "hash": original_hash,
                    "reason": "test binary"
                }
            }
            allowlist_file = Path(tmpdir) / "allowlist.json"
            allowlist_file.write_text(json.dumps(allowlist_data))

            # Modify the binary
            test_binary.write_bytes(b"modified content")

            gate = AuthorizationGate(str(allowlist_file))
            with pytest.raises(AuthorizationError):
                gate.authorize(str(test_binary))
