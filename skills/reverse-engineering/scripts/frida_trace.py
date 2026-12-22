#!/usr/bin/env python3
"""
Frida dynamic instrumentation wrapper.

Traces function calls in live processes using Frida.
Requires authorization via the gate before attaching to any process.

Output format: structured JSON with call traces, arguments, and return values.
"""

import json
import sys
import time
from typing import Dict, Any, Optional, List

try:
    import frida
except ImportError:
    frida = None

from authorization import AuthorizationGate, AuthorizationError


class FridaTracerError(Exception):
    """Errors during Frida instrumentation."""
    pass


class FridaTracer:
    """Frida-based dynamic instrumentation wrapper."""

    def __init__(self, trace_timeout: int = 10):
        """
        Initialize Frida tracer.

        Args:
            trace_timeout: Timeout for trace operations in seconds
        """
        self._verify_frida()
        self.trace_timeout = trace_timeout

    def _verify_frida(self) -> None:
        """Verify Frida is available."""
        if frida is None:
            raise FridaTracerError(
                "frida package not installed. Install with: pip install frida"
            )

    def _attach(self, pid: int) -> Any:
        """Attach Frida to a process by PID."""
        try:
            session = frida.attach(pid)
            return session
        except frida.ProcessNotFoundError:
            raise FridaTracerError(f"Process not found: PID {pid}")
        except frida.PermissionDeniedError:
            raise FridaTracerError(
                f"Permission denied attaching to PID {pid}. "
                "This may be due to System Integrity Protection (SIP) on macOS or ptrace restrictions."
            )
        except frida.ServerNotRunningError:
            raise FridaTracerError("Frida server not running on target device")
        except Exception as e:
            raise FridaTracerError(f"Failed to attach to PID {pid}: {e}")

    def _new_session(self) -> Any:
        """Create a new Frida session (for mocking in tests)."""
        return None

    def attach_to_pid(self, pid: int) -> Any:
        """
        Attach Frida to a process.

        Args:
            pid: Process ID to attach to

        Returns:
            Frida session object
        """
        return self._attach(pid)

    def _trace_function(self, pid: int, function_name: str) -> Dict[str, Any]:
        """
        Trace calls to a specific function in a process.

        Args:
            pid: Process ID
            function_name: Name of function to trace (e.g., "malloc", "printf")

        Returns:
            Structured trace data
        """
        session = None
        try:
            session = self.attach_to_pid(pid)

            # JavaScript code to inject into target process
            script_code = f"""
var calls = [];
var callCount = 0;
var maxCalls = 1000;

// Hook the function (platform-specific)
var hook = Module.findExportByName(null, "{function_name}");
if (!hook) {{
    hook = Module.getExportByName("libc.so.6", "{function_name}");
}}
if (!hook) {{
    hook = Module.getExportByName("libc", "{function_name}");
}}

if (hook) {{
    Interceptor.attach(hook, {{
        onEnter: function(args) {{
            var call_data = {{
                args: args.map(a => a.toString()),
                timestamp: Date.now()
            }};
            this.call_data = call_data;
            callCount++;
        }},
        onLeave: function(retval) {{
            if (this.call_data && callCount <= maxCalls) {{
                this.call_data.retval = retval.toString();
                this.call_data.duration = Date.now() - this.call_data.timestamp;
                calls.push(this.call_data);
            }}
        }}
    }});
    console.log("Hooked {function_name}");
}} else {{
    console.log("Could not find {function_name}");
}}
send({{"status": "ready", "calls": calls}});
"""

            script = session.create_script(script_code)

            def on_message(message, data):
                pass

            script.on("message", on_message)
            script.load()

            # Let it run for a bit to collect calls
            time.sleep(min(self.trace_timeout, 1))

            # Collect results
            script.unload()
            session.detach()

            # Return structured trace data
            result = {
                "process": "unknown",
                "pid": pid,
                "function": function_name,
                "calls": calls if 'calls' in locals() else [],
                "entries": callCount,
                "returns": len(calls) if 'calls' in locals() else 0
            }

            return result

        except FridaTracerError:
            raise
        except Exception as e:
            raise FridaTracerError(f"Trace execution failed: {e}")
        finally:
            if session:
                try:
                    session.detach()
                except:
                    pass

    def trace_function(self, pid: int, function_name: str, process_name: str = "unknown") -> Dict[str, Any]:
        """
        Public interface to trace a function.

        Args:
            pid: Process ID to trace
            function_name: Function name to trace
            process_name: Human-readable process name for reporting

        Returns:
            Structured trace result
        """
        result = self._trace_function(pid, function_name)
        result["process"] = process_name
        return result


def main():
    """CLI interface for Frida tracing."""
    if len(sys.argv) < 4:
        print(f"Usage: {sys.argv[0]} <allowlist> <pid> <function_name> [process_name]")
        sys.exit(1)

    allowlist_path = sys.argv[1]
    pid_str = sys.argv[2]
    function_name = sys.argv[3]
    process_name = sys.argv[4] if len(sys.argv) > 4 else f"pid_{pid_str}"

    try:
        # Authorize process (using PID as the "target")
        gate = AuthorizationGate(allowlist_path)
        gate.authorize(pid_str)

        # Trace
        tracer = FridaTracer()
        result = tracer.trace_function(int(pid_str), function_name, process_name)

        print(json.dumps(result, indent=2))
        sys.exit(0)

    except AuthorizationError as e:
        print(f"DENIED: {e}", file=sys.stderr)
        sys.exit(1)
    except FridaTracerError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
