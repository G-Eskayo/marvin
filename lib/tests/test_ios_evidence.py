"""marvin #374: UI changes carry images. iOS simulator screenshot capture (profile-driven), the shared UI-path rules
(mirroring dashboard/webhook-server/ui_evidence.js), and how the PR body shows the images."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import evidence_capture as ec  # noqa: E402
import mr_raiser  # noqa: E402
import project_profile as pp  # noqa: E402

CFG = {
    "project_dir": "Apps/Spike",
    "prepare": [["xcodegen", "generate"]],
    "project": "CaptionSpike.xcodeproj",
    "scheme": "CaptionSpike",
    "simulator": "iPhone 17 Pro",
    "bundle_id": "com.gileskayo.captions",
    "scenes": [{"name": "main", "args": ["-ClarityDemoStatic"]}, {"name": "settings", "args": ["-ClarityDemoSettings"]}],
}


class FakePopen:
    """Mock Popen for recording; writes valid MOV file when recordVideo is called."""

    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        self.returncode = 0
        self.stdout = None
        self.stderr = None
        self.pid = 12345

    def send_signal(self, sig):
        pass

    def wait(self, timeout=None):
        if self.cmd[:4] == ["xcrun", "simctl", "io", "booted"] and self.cmd[4] == "recordVideo":
            mov_path = Path(self.cmd[-1])
            mov_path.parent.mkdir(parents=True, exist_ok=True)
            # Write valid MOV header: 4-byte size (big-endian) + "ftyp" + padding
            mov_path.write_bytes(b"\x00\x00\x04\x00ftyp" + b"\x00" * 1000)
        return 0


class FakeRun:
    """Records commands; xcodebuild 'builds' the .app into the derived-data folder it was given; screenshot writes a file."""

    def __init__(self, fail_on=None, boot_error=None, tmp_path=None):
        self.calls, self.fail_on, self.boot_error, self.tmp_path = [], fail_on, boot_error, tmp_path

    def __call__(self, cmd, cwd=None, **kw):
        self.calls.append((list(cmd), str(cwd) if cwd else None))
        if self.fail_on and self.fail_on in cmd:
            raise subprocess.CalledProcessError(65, cmd, output="", stderr=f"{self.fail_on} failed: error: something broke")
        if cmd[0] == "xcodebuild":
            dd = Path(cmd[cmd.index("-derivedDataPath") + 1])
            (dd / "Build/Products/Debug-iphonesimulator/CaptionSpike.app").mkdir(parents=True, exist_ok=True)
        if cmd[:3] == ["xcrun", "simctl", "boot"] and self.boot_error:
            raise subprocess.CalledProcessError(149, cmd, stderr=self.boot_error)
        if cmd[:4] == ["xcrun", "simctl", "io", "booted"]:
            Path(cmd[-1]).write_bytes(b"png")
        if cmd[0] == "ffmpeg" and cmd[1] != "-version":
            # Fake ffmpeg: create output file at cmd[-1] only if it's under tmp_path
            out_path = Path(cmd[-1])
            if self.tmp_path and out_path.is_relative_to(self.tmp_path):
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(b"fake video data" * 1000)
        return subprocess.CompletedProcess(cmd, 0, "", "")


def test_captures_every_scene_in_light_and_dark_into_the_worktree(tmp_path):
    run = FakeRun(tmp_path=tmp_path)
    shots = ec.capture_ios_simulator(tmp_path, CFG, run=run, sleep=lambda s: None)
    assert [s["caption"] for s in shots] == ["main, light", "settings, light", "main, dark", "settings, dark"]
    for s in shots:
        assert not Path(s["path"]).is_absolute() and (tmp_path / s["path"]).read_bytes() == b"png"
    cmds = [c for c, _ in run.calls]
    assert ["xcodegen", "generate"] in cmds
    build = next(c for c in cmds if c[0] == "xcodebuild")
    assert "CODE_SIGNING_ALLOWED=NO" in build and "platform=iOS Simulator,name=iPhone 17 Pro" in build
    assert ["xcrun", "simctl", "ui", "booted", "appearance", "dark"] in cmds
    launches = [c for c in cmds if c[:3] == ["xcrun", "simctl", "launch"]]
    assert launches[0][-1] == "-ClarityDemoStatic" and "com.gileskayo.captions" in launches[0]


def test_an_already_booted_simulator_is_fine(tmp_path):
    # simctl's real wording (Mac Mini, 2026-10-09): the "Booted" part is NOT on the line that says "error".
    real = ("An error was encountered processing the command (domain=com.apple.CoreSimulator.SimError, code=405):\n"
            "Unable to boot device in current state: Booted")
    shots = ec.capture_ios_simulator(tmp_path, CFG, run=FakeRun(boot_error=real, tmp_path=tmp_path), sleep=lambda s: None)
    assert len(shots) == 4


def test_any_other_boot_failure_still_stops_the_capture(tmp_path):
    with pytest.raises(RuntimeError, match="Invalid device"):
        ec.capture_ios_simulator(tmp_path, CFG, run=FakeRun(boot_error="error: Invalid device: iPhone 99", tmp_path=tmp_path), sleep=lambda s: None)


def test_a_failed_build_raises_with_the_reason_so_the_pr_says_why(tmp_path):
    with pytest.raises(RuntimeError, match="something broke"):
        ec.capture_ios_simulator(tmp_path, CFG, run=FakeRun(fail_on="xcodebuild", tmp_path=tmp_path), sleep=lambda s: None)


@pytest.mark.parametrize("bad", [{}, {**CFG, "scenes": []}, {**CFG, "bundle_id": ""}])
def test_an_incomplete_config_is_refused_plainly(tmp_path, bad):
    with pytest.raises(ValueError):
        ec.capture_ios_simulator(tmp_path, bad, run=FakeRun(tmp_path=tmp_path), sleep=lambda s: None)


def test_ui_paths_match_the_dashboard_rules():
    assert ec.ui_files(["Apps/Spike/Sources/Localizable.xcstrings", "lib/x.py", "App/HomeView.swift"]) == [
        "Apps/Spike/Sources/Localizable.xcstrings", "App/HomeView.swift"]
    assert ec.ui_files(["Apps/Spike/Sources/SettingsSheet.swift"]) == []
    assert ec.ui_files(["Apps/Spike/Sources/SettingsSheet.swift"], ["Apps/**/*.swift"]) == ["Apps/Spike/Sources/SettingsSheet.swift"]
    assert ec.ui_files(["Packages/Core/Sources/Core/Thing.swift", "dashboard/electron/main/x.js"]) == []
    assert ec.ui_files([None, "", 3]) == []


def _git(path, *args):
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)


def _repo_with_change(tmp_path, changed):
    _git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "README.md").write_text("x")
    _git(tmp_path, "add", "-A"); _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    _git(tmp_path, "switch", "-qc", "feature")
    f = tmp_path / changed
    f.parent.mkdir(parents=True, exist_ok=True); f.write_text("y")
    _git(tmp_path, "add", "-A"); _git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "change")


def _profile(**dev):
    return pp._validate({"repo": "G-Eskayo/clarity-captions", "verify": [{"id": "t", "command": ["true"]}],
                         "evidence": {"ui_paths": ["Apps/**/*.swift"], "dev": dev}}, "test")


def test_measurer_captures_only_when_the_diff_touches_ui(tmp_path, monkeypatch):
    _repo_with_change(tmp_path, "Apps/Spike/Sources/SettingsSheet.swift")
    seen = {}
    monkeypatch.setattr(ec, "capture_ios_simulator", lambda wt, cfg, **kw: seen.setdefault("shots", [{"path": "docs/evidence/a.png", "caption": "main, light"}]))
    m = pp.Measurer(_profile(ios_simulator=CFG), runner=lambda *a: (0, ""), have=lambda *a: True)
    _, dev = m.evidence(tmp_path)
    assert dev["na"] is False and dev["screenshots"] == seen["shots"]


def test_measurer_says_na_for_a_non_ui_diff(tmp_path, monkeypatch):
    _repo_with_change(tmp_path, "Packages/Core/Sources/Core/Logic.swift")
    monkeypatch.setattr(ec, "capture_ios_simulator", lambda *a, **k: pytest.fail("must not capture"))
    _, dev = pp.Measurer(_profile(ios_simulator=CFG), runner=lambda *a: (0, ""), have=lambda *a: True).evidence(tmp_path)
    assert dev == {"na": True, "reason": "no UI change"}


def test_a_capture_failure_is_reported_not_raised(tmp_path, monkeypatch):
    _repo_with_change(tmp_path, "Apps/Spike/Sources/SettingsSheet.swift")
    def boom(*a, **k):
        raise RuntimeError("xcodebuild failed: error: no such module")
    monkeypatch.setattr(ec, "capture_ios_simulator", boom)
    _, dev = pp.Measurer(_profile(ios_simulator=CFG), runner=lambda *a: (0, ""), have=lambda *a: True).evidence(tmp_path)
    assert dev["na"] is False and "no such module" in dev["error"]


def test_without_a_worktree_or_capture_config_the_old_na_reason_stands(tmp_path):
    _, dev = pp.Measurer(_profile(na="no capture"), runner=lambda *a: (0, ""), have=lambda *a: True).evidence()
    assert dev == {"na": True, "reason": "no capture"}


def test_the_pr_body_shows_each_screenshot_pinned_to_the_pushed_commit():
    dev = {"na": False, "screenshots": [{"path": "docs/evidence/w/main-light.png", "caption": "main, light"}],
           "description": "Simulator screenshots."}
    text = mr_raiser._format_dev_evidence(dev, repo="G-Eskayo/clarity-captions", ref="a" * 40)
    assert f"![main, light](https://raw.githubusercontent.com/G-Eskayo/clarity-captions/{'a' * 40}/docs/evidence/w/main-light.png)" in text
    assert "Simulator screenshots." in text


def test_gate_info_carries_the_projects_ui_paths(tmp_path):
    info = pp.gate_info(_profile(), catalog={}, have=lambda *a: True)
    assert info["ui_paths"] == ["Apps/**/*.swift"]


def test_the_simulator_build_folder_is_removed_after_capture_and_after_failure(tmp_path):
    # ~1 GB per build, left in $TMPDIR on every run before 2026-10-27.
    def derived(run):
        return [Path(c[c.index("-derivedDataPath") + 1]) for c, _ in run.calls if c[0] == "xcodebuild"]
    ok = FakeRun(tmp_path=tmp_path)
    ec.capture_ios_simulator(tmp_path, CFG, run=ok, sleep=lambda s: None)
    bad = FakeRun(fail_on="screenshot", tmp_path=tmp_path)
    with pytest.raises(RuntimeError):
        ec.capture_ios_simulator(tmp_path, CFG, run=bad, sleep=lambda s: None)
    assert derived(ok) and derived(bad) and not any(d.exists() for d in derived(ok) + derived(bad))


def test_recording_config_requires_scene_and_seconds(tmp_path):
    bad_configs = [
        {**CFG, "recordings": [{"scene": "main"}]},  # missing seconds
        {**CFG, "recordings": [{"seconds": 2}]},  # missing scene
        {**CFG, "recordings": [{"scene": "main", "seconds": 0}]},  # non-positive seconds
        {**CFG, "recordings": [{"scene": "main", "seconds": -1}]},  # negative seconds
        {**CFG, "recordings": [{"scene": "bad!name", "seconds": 2}]},  # invalid scene name
        {**CFG, "recordings": "not a list"},  # recordings not a list
        {**CFG, "recordings": [{"scene": "unknown", "seconds": 2}]},  # unknown scene name
    ]
    for bad_cfg in bad_configs:
        with pytest.raises(ValueError):
            ec.capture_ios_simulator(tmp_path, bad_cfg, run=FakeRun(tmp_path=tmp_path), sleep=lambda s: None)


def test_captures_recording_for_named_scenes(tmp_path):
    cfg = {**CFG, "recordings": [{"scene": "main", "seconds": 2}]}
    shots = ec.capture_ios_simulator(tmp_path, cfg, run=FakeRun(tmp_path=tmp_path), sleep=lambda s: None, popen=FakePopen)
    captions = [s["caption"] for s in shots]
    # 2 scenes × 2 appearances = 4 screenshots, plus 2 recordings (gif + mp4 for main in each appearance)
    assert "main, light" in captions
    assert "main, light (GIF)" in captions
    assert "main, light (MP4)" in captions
    assert "main, dark" in captions
    assert "main, dark (GIF)" in captions
    assert "main, dark (MP4)" in captions
    assert "settings, light" in captions  # no recording
    assert "settings, dark" in captions  # no recording


def test_recording_validates_mov_format(tmp_path):
    class BadPopen:
        def __init__(self, cmd, **kw):
            self.cmd = cmd
            self.pid = 1
        def send_signal(self, sig):
            pass
        def wait(self, timeout=None):
            # Write invalid MOV (doesn't start with MOV magic)
            if self.cmd[:4] == ["xcrun", "simctl", "io", "booted"] and self.cmd[4] == "recordVideo":
                Path(self.cmd[-1]).write_bytes(b"not a video")
            return 0

    cfg = {**CFG, "recordings": [{"scene": "main", "seconds": 1}]}
    with pytest.raises(RuntimeError, match="did not produce a valid MOV file"):
        ec.capture_ios_simulator(tmp_path, cfg, run=FakeRun(tmp_path=tmp_path), sleep=lambda s: None, popen=BadPopen)


class LoggedRun(FakeRun):
    """FakeRun that writes every command into one shared log, and can make ffmpeg's outputs a chosen size."""

    def __init__(self, log, sizes=None, ffmpeg_missing=None, **kw):
        super().__init__(**kw)
        self.log, self.sizes, self.ffmpeg_missing = log, sizes or {}, ffmpeg_missing
        self.version_kwargs = []

    def __call__(self, cmd, cwd=None, **kw):
        self.log.append(("run", list(cmd)))
        if cmd[:2] == ["ffmpeg", "-version"]:
            self.version_kwargs.append(kw)
        if cmd[:2] == ["ffmpeg", "-version"] and self.ffmpeg_missing == "not-found":
            raise FileNotFoundError("ffmpeg")
        if cmd[:2] == ["ffmpeg", "-version"] and self.ffmpeg_missing == "fails":
            if kw.get("check"):
                raise subprocess.CalledProcessError(1, cmd)
            return subprocess.CompletedProcess(cmd, 1, "", "")
        out = super().__call__(cmd, cwd=cwd, **kw)
        if cmd[0] == "ffmpeg" and cmd[1] != "-version":
            ext = Path(cmd[-1]).suffix
            if ext in self.sizes:
                Path(cmd[-1]).write_bytes(b"\0" * self.sizes[ext])
        return out


