import subprocess

import pytest

import host_os


def test_os_name_maps_darwin_and_linux_and_refuses_the_rest(monkeypatch):
    monkeypatch.setattr(host_os.sys, "platform", "darwin")
    assert host_os.os_name() == "macos"
    monkeypatch.setattr(host_os.sys, "platform", "linux")
    assert host_os.os_name() == "linux"
    monkeypatch.setattr(host_os.sys, "platform", "win32")
    assert host_os.os_name() == "unknown"


def _installed(monkeypatch, *paths):
    # Pretend exactly these files are executable; nothing on the real disk is consulted.
    monkeypatch.setattr(host_os.os, "access", lambda p, mode: str(p) in paths)


def test_tailscale_on_a_mac_is_the_app_binary_even_when_path_has_none(monkeypatch):
    # launchd's PATH omits the shell's additions, so an absolute path must win on macOS.
    monkeypatch.setattr(host_os.sys, "platform", "darwin")
    monkeypatch.setattr(host_os.shutil, "which", lambda name: None)
    _installed(monkeypatch, "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    assert host_os.tailscale_bin() == "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


@pytest.mark.parametrize("path", ["/opt/homebrew/bin/tailscale", "/usr/local/bin/tailscale"])
def test_tailscale_on_a_mac_with_only_homebrew_is_found_with_a_bare_path(monkeypatch, path):
    # marvin#889: the Mac mini runs Homebrew's tailscale and no app since 2026-10-26; the app-only path made every
    # peer read as offline for four days.
    monkeypatch.setattr(host_os.sys, "platform", "darwin")
    monkeypatch.setattr(host_os.shutil, "which", lambda name: None)
    _installed(monkeypatch, path)
    assert host_os.tailscale_bin() == path


def test_tailscale_on_a_mac_with_both_prefers_the_app(monkeypatch):
    # The app is what the MacBook runs; its CLI talks to the app's daemon.
    monkeypatch.setattr(host_os.sys, "platform", "darwin")
    _installed(monkeypatch, "/Applications/Tailscale.app/Contents/MacOS/Tailscale", "/opt/homebrew/bin/tailscale")
    assert host_os.tailscale_bin() == "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def test_tailscale_on_a_mac_with_neither_uses_path_then_says_none(monkeypatch):
    monkeypatch.setattr(host_os.sys, "platform", "darwin")
    _installed(monkeypatch)
    monkeypatch.setattr(host_os.shutil, "which", lambda name: "/somewhere/tailscale")
    assert host_os.tailscale_bin() == "/somewhere/tailscale"
    monkeypatch.setattr(host_os.shutil, "which", lambda name: None)
    assert host_os.tailscale_bin() is None
    assert host_os.tailscale_bin_or_default() == "/Applications/Tailscale.app/Contents/MacOS/Tailscale"


def test_peer_care_has_no_tailscale_lookup_of_its_own():
    # One answer to "where is tailscale" (ADR 0069); a second copy is how #889 happened.
    import peer_care
    assert peer_care.TAILSCALE_CANDIDATES is host_os.TAILSCALE_CANDIDATES
    assert peer_care.tailscale_bin is host_os.tailscale_bin


def test_tailscale_on_linux_is_found_on_path(monkeypatch):
    monkeypatch.setattr(host_os.sys, "platform", "linux")
    _installed(monkeypatch)
    monkeypatch.setattr(host_os.shutil, "which", lambda name: "/usr/local/bin/tailscale" if name == "tailscale" else None)
    assert host_os.tailscale_bin() == "/usr/local/bin/tailscale"


def test_tailscale_on_linux_falls_back_to_the_package_path_when_path_is_bare(monkeypatch):
    # systemd units get a minimal PATH too; the Debian package installs to /usr/bin.
    monkeypatch.setattr(host_os.sys, "platform", "linux")
    monkeypatch.setattr(host_os.shutil, "which", lambda name: None)
    _installed(monkeypatch, "/usr/bin/tailscale")
    assert host_os.tailscale_bin() == "/usr/bin/tailscale"


def test_task_dispatch_uses_the_host_os_tailscale_path():
    import task_dispatch
    assert task_dispatch.TAILSCALE_BIN == host_os.tailscale_bin_or_default()


def _settings(tmp_path, monkeypatch, body):
    claude = tmp_path / "home" / ".claude"
    claude.mkdir(parents=True)
    if body is not None:
        (claude / "settings.json").write_text(body)
    monkeypatch.setattr(host_os.Path, "home", lambda: tmp_path / "home")
    return claude


def test_memory_dir_follows_the_synced_setting_on_a_machine_with_a_different_home(tmp_path, monkeypatch):
    # The setting names the Mac's absolute path; on mac-mini-2012 (/home/marvin) it must land in this home's .claude.
    claude = _settings(tmp_path, monkeypatch,
                       '{"autoMemoryDirectory": "/Users/someone/.claude/projects/-Users-someone/memory"}')
    assert host_os.memory_dir() == claude / "projects" / "-Users-someone" / "memory"


def test_memory_dir_accepts_a_tilde_setting(tmp_path, monkeypatch):
    claude = _settings(tmp_path, monkeypatch, '{"autoMemoryDirectory": "~/.claude/projects/-x/memory"}')
    assert host_os.memory_dir() == claude / "projects" / "-x" / "memory"


@pytest.mark.parametrize("body", [None, "not json", "{}", '{"autoMemoryDirectory": 5}',
                                  '{"autoMemoryDirectory": "/etc/passwd"}', '{"autoMemoryDirectory": "/a/.claude/../../etc"}'])
def test_memory_dir_falls_back_to_claude_codes_own_default_when_the_setting_is_missing_or_bad(tmp_path, monkeypatch, body):
    claude = _settings(tmp_path, monkeypatch, body)
    home = str(tmp_path / "home")
    assert host_os.memory_dir() == claude / "projects" / home.replace("/", "-") / "memory"


def test_graphical_session_env_returns_empty_on_macos(monkeypatch):
    monkeypatch.setattr(host_os.sys, "platform", "darwin")
    assert host_os.graphical_session_env() == {}


def test_graphical_session_env_returns_empty_when_no_process_matches(monkeypatch):
    monkeypatch.setattr(host_os.sys, "platform", "linux")
    monkeypatch.setattr(host_os.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(["pgrep"], 1, "", ""))
    assert host_os.graphical_session_env() == {}


def test_graphical_session_env_reads_environ_from_first_matching_process(monkeypatch, tmp_path):
    monkeypatch.setattr(host_os.sys, "platform", "linux")
    proc_path = tmp_path / "proc" / "1234" / "environ"
    proc_path.parent.mkdir(parents=True)
    env_bytes = b"DISPLAY=:0\x00HOME=/home/u\x00XAUTHORITY=/home/u/.Xauthority\x00PATH=/usr/bin\x00LANG=en_US\x00USER=u\x00XDG_SESSION_TYPE=x11\x00XDG_CURRENT_DESKTOP=XFCE\x00DBUS_SESSION_BUS_ADDRESS=unix:path=/run/dbus\x00XDG_RUNTIME_DIR=/run/user/1000\x00"
    proc_path.write_bytes(env_bytes)
    monkeypatch.setattr(host_os.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(["pgrep"], 0, "1234\n", ""))
    original_read_bytes = host_os.Path.read_bytes
    def patched_read_bytes(self):
        if "/proc/" in str(self):
            return env_bytes
        return original_read_bytes(self)
    monkeypatch.setattr(host_os.Path, "read_bytes", patched_read_bytes)
    result = host_os.graphical_session_env()
    assert result.get("DISPLAY") == ":0"
    assert result.get("HOME") == "/home/u"
    assert "XAUTHORITY" in result
    assert "XDG_SESSION_TYPE" in result


def test_graphical_session_env_ignores_processes_without_display(monkeypatch, tmp_path):
    monkeypatch.setattr(host_os.sys, "platform", "linux")
    proc_path = tmp_path / "proc" / "9999" / "environ"
    proc_path.parent.mkdir(parents=True)
    env_bytes = b"HOME=/home/u\x00PATH=/usr/bin\x00"
    proc_path.write_bytes(env_bytes)
    monkeypatch.setattr(host_os.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(["pgrep"], 0, "9999\n", ""))
    original_read_bytes = host_os.Path.read_bytes
    def patched_read_bytes(self):
        if "/proc/" in str(self):
            return env_bytes
        return original_read_bytes(self)
    monkeypatch.setattr(host_os.Path, "read_bytes", patched_read_bytes)
    assert host_os.graphical_session_env() == {}


# ── low-priority task wrapping (#1479) ────────────────────────────────────────────────────────────────────────────

def _tools(monkeypatch, osname, present):
    monkeypatch.setattr(host_os, "os_name", lambda: osname)
    monkeypatch.setattr(host_os.os, "access", lambda p, mode: p in present)
    monkeypatch.setattr(host_os.shutil, "which", lambda name: None)


def test_macos_uses_taskpolicy_background_the_decided_qos(monkeypatch):
    _tools(monkeypatch, "macos", {"/usr/sbin/taskpolicy", "/usr/bin/nice"})
    assert host_os.low_priority_cmd(["pytest", "-q"]) == ["/usr/sbin/taskpolicy", "-b", "pytest", "-q"]


def test_macos_without_taskpolicy_falls_back_to_nice(monkeypatch):
    _tools(monkeypatch, "macos", {"/usr/bin/nice"})
    assert host_os.low_priority_cmd(["pytest"]) == ["/usr/bin/nice", "-n", "10", "pytest"]


def test_linux_never_uses_taskpolicy_even_if_a_file_by_that_name_exists(monkeypatch):
    _tools(monkeypatch, "linux", {"/usr/sbin/taskpolicy", "/bin/nice"})
    assert host_os.low_priority_cmd(["pytest"]) == ["/bin/nice", "-n", "10", "pytest"]


def test_nice_found_only_on_path(monkeypatch):
    _tools(monkeypatch, "linux", set())
    monkeypatch.setattr(host_os.shutil, "which", lambda name: "/opt/bin/nice" if name == "nice" else None)
    assert host_os.low_priority_cmd(["x"]) == ["/opt/bin/nice", "-n", "10", "x"]


def test_no_tool_runs_the_command_unchanged_and_says_so(monkeypatch, capsys):
    _tools(monkeypatch, "linux", set())
    assert host_os.low_priority_cmd(["x", "y"]) == ["x", "y"]
    assert "normal priority" in capsys.readouterr().err


def test_the_taskpolicy_constant_is_used_not_a_second_inline_copy(monkeypatch):
    _tools(monkeypatch, "macos", {"/opt/tp"})
    monkeypatch.setattr(host_os, "TASKPOLICY_BIN", "/opt/tp")
    assert host_os.low_priority_cmd(["x"])[:2] == ["/opt/tp", "-b"]


def _sh(script: str, path_dir: str) -> str:
    import subprocess
    return subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=20,
                          env={"PATH": f"{path_dir}:/usr/bin:/bin"}).stdout


