import pytest

import task_dispatch as td


def test_tailscale_status_gets_a_term_and_ignores_error_text(monkeypatch):
    import subprocess
    seen = {}

    def fake_run(cmd, **kw):
        seen["env"] = kw.get("env")
        out = "The Tailscale GUI failed to start: error 3.\n100.1.1.1  box  me@  macOS  active\n100.1.1.2  gone  me@  macOS  offline, last seen 1h ago\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(td.subprocess, "run", fake_run)
    assert td._tailscale_online_hosts() == {"box"}
    assert seen["env"]["TERM"] == "dumb"


def test_the_dispatch_wrapper_puts_the_claude_install_dir_on_path():
    # Same incident: the wrapper added Homebrew dirs but not ~/.local/bin, where the claude CLI lives.
    import task_dispatch as td
    script = td._build_wrapper_script("echo hi", "abc", "label", "test-device")
    path_line = next(l for l in script.splitlines() if l.startswith("export PATH="))
    assert "$HOME/.local/bin" in path_line


def test_the_wrapper_refreshes_the_busy_summary_from_marvins_folder_with_marvins_python(tmp_path):
    # `python3 -m lib.dispatch_concurrency` ran relative to whatever folder the job started in, so on every machine it
    # failed with "No module named 'lib'" and the summary never refreshed (found registering mac-mini-2012).
    import subprocess
    import task_dispatch as td
    script = td._build_wrapper_script("true", "abc", "label", "test-device")
    lines = [l for l in script.splitlines() if "dispatch_concurrency" in l]
    assert lines and all('cd "$HOME/.agents"' in l and "$HOME/.agents/venv/bin/python" in l for l in lines)


def test_the_wrapper_names_no_path_from_the_machine_that_built_it():
    # Built on a Mac, run on mac-mini-2012 (home /home/marvin): the busy flag and task record must land in the
    # RUNNING machine's ~/.claude, or the box never looks busy and gets a second job (ADR 0069).
    from pathlib import Path
    import task_dispatch as td
    script = td._build_wrapper_script("true", "abc", "label", "mac-mini-2012")
    assert str(Path.home()) not in script
    assert "$HOME/.claude/dispatch/tasks" in script and "$HOME/.claude/dispatch-state.json" in script


def test_the_wrapper_really_marks_busy_and_idle_under_the_running_home(tmp_path):
    import subprocess
    import task_dispatch as td
    script = td._build_wrapper_script('cat "$HOME/.claude/dispatch-state.json"', "abc", "label", "box")
    f = tmp_path / "w.sh"
    f.write_text(script)
    out = subprocess.run(["/bin/bash", str(f)], env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"},
                         capture_output=True, text=True).stdout
    assert '"busy": true' in out
    assert '"busy": false' in (tmp_path / ".claude" / "dispatch-state.json").read_text()


# ── memory guard (marvin#845) ────────────────────────────────────────────────────────────────────────────────

def _local(monkeypatch):
    monkeypatch.setattr(td, "select_machine", lambda target=None, need=None: ("mac-mini-1", {"is_self": True}))
    monkeypatch.setattr(td, "_run_local", lambda *a, **k: pytest.fail("nothing may start under memory pressure"))


def test_local_work_under_memory_pressure_is_refused_with_the_plain_message(monkeypatch):
    import memory_guard
    _local(monkeypatch)
    seen = []
    monkeypatch.setattr(memory_guard, "guard", lambda what, argv, cwd, **k: seen.append(argv) or
                        {"ok": False, "queued": bool(argv), "message": f"The Mac mini's memory is under pressure, so {what} waits."})
    r = td.dispatch("make build", task_label="ticket #845: guard")
    assert r.ok is False and r.waiting is False and "so ticket #845: guard waits" in r.error
    assert seen == [None], "a caller that didn't hand over a command to re-run gets a refusal, nothing queued"


def test_async_work_hands_over_its_rerun_and_is_reported_waiting(monkeypatch):
    import memory_guard
    _local(monkeypatch)
    seen = []
    monkeypatch.setattr(memory_guard, "guard", lambda what, argv, cwd, **k: seen.append(argv) or
                        {"ok": False, "queued": True, "message": "waits"})
    r = td.dispatch("make build", mode="async", queue_argv=["python", "task_dispatch.py", "make build", "--async"])
    assert r.ok is False and r.waiting is True and seen == [["python", "task_dispatch.py", "make build", "--async"]]


