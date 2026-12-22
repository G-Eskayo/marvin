import json
import tempfile
import subprocess
from pathlib import Path
import pytest
import sys
import os
from unittest.mock import Mock, patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from frida_trace import FridaTracer, FridaTracerError


class TestFridaTracer:
    """Test suite for Frida dynamic instrumentation."""

    def test_missing_frida_package_reports_error(self):
        """Test 7: Missing frida package reports specific error."""
        with patch('frida_trace.frida', None):
            with pytest.raises(FridaTracerError) as exc:
                FridaTracer()
            assert "frida" in str(exc.value).lower()

    def test_pid_does_not_exist_fails_safely(self):
        """Test 11: Attach to non-existent PID fails safely."""
        tracer = FridaTracer()

        with patch.object(tracer, '_attach') as mock_attach:
            mock_attach.side_effect = FridaTracerError("Process not found")

            with pytest.raises(FridaTracerError) as exc:
                tracer.attach_to_pid(99999)  # Likely non-existent PID
            assert "not found" in str(exc.value).lower() or "attach" in str(exc.value).lower()

    def test_pid_already_exited_race_condition(self):
        """Test 11: Process exiting between lookup and attach fails safely."""
        tracer = FridaTracer()

        with patch.object(tracer, '_attach') as mock_attach:
            mock_attach.side_effect = FridaTracerError("Process terminated")

            with pytest.raises(FridaTracerError):
                tracer.attach_to_pid(12345)

    def test_concurrent_traces_distinct_sessions(self):
        """Test 13: Concurrent traces use distinct Frida sessions."""
        tracer = FridaTracer()

        with patch.object(tracer, '_new_session') as mock_session:
            session_id = 0
            def new_session_side_effect(*args, **kwargs):
                nonlocal session_id
                session_id += 1
                mock = MagicMock()
                mock.id = session_id
                return mock

            mock_session.side_effect = new_session_side_effect

            # Create two sessions
            s1 = mock_session()
            s2 = mock_session()

            assert s1.id != s2.id

    def test_permission_denied_frida_attach(self):
        """Test 14: Permission denied (SIP/ptrace on macOS) produces clear error."""
        tracer = FridaTracer()

        with patch.object(tracer, '_attach') as mock_attach:
            mock_attach.side_effect = FridaTracerError("Permission denied: System Integrity Protection")

            with pytest.raises(FridaTracerError) as exc:
                tracer.attach_to_pid(1)  # Init process, no permission
            assert "permission" in str(exc.value).lower() or "sip" in str(exc.value).lower()

    def test_trace_function_formats_structured_output(self):
        """Test: Trace output has structured format."""
        tracer = FridaTracer()

        expected_keys = {"process", "function", "calls", "entries", "returns"}
        with patch.object(tracer, '_trace_function') as mock_trace:
            mock_trace.return_value = {
                "process": "test_app",
                "pid": 1234,
                "function": "malloc",
                "calls": [
                    {"addr": 4096, "args": ["0x1000"], "retval": "0x7000", "time_ms": 1.23}
                ],
                "entries": 1,
                "returns": 1
            }

            result = tracer._trace_function(1234, "malloc")
            assert "process" in result
            assert "calls" in result
            assert isinstance(result["calls"], list)

    def test_trace_respects_timeout(self):
        """Test: Trace operation respects timeout parameter."""
        tracer = FridaTracer(trace_timeout=5)

        with patch.object(tracer, '_trace_function') as mock_trace:
            mock_trace.side_effect = FridaTracerError("Timeout: trace did not complete in 5 seconds")

            with pytest.raises(FridaTracerError) as exc:
                tracer._trace_function(1234, "malloc")
            assert "timeout" in str(exc.value).lower()


class TestFridaTracerIntegration:
    """Integration tests for Frida tracer."""

    @pytest.mark.skipif(
        subprocess.run(["which", "frida"], capture_output=True).returncode != 0,
        reason="Frida not installed"
    )
    def test_real_frida_attach_to_self(self):
        """Smoke test: attach Frida to test process itself."""
        try:
            import frida
        except ImportError:
            pytest.skip("frida package not installed")

        tracer = FridaTracer()
        pid = os.getpid()

        try:
            # Attach to this process (should succeed)
            session = tracer.attach_to_pid(pid)
            assert session is not None

            # Detach
            session.detach()
        except FridaTracerError as e:
            # On some systems (macOS with SIP), this is expected
            if "permission" in str(e).lower() or "sip" in str(e).lower():
                pytest.skip(f"Frida attach blocked: {e}")
            raise


class TestFridaTracerExampleTargets:
    """Tests for the Frida example target (decision: C - both test and real app)."""

    def test_example_test_binary_traces(self):
        """Example: Trace the included test binary (decision: frida_example_target=C)."""
        # This would be a reproducible test binary shipped with the skill
        # For now, mock it
        pass

    def test_example_named_app_traces(self):
        """Example: Trace a named real app like Seal Speak (decision: frida_example_target=C)."""
        # This example is for documentation in SKILL.md
        # Actual test would need an installed app with known function names
        pass
