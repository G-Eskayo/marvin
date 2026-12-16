#!/usr/bin/env python3
"""Bounded, self-terminating CPU load generator for stress testing.

Spawns N CPU-bound child processes that consume CPU cycles for a fixed duration.
Each child terminates itself at its deadline, regardless of parent state.
Useful for reproducing flaky tests under realistic load conditions.

Usage:
  cpu_load.py start --seconds S [--cores N]
  - S: seconds to run (required)
  - N: number of CPU-bound processes (default: system CPU count)

Child processes stop themselves at the deadline; parent can exit without cleanup.
"""

import argparse
import multiprocessing
import signal
import sys
import time
from pathlib import Path

def busy_wait(deadline):
    """CPU-bound loop that terminates itself at deadline."""
    try:
        # Ignore parent signals; self-terminate at deadline instead
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    except (ValueError, OSError):
        pass

    while time.monotonic() < deadline:
        # CPU-bound: compute something irreducible
        _ = sum(x * x for x in range(10000))

class _Stopped(Exception):
    """SIGTERM from whoever started the load (the merge gate, when its reps are done)."""


def _on_sigterm(signum, frame):
    raise _Stopped()


def start_load(seconds, cores=None, process=multiprocessing.Process, clock=time.monotonic):
    """Run `cores` busy children (default: every CPU) until `seconds` pass or this process gets SIGTERM.

    The children ignore SIGTERM, so one orphaned by a crashed parent still stops at its own deadline; the parent
    therefore stops them itself (kill, which can't be ignored) when it is told to stop, and on any way out.
    Returns the number of children started.
    """
    if cores is None:
        cores = multiprocessing.cpu_count()
    if cores <= 0:
        raise ValueError(f"cores must be positive, got {cores}")
    if seconds <= 0:
        raise ValueError(f"seconds must be positive, got {seconds}")

    deadline = clock() + seconds
    processes = []
    previous = signal.signal(signal.SIGTERM, _on_sigterm)
    try:
        for _ in range(cores):
            p = process(target=busy_wait, args=(deadline,))
            p.daemon = True
            p.start()
            processes.append(p)
        for p in processes:
            p.join(timeout=max(0.0, deadline - clock()) + 1)
    except (_Stopped, KeyboardInterrupt):
        pass
    finally:
        for p in processes:
            if p.is_alive():
                try:
                    p.kill()
                    p.join(timeout=2)
                except (ProcessLookupError, ValueError, OSError):
                    pass
        signal.signal(signal.SIGTERM, previous)
    return len(processes)


def main():
    parser = argparse.ArgumentParser(
        description='CPU load generator for stress testing',
        prog='cpu_load.py'
    )
    subparsers = parser.add_subparsers(dest='command', required=True)

    start_parser = subparsers.add_parser('start', help='Start CPU load')
    start_parser.add_argument('--seconds', type=float, required=True, help='Duration in seconds')
    start_parser.add_argument('--cores', type=int, default=None, help='Number of CPU-bound processes')

    args = parser.parse_args()

    if args.command == 'start':
        start_load(args.seconds, args.cores)

if __name__ == '__main__':
    main()