def test_work_sent_to_another_mac_is_not_checked_against_this_macs_memory(monkeypatch):
    import memory_guard
    monkeypatch.setattr(td, "select_machine", lambda target=None, need=None: ("macbook-pro-1", {"is_self": False, "tailscale_hostname": "mbp"}))
    monkeypatch.setattr(memory_guard, "guard", lambda *a, **k: pytest.fail("not this Mac's memory"))
    monkeypatch.setattr(td, "_run_remote", lambda *a, **k: td.DispatchResult(ok=True, device_id="macbook-pro-1"))
    assert td.dispatch("true").ok is True


def test_a_finished_task_starts_the_next_one_queued_for_memory():
    script = td._build_wrapper_script("echo hi", "task123", "my task", "mac-mini-1")
    trap = script[script.index("trap "):script.index("' EXIT")]
    assert '"$HOME/.agents/lib/memory_guard.py" kick' in trap


def test_online_hosts_says_none_when_tailscale_cannot_run_and_dispatch_still_gets_a_set(monkeypatch):
    # marvin#889: "the CLI can't run" must be distinguishable from "every peer is offline".
    import task_dispatch as td

    def missing(*a, **k):
        raise FileNotFoundError("no tailscale")
    monkeypatch.setattr(td.subprocess, "run", missing)
    assert td.tailscale_online_hosts_or_none() is None
    assert td._tailscale_online_hosts() == set()


def test_online_hosts_says_none_when_tailscale_exits_non_zero(monkeypatch):
    import subprocess as sp
    import task_dispatch as td
    monkeypatch.setattr(td.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 1, "", "failed to connect to local tailscaled"))
    assert td.tailscale_online_hosts_or_none() is None


def test_online_hosts_reads_peers_when_tailscale_answers(monkeypatch):
    import subprocess as sp
    import task_dispatch as td
    out = ("100.82.55.107    gils-mac-mini   geskayo@  macOS  -\n"
           "100.80.189.85    mbp             geskayo@  macOS  active; direct 192.168.0.40:41641\n"
           "100.102.243.126  box             geskayo@  linux  offline, last seen 1d ago\n")
    monkeypatch.setattr(td.subprocess, "run", lambda *a, **k: sp.CompletedProcess(a, 0, out, ""))
    assert td.tailscale_online_hosts_or_none() == {"gils-mac-mini", "mbp"}


def test_mini_device_id_returns_first_desktop_device():
    """mini_device_id returns the first device with kind=='desktop', or None."""
    devices = {
        "macbook-pro-1": {"kind": "laptop", "is_self": False},
        "mac-mini-1": {"kind": "desktop", "is_self": False},
        "mac-mini-2": {"kind": "desktop", "is_self": True},
    }
    result = td.mini_device_id(devices)
    assert result == "mac-mini-1"


def test_mini_device_id_returns_none_when_no_desktop():
    """mini_device_id returns None when no device has kind=='desktop'."""
    devices = {
        "macbook-pro-1": {"kind": "laptop", "is_self": True},
        "mbp-2": {"kind": "laptop", "is_self": False},
    }
    result = td.mini_device_id(devices)
    assert result is None


def test_mini_device_id_queries_candidates_when_given_none(monkeypatch):
    """mini_device_id calls _candidates() when devices is None."""
    seen = {}
    def fake_candidates():
        seen["called"] = True
        return {"mini": {"kind": "desktop"}, "mbp": {"kind": "laptop"}}
    monkeypatch.setattr(td, "_candidates", fake_candidates)
    result = td.mini_device_id(None)
    assert seen.get("called") is True
    assert result == "mini"


# ── error logging for hook failures ──────────────────────────────────────────────────────────────────────

from unittest.mock import Mock, patch


@pytest.fixture
def hook_errors_log(tmp_path, monkeypatch):
	"""Hook errors log in tmp_path. Also stubs error_log.record so tests don't write to the real error store."""
	import hook_errors
	import error_log
	log_file = tmp_path / "hook-errors.log"
	monkeypatch.setattr(hook_errors, "LOG_PATH", log_file)
	monkeypatch.setattr(error_log, "record", Mock())  # Stub to prevent writing to real ~/.claude/logs/errors.jsonl
	yield log_file


