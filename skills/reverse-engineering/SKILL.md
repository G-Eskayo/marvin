---
name: reverse-engineering
description: Static and dynamic binary analysis on owned/authorized targets. Wraps Ghidra headless, radare2, and Frida for agent-automatable RE.
---

# Reverse-engineering skill

Provides agent-automatable binary analysis on **owned and explicitly authorized targets only**. No unauthorized analysis — same actor/gain discipline as `security-sweep`.

Three separate tools, each called independently after authorization:

1. **Static analysis**: radare2 (`r2_triage.py`) or Ghidra (`ghidra_analyze.sh`)
2. **Dynamic instrumentation**: Frida (`frida_trace.py`)

All three use a shared authorization gate: targets are verified against an allowlist (path + content hash) before any tool runs.

## Actor and gain

- **Actor**: Gil (the system owner)
- **Gain**: The ability to perform static and dynamic analysis on binaries of his own design or of systems he owns or has explicit authorization to test
- **Boundary**: No analysis of binaries not on the authorized list; no access to processes blocked by OS restrictions (SIP on macOS, SELinux, etc.)

## Authorization gate

Targets are matched by:
- **Real path** (symlinks resolved, `../` normalized)
- **Content hash** (SHA256 of file bytes)

Both must match an entry in the allowlist. If a binary is modified after authorization, the hash no longer matches and the analysis is rejected.

**Gate mechanism**: B (path + content hash)
- **Why**: Binaries change after authorization. A content hash ensures we analyze the exact binary that was reviewed and authorized, not a modified version.
- **Allowlist file format**: JSON, path → {hash, reason}
  ```json
  {
    "/path/to/my/app": {
      "hash": "abc123def456...",
      "reason": "my own app"
    },
    "/path/to/pentest/target": {
      "hash": "xyz789...",
      "reason": "pentest engagement, authorized until 2026-12-31"
    }
  }
  ```

**Gate rejects**:
- Targets not on the allowlist
- Targets with hash mismatch (modified binaries)
- Shell metacharacters in target strings (`; | & $ backtick`, etc.)
- Path traversal attempts (`../`)

## Tools

### Radare2 triage (`r2_triage.py`)

Static analysis via radare2/rizin. Fastest for quick function/string enumeration.

**Usage**:
```bash
python skills/reverse-engineering/scripts/r2_triage.py <allowlist> <binary_path>
```

**Output** (JSON):
```json
{
  "functions": [
    {"name": "main", "addr": 4096, "size": 100},
    {"name": "malloc", "addr": 4200, "size": 50}
  ],
  "strings": [
    {"string": "hello world", "addr": 8192, "size": 11},
    {"string": "error", "addr": 8203, "size": 5}
  ],
  "imports": ["printf", "malloc", "exit"]
}
```

**Requirements**: radare2 or rizin installed, r2pipe Python package

### Ghidra headless (`ghidra_analyze.sh`)

Static analysis via Ghidra's `analyzeHeadless` script. More comprehensive than radare2 for large binaries.

**Usage**:
```bash
python skills/reverse-engineering/scripts/ghidra_analyze.py <allowlist> <binary_path>
```

**Output**: Same structure as radare2

**Requirements**: Ghidra installation, `GHIDRA_HOME` environment variable set

### Frida instrumentation (`frida_trace.py`)

Dynamic instrumentation: attach to live processes and trace function calls.

**Usage**:
```bash
python skills/reverse-engineering/scripts/frida_trace.py <allowlist> <pid> <function_name> [process_name]
```

**Example** (decision: frida_example_target=C, using test binary):
```bash
# Trace malloc calls in a test process
python skills/reverse-engineering/scripts/frida_trace.py ~/.authorized_targets.json 1234 malloc test_app
```

**Output** (JSON):
```json
{
  "process": "test_app",
  "pid": 1234,
  "function": "malloc",
  "calls": [
    {
      "args": ["0x1000"],
      "retval": "0x7f0000",
      "timestamp": 1702500000000,
      "duration": 2
    }
  ],
  "entries": 42,
  "returns": 42
}
```

**Requirements**: Frida installed, Python frida package, permissions to ptrace (blocked by SIP on macOS for privileged processes)

## Permitted use

- Analyze your own binaries (own design, own build)
- Analyze systems you own or operate
- Analyze targets of authorized security engagements (with written authorization kept on file)

## Dispatch

**Host placement** (decision: host_placement=A): mac-mini-2012 only
- Uses the existing `security` tag (ADR 0069)
- Never falls back to a Mac
- These tools and this work belong on the dedicated security/network host

**Requirement**: macOS/Linux only (not Windows)

## Installing tools

Run the provisioning check:
```bash
bash skills/reverse-engineering/install.sh
```

It verifies (doesn't auto-install):
- **radare2** / **rizin**: For static analysis (optional, pick one)
  - Install: `brew install radare2` or `apt install radare2` or `dnf install radare2`
  - Python: `pip install r2pipe`
- **Ghidra**: For headless analysis (optional)
  - Install: download from https://ghidra-sre.org/, set `GHIDRA_HOME`
- **Frida**: For dynamic instrumentation (optional)
  - Install: `brew install frida` or `pip install frida`

At least one static tool (radare2 or Ghidra) is required; Frida is optional.

## Limitations

- **Radare2**: Fastest for quick triage, less comprehensive than Ghidra
- **Ghidra**: More thorough, slower, requires Java
- **Frida**: Requires live process, subject to OS permissions (SIP, SELinux); no access to system processes or privileged services on a default macOS install
- **IDA**: Explicitly deferred — not in scope yet, revisit if licensed

## See also

- Authorization gate design: `skills/reverse-engineering/scripts/authorization.py`
- Tests: `skills/reverse-engineering/scripts/tests/`
- Allowlist file location: `~/.authorized_targets.json` (expected location, schema in `CONTEXT.md`)