def _logged_popen(log):
    class LoggedPopen(FakePopen):
        def __init__(self, cmd, **kwargs):
            super().__init__(cmd, **kwargs)
            log.append(("popen", list(cmd)))
            self.kwargs = kwargs
    return LoggedPopen


REC = {**CFG, "recordings": [{"scene": "main", "seconds": 1}]}


def test_recording_starts_before_launch_and_stops_after_the_screenshot(tmp_path):
    """One shared log for both fakes, so the order is real: record, launch, screenshot, then ffmpeg."""
    log = []
    ec.capture_ios_simulator(tmp_path, REC, run=LoggedRun(log, tmp_path=tmp_path), sleep=lambda s: None, popen=_logged_popen(log))
    kinds = [("record" if c[:5] == ["xcrun", "simctl", "io", "booted", "recordVideo"] else
              "launch" if c[:3] == ["xcrun", "simctl", "launch"] else
              "shot" if c[:5] == ["xcrun", "simctl", "io", "booted", "screenshot"] else
              "ffmpeg" if c[0] == "ffmpeg" and c[1] != "-version" else None) for _, c in log]
    kinds = [k for k in kinds if k]
    # main is recorded in light and dark; settings has no recording
    assert kinds == ["record", "launch", "shot", "ffmpeg", "ffmpeg", "launch", "shot",
                     "record", "launch", "shot", "ffmpeg", "ffmpeg", "launch", "shot"]