def test_tailscale_subprocess_exception_is_logged(hook_errors_log, monkeypatch):
	"""When subprocess.run raises, the exception is logged and None is returned."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", side_effect=OSError("Tailscale binary not found")):
		result = td.tailscale_online_hosts_or_none()
	assert result is None
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "[task_dispatch]" in logs
	assert "tailscale_online_hosts_or_none" in logs
	assert "OSError" in logs


def test_tailscale_timeout_exception_is_logged(hook_errors_log, monkeypatch):
	"""When subprocess times out, the exception is logged and None is returned."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", side_effect=sp.TimeoutExpired("cmd", 10)):
		result = td.tailscale_online_hosts_or_none()
	assert result is None
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "TimeoutExpired" in logs
	assert "tailscale_online_hosts_or_none" in logs


def test_tailscale_non_zero_exit_is_not_logged(hook_errors_log, monkeypatch):
	"""When subprocess exits non-zero but completes, no exception is logged (it's a normal path)."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 1, "", "error")):
		result = td.tailscale_online_hosts_or_none()
	assert result is None
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "tailscale_online_hosts_or_none" not in logs


def test_tailscale_success_path_no_logging(hook_errors_log, monkeypatch):
	"""When subprocess succeeds normally, no logging happens."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 0, "100.1.1.1 mac-mini status=active\n", "")):
		result = td.tailscale_online_hosts_or_none()
	assert result is not None
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "tailscale_online_hosts_or_none" not in logs


def test_read_remote_ssh_non_zero_is_logged(hook_errors_log, monkeypatch):
	"""When ssh exits non-zero, a RuntimeError is logged."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 255, "", "ssh: could not resolve hostname")):
		result = td._read_remote_dispatch_state("box.ts")
	assert result == {"busy": True, "unreachable": True}   # #1725: a peer that can't be read is never taken for idle
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "[task_dispatch]" in logs
	assert "_read_remote_dispatch_state" in logs
	assert "RuntimeError" in logs
	assert "exited 255" in logs


def test_read_remote_ssh_non_zero_truncates_stderr(hook_errors_log, monkeypatch):
	"""SSH error message is truncated to 300 chars in the log."""
	import subprocess as sp
	import task_dispatch as td
	long_err = "x" * 500
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 1, "", long_err)):
		result = td._read_remote_dispatch_state("box.ts")
	assert result == {"busy": True, "unreachable": True}   # #1725: a peer that can't be read is never taken for idle
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert logs.count("x") <= 320, "stderr truncated to at most 300 chars plus some formatting"
	assert logs.count("x") >= 250, "stderr includes most of the error message"


def test_read_remote_empty_stdout_not_logged(hook_errors_log, monkeypatch):
	"""Empty stdout returns normally with no logging."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 0, "", "")):
		result = td._read_remote_dispatch_state("box.ts")
	assert result == {"busy": False}
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "_read_remote_dispatch_state" not in logs


def test_read_remote_subprocess_exception_is_logged(hook_errors_log, monkeypatch):
	"""When subprocess raises an exception, it's logged."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", side_effect=TimeoutError("ssh timed out")):
		result = td._read_remote_dispatch_state("box.ts")
	assert result == {"busy": True, "unreachable": True}   # #1725: a peer that can't be read is never taken for idle
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "TimeoutError" in logs
	assert "_read_remote_dispatch_state" in logs


def test_read_remote_json_decode_exception_is_logged(hook_errors_log, monkeypatch):
	"""When JSON parsing fails, it's logged."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 0, "not valid json", "")):
		result = td._read_remote_dispatch_state("box.ts")
	assert result == {"busy": True, "unreachable": True}   # #1725: a peer that can't be read is never taken for idle
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "_read_remote_dispatch_state" in logs


def test_read_remote_success_path_no_logging(hook_errors_log, monkeypatch):
	"""When subprocess and JSON parsing succeed, no logging."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 0, '{"busy": true}', "")):
		result = td._read_remote_dispatch_state("box.ts")
	assert result == {"busy": True}
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "_read_remote_dispatch_state" not in logs


def test_machine_load_remote_subprocess_exception_is_logged(hook_errors_log, monkeypatch):
	"""When remote ssh raises an exception, it's logged."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", side_effect=OSError("no ssh")):
		result = td.machine_load("box-id", {"is_self": False, "tailscale_hostname": "box.ts"})
	assert result is None
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "OSError" in logs
	assert "machine_load" in logs


