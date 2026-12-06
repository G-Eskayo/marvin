#!/bin/bash
# workflows-scan.sh — GitHub Actions workflow security scanning (marvin#1507 step 3).
#
# Scans .github/workflows/*.yml and onboarding templates (config/onboarding/*/ci.yml) with zizmor,
# mirroring the secret-scan.sh pattern: uses CI's checksum-pinned ./zizmor or PATH's zizmor.
# Exit codes: 0 clean, 1 findings (high or medium), 3 zizmor missing.
#
# Runs through `.github/run-check.sh workflows` on merge gates and in GitHub CI.
set -uo pipefail
top=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$top" || exit 1
zizmor="./zizmor"
[ -x "$zizmor" ] || zizmor=$(command -v zizmor || true)
if [ -z "$zizmor" ]; then
  echo "workflows-scan: zizmor isn't installed here; refusing to report clean without it" >&2
  exit 3
fi
echo "workflows-scan: checking .github/workflows and config/onboarding"
python lib/zizmor_check.py ci .github/workflows config/onboarding || exit 1
echo "workflows-scan: clean"