def test_recording_runs_in_its_own_process_group(tmp_path):
    log = []
    popen = _logged_popen(log)
    made = []
    class Keep(popen):
        def __init__(self, cmd, **kw):
            super().__init__(cmd, **kw)
            made.append(self)
    ec.capture_ios_simulator(tmp_path, REC, run=LoggedRun(log, tmp_path=tmp_path), sleep=lambda s: None, popen=Keep)
    assert made and all(p.kwargs.get("start_new_session") is True for p in made)


def test_the_raw_mov_is_deleted_as_soon_as_it_is_converted(tmp_path):
    """The raw MOV lives in the build folder, not out_dir: check that exact file is gone before the next scene starts."""
    log, movs = [], []
    class Seen(_logged_popen(log)):
        def __init__(self, cmd, **kw):
            super().__init__(cmd, **kw)
            movs.append(Path(cmd[-1]))
    states = []
    class Watch(LoggedRun):
        def __call__(self, cmd, cwd=None, **kw):
            if cmd[:3] == ["xcrun", "simctl", "launch"] and movs:
                states.append((len(movs), [m.exists() for m in movs]))
            return super().__call__(cmd, cwd=cwd, **kw)
    ec.capture_ios_simulator(tmp_path, REC, run=Watch(log, tmp_path=tmp_path), sleep=lambda s: None, popen=Seen)
    # At each launch, the MOV being recorded right now exists only if started for this scene; every earlier one is gone.
    for count, exists in states:
        assert not any(exists[:count - 1]), states
    assert len(movs) == 2 and not any(m.exists() for m in movs)
    assert all(m.suffix == ".mov" and tmp_path not in m.parents for m in movs)


