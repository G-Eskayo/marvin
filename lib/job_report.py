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

import json
import re
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import job_events  # noqa: E402
import job_reservations  # noqa: E402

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


def _get_child_rusage(proc: subprocess.Popen) -> dict:
    try:
        ru = resource.getrusage(resource.RUSAGE_CHILDREN)
        rss_bytes = ru.ru_maxrss
        if sys.platform != "darwin":
            rss_bytes *= 1024
        return {
            "peak_rss_bytes": int(rss_bytes),
            "cpu_s": ru.ru_utime + ru.ru_stime,
        }
    except Exception:
        return {"peak_rss_bytes": None, "cpu_s": None}


def _load_job_history(job: str, directory: Path | None = None) -> list[dict]:
    """Load past runs of a job from job_events log. Returns runs in reverse order (newest first)."""
    try:
        jobs_dir = directory or job_events.JOBS_DIR
        job_file = jobs_dir / f"{job}.json"
        if not job_file.exists():
            return []
        doc = json.loads(job_file.read_text())
        return doc.get("runs", [])
    except Exception:
        return []


def run(job: str, command: list[str], label: str | None = None, directory: Path | None = None,
        out=None, err=None) -> int:
    if not JOB_RE.match(job or ""):
        print(f"job_report: not a job name: {str(job)[:60]!r}", file=sys.stderr)
        return 2
    if not command:
        print("job_report: no command after --", file=sys.stderr)
        return 2
    out = out or sys.stdout

    with job_events.job_run(job, label or job.replace("-", " ").capitalize(), directory=directory) as rec:
        seen = {"reason": None, "last": ""}

        try:
            import test_slot
            free = test_slot.free_memory()
        except Exception:
            free = None

        history = _load_job_history(job, directory)
        needs = job_reservations.needs_for(job, history) or (512 * 2**20)
        lease = None
        if free is not None:
            committed = job_reservations.committed_bytes(exclude=job)
            if free - committed >= needs:
                lease = job_reservations.reserve(job, needs, ttl=3600)
            if lease is None and free - committed < needs:
                try:
                    import memory_guard
                    cwd = str(Path.cwd()) if Path.cwd().is_dir() else str(Path.home())
                    PY = Path.home() / ".agents" / "venv" / "bin" / "python"
                    JR = Path.home() / ".agents" / "lib" / "job_report.py"
                    wrapped_cmd = [str(PY), str(JR), job, "--"] + command
                    result = memory_guard.guard(f"job:{job}", wrapped_cmd, cwd, key=f"job:{job}")
                    if result.get("queued"):
                        rec.fail(f"queued: {result.get('reason', 'memory guard')}")
                        print(f"job_report: {job} queued: {result['message']}", file=sys.stderr)
                        return 0
                except Exception:
                    pass

        if lease is None and free is not None and free < (100 * 2**20):
            rec.fail("insufficient free memory to start")
            print(f"job_report: insufficient free memory: {free / 2**30:.1f} GB free", file=sys.stderr)
            return 1

        start_time = time.time()
        try:
            proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    errors="replace", bufsize=1)
        except OSError as exc:
            rec.fail(f"could not start: {exc}"[:300])
            if lease:
                job_reservations.release(job)
            print(f"job_report: could not start {command[0]}: {exc}", file=sys.stderr)
            return 127

        rec.set_resource_usage(pid=proc.pid)
        if lease:
            try:
                job_reservations.update_lease_pid(job, proc.pid)
            except Exception:
                pass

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
        reason, last = seen["reason"], seen["last"]
        rc = proc.wait()
        wall_s = time.time() - start_time

        usage = _get_child_rusage(proc)
        rec.set_resource_usage(peak_rss_bytes=usage.get("peak_rss_bytes"),
                              cpu_s=usage.get("cpu_s"), wall_s=wall_s)

        if rc != 0:
            rec.fail(f"exited with status {rc}" + (f": {last}" if last else ""))
        elif reason:
            rec.fail(reason)
        rec.summary(last)

        if lease:
            job_reservations.release(job)
            try:
                import memory_guard
                memory_guard.kick()
            except Exception:
                pass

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
