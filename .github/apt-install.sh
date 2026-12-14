#!/usr/bin/env bash
# Install apt packages on a CI runner, retrying the mirror (marvin#1658). On 2026-12-10 `apt-get update -qq` failed
# quietly on GitHub's runner and the job then died on "Unable to locate package ripgrep" before any test ran: main
# looked red for ~22 h. A mirror that stays down still fails the job, but with a message that says it was apt.
#   .github/apt-install.sh ripgrep zsh
set -uo pipefail
[ $# -gt 0 ] || { echo "apt-install: name the packages to install" >&2; exit 2; }
for attempt in 1 2 3 4; do
  if sudo apt-get update -q -o Acquire::Retries=3 && sudo apt-get install -y -q -o Acquire::Retries=3 "$@"; then
    exit 0
  fi
  echo "::warning::apt-install: attempt $attempt to install $* failed (a mirror or network problem on the runner, not the code)" >&2
  sleep $((attempt * 15))
done
echo "::error::apt-install: could not install $* after 4 attempts: the runner's apt mirror is unreachable. This is not a test failure." >&2
exit 1
