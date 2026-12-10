#!/usr/bin/env python3
"""
Load generator for stress-testing: spawns concurrent workers to run a command
repeatedly, with per-worker safety timeouts and coordinated process-group
management for clean shutdown.

Usage:
  python load_generator.py run --command "pytest test.py" --workers 4 --max-seconds 60
    - Runs the command 4 times concurrently, each worker capped at 60 seconds
    - Workers run to completion or timeout; process group is killed on the first abort
    - Exit code: 0 if all workers succeeded, 1+ if any worker timed out or failed

CLI:
  run [--command CMD] [--workers N] [--max-seconds S] [--output-dir DIR] [--verbose]
    --command: the command to run (required)
    --workers: number of concurrent workers (default: 1)
    --max-seconds: per-worker timeout in seconds (default: none)
    --output-dir: where to write per-worker stdout/stderr (default: none)
    --verbose: print worker names as they start/finish
"""

import sys
import os
import subprocess
import signal
import time
import json
import argparse
import tempfile
import threading
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import Optional, List


@dataclass
class WorkerResult:
    """Outcome of one worker's execution."""
    worker_id: int
    command: str
    exit_code: Optional[int] = None
    timed_out: bool = False
    duration_sec: float = 0.0
    error: Optional[str] = None


class ProcessGroupKiller:
    """Manages a process group and kills all children on abort."""

    def __init__(self):
        self.workers: List[subprocess.Popen] = []
        self.lock = threading.Lock()
        self.aborted = False

    def add(self, proc: subprocess.Popen):
        """Add a worker process to the group."""
        with self.lock:
            self.workers.append(proc)

    def abort(self, reason: str = ""):
        """Kill all workers in the group."""
        with self.lock:
            if self.aborted:
                return
            self.aborted = True
            for proc in self.workers:
                try:
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                except (ProcessLookupError, OSError):
                    pass


def run_worker(
    worker_id: int,
    command,  # str (with shell=True) or list (with shell=False)
    max_seconds: Optional[float] = None,
    output_dir: Optional[str] = None,
    verbose: bool = False,
    killer: Optional[ProcessGroupKiller] = None
) -> WorkerResult:
    """
    Run one worker: execute the command with optional timeout, capture output.
    Command can be a str (runs with shell=True) or list (runs with shell=False).
    Returns WorkerResult with exit code, timeout flag, and duration.
    """
    start = time.time()
    # For logging, show command as str or space-joined argv
    command_str = command if isinstance(command, str) else ' '.join(command)
    result = WorkerResult(worker_id=worker_id, command=command_str)

    if verbose:
        print(f"[worker {worker_id}] starting")

    try:
        # Spawn in its own process group for clean killpg (Unix/macOS only)
        # On Windows, preexec_fn is not available; skip for now (marvin is Unix/macOS)
        spawn_kwargs = {
            'shell': isinstance(command, str),  # shell=True only if command is a str
            'stdout': subprocess.PIPE,
            'stderr': subprocess.PIPE,
            'text': True
        }
        if hasattr(os, 'setpgrp'):
            # Unix/macOS: use preexec_fn to create a new process group
            spawn_kwargs['preexec_fn'] = os.setpgrp

        # Set WORKER_ID in environment for worker commands that use it
        env = os.environ.copy()
        env['WORKER_ID'] = str(worker_id)
        spawn_kwargs['env'] = env

        proc = subprocess.Popen(command, **spawn_kwargs)

        if killer:
            killer.add(proc)

        try:
            stdout, stderr = proc.communicate(timeout=max_seconds)
        except subprocess.TimeoutExpired:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            stdout, stderr = proc.communicate()
            result.timed_out = True
            result.error = f"Worker {worker_id} timed out after {max_seconds}s"
            if verbose:
                print(f"[worker {worker_id}] TIMEOUT after {max_seconds}s")

        result.exit_code = proc.returncode

        # Stream output: write to stdout/stderr so test names appear in parent's output,
        # and also to output files if requested
        if stdout:
            print(stdout, end='')
        if stderr:
            print(stderr, file=sys.stderr, end='')

        if output_dir:
            os.makedirs(output_dir, exist_ok=True)
            with open(os.path.join(output_dir, f"worker-{worker_id}.out"), 'w') as f:
                f.write(stdout)
            with open(os.path.join(output_dir, f"worker-{worker_id}.err"), 'w') as f:
                f.write(stderr)

        if verbose and not result.timed_out:
            status = "✓" if result.exit_code == 0 else "✗"
            print(f"[worker {worker_id}] {status} exit code {result.exit_code}")

    except Exception as e:
        result.error = str(e)
        result.exit_code = 1
        if verbose:
            print(f"[worker {worker_id}] ERROR: {e}")

    result.duration_sec = time.time() - start
    return result


def main():
    parser = argparse.ArgumentParser(
        description="Load generator for concurrent test execution",
        add_help=True
    )
    subparsers = parser.add_subparsers(dest='subcommand', required=True)

    run_parser = subparsers.add_parser('run', help='Run concurrent workers')
    run_parser.add_argument('--command', default=None, help='Command to run (deprecated: use -- instead)')
    run_parser.add_argument('--workers', type=int, default=1, help='Number of workers')
    run_parser.add_argument('--max-seconds', type=float, default=None, help='Timeout per worker')
    run_parser.add_argument('--output-dir', default=None, help='Directory for worker output')
    run_parser.add_argument('--verbose', action='store_true', help='Verbose output')
    run_parser.add_argument('cmd_argv', nargs=argparse.REMAINDER, help='Command and args (after --)')

    args = parser.parse_args()

    if args.subcommand == 'run':
        # Support both --command string and argv after -- (argv takes precedence, no shell injection)
        command = args.command
        if args.cmd_argv:
            # cmd_argv style: use as list, run with shell=False
            command = args.cmd_argv
        elif not command:
            parser.error("Either --command or command argv (after --) is required")

        killer = ProcessGroupKiller()

        def signal_handler(signum, frame):
            killer.abort(f"Received signal {signum}")
            sys.exit(1)

        # Install signal handlers for SIGTERM and SIGINT to cleanly abort workers
        signal.signal(signal.SIGTERM, signal_handler)
        signal.signal(signal.SIGINT, signal_handler)

        results = []
        threads = []

        for i in range(args.workers):
            t = threading.Thread(
                target=lambda i=i: results.append(
                    run_worker(
                        i,
                        command,
                        max_seconds=args.max_seconds,
                        output_dir=args.output_dir,
                        verbose=args.verbose,
                        killer=killer
                    )
                ),
                daemon=False
            )
            t.start()
            threads.append(t)

        # Wait for all workers
        for t in threads:
            t.join()

        # Sort by worker_id for consistent output
        results.sort(key=lambda r: r.worker_id)

        # Summary
        timed_out = sum(1 for r in results if r.timed_out)
        failed = sum(1 for r in results if r.exit_code != 0)

        if args.verbose or failed or timed_out:
            print(f"\n[summary] {len(results)} workers: {sum(1 for r in results if r.exit_code == 0)} passed", end='')
            if failed:
                print(f", {failed} failed", end='')
            if timed_out:
                print(f", {timed_out} timed out", end='')
            print()

        # Exit with failure if any worker failed or timed out
        sys.exit(1 if (failed or timed_out) else 0)


if __name__ == '__main__':
    main()