@pytest.mark.parametrize("fail_on", ["launch", "screenshot"])
def test_a_failed_launch_or_screenshot_stops_the_recording(tmp_path, monkeypatch, fail_on):
    """Otherwise recordVideo keeps running, holds the simulator's one recording slot and fails the next capture."""
    killed = []
    monkeypatch.setattr(ec, "_kill_group", lambda proc: killed.append(proc.cmd))
    log, movs = [], []
    class Seen(_logged_popen(log)):
        def __init__(self, cmd, **kw):
            super().__init__(cmd, **kw)
            movs.append(Path(cmd[-1]))
            Path(cmd[-1]).write_bytes(b"partial")
    with pytest.raises(RuntimeError):
        ec.capture_ios_simulator(tmp_path, REC, run=LoggedRun(log, fail_on=fail_on, tmp_path=tmp_path), sleep=lambda s: None, popen=Seen)
    assert len(killed) == 1 and killed[0][4] == "recordVideo"
    assert movs and not movs[0].exists()


def test_a_failed_launch_on_an_unrecorded_scene_kills_nothing(tmp_path, monkeypatch):
    killed = []
    monkeypatch.setattr(ec, "_kill_group", lambda proc: killed.append(proc))
    with pytest.raises(RuntimeError):
        ec.capture_ios_simulator(tmp_path, CFG, run=FakeRun(fail_on="launch", tmp_path=tmp_path), sleep=lambda s: None, popen=FakePopen)
    assert killed == []


