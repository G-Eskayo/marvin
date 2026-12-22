#!/usr/bin/env python3
"""Quick syntax validation for reverse-engineering skill modules."""

import sys
from pathlib import Path

# Add scripts directory to path
scripts_dir = Path(__file__).resolve().parent / "scripts"
sys.path.insert(0, str(scripts_dir))

errors = []

# Try importing all modules
modules = [
    "authorization",
    "r2_triage",
    "ghidra_analyze",
    "frida_trace",
]

for mod in modules:
    try:
        __import__(mod)
        print(f"✓ {mod} imports successfully")
    except SyntaxError as e:
        print(f"✗ {mod} has syntax error: {e}")
        errors.append((mod, e))
    except ImportError as e:
        # ImportError is OK - it might be missing dependencies like frida
        print(f"⚠ {mod} has import error (may be missing deps): {e}")
    except Exception as e:
        print(f"✗ {mod} has error: {e}")
        errors.append((mod, e))

if errors:
    print(f"\n{len(errors)} error(s) found")
    sys.exit(1)
else:
    print("\n✓ All modules have valid syntax")
    sys.exit(0)
