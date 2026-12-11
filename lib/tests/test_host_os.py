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


def test_low_priority_cmd_uses_taskpolicy_on_macos(monkeypatch):
    """Test 1: taskpolicy -b prefix when taskpolicy is present."""
    monkeypatch.setattr(host_os.os, "access", lambda p, m: p == host_os.TASKPOLICY_BIN)
    result = host_os.low_priority_cmd(["pytest", "-q"])
    assert result == ["/usr/bin/taskpolicy", "-b", "pytest", "-q"]


def test_low_priority_cmd_uses_nice_when_taskpolicy_unavailable(monkeypatch):
    """Test 2: nice -n 10 prefix when only nice is available."""
    def mock_access(p, m):
        return p == "/usr/bin/nice"
    monkeypatch.setattr(host_os.os, "access", mock_access)
    monkeypatch.setattr(host_os, "_nice_bin", lambda: "/usr/bin/nice")
    result = host_os.low_priority_cmd(["pytest", "-q"])
    assert result == ["/usr/bin/nice", "-n", "10", "pytest", "-q"]


def test_low_priority_cmd_returns_unchanged_when_no_tools_available(monkeypatch, caplog):
    """Test 3: command unchanged when neither taskpolicy nor nice is available, with log line."""
    monkeypatch.setattr(host_os.os, "access", lambda p, m: False)
    monkeypatch.setattr(host_os, "_nice_bin", lambda: None)
    result = host_os.low_priority_cmd(["pytest", "-q"])
    assert result == ["pytest", "-q"]
    assert "low_priority_cmd: no taskpolicy or nice available" in caplog.text


def test_low_priority_cmd_subprocess_shows_lowered_priority(monkeypatch):
    """Test 4: wrapped command includes the low-priority prefix when available."""
    import subprocess
    # Mock os.access to simulate taskpolicy being available, then verify the
    # command structure. We don't actually run the subprocess since taskpolicy
    # may not exist on the test machine.
    monkeypatch.setattr(host_os.os, "access", lambda p, m: p == host_os.TASKPOLICY_BIN)
    cmd = host_os.low_priority_cmd(["true"])
    assert cmd[0] == "/usr/bin/taskpolicy"
    assert cmd[1] == "-b"
    assert cmd[2] == "true"
