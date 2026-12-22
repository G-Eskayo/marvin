#!/bin/bash
#
# Provisioning check for reverse-engineering skill tools.
# Verifies (does not auto-install) that required tools are present.
# Host placement: mac-mini-2012 (security box) only.

set -e

echo "Checking reverse-engineering skill dependencies..."
echo ""

MISSING=0
OPTIONAL=0

# Check for static analysis tools (at least one required)
HAS_STATIC=0

if command -v radare2 &> /dev/null; then
    echo "✓ radare2 found"
    HAS_STATIC=1

    # Check r2pipe Python package
    if python3 -c "import r2pipe" 2>/dev/null; then
        echo "  ✓ r2pipe Python package found"
    else
        echo "  ✗ r2pipe Python package NOT found (install: pip install r2pipe)"
        MISSING=1
    fi
elif command -v rz &> /dev/null; then
    echo "✓ rizin found"
    HAS_STATIC=1

    # Check r2pipe Python package (works with rizin too)
    if python3 -c "import r2pipe" 2>/dev/null; then
        echo "  ✓ r2pipe Python package found"
    else
        echo "  ✗ r2pipe Python package NOT found (install: pip install r2pipe)"
        MISSING=1
    fi
else
    echo "✗ radare2 / rizin NOT found"
    echo "  Install: brew install radare2  (or: apt install radare2 / dnf install radare2)"
    MISSING=1
fi

# Check for Ghidra
if [ -n "$GHIDRA_HOME" ] && [ -f "$GHIDRA_HOME/support/analyzeHeadless" ]; then
    echo "✓ Ghidra found at $GHIDRA_HOME"
    HAS_STATIC=1
elif [ -d "/opt/ghidra" ] && [ -f "/opt/ghidra/support/analyzeHeadless" ]; then
    echo "✓ Ghidra found at /opt/ghidra"
    HAS_STATIC=1
else
    echo "⚠ Ghidra NOT found (optional)"
    echo "  Install: download from https://ghidra-sre.org/ and set GHIDRA_HOME=/path/to/ghidra"
    OPTIONAL=1
fi

echo ""

# Check for Frida (optional)
if command -v frida &> /dev/null; then
    echo "✓ Frida found"

    # Check Python package
    if python3 -c "import frida" 2>/dev/null; then
        echo "  ✓ frida Python package found"
    else
        echo "  ✗ frida Python package NOT found (install: pip install frida)"
        MISSING=1
    fi
else
    echo "⚠ Frida NOT found (optional for dynamic instrumentation)"
    echo "  Install: brew install frida  (or: pip install frida)"
    OPTIONAL=1
fi

echo ""

# Check that this is running on the right machine
if [ "$HOSTNAME" != "mac-mini-2012" ] && [ "$HOSTNAME" != "mini" ]; then
    echo "⚠ Warning: This machine is not mac-mini-2012 (security box)"
    echo "  Reverse-engineering work is tagged 'security' and should run on mac-mini-2012."
    echo "  Ticket dispatch will route it correctly, but verify this is intentional."
fi

echo ""
echo "Required static tool check:"
if [ $HAS_STATIC -eq 0 ]; then
    echo "✗ FAIL: At least one static analysis tool (radare2/rizin or Ghidra) is required"
    exit 1
else
    echo "✓ PASS: Static analysis tool available"
fi

if [ $MISSING -eq 1 ]; then
    echo ""
    echo "✗ Some dependencies are missing. Install them above."
    exit 1
fi

echo ""
echo "✓ All required dependencies are present"
exit 0