def test_machine_load_remote_timeout_is_logged(hook_errors_log, monkeypatch):
	"""When remote ssh times out, it's logged."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", side_effect=sp.TimeoutExpired("cmd", 10)):
		result = td.machine_load("box-id", {"is_self": False, "tailscale_hostname": "box.ts"})
	assert result is None
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "TimeoutExpired" in logs
	assert "machine_load" in logs


def test_machine_load_remote_parse_error_is_logged(hook_errors_log, monkeypatch):
	"""When output parsing fails, it's logged."""
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 0, "not parseable", "")):
		result = td.machine_load("box-id", {"is_self": False, "tailscale_hostname": "box.ts"})
	assert result is None
	assert hook_errors_log.exists()
	logs = hook_errors_log.read_text()
	assert "machine_load" in logs


def test_machine_load_remote_success_no_logging(hook_errors_log, monkeypatch):
	"""When remote load succeeds, no logging."""
	import subprocess as sp
	import task_dispatch as td
	output = "{ 1.5 2.0 1.2 }\n4\n2"
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 0, output, "")):
		result = td.machine_load("box-id", {"is_self": False, "tailscale_hostname": "box.ts"})
	assert result == (1.5, 4, 2)
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "machine_load" not in logs


def test_machine_load_local_success_no_logging(hook_errors_log, monkeypatch):
	"""When local load succeeds, no logging."""
	import os as os_module
	import task_dispatch as td
	monkeypatch.setattr(os_module, "getloadavg", Mock(return_value=(1.0, 2.0, 3.0)))
	monkeypatch.setattr(os_module, "cpu_count", Mock(return_value=4))
	monkeypatch.setattr(td, "_live_task_count", Mock(return_value=0))
	result = td.machine_load("self-id", {"is_self": True})
	assert result == (1.0, 4, 0)
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "machine_load" not in logs


def test_machine_load_local_oserror_no_logging(hook_errors_log, monkeypatch):
	"""When local getloadavg fails with OSError (normal on some systems), no logging."""
	import os as os_module
	import task_dispatch as td
	monkeypatch.setattr(os_module, "getloadavg", Mock(side_effect=OSError("not supported")))
	result = td.machine_load("self-id", {"is_self": True})
	assert result is None
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "machine_load" not in logs


def test_an_explicit_remote_target_can_skip_its_single_busy_flag(monkeypatch):
    # #1474: under parallel dispatch the pipeline counts live tickets against slots; the busy flag only knows "one".
    info = {"is_self": False, "tailscale_hostname": "laptop.ts", "accepts": ["general"]}
    monkeypatch.setattr(td, "_candidates", lambda: {"macbook-pro-1": info})
    monkeypatch.setattr(td, "_tailscale_online_hosts", lambda: {"laptop.ts"})
    monkeypatch.setattr(td, "_read_remote_dispatch_state", lambda host: {"busy": True})
    assert td.select_machine("macbook-pro-1") is None
    assert td.select_machine("macbook-pro-1", ignore_busy=True)[0] == "macbook-pro-1"


def test_skipping_the_busy_flag_still_needs_the_target_online(monkeypatch):
    info = {"is_self": False, "tailscale_hostname": "laptop.ts", "accepts": ["general"]}
    monkeypatch.setattr(td, "_candidates", lambda: {"macbook-pro-1": info})
    monkeypatch.setattr(td, "_tailscale_online_hosts", lambda: set())
    assert td.select_machine("macbook-pro-1", ignore_busy=True) is None


def test_dispatch_hands_ignore_busy_to_the_machine_check(monkeypatch):
    seen = []
    monkeypatch.setattr(td, "select_machine", lambda target=None, need=None, ignore_busy=False: seen.append(ignore_busy) or None)
    assert not td.dispatch("true", target="macbook-pro-1", mode="async", ignore_busy=True).ok
    assert not td.dispatch("true", target="macbook-pro-1", mode="async").ok
    assert seen == [True, False]


# ── #1479 review: _ssh retries only calls that are safe to run twice ──

import subprocess as _sp
from types import SimpleNamespace as _NS


def _fake_ssh(monkeypatch, results):
    calls = []
    def run(cmd, **k):
        calls.append(cmd)
        r = results[min(len(calls), len(results)) - 1]
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(td.subprocess, "run", run)
    return calls


TIMED_OUT = _NS(returncode=255, stdout="", stderr="ssh: connect to host x port 22: Operation timed out")
OK = _NS(returncode=0, stdout="fine", stderr="")


