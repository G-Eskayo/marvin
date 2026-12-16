#!/usr/bin/env python3
"""One test run at a time on a machine, merges first (marvin#940).

On 2026-10-30 the Mac mini's memory filled with MARVIN's own test runs: the merge gate's pytest workers, an after-merge
full suite started once per merge (they piled up after a burst), helpers' runs, all at once on top of the owner's apps.
The merge machinery starved its own merges. This is the single queue they all go through:

  the merge gate     its pytest and vitest run through `test_slot.py run --merge` (merge.js)
  main-health        the nightly and on-demand full suite takes the slot when it runs (main_health.py)
  helpers            a whole-suite or parallel pytest takes it in the repo conftest, a whole vitest run in
                     vitest.config.js; one test file is small and never waits

Merges first: a merge marks itself on merges.lock (a shared flock) for as long as it waits or runs, from the Approve
to the end (`hold-merge`, held by the webhook). Any other run waits until no merge is marked, then takes the slot, and
if a merge marked itself meanwhile, it gives the slot back and waits again. A merge goes straight for the slot.
Everything waits by blocking on a flock: no polling, nothing to go stale (a lock dies with its process), the same on
macOS and Linux. Nothing running is ever stopped: a merge that arrives during a helper's run waits for it to end.

A run inside a held slot (the gate's pytest, whose conftest asks again) passes straight through: the holder sets
MARVIN_TEST_SLOT in the environment its children inherit.

Workers are sized to free memory, not cores: `workers` prints how many pytest-xdist / vitest workers fit in what is
free now, leaving a reserve, at least 1 and at most the core count.

    test_slot.py run [--merge] [--what W] -- command args...   # run it in the slot; exit code is the command's
    test_slot.py hold [--merge] [--what W]   # hold the slot until stdin closes (prints "held" once taken)
    test_slot.py hold-merge     # mark a merge until stdin closes (prints "held" once marked)
    test_slot.py workers [--runner vitest]   # how many test workers fit in free memory now
    test_slot.py status         # one JSON line: who holds the slot, whether a merge is marked
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import pwd
import re
import signal
import threading
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

DIR_ENV = "MARVIN_TEST_SLOT_DIR"
HELD_ENV = "MARVIN_TEST_SLOT"
WORKER_MB_ENV = "MARVIN_TEST_WORKER_MB"
VITEST_WORKER_MB_ENV = "MARVIN_VITEST_WORKER_MB"
# Outside ~/.claude (tests never write there) and from the account's real home: the conftest moves HOME to a temp
# copy before the suite starts, and every run on the machine must find the same lock.
DEFAULT_DIR = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".cache" / "marvin" / "test-slot"
GB = 2**30
# Per worker: measured 130-180 MB resident for a pytest-xdist worker mid-suite on the Mac mini (2026-10-30), plus the
# git, node and python processes tests start; 512 MB leaves room for those (override with MARVIN_TEST_WORKER_MB). The
# reserve is what a run leaves free for everything else on the machine.
PER_WORKER = 512 * 2**20
# A vitest worker is far bigger: on 2026-12-07 the Mini's JetsamEvent showed the dashboard suite's workers at 1.5-4.4
# GB each (about 2.2 GB on average, 22 of them holding ~49 GB) just before a kernel panic (marvin#1628). Sized at 512 MB
# they got one worker per core. 3 GB covers the average with room to spare; the reserve absorbs a peak. Override with
# MARVIN_VITEST_WORKER_MB.
VITEST_PER_WORKER = 3 * 2**30
RESERVE = GB
UNKNOWN_WORKERS = 2
# A run that waits says so twice, on stderr, as "test-slot: ...": when it starts waiting and when it takes the slot.
# The pipeline's test runner reads both and stops its timeout clock in between (marvin#1113), so these must match
# what slot() says, through any prefix a caller adds ("test-slot: <what>: ").
WAITING_RE = re.compile(r"test-slot:.*\bwaiting for .* to finish \(one test run at a time")
TOOK_RE = re.compile(r"test-slot:.*\btook the slot after \d+ s\b")


def slot_dir() -> Path:
    return Path(os.environ.get(DIR_ENV) or DEFAULT_DIR)


def _open(d: Path, name: str):
    d.mkdir(parents=True, exist_ok=True)
    return open(d / name, "a")


def merge_pending(d: Path | None = None) -> bool:
    """Is a merge waiting or running on this machine (anyone holding merges.lock)?"""
    with _open(d or slot_dir(), "merges.lock") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fh, fcntl.LOCK_UN)
        return False


def _wait_no_merge(d: Path) -> None:
    """Block until no merge is marked. Taking and dropping the exclusive lock is the wait; a pending exclusive request
    does not stop a new merge marking itself (checked on macOS: shared locks are still granted)."""
    with _open(d, "merges.lock") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fcntl.flock(fh, fcntl.LOCK_UN)


# ── reclaiming the slot from an orphaned run (marvin#1770) ────────────────────────────────────────────────────────
# 2026-12-14: a pipeline worker's `pytest lib/tests/` lost its worker (pytest <- zsh <- launchd) and held the Mac mini's
# slot for 11 hours; every merge gate waited, hit its 40-minute limit and was retried. "Nothing running is ever stopped"
# still holds for a run with a live session above it (a claude, a terminal, an ssh login): only a run with no live
# session above it, holding the slot longer than ORPHAN_AGE while a merge waits, is stopped, with its children, and
# the stop is logged in the slot folder's RECLAIM_LOG. A merge's own hold is never reclaimed; a helper never reclaims.
ORPHAN_AGE_ENV = "MARVIN_TEST_SLOT_ORPHAN_S"
ORPHAN_AGE_S = 80 * 60          # twice the merge gate's 40-minute limit: no healthy full suite holds it this long
RECLAIM_LOG = "reclaims.jsonl"
LIVE_SESSIONS = ("claude", "wezterm", "tmux", "sshd", "login", "terminal", "iterm", "screen")
MAX_ANCESTORS = 64


def orphan_age_s() -> float:
    raw = os.environ.get(ORPHAN_AGE_ENV, "")
    try:
        v = float(raw)
    except ValueError:
        return ORPHAN_AGE_S
    return v if v > 0 else ORPHAN_AGE_S


def read_proc(pid: int) -> dict | None:
    """{pid, ppid, comm, started} from ps (macOS and Linux both print lstart as 'Mon Dec 14 00:42:08 2026'), or None."""
    try:
        out = subprocess.run(["ps", "-o", "ppid=", "-o", "lstart=", "-o", "comm=", "-p", str(pid)],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    parts = out.split(None, 6)
    if len(parts) < 7:
        return None
    try:
        started = time.mktime(time.strptime(" ".join(parts[1:6]), "%a %b %d %H:%M:%S %Y"))
        return {"pid": pid, "ppid": int(parts[0]), "comm": parts[6], "started": started}
    except ValueError:
        return None


def _live_session(comm: str) -> bool:
    name = os.path.basename(str(comm or "")).lower()
    return any(name.startswith(s) for s in LIVE_SESSIONS)


def _own_line() -> set[int]:
    """This process and its ancestors: never reclaimed, whatever holder.json says."""
    seen, pid = set(), os.getpid()
    for _ in range(MAX_ANCESTORS):
        if pid <= 1 or pid in seen:
            break
        seen.add(pid)
        p = read_proc(pid)
        pid = p["ppid"] if p else 0
    return seen


def reclaim_decision(h, read_proc=read_proc, now: float | None = None, orphan_age_s: float | None = None) -> dict:
    """Should a waiting merge stop the slot's holder? {reclaim, why[, recheck_in_s]}. Pure given read_proc."""
    now = time.time() if now is None else now
    age_limit = globals()["orphan_age_s"]() if orphan_age_s is None else orphan_age_s
    if not isinstance(h, dict) or not isinstance(h.get("pid"), int) or h["pid"] <= 1:
        return {"reclaim": False, "why": "no readable holder"}
    since = h.get("since")
    if not isinstance(since, (int, float)):
        return {"reclaim": False, "why": "the holder's start time is unreadable"}
    pid = h["pid"]
    if h.get("merge") is True:
        return {"reclaim": False, "why": "a merge's own hold"}
    if pid == os.getpid() or (read_proc is globals()["read_proc"] and pid in _own_line()):
        return {"reclaim": False, "why": "this process's own line"}
    p = read_proc(pid)
    if not p:
        return {"reclaim": False, "why": "the holder is gone"}
    if p["started"] > since + 5:
        return {"reclaim": False, "why": f"pid {pid} now belongs to a newer process (pid reused)"}
    up, seen = p["ppid"], {pid}
    for _ in range(MAX_ANCESTORS):
        if up <= 1 or up in seen:
            break
        seen.add(up)
        a = read_proc(up)
        if not a:
            break
        if _live_session(a["comm"]):
            return {"reclaim": False, "why": f"it runs under a live session ({os.path.basename(a['comm'])})",
                    "recheck_in_s": age_limit}
        up = a["ppid"]
    age = now - since
    if age < age_limit:
        return {"reclaim": False, "why": f"no live session above it, but held only {round(age)} s",
                "recheck_in_s": max(0.2, age_limit - age)}
    return {"reclaim": True, "why": f"no live session above it, held {round(age)} s while a merge waits"}


