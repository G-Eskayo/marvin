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

Ticket #1201: job_report acquires a resource lease before running the job, captures peak_rss/cpu_time_s/wall_time_s,
and records them in the job_events record.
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


def run(job: str, command: list[str], label: str | None = None, directory: Path | None = None,
        out=None, err=None) -> int:
    if not JOB_RE.match(job or ""):
        print(f"job_report: not a job name: {str(job)[:60]!r}", file=sys.stderr)
        return 2
    if not command:
        print("job_report: no command after --", file=sys.stderr)
        return 2
    out = out or sys.stdout

    # Acquire resource lease (ticket #1201)
    lease = None
    refused = False
    try:
        import reservations
        needs = reservations.needs(job)
        lease = reservations.acquire(job, needs)
        if lease is None:
            refused = True
    except Exception:
        # On error (not refusal), run the job anyway; infrastructure fault is not a reason to block
        pass

    if refused:
        # Refusal (no room): block and queue; job_report will retry when space frees
        try:
            with job_events.job_run(job, label or job.replace("-", " ").capitalize(), directory=directory) as rec:
                rec.block("No resource headroom available; job will retry when space frees")
        except Exception:
            pass
        return 0

    with job_events.job_run(job, label or job.replace("-", " ").capitalize(), directory=directory) as rec:
        seen = {"reason": None, "last": ""}

        # Wall time measurement starts before process
        wall_start = time.time()

        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    errors="replace", bufsize=1)
        except OSError as exc:
            rec.fail(f"could not start: {exc}"[:300])
            print(f"job_report: could not start {command[0]}: {exc}", file=sys.stderr)
            # Release lease on failure
            try:
                if lease:
                    reservations.release(job)
            except Exception:
                pass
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

        # Wall time measurement ends after all output is consumed
        wall_end = time.time()
        rec.record["wall_time_s"] = wall_end - wall_start

        reason, last = seen["reason"], seen["last"]
        # wait() reaps the child, making RUSAGE_CHILDREN valid
        rc = proc.wait()

        # Capture resource usage after reaping child
        try:
            # Use wait4() to get per-child rusage instead of RUSAGE_CHILDREN which is aggregate
            pid, status, rusage = os.wait4(proc.pid, os.WNOHANG)
            # pid == 0 when already reaped; use the global RUSAGE_CHILDREN as fallback
            if pid == 0:
                rusage = resource.getrusage(resource.RUSAGE_CHILDREN)
        except Exception:
            rusage = resource.getrusage(resource.RUSAGE_CHILDREN)

        if rusage:
            rec.record["cpu_time_s"] = rusage.ru_utime + rusage.ru_stime
            # Peak memory: ru_maxrss is in KB on Linux, bytes on macOS
            peak_rss_val = rusage.ru_maxrss
            if sys.platform != "darwin":
                peak_rss_val *= 1024  # Linux reports in KB, convert to bytes
            rec.record["peak_rss"] = peak_rss_val

        if rc != 0:
            rec.fail(f"exited with status {rc}" + (f": {last}" if last else ""))
        elif reason:
            rec.fail(reason)
        rec.summary(last)

    # Release lease
    try:
        if lease:
            reservations.release(job)
    except Exception:
        pass  # Never breaks the job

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
