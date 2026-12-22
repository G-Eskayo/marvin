"""The marvin-build image recipe (config/mac-mini-2012): Android tools for Seal Speak's tickets (marvin#1786).

These try to break it: a download with no checksum or from somewhere other than the official source, an emulator
installed on a VM without KVM, a build that starts with no room and fills the box."""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

BOX = Path(__file__).resolve().parents[2] / "config" / "mac-mini-2012"
PROVISION = (BOX / "builder" / "provision.sh").read_text()
BUILD = BOX / "build-builder-image.sh"
OFFICIAL = ("https://nodejs.org/", "https://claude.ai/install.sh", "https://download.pytorch.org/",
            "https://dl.google.com/android/repository/", "https://services.gradle.org/distributions/")


def test_provision_downloads_only_from_official_sources():
    urls = re.findall(r'https://[^"\s)]+', PROVISION)
    assert urls, "no downloads found: the test is reading the wrong file"
    for url in urls:
        if url.startswith("https://github.com/G-Eskayo/marvin"):
            continue
        assert url.startswith(OFFICIAL), url


def test_every_android_download_is_checked_before_use():
    assert re.search(r'CMDLINE_TOOLS_SHA1=[0-9a-f]{40}\n', PROVISION)
    assert re.search(r'GRADLE_SHA256=[0-9a-f]{64}\n', PROVISION)
    assert PROVISION.index('sha1sum -c') < PROVISION.index('unzip -q "$tmp/cmdline-tools.zip"')
    assert PROVISION.index('sha256sum -c') < PROVISION.index('unzip -q "$tmp/gradle.zip"')


def test_the_sdk_has_the_platform_seal_speak_targets():
    assert '"platforms;android-36"' in PROVISION and '"build-tools;36' in PROVISION and '"platform-tools"' in PROVISION
    assert "JDK_PACKAGE=openjdk-21-jdk-headless" in PROVISION


def test_the_emulator_is_only_installed_when_asked_and_kvm_is_there():
    install = PROVISION.index('--install emulator')
    assert PROVISION.rfind('ANDROID_EMULATOR:-0}" = 1', 0, install) != -1
    assert PROVISION.rfind('-e /dev/kvm', 0, install) != -1


def test_the_vm_checks_its_own_room_before_any_android_download():
    assert PROVISION.index('ANDROID_MIN_FREE_GB" ]') < PROVISION.index('apt-get install -y -q --no-install-recommends "$JDK_PACKAGE"')


def test_the_smoke_build_leaves_nothing_behind_in_the_image():
    smoke = PROVISION.index('assembleDebug testDebugUnitTest')
    cleanup = PROVISION.index('rm -rf "$tmp/android-hello"', smoke)
    assert '"$HOME/.gradle"' in PROVISION[cleanup:cleanup + 200]
    # and the credential check still runs after it
    assert PROVISION.index('No credentials in the image') > cleanup


def _run_build(tmp_path, free_gb: int, **env):
    stub = tmp_path / "bin"
    stub.mkdir(exist_ok=True)
    (stub / "df").write_text(f"#!/bin/sh\necho Avail\necho {free_gb}G\n")
    (stub / "df").chmod(0o755)
    home = tmp_path / "home"
    (home / ".agents" / "venv" / "bin").mkdir(parents=True, exist_ok=True)
    marker = tmp_path / "vm_run_called"
    py = home / ".agents" / "venv" / "bin" / "python"
    py.write_text(f"#!/bin/sh\ntouch {marker}\nexit 0\n")
    py.chmod(0o755)
    e = {**os.environ, "PATH": f"{stub}:{os.environ['PATH']}", "HOME": str(home),
         "MARVIN_GOLDEN_DIR": str(tmp_path / "golden"), **env}
    r = subprocess.run(["bash", str(BUILD)], capture_output=True, text=True, env=e, timeout=30)
    return r, marker.exists()


@pytest.mark.parametrize("free,minimum,starts", [(10, None, False), (29, None, False), (30, None, True),
                                                 (12, "10", True), (5, "10", False), (0, None, False)])
def test_the_image_build_refuses_to_start_without_room(tmp_path, free, minimum, starts):
    r, called = _run_build(tmp_path, free, **({"MIN_FREE_GB": minimum} if minimum else {}))
    assert called is starts, r.stderr
    if not starts:
        assert r.returncode != 0 and "Nothing started" in r.stderr


def test_answering_sdkmanager_prompts_cannot_fail_the_build_by_sigpipe(tmp_path):
    # Current cmdline-tools exit at once on --licenses; `yes` then dies of SIGPIPE (141) and, under pipefail, that
    # killed the whole image build on the box (2026-12-22). Only sdkmanager's own exit code may count.
    import subprocess
    fn = PROVISION[PROVISION.index("answer_yes()"):]
    fn = fn[:fn.index("\n}\n") + 3]
    quick = tmp_path / "quick"
    quick.write_text("#!/bin/sh\nexit 0\n")
    quick.chmod(0o755)
    failing = tmp_path / "failing"
    failing.write_text("#!/bin/sh\nexit 3\n")
    failing.chmod(0o755)
    run = lambda tool: subprocess.run(["bash", "-c", f"set -euo pipefail\n{fn}\nanswer_yes {tool}\necho done"],
                                      capture_output=True, text=True)
    ok = run(quick)
    assert ok.returncode == 0 and "done" in ok.stdout
    bad = run(failing)
    assert bad.returncode == 3 and "done" not in bad.stdout


def test_every_sdkmanager_call_goes_through_the_prompt_answerer_and_the_platform_is_checked():
    calls = [l for l in PROVISION.splitlines() if '"$sdkmanager"' in l]
    assert calls and all(l.strip().startswith("answer_yes ") for l in calls)
    assert 'test -d "$ANDROID_HOME/platforms/android-36"' in PROVISION


def test_the_smoke_app_has_a_package_name_agp_accepts():
    # AGP's manifest merger refuses a package name without a dot (the box's image build failed on "hello", 2026-12-22).
    import re
    app = BOX / "builder" / "android-hello" / "app"
    gradle = (app / "build.gradle.kts").read_text()
    names = re.findall(r'(?:namespace|applicationId) = "([^"]+)"', gradle)
    assert len(names) == 2 and all("." in n for n in names)
    for src in app.glob("src/*/java/**/*.java"):
        pkg = re.search(r"^package ([\w.]+);", src.read_text(), re.M).group(1)
        assert src.parent.relative_to(app / "src" / src.relative_to(app / "src").parts[0] / "java").as_posix() \
            == pkg.replace(".", "/")