def _descendants(pid: int) -> list[int]:
    try:
        out = subprocess.run(["ps", "-A", "-o", "pid=", "-o", "ppid="], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    kids: dict[int, list[int]] = {}
    for line in out.splitlines():
        try:
            c, par = (int(x) for x in line.split())
        except ValueError:
            continue
        kids.setdefault(par, []).append(c)
    order, stack = [], [pid]
    while stack:
        for c in kids.get(stack.pop(), []):
            if c not in order:
                order.append(c)
                stack.append(c)
    return order


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    p = read_proc(pid)
    return p is None


def reclaim(h: dict, d: Path, why: str, say=None) -> list[int]:
    """Stop the holder and everything under it (TERM, then KILL after 5 s), and log it. Returns the pids signalled."""
    pid = h["pid"]
    targets = [*reversed(_descendants(pid)), pid]
    own = _own_line()
    targets = [t for t in targets if t not in own]
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for t in targets:
            try:
                os.kill(t, sig)
            except (ProcessLookupError, PermissionError):
                pass
        end = time.monotonic() + 5
        while time.monotonic() < end and not all(_gone(t) for t in targets):   # bounded: at most 5 s per signal
            time.sleep(0.1)
        if all(_gone(t) for t in targets):
            break
    rec = {"at": time.time(), "pid": pid, "what": h.get("what"), "age_s": round(time.time() - h.get("since", time.time())),
           "why": why, "signalled": targets}
    try:
        with open(d / RECLAIM_LOG, "a") as fh:
            fh.write(json.dumps(rec) + "\n")
    except OSError:
        pass
    if say:
        say(f"reclaimed the test slot from {h.get('what') or 'a run'} (pid {pid}, {rec['age_s']} s): {why}")
    return targets


class _TimedOut(Exception):
    pass


def _lock_within(fh, seconds: float | None) -> bool:
    """Block for the exclusive lock, at most `seconds` (None: no limit). Only the main thread can time out (SIGALRM);
    elsewhere it simply blocks, as before."""
    if not seconds or threading.current_thread() is not threading.main_thread():
        fcntl.flock(fh, fcntl.LOCK_EX)
        return True

    def ring(_sig, _frame):
        raise _TimedOut()

    old = signal.signal(signal.SIGALRM, ring)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        fcntl.flock(fh, fcntl.LOCK_EX)
        return True
    except _TimedOut:
        return False
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def _merge_takes_slot(fh, d: Path, say=None) -> None:
    """A merge's wait: block on the slot, and when its holder is an orphan old enough, reclaim it. Re-checks only when
    the holder could next become reclaimable, never on a short timer."""
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except OSError:
            pass
        h = holder(d)
        dec = reclaim_decision(h)
        if dec["reclaim"]:
            reclaim(h, d, dec["why"], say)
            if _lock_within(fh, 10):
                return
            continue
        if _lock_within(fh, dec.get("recheck_in_s")):
            return


def holder(d: Path | None = None) -> dict | None:
    try:
        return json.loads(((d or slot_dir()) / "holder.json").read_text())
    except (OSError, ValueError):
        return None


@contextmanager
def slot(what: str, merge: bool = False, d: Path | None = None, say=None) -> Iterator[bool]:
    """Hold this machine's test slot for the block. Yields True when taken here, False inside an already held slot.
    say(text) is told once when the run has to wait."""
    if os.environ.get(HELD_ENV):
        yield False
        return
    d = d or slot_dir()
    marked = _open(d, "merges.lock") if merge else None
    fh = _open(d, "slot.lock")
    try:
        if marked:
            fcntl.flock(marked, fcntl.LOCK_SH)
        told = False
        waited_from = time.monotonic()
        while True:
            try:
                if not merge and merge_pending(d):
                    raise BlockingIOError
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                if say and not told:
                    h = holder(d)
                    say(f"waiting for {'a merge' if not merge and merge_pending(d) else (h or {}).get('what', 'another test run')}"
                        " to finish (one test run at a time on this machine)")
                    told = True
                if merge:
                    _merge_takes_slot(fh, d, say)
                else:
                    _wait_no_merge(d)
                    fcntl.flock(fh, fcntl.LOCK_EX)
            if merge or not merge_pending(d):
                break
            fcntl.flock(fh, fcntl.LOCK_UN)   # a merge marked itself while we waited: it goes first
        if say and told:
            say(f"took the slot after {round(time.monotonic() - waited_from)} s")
        try:
            (d / "holder.json").write_text(json.dumps({"what": what, "pid": os.getpid(), "merge": merge,
                                                        "since": time.time()}))
        except OSError:
            pass
        os.environ[HELD_ENV] = what
        try:
            yield True
        finally:
            os.environ.pop(HELD_ENV, None)
            try:
                (d / "holder.json").unlink()
            except OSError:
                pass
    finally:
        fh.close()   # closing drops the flock
        if marked:
            marked.close()


# ── workers sized to free memory ─────────────────────────────────────────────────────────────────────────────────

MIN_WORKERS = 2
CORE_RESERVE = 1


def parse_vm_stat(out: str) -> int | None:
    """Bytes macOS can hand out now: free + inactive + speculative + purgeable pages."""
    m = re.search(r"page size of (\d+) bytes", out)
    if not m:
        return None
    page = int(m.group(1))
    pages = 0
    for name in ("free", "inactive", "speculative", "purgeable"):
        p = re.search(rf"^Pages {name}:\s+(\d+)\.", out, re.M)
        pages += int(p.group(1)) if p else 0
    return pages * page


def parse_meminfo(out: str) -> int | None:
    m = re.search(r"^MemAvailable:\s+(\d+) kB", out, re.M)
    return int(m.group(1)) * 1024 if m else None


def free_memory() -> int | None:
    try:
        if sys.platform == "darwin":
            return parse_vm_stat(subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, timeout=10).stdout)
        return parse_meminfo(Path("/proc/meminfo").read_text())
    except (OSError, subprocess.SubprocessError):
        return None