@pytest.mark.parametrize("cmd,want", [
    ("X=hello; echo $X", "hello"),                       # an assignment then a command
    ("MARVIN_RUN_ID=abc sh -c 'echo $MARVIN_RUN_ID'", "abc"),   # an env assignment prefixing a program
    ("cd /tmp && pwd", "/tmp"),                          # a builtin and a compound list
    ("echo 'it'\\''s $HOME'", "it's $HOME"),             # single quotes inside survive shlex quoting
])
def test_the_shell_wrapper_really_runs_assignments_builtins_and_lists(tmp_path, cmd, want):
    assert _sh(host_os.low_priority_shell_wrapper(cmd), str(tmp_path)).strip() == want


def test_the_shell_wrapper_lowers_the_whole_command_at_run_time(tmp_path):
    # A fake `nice` on PATH records that it ran, and with what: the tool is chosen by the target's shell, not here
    fake = tmp_path / "nice"
    fake.write_text('#!/bin/sh\necho "NICE:$1:$2" >&2\nshift 2\nexec "$@"\n')
    fake.chmod(0o755)
    import subprocess
    script = host_os.low_priority_shell_wrapper("cd /tmp && echo done > " + str(tmp_path / "out.txt"))
    if __import__("os").access(host_os.TASKPOLICY_BIN, __import__("os").X_OK):
        script = script.replace(host_os.TASKPOLICY_BIN, str(tmp_path / "no-taskpolicy"))
    r = subprocess.run(["/bin/sh", "-c", script], capture_output=True, text=True, timeout=20,
                       env={"PATH": f"{tmp_path}:/usr/bin:/bin"})
    assert "NICE:-n:10" in r.stderr
    assert (tmp_path / "out.txt").read_text().strip() == "done"     # the redirect is inside the lowered command


def test_the_real_taskpolicy_path_exists_on_this_mac():
    import sys as _sys
    if _sys.platform != "darwin":
        pytest.skip("macOS only")
    assert __import__("os").access(host_os.TASKPOLICY_BIN, __import__("os").X_OK)


def test_graphical_session_lookup_captures_pgrep_and_gives_up_within_5_seconds(monkeypatch):
    seen = {}
    monkeypatch.setattr(host_os.sys, "platform", "linux")
    monkeypatch.setattr(host_os.subprocess, "run",
                        lambda cmd, **k: seen.update(k) or subprocess.CompletedProcess(cmd, 1, "", ""))
    assert host_os.graphical_session_env() == {}
    assert seen.get("capture_output") is True and seen.get("text") is True and 0 < seen.get("timeout", 0) <= 5
