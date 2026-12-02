#!/usr/bin/env python3
"""Run any scheduled job as a job_events run (ADR 0083, marvin#1123): every launchd job reports, honestly.

    job_report.py <job> [--label TEXT] -- <command> [args...]

The command runs unchanged: its stdout and stderr still go to the job's own launchd logs, line by line, and its exit status is
passed on. The run is recorded in ~/.claude/logs/jobs/<job>.json (what Activity, Health and the Loops panel read) and
counts as FAILED when:
- it exits non-zero, or is killed;
- a line starts with "REFUSING" (code-sync's and the launcher's refusal; it used to exit 0 and look green);
- a line says it skipped because of an error ("skipped ... error", "skipping ... failed").
A run that skips on purpose ("skipped: the Mini already ran today") stays a pass.

job_units wraps every scheduled job in config/jobs with this, unless the job declares "reports_itself" (its script
already uses job_events.reported) or is a keep-alive service (a server never finishes, so it has no runs).
Complexity: O(output lines), streamed (one thread per stream); memory holds only the last line.
"""
from __future__ import annotations

import os
import re
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import job_events  # noqa: E402
import job_needs  # noqa: E402
import job_reservations  # noqa: E402
import memory_guard  # noqa: E402

JOB_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
REFUSING_RE = re.compile(r"^\s*(\S+\s+)?REFUSING\b")
ERROR_SKIP_RE = re.compile(r"\bskip(?:ped|ping)?\b.*\b(error|failed|failure|exception|traceback)\b", re.I)


def failure_in(line: str) -> str | None:
    """Why this output line makes the run a failure, or None. Pure."""
    if REFUSING_RE.match(line):
        return line.strip()[:200]
    if ERROR_SKIP_RE.search(line):
        return line.strip()[:200]
    return None


def _rusage_to_mb(ru_maxrss: int) -> int:
    """Normalize ru_maxrss to MB: macOS uses bytes, Linux uses KB."""
    if sys.platform == "darwin":
        return int(ru_maxrss / 2**20) if ru_maxrss > 0 else 0
    return int(ru_maxrss / 1024) if ru_maxrss > 0 else 0


def run(job: str, command: list[str], label: str | None = None, directory: Path | None = None,
        out=None, err=None) -> int:
    if not JOB_RE.match(job or ""):
        print(f"job_report: not a job name: {str(job)[:60]!r}", file=sys.stderr)
        return 2
    if not command:
        print("job_report: no command after --", file=sys.stderr)
        return 2
    out = out or sys.stdout

    # Check resource needs and try to reserve
    needs = job_needs.needs(job)
    # Try to get free memory; in tests this may be blocked and we'll reserve without checking
    free_state = None
    try:
        import test_slot
        free_bytes = test_slot.free_memory()
        if free_bytes is not None:
            free_state = {"memory_bytes": free_bytes, "cores": os.cpu_count() or 8}
    except (OSError, AssertionError):
        # In tests, free_memory may be blocked or fail; reserve without room check
        pass

    reserved = job_reservations.reserve(job, needs, free=free_state) if free_state else job_reservations.reserve(job, needs)
    if not reserved:
        # Reservation failed; job_reservations already checked memory constraints
        # Queue this job and exit
        print(f"job_report: {job} could not reserve resources, queued", file=sys.stderr)
        return 3  # Refused code, same as memory_guard.REFUSED_RC

    try:
        with job_events.job_run(job, label or job.replace("-", " ").capitalize(), directory=directory) as rec:
            seen = {"reason": None, "last": ""}
            peak_rss = 0
            cpu_seconds = 0.0
            wall_start = time.time()
            try:
                proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        errors="replace", bufsize=1)
            except OSError as exc:
                rec.fail(f"could not start: {exc}"[:300])
                print(f"job_report: could not start {command[0]}: {exc}", file=sys.stderr)
                return 127

            def pump(src, dst):
                for line in src:
                    dst.write(line)
                    dst.flush()
                    if line.strip():
                        seen["last"] = line.strip()[:200]
                    seen["reason"] = seen["reason"] or failure_in(line)

            side = threading.Thread(target=pump, args=(proc.stderr, err or sys.stderr), daemon=True)
            side.start()
            pump(proc.stdout, out)
            side.join()

            # Use os.wait4 to get rusage (replaces proc.wait())
            try:
                pid, status, rusage = os.wait4(proc.pid, 0)
                proc.returncode = os.waitstatus_to_exitcode(status)
                peak_rss = _rusage_to_mb(rusage.ru_maxrss)
                cpu_seconds = rusage.ru_utime + rusage.ru_stime
            except (OSError, AttributeError):
                # Fallback: use proc.wait() if wait4 unavailable
                proc.wait()
                peak_rss = 0
                cpu_seconds = 0.0

            reason, last = seen["reason"], seen["last"]
            rc = proc.returncode
            wall_seconds = time.time() - wall_start

            # Record resource usage
            rec.resources(memory_mb=peak_rss, cores=1, cpu_seconds=cpu_seconds, wall_seconds=wall_seconds)

            if rc != 0:
                rec.fail(f"exited with status {rc}" + (f": {last}" if last else ""))
            elif reason:
                rec.fail(reason)
            rec.summary(last)
    finally:
        # Always release the lease and kick waiting jobs
        job_reservations.release(job)
        memory_guard.kick()

    return rc if rc >= 0 else 128 - rc


def main(argv: list[str]) -> int:
    if "--" not in argv:
        print("usage: job_report.py <job> [--label TEXT] -- <command> [args...]", file=sys.stderr)
        return 2
    i = argv.index("--")
    head, command = argv[:i], argv[i + 1:]
    label = None
    if len(head) == 3 and head[1] == "--label":
        label = head[2]
    elif len(head) != 1:
        print("usage: job_report.py <job> [--label TEXT] -- <command> [args...]", file=sys.stderr)
        return 2
    return run(head[0], command, label)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