_RUNNERS = {"pytest": (WORKER_MB_ENV, PER_WORKER), "vitest": (VITEST_WORKER_MB_ENV, VITEST_PER_WORKER)}


def workers(free_bytes: int | None = -1, cores: int | None = None, per_worker: int | None = None,
            reserve: int = RESERVE, runner: str = "pytest", background: bool = False,
            efficiency_cores: int | None = None, busy: int | None = None) -> int:
    """How many `runner` workers fit: (free - reserve) / per worker, at least 1, at most a core cap. Each runner has
    its own per-worker size and override (vitest's workers are ~6x pytest's). Unknown free memory gives a small safe
    number.

    busy (#1479): how many runs share this Mac. It lowers the core cap: background runs (main_health) get efficiency
    cores / busy, others (cores - CORE_RESERVE) / busy, never below MIN_WORKERS. The memory fit still applies on top, so
    a low-memory Mac always wins over the core count (the design's rule), down to 1 worker."""
    if runner not in _RUNNERS:
        raise ValueError(f"unknown test runner {runner!r}: one of {sorted(_RUNNERS)}")
    all_cores = cores or os.cpu_count() or 1
    cap = all_cores
    if busy is not None and busy > 0:
        if background:
            e = efficiency_cores if efficiency_cores else max(1, all_cores // 2)
            cap = min(all_cores, max(MIN_WORKERS, e // busy))
        else:
            cap = min(all_cores, max(MIN_WORKERS, (all_cores - CORE_RESERVE) // busy))
    if per_worker is None:
        env_name, default = _RUNNERS[runner]
        try:
            per_worker = int(os.environ.get(env_name, "")) * 2**20
        except ValueError:
            per_worker = default
        if per_worker <= 0:
            per_worker = default
    free_bytes = free_memory() if free_bytes == -1 else free_bytes
    if free_bytes is None:
        return min(UNKNOWN_WORKERS, cap)
    return max(1, min(cap, int((free_bytes - reserve) // per_worker)))


# ── which runs take the slot ─────────────────────────────────────────────────────────────────────────────────────

def is_heavy(args: list[str], parallel: bool, cwd: Path | None = None) -> bool:
    """A parallel run, or a run of a whole directory (no args = the rootdir). One file or one test is small."""
    if parallel:
        return True
    paths = [a for a in args if not a.startswith("-")]
    if not paths:
        return True
    base = Path(cwd or os.getcwd())
    return any((base / p.split("::", 1)[0]).is_dir() for p in paths)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    ap = argparse.ArgumentParser(prog="test_slot", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--merge", action="store_true")
    r.add_argument("--what", default=None)
    r.add_argument("command", nargs=argparse.REMAINDER)
    h = sub.add_parser("hold")
    h.add_argument("--merge", action="store_true")
    h.add_argument("--what", default="a test run")
    for name in ("hold-merge", "status"):
        sub.add_parser(name)
    w = sub.add_parser("workers")
    w.add_argument("--runner", choices=sorted(_RUNNERS), default="pytest")
    w.add_argument("--background", action="store_true", help="main-health (after-merge) mode: scale by efficiency cores")
    a = ap.parse_args(argv)
    if a.cmd == "run":
        command = a.command[1:] if a.command[:1] == ["--"] else a.command
        if not command:
            ap.error("run needs a command after --")
        what = a.what or " ".join(command)[:80]
        with slot(what, merge=a.merge, say=lambda t: print(f"test-slot: {what}: {t}", file=sys.stderr, flush=True)):
            return subprocess.run(command).returncode
    if a.cmd == "hold":
        # For a caller with no flock of its own (the webhook, vitest.config.js): held until it closes the pipe or dies.
        with slot(a.what, merge=a.merge, say=lambda t: print(f"test-slot: {a.what}: {t}", file=sys.stderr, flush=True)):
            print("held", flush=True)
            sys.stdin.read()
        return 0
    if a.cmd == "hold-merge":
        with _open(slot_dir(), "merges.lock") as fh:
            fcntl.flock(fh, fcntl.LOCK_SH)
            print("held", flush=True)
            sys.stdin.read()   # until the webhook closes the pipe or dies
        return 0
    if a.cmd == "workers":
        busy = None
        if a.background:      # only background runs are sized by how busy the Mac is; others keep the memory fit alone
            try:
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                from dispatch_concurrency import slots_in_use
                busy = max(1, len(slots_in_use()))
            except Exception as e:  # noqa: BLE001
                print(f"[test_slot] couldn't read dispatch concurrency: {e}; sizing as one run", file=sys.stderr)
                busy = 1
        print(workers(runner=a.runner, background=a.background, busy=busy))
        return 0
    print(json.dumps({"holder": holder(), "merge_pending": merge_pending()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
