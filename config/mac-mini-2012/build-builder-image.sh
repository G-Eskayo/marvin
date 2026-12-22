#!/bin/bash
# Build the marvin-build golden image on mac-mini-2012 (marvin #950, ADR 0069), as the box's user: no sudo.
#   bash ~/.agents/config/mac-mini-2012/build-builder-image.sh
# vm_run boots a throwaway copy of golden/marvin-test, runs builder/provision.sh in it, and only if that succeeds shuts
# it down and flattens it into runs/golden/marvin-build.qcow2 (read-only). Every box ticket build runs on a throwaway
# copy of that file; nothing writes to it. A failed build leaves the previous image in place and no VM behind.
# Takes ~25-40 min on the box (downloads Node, Claude Code, the venv, Java and the Android SDK, then builds a small
# Android app as a smoke test).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
lib="$(cd "$here/../../lib" && pwd)"
out="${MARVIN_GOLDEN_DIR:-/var/lib/libvirt/images/runs/golden}"   # override: tests only
mkdir -p "$out"
# Room on the box first (marvin#1786): the throwaway VM's disk can grow to its 20 GB and the frozen copy (~7 GB) is
# written beside the current image before it replaces it. Refuse rather than fill the box. MIN_FREE_GB overrides.
min_free_gb="${MIN_FREE_GB:-30}"
free_gb="$(df --output=avail -BG "$out" | tail -1 | tr -dc 0-9)"
if [ "${free_gb:-0}" -lt "$min_free_gb" ]; then
  echo "only ${free_gb} GB free under $out; building the image needs $min_free_gb GB. Nothing started." >&2
  exit 1
fi
"$HOME/.agents/venv/bin/python" "$lib/vm_run.py" --image marvin-test --repo-dir "$here/builder" \
  --memory-mb 4096 --vcpus 4 --timeout 5400 --freeze-to "$out/marvin-build.qcow2" -- bash provision.sh
qemu-img info "$out/marvin-build.qcow2" | grep -E "virtual size|disk size"