def test_a_safe_call_retries_once_with_a_longer_connect_timeout(monkeypatch):
    calls = _fake_ssh(monkeypatch, [TIMED_OUT, OK])
    assert td._ssh("h", "cat x", retry=True).stdout == "fine"
    assert len(calls) == 2 and "ConnectTimeout=20" in calls[1] and "ConnectTimeout=5" in calls[0]


def test_a_safe_call_whose_first_attempt_hangs_is_retried(monkeypatch):
    calls = _fake_ssh(monkeypatch, [_sp.TimeoutExpired("ssh", 10), OK])
    assert td._ssh("h", "cat x", retry=True).returncode == 0 and len(calls) == 2


def test_running_the_script_is_never_retried_even_on_a_timeout(monkeypatch):
    calls = _fake_ssh(monkeypatch, [TIMED_OUT, OK])
    assert td._ssh("h", "/tmp/dispatch-1.sh").returncode == 255 and len(calls) == 1
    calls2 = _fake_ssh(monkeypatch, [_sp.TimeoutExpired("ssh", 10)])
    import pytest as _pt
    with _pt.raises(_sp.TimeoutExpired):
        td._ssh("h", "/tmp/dispatch-1.sh")
    assert len(calls2) == 1


def test_ssh_uses_the_shared_options(monkeypatch):
    calls = _fake_ssh(monkeypatch, [OK])
    td._ssh("h", "true")
    assert calls[0][1:1 + len(td.SSH_OPTS)] == td.SSH_OPTS


def test_run_remote_retries_writing_the_script_but_never_running_it(monkeypatch):
    seen = []
    monkeypatch.setattr(td, "_ssh", lambda host, cmd, **k: seen.append((cmd.split()[0], k.get("retry", False))) or OK)
    td._run_remote("h", "echo hi", "sync", 30, "mac-mini-1")
    assert seen[0] == ("cat", True)
    assert all(not r for c, r in seen[1:])


import json  # noqa: E402


# ── marvin#1725: an unreachable Mac is skipped, and a dark-wake connect timeout is not a hook error ──────────────────

@pytest.fixture
def unreachable_log(tmp_path, monkeypatch):
	import task_dispatch as td
	f = tmp_path / "peer-unreachable.jsonl"
	monkeypatch.setattr(td, "UNREACHABLE_LOG", f)
	return f


@pytest.mark.parametrize("stderr", ["ssh: connect to host gils-mac-mini port 22: Operation timed out",
                                    "ssh: connect to host 100.102.243.126 port 22: Connection timed out"])
def test_a_connect_timeout_is_recorded_as_unreachable_not_as_a_hook_error(hook_errors_log, unreachable_log, stderr):
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 255, "", stderr)):
		result = td._read_remote_dispatch_state("gils-mac-mini")
	assert result == {"busy": True, "unreachable": True}
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "_read_remote_dispatch_state" not in logs
	line = json.loads(unreachable_log.read_text().splitlines()[-1])
	assert line["host"] == "gils-mac-mini" and "timed out" in line["why"] and line["t"]


def test_the_whole_call_timing_out_is_unreachable_too_not_a_hook_error(hook_errors_log, unreachable_log):
	import subprocess as sp
	import task_dispatch as td
	with patch.object(td.subprocess, "run", side_effect=sp.TimeoutExpired(["ssh"], 10)):
		result = td._read_remote_dispatch_state("box.ts")
	assert result == {"busy": True, "unreachable": True}
	logs = hook_errors_log.read_text() if hook_errors_log.exists() else ""
	assert "_read_remote_dispatch_state" not in logs
	assert unreachable_log.exists()


def test_an_unwritable_unreachable_log_never_breaks_the_read(hook_errors_log, monkeypatch, tmp_path):
	import subprocess as sp
	import task_dispatch as td
	blocker = tmp_path / "a-file"
	blocker.write_text("")
	monkeypatch.setattr(td, "UNREACHABLE_LOG", blocker / "logs" / "peer-unreachable.jsonl")   # its parent can't exist
	with patch.object(td.subprocess, "run", return_value=sp.CompletedProcess(["cmd"], 255, "", "Operation timed out")):
		assert td._read_remote_dispatch_state("h") == {"busy": True, "unreachable": True}


