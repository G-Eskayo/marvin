#!/bin/bash
# Build the nod-trial golden image on mac-mini-2012 (Option B, marvin ticket TBD).
# Run as the box's user: no sudo.
#   bash ~/.agents/config/mac-mini-2012/build-nod-trial.sh
#
# vm_run boots a throwaway copy of golden/marvin-test, runs nod-trial/provision.sh in it to install Docker,
# and only if that succeeds shuts it down and flattens it into runs/golden/nod-trial.qcow2 (read-only).
# Every nod-trial task runs on a throwaway copy of that file; nothing writes to it.
# A failed build leaves the previous image in place and no VM behind.
#
# Takes ~10-15 min on the box (Docker download + setup).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
lib="$(cd "$here/../../lib" && pwd)"
out=/var/lib/libvirt/images/runs/golden
mkdir -p "$out"
"$HOME/.agents/venv/bin/python" "$lib/vm_run.py" --image marvin-test --repo-dir "$here/nod-trial" \
  --memory-mb 2048 --vcpus 2 --timeout 1800 --freeze-to "$out/nod-trial.qcow2" -- bash provision.sh
qemu-img info "$out/nod-trial.qcow2" | grep -E "virtual size|disk size"
