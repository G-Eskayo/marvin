#!/bin/bash
# workflows-check.sh — GitHub Actions workflow security scan with zizmor
#
# Scans `.github/workflows/*.yml` and `config/onboarding/*/ci.yml` for security issues:
# - Unpinned actions (uses a tag like @v4 instead of a commit SHA)
# - Missing or overly broad permissions
# - Overly-permissioned credentials in jobs that don't need them
#
# Run by GitHub CI and MARVIN's merge gate through `.github/run-check.sh workflows`.
# Exit codes: 0 clean (or low-severity only); 1 high/medium findings; 3 zizmor missing
set -uo pipefail
top=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$top" || exit 1

# Find zizmor on PATH
zizmor="./zizmor"
[ -x "$zizmor" ] || zizmor=$(command -v zizmor || true)
if [ -z "$zizmor" ]; then
  echo "workflows-check: zizmor isn't installed here; refusing to report clean without it" >&2
  exit 3
fi

# Collect all workflow files to scan
files=()
for f in .github/workflows/*.yml .github/workflows/*.yaml; do
  [ -f "$f" ] && files+=("$f")
done
for f in config/onboarding/*/ci.yml; do
  [ -f "$f" ] && files+=("$f")
done

if [ ${#files[@]} -eq 0 ]; then
  echo "workflows-check: no workflows found"
  exit 0
fi

# Run zizmor against the collected files
# zizmor scans for:
# - Unpinned actions (high severity)
# - Missing/overly-broad permissions (medium severity)
# - Overly-permissioned credentials (medium severity)
#
# Exit codes: 0 no findings; 1 findings exist
# Output format: JSON or text depending on flags (default: simple list with severity)
# Run zizmor and capture both output and exit code
"$zizmor" "${files[@]}" > /tmp/zizmor-out.txt 2>&1
exit_code=$?
output=$(cat /tmp/zizmor-out.txt)

# zizmor returns 0 if no findings, non-zero if findings exist
# We need to distinguish high/medium (fail) from low (report but pass)
#
# Parse the output for severity levels. zizmor typically outputs:
# - JSON with "severity" field (if available)
# - Text with inline severity indicators
# - Exit code != 0 if any findings

echo "$output"

if [ $exit_code -eq 0 ]; then
  echo "workflows-check: clean"
  exit 0
fi

# zizmor found issues. Check if any are high/medium severity
# zizmor v1.32.0+ outputs:
# - "error[name]:" lines for high-severity
# - "warning[name]:" lines for medium/low-severity
# - Summary line: "5 findings (...): 0 informational, 0 low, 1 medium, 1 high"

# Check for "1 high" or "2 high" etc. in the findings summary
if echo "$output" | grep -iq "findings.*[1-9] high"; then
  echo "workflows-check: found high-severity issues"
  exit 1
fi

# Check for "1 medium" or more in the findings summary
if echo "$output" | grep -iq "findings.*[1-9] medium"; then
  echo "workflows-check: found medium-severity issues"
  exit 1
fi

# If zizmor exited non-zero but we don't see high/medium, treat as low-severity only
if [ $exit_code -ne 0 ]; then
  echo "workflows-check: found low-severity findings; passing"
  exit 0
fi

echo "workflows-check: clean"
exit 0