def _two_peers(monkeypatch, states):
	import task_dispatch as td
	monkeypatch.setattr(td, "registry_id", lambda: "laptop")
	monkeypatch.setattr(td, "_candidates", lambda: {
		"laptop": {"is_self": True, "tailscale_hostname": None},
		"mini": {"is_self": False, "tailscale_hostname": "mini.ts"},
		"box": {"is_self": False, "tailscale_hostname": "box.ts"}})
	monkeypatch.setattr(td, "_read_local_dispatch_state", lambda: {"busy": True})
	monkeypatch.setattr(td, "_tailscale_online_hosts", lambda: {"mini.ts", "box.ts"})
	monkeypatch.setattr(td, "_read_remote_dispatch_state", lambda host: states[host])
	return td


def test_select_machine_skips_a_peer_that_could_not_be_read(monkeypatch):
	td = _two_peers(monkeypatch, {"mini.ts": {"busy": True, "unreachable": True}, "box.ts": {"busy": False}})
	assert td.select_machine()[0] == "box"


def test_select_machine_finds_nothing_when_every_peer_is_unreachable(monkeypatch):
	td = _two_peers(monkeypatch, {"mini.ts": {"busy": True, "unreachable": True}, "box.ts": {"busy": True, "unreachable": True}})
	assert td.select_machine() is None


def test_an_unreachable_explicit_target_is_refused(monkeypatch):
	td = _two_peers(monkeypatch, {"mini.ts": {"busy": True, "unreachable": True}, "box.ts": {"busy": False}})
	assert td.select_machine(explicit_target="mini") is None
	assert td.select_machine(explicit_target="box")[0] == "box"


# ── pick_fallback_mac: where a fallback rerun goes (#1076 moved the Mini lookup into mini_device_id) ──────

def _fallback_world(monkeypatch, devices, scores):
    """Every device online; each device's load score is given directly (None = unreadable)."""
    monkeypatch.setattr(td, "_tailscale_online_hosts", lambda: set())
    monkeypatch.setattr(td, "_candidates", lambda: {d: {"is_self": True, **i} for d, i in devices.items()})
    monkeypatch.setattr(td, "machine_load", lambda d, info: d)
    monkeypatch.setattr(td, "load_score", lambda d: scores[d])


def test_fallback_tie_goes_to_the_mini_even_when_the_laptop_is_slightly_less_busy(monkeypatch):
    _fallback_world(monkeypatch, {"mbp": {"kind": "laptop"}, "mini": {"kind": "desktop"}},
                    {"mbp": 0.50, "mini": 0.55})
    assert td.pick_fallback_mac()[0] == "mini"


def test_fallback_clear_winner_beats_the_mini(monkeypatch):
    _fallback_world(monkeypatch, {"mbp": {"kind": "laptop"}, "mini": {"kind": "desktop"}},
                    {"mbp": 0.2, "mini": 3.0})
    assert td.pick_fallback_mac()[0] == "mbp"


def test_fallback_with_no_mini_picks_the_least_busy(monkeypatch):
    _fallback_world(monkeypatch, {"a": {"kind": "laptop"}, "b": {"kind": "laptop"}}, {"a": 2.0, "b": 0.5})
    assert td.pick_fallback_mac()[0] == "b"


def test_fallback_unreadable_load_goes_to_the_mini(monkeypatch):
    _fallback_world(monkeypatch, {"mbp": {"kind": "laptop"}, "mini": {"kind": "desktop"}},
                    {"mbp": 0.1, "mini": None})
    assert td.pick_fallback_mac() == ("mini", {"is_self": True, "kind": "desktop"}, None)


def test_fallback_unreadable_load_with_no_mini_picks_the_readable_mac(monkeypatch):
    _fallback_world(monkeypatch, {"a": {"kind": "laptop"}, "b": {"kind": "laptop"}}, {"a": None, "b": 0.7})
    assert td.pick_fallback_mac()[:1] + td.pick_fallback_mac()[2:] == ("b", 0.7)


def test_fallback_all_unreadable_with_no_mini_picks_the_first_mac(monkeypatch):
    _fallback_world(monkeypatch, {"a": {"kind": "laptop"}, "b": {"kind": "laptop"}}, {"a": None, "b": None})
    assert td.pick_fallback_mac()[0] == "a"


def test_fallback_with_no_online_mac_returns_none(monkeypatch):
    _fallback_world(monkeypatch, {"a": {"kind": "laptop", "accepts": ["voice"]}}, {"a": 0.1})
    assert td.pick_fallback_mac() is None