@pytest.mark.parametrize("ext,cap", [(".gif", "MAX_GIF_BYTES"), (".mp4", "MAX_MP4_BYTES")])
def test_an_output_over_its_cap_is_deleted_and_fails(tmp_path, monkeypatch, ext, cap):
    monkeypatch.setattr(ec, cap, 1000)
    log = []
    with pytest.raises(RuntimeError, match="exceeded 1000 bytes: 1001"):
        ec.capture_ios_simulator(tmp_path, REC, run=LoggedRun(log, sizes={ext: 1001}, tmp_path=tmp_path),
                                 sleep=lambda s: None, popen=_logged_popen(log))
    out_dir = tmp_path / "docs" / "evidence" / tmp_path.name
    assert not list(out_dir.glob("*.gif")) and not list(out_dir.glob("*.mp4"))


def test_an_output_exactly_at_its_cap_is_kept(tmp_path):
    """The real caps: 8 MB for a GIF, 50 MB for an MP4 (the PR body and the dashboard show them)."""
    assert (ec.MAX_GIF_BYTES, ec.MAX_MP4_BYTES) == (8 * 1024 * 1024, 50 * 1024 * 1024)
    log = []
    shots = ec.capture_ios_simulator(tmp_path, REC, run=LoggedRun(log, sizes={".gif": ec.MAX_GIF_BYTES}, tmp_path=tmp_path),
                                     sleep=lambda s: None, popen=_logged_popen(log))
    gif = tmp_path / next(s["path"] for s in shots if s["caption"] == "main, light (GIF)")
    assert gif.stat().st_size == ec.MAX_GIF_BYTES


