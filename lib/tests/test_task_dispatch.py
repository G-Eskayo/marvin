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
	assert result == {"busy": False}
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
	assert result == {"busy": False}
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
	assert result == {"busy": False}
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
	assert result == {"busy": False}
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


# ── SSH retry tests (marvin #930 / #1456) ─────────────────────────────────────────────────────────────────────

def test_write_remote_script_succeeds_on_first_try(monkeypatch):
    # Test 11: first write attempt succeeds → exactly one ssh call, no retry
    import subprocess
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(td.subprocess, "run", fake_run)
    success, rc, stderr = td._write_remote_script("host.ts", "/tmp/script.sh", "echo hi")
    assert success is True and rc == 0
    assert len(calls) == 1


def test_write_remote_script_retries_on_255_then_succeeds(monkeypatch):
    # Test 12: first attempt is connection failure (255), second succeeds → two calls, second has longer timeout
    import subprocess
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        if len(calls) == 1:
            return subprocess.CompletedProcess(cmd, 255, "", "ssh: network unreachable")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(td.subprocess, "run", fake_run)
    success, rc, stderr = td._write_remote_script("host.ts", "/tmp/script.sh", "echo hi")
    assert success is True and rc == 0
    assert len(calls) == 2
    # Second call should have RETRY_SSH_OPTS (ConnectTimeout=15)
    assert "15" in str(calls[1])


def test_write_remote_script_both_fail_with_255(monkeypatch):
    # Test 13: both attempts fail with 255 → unreachable=True, exactly two calls
    import subprocess
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 255, "", "ssh: network unreachable")

    monkeypatch.setattr(td.subprocess, "run", fake_run)
    success, rc, stderr = td._write_remote_script("host.ts", "/tmp/script.sh", "echo hi")
    assert success is False and rc == 255
    assert len(calls) == 2


def test_write_remote_script_non_255_failure_no_retry(monkeypatch):
    # Test 14: non-connection failure (rc=1, permission denied) → exactly one call, no retry
    import subprocess
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "permission denied")

    monkeypatch.setattr(td.subprocess, "run", fake_run)
    success, rc, stderr = td._write_remote_script("host.ts", "/tmp/script.sh", "echo hi")
    assert success is False and rc == 1
    assert len(calls) == 1


def test_run_remote_script_write_retry_recovery_e2e(monkeypatch):
    # Test 15: end-to-end through _run_remote: slow banner first try fails, second succeeds → ok=True
    import subprocess
    calls = []
    call_count = [0]

    def fake_run(cmd, **kw):
        call_count[0] += 1
        calls.append((cmd, kw.get("timeout")))
        # First ssh call (write script) fails with 255
        if call_count[0] == 1:
            return subprocess.CompletedProcess(cmd, 255, "", "ssh: network unreachable")
        # Second ssh call (retry write) succeeds
        if call_count[0] == 2:
            return subprocess.CompletedProcess(cmd, 0, "", "")
        # Third ssh call (run script) succeeds
        if call_count[0] == 3:
            return subprocess.CompletedProcess(cmd, 0, "test output\n", "")
        return subprocess.CompletedProcess(cmd, 1, "", "unexpected")

    monkeypatch.setattr(td.subprocess, "run", fake_run)
    result = td._run_remote("host.ts", "echo test", "sync", 300, "device-id", "macos")
    assert result.ok is True
    assert result.output == "test output\n"
