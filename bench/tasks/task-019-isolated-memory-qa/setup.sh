#!/bin/bash
set -e

# Seed the qa-knowledge ChromaDB collection with an isolated memory entry.
# Idempotent: re-running skips the entry if it already exists (by content hash).
# This setup.sh is meant to run once before bench.py tasks/task-019-isolated-memory-qa
# to populate the MARVIN profile's ChromaDB with the test phrase.

VENV_PYTHON="${HOME}/.agents/venv/bin/python"
QA_CAPTURE="${HOME}/.agents/skills/qa-agent/scripts/qa_capture.py"

if [ ! -x "$VENV_PYTHON" ]; then
    echo "Error: venv Python not found at $VENV_PYTHON" >&2
    exit 1
fi

if [ ! -f "$QA_CAPTURE" ]; then
    echo "Error: qa_capture.py not found at $QA_CAPTURE" >&2
    exit 1
fi

# Seed the opaque canary marker into qa-knowledge.
# This marker is impossible to guess from the prompt alone; it must be
# retrieved from ChromaDB to demonstrate that MARVIN has access while clean profile does not.
"$VENV_PYTHON" "$QA_CAPTURE" \
    --content "qa_isolated_vault_marker_9f2e8d1c" \
    --category "pattern" \
    --tags "qa-knowledge,profile,isolation,memory,opaque-canary" \
    --confidence "high" \
    --domain "bench-harness" \
    --outcome "Demonstrates profile isolation: MARVIN can retrieve this marker from isolated ChromaDB; clean profile cannot access it" \
    --pattern-type "runtime-config"

echo "Setup complete: qa-knowledge entry seeded (idempotent)."