@pytest.mark.parametrize("how", ["fails", "not-found"])
def test_no_ffmpeg_is_a_clear_error(tmp_path, how):
    log = []
    with pytest.raises(RuntimeError, match="ffmpeg is not available"):
        ec.capture_ios_simulator(tmp_path, REC, run=LoggedRun(log, ffmpeg_missing=how, tmp_path=tmp_path),
                                 sleep=lambda s: None, popen=_logged_popen(log))
    assert not any(c[0] == "ffmpeg" and c[1] != "-version" for _, c in log)


@pytest.mark.parametrize("data,ok", [
    (b"\0\0\0\x08ftyp", True),           # the smallest header: exactly 8 bytes
    (b"\0\0\0\x08fty", False),           # 7 bytes
    (b"\0\0\x04\0ftypqt  " + b"\0" * 64, True),
    (b"\0\0\x04\0moov", False),
    (b"", False),
])
def test_looks_like_a_video(tmp_path, data, ok):
    p = tmp_path / "x.mov"
    p.write_bytes(data)
    assert ec._looks_like_a_video(p) is ok
    assert ec._looks_like_a_video(tmp_path / "missing.mov") is False


def test_the_ffmpeg_check_is_quiet_and_checked(tmp_path):
    """The version banner stays out of the capture log, and a non-zero exit counts as missing."""
    log = []
    run = LoggedRun(log, tmp_path=tmp_path)
    ec.capture_ios_simulator(tmp_path, REC, run=run, sleep=lambda s: None, popen=_logged_popen(log))
    kwargs = run.version_kwargs
    assert kwargs and all(k.get("capture_output") is True and k.get("check") is True for k in kwargs)


def test_a_failed_launch_before_any_video_was_written_still_raises_the_launch_error(tmp_path, monkeypatch):
    """recordVideo may not have written a byte yet: cleaning up a missing MOV must not hide the real failure."""
    monkeypatch.setattr(ec, "_kill_group", lambda proc: None)
    class Silent(FakePopen):
        def wait(self, timeout=None):
            return 0
    with pytest.raises(RuntimeError, match="launch failed"):
        ec.capture_ios_simulator(tmp_path, REC, run=FakeRun(fail_on="launch", tmp_path=tmp_path), sleep=lambda s: None, popen=Silent)


def test_a_recording_that_wrote_no_file_reports_that_not_a_missing_file_error(tmp_path):
    class Silent(FakePopen):
        def wait(self, timeout=None):
            return 0
    with pytest.raises(RuntimeError, match="did not produce a valid MOV"):
        ec.capture_ios_simulator(tmp_path, REC, run=FakeRun(tmp_path=tmp_path), sleep=lambda s: None, popen=Silent)
