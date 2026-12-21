"""Tests for cpu_load.py stress generator."""

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

def test_cpu_load_starts_and_stops():
    """The load generator starts child processes and stops at deadline."""
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'

    # Request 1 second of load on 1 core: should exit near 1s, never >3s
    start = time.monotonic()
    result = subprocess.run(
        [sys.executable, str(script), 'start', '--seconds', '1', '--cores', '1'],
        timeout=10,
        capture_output=True,
        text=True
    )
    elapsed = time.monotonic() - start

    assert result.returncode == 0, f"cpu_load failed: {result.stderr}"
    assert elapsed >= 0.9, f"load finished too early: {elapsed}s"
    assert elapsed <= 3.0, f"load took too long: {elapsed}s (should be ~1s)"

class _FakeProcess:
    """Stands in for multiprocessing.Process: records each child, never forks."""
    made = []

    def __init__(self, target, args):
        self.target, self.args, self.daemon, self.started, self.killed = target, args, False, False, False
        self.alive, self.joins = True, []
        _FakeProcess.made.append(self)

    def start(self):
        self.started = True

    def join(self, timeout=None):
        self.joins.append(timeout)

    def is_alive(self):
        return self.alive

    def kill(self):
        self.killed, self.alive = True, False


def _fake(monkeypatch=None):
    _FakeProcess.made = []
    return _FakeProcess


def test_cpu_load_starts_exactly_the_cores_asked_for():
    """Review finding: the old test only timed two runs, so it passed even if --cores were ignored."""
    import cpu_load
    assert cpu_load.start_load(0.5, cores=3, process=_fake(), clock=lambda: 100.0) == 3
    made = _FakeProcess.made
    assert len(made) == 3 and all(p.started and p.daemon for p in made)
    assert all(p.args == (100.5,) for p in made)            # every child gets the same deadline
    assert all(p.joins[0] == 1.5 for p in made)             # waits out the deadline plus a second, no longer


def test_cpu_load_defaults_to_every_cpu(monkeypatch):
    import cpu_load
    monkeypatch.setattr(cpu_load.multiprocessing, "cpu_count", lambda: 5)
    assert cpu_load.start_load(1, process=_fake(), clock=lambda: 0.0) == 5


def test_children_still_running_at_the_end_are_killed_and_ones_done_are_left():
    import cpu_load
    cpu_load.start_load(1, cores=2, process=_fake(), clock=lambda: 0.0)
    first, second = _FakeProcess.made
    assert first.killed and second.killed
    _FakeProcess.made = []

    class Done(_FakeProcess):
        def is_alive(self):
            return False
    cpu_load.start_load(1, cores=2, process=Done, clock=lambda: 0.0)
    assert not any(p.killed for p in _FakeProcess.made)


def test_sigterm_stops_the_load_and_its_children_at_once():
    """The merge gate stops the generator when its reps finish: the children, which ignore SIGTERM so an orphan
    still ends on its own clock, must die with it, not run out the full budget."""
    import os
    import signal as sig
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'
    proc = subprocess.Popen([sys.executable, str(script), 'start', '--seconds', '60', '--cores', '2'])
    try:
        children = []
        for _ in range(50):
            out = subprocess.run(['pgrep', '-P', str(proc.pid)], capture_output=True, text=True).stdout.split()
            children = [int(c) for c in out]
            if len(children) >= 2:
                break
            time.sleep(0.1)
        assert len(children) >= 2, "children never started"
        start = time.monotonic()
        proc.send_signal(sig.SIGTERM)
        assert proc.wait(timeout=5) == 0
        assert time.monotonic() - start < 4
        time.sleep(0.2)
        for c in children:
            try:
                os.kill(c, 0)
                alive = subprocess.run(['ps', '-o', 'stat=', '-p', str(c)], capture_output=True, text=True).stdout.strip()
                assert alive.startswith('Z') or alive == '', f"child {c} still running ({alive})"
            except ProcessLookupError:
                pass
    finally:
        if proc.poll() is None:
            proc.kill()


def test_cpu_load_requires_positive_seconds():
    """The load generator rejects non-positive seconds."""
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'

    result = subprocess.run(
        [sys.executable, str(script), 'start', '--seconds', '0', '--cores', '1'],
        timeout=5,
        capture_output=True,
        text=True
    )
    assert result.returncode != 0
    assert 'positive' in result.stderr.lower()

def test_cpu_load_requires_command():
    """The load generator requires a subcommand."""
    script = Path(__file__).resolve().parent.parent / 'cpu_load.py'

    result = subprocess.run(
        [sys.executable, str(script)],
        timeout=5,
        capture_output=True,
        text=True
    )
    assert result.returncode != 0
