"""exam_mode: quiet a Mac for a proctored test and put back exactly what it stopped (ticket 1620).

Fakes stand in for launchctl, tailscale, osascript and open, so these tests never touch the
real machine. They try to break it: double on, off without on, a failing reload, an agent the
user had already unloaded, Tailscale already down.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import exam_mode  # noqa: E402


class FakeMac:
    def __init__(self, tmp_path, loaded, ts_running=True, apps=()):
        self.agents_dir = tmp_path / "LaunchAgents"
        self.agents_dir.mkdir()
        for label in loaded + ["com.marvin.not-loaded"]:
            (self.agents_dir / f"{label}.plist").write_text("<plist/>")
        (self.agents_dir / "com.other.thing.plist").write_text("<plist/>")
        self.loaded = set(loaded) | {"com.apple.something"}
        self.apps = set(apps)  # bundle ids running as login items
        self.ts_running = ts_running
        self.calls = []
        self.fail_bootstrap = set()

    def run(self, argv):
        self.calls.append(argv)
        cmd = argv[0]
        if cmd == "launchctl" and argv[1] == "list":
            lines = ["PID\tStatus\tLabel"] + [f"-\t0\t{label}" for label in sorted(self.loaded)]
            lines += [f"123\t0\tapplication.{b}.1.2" for b in sorted(self.apps)]
            return 0, "\n".join(lines)
        if cmd == "launchctl" and argv[1] == "bootout":
            self.loaded.discard(argv[2].rsplit("/", 1)[1])
            return 0, ""
        if cmd == "launchctl" and argv[1] == "bootstrap":
            label = Path(argv[3]).stem
            if label in self.fail_bootstrap:
                return 5, "Bootstrap failed: 5: Input/output error"
            self.loaded.add(label)
            return 0, ""
        if cmd == "tailscale" and argv[1:3] == ["debug", "prefs"]:
            return 0, json.dumps({"WantRunning": self.ts_running})
        if cmd == "tailscale" and argv[1] == "down":
            self.ts_running = False
            return 0, ""
        if cmd == "tailscale" and argv[1] == "up":
            self.ts_running = True
            return 0, ""
        if cmd == "osascript":
            bundle = argv[2].split('"')[1]
            self.apps.discard(bundle)
            return 0, ""
        if cmd == "open":
            self.apps.add(argv[2])
            return 0, ""
        raise AssertionError(f"unexpected command {argv}")


@pytest.fixture
def mac(tmp_path):
    return FakeMac(
        tmp_path,
        loaded=["com.marvin.ticket-pipeline", "com.marvin.code-sync-push"],
        apps=["com.gileskayo.marvin-metrics-dashboard", "com.example.unrelated"],
    )


def make(mac, tmp_path):
    return exam_mode.ExamMode(
        state_path=tmp_path / "var" / "exam-mode.json",
        agents_dir=mac.agents_dir,
        uid=501,
        run=mac.run,
        tailscale="tailscale",
    )


def test_on_stops_marvin_agents_apps_and_tailscale_only(mac, tmp_path):
    make(mac, tmp_path).on()
    assert not any(l.startswith("com.marvin.") for l in mac.loaded)
    assert "com.apple.something" in mac.loaded
    assert mac.apps == {"com.example.unrelated"}
    assert mac.ts_running is False


def test_off_puts_back_exactly_what_on_stopped(mac, tmp_path):
    em = make(mac, tmp_path)
    em.on()
    em.off()
    assert mac.loaded == {"com.marvin.ticket-pipeline", "com.marvin.code-sync-push", "com.apple.something"}
    assert "com.marvin.not-loaded" not in mac.loaded  # it was never running: don't start it
    assert mac.apps == {"com.gileskayo.marvin-metrics-dashboard", "com.example.unrelated"}
    assert mac.ts_running is True
    assert not (tmp_path / "var" / "exam-mode.json").exists()


def test_second_on_keeps_the_first_saved_state(mac, tmp_path):
    em = make(mac, tmp_path)
    em.on()
    em.on()  # everything is already stopped now; must not overwrite the record with "nothing"
    em.off()
    assert "com.marvin.ticket-pipeline" in mac.loaded
    assert mac.ts_running is True


def test_off_without_on_does_nothing(mac, tmp_path):
    msg = make(mac, tmp_path).off()
    assert "not on" in msg
    assert mac.calls == []


def test_tailscale_already_down_stays_down(tmp_path):
    mac = FakeMac(tmp_path, loaded=["com.marvin.a"], ts_running=False)
    em = make(mac, tmp_path)
    em.on()
    em.off()
    assert mac.ts_running is False
    assert ["tailscale", "up"] not in mac.calls


def test_failed_reload_keeps_state_for_retry(mac, tmp_path):
    em = make(mac, tmp_path)
    em.on()
    mac.fail_bootstrap = {"com.marvin.code-sync-push"}
    msg = em.off()
    assert "com.marvin.code-sync-push" in msg
    state = json.loads((tmp_path / "var" / "exam-mode.json").read_text())
    assert state["agents"] == ["com.marvin.code-sync-push"]
    mac.fail_bootstrap = set()
    em.off()
    assert "com.marvin.code-sync-push" in mac.loaded
    assert not (tmp_path / "var" / "exam-mode.json").exists()


def test_status_reports_what_was_stopped(mac, tmp_path):
    em = make(mac, tmp_path)
    assert "off" in em.status()
    em.on()
    s = em.status()
    assert "ON" in s and "com.marvin.ticket-pipeline" in s and "Tailscale" in s


def test_install_app_compiles_the_applet_into_user_applications(tmp_path):
    calls = []
    def run(argv):
        calls.append(argv)
        Path(argv[argv.index("-o") + 1]).mkdir(parents=True)  # osacompile makes the bundle
        return 0, ""
    dest = tmp_path / "Applications"
    msg = exam_mode.install_app(dest, run=run)
    (argv,) = calls
    assert argv[0] == "osacompile"
    assert argv[argv.index("-o") + 1] == str(dest / "Exam Mode.app")
    assert argv[-1].endswith("exam_mode_app.applescript") and Path(argv[-1]).exists()
    assert "Exam Mode.app" in msg


def test_install_app_replaces_an_old_copy(tmp_path):
    old = tmp_path / "Exam Mode.app" / "Contents"
    old.mkdir(parents=True)
    (old / "stale").write_text("x")
    def run(argv):
        out = Path(argv[argv.index("-o") + 1])
        assert not out.exists()  # the old bundle is gone before compiling, no leftovers mixed in
        out.mkdir()
        return 0, ""
    exam_mode.install_app(tmp_path, run=run)


def test_install_app_reports_a_compile_failure(tmp_path):
    with pytest.raises(RuntimeError, match="syntax error"):
        exam_mode.install_app(tmp_path, run=lambda argv: (1, "syntax error"))


def test_applet_reads_state_from_status_wording(mac, tmp_path):
    # The applet decides ON/OFF by looking for "is ON" in `status`; keep the wording stable.
    em = make(mac, tmp_path)
    assert "is ON" not in em.status()
    em.on()
    assert "is ON" in em.status()
    src = (Path(exam_mode.__file__).parent / "exam_mode_app.applescript").read_text()
    assert '"is ON"' in src and "marvin-exam" in src
