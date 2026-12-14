#!/usr/bin/env python3
"""Evidence capture for the MR pipeline (G-Eskayo/marvin#72, ADR 0024).

Captures real test-suite results (`capture_test_results`,
G-Eskayo/marvin#76) and, for UI-touching tickets, dev-environment
screenshot evidence (`ticket_touches_ui`/`capture_dev_evidence`,
G-Eskayo/marvin#77).

Kept as its own module rather than folded into
`sandbox_orchestration.execute_ticket`, whose own tune-and-compare-loop
interface and tests stay untouched by this addition: `mr_raiser.raise_mr`
calls into this module directly with the worktree path `execute_ticket`
already returned, rather than `execute_ticket` absorbing capture logic it
has no reason to know about.

`parse_test_output` is split out from `capture_test_results`, and
`ticket_touches_ui` from `capture_dev_evidence`, as pure logic
independently testable without a real subprocess run.
"""
from __future__ import annotations
import os
import re
import resource
import signal
import codecs
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_slot  # noqa: E402  (stdlib only: the slot's own waiting/took lines, marvin#1113)


def parse_test_output(suite: str, output: str) -> dict:
    """Extract pass/fail/total from a test runner's real stdout+stderr.
    Recognizes pytest's summary line ("11 passed in 2.72s",
    "3 failed, 8 passed in 2.72s") and vitest's ("Tests  33 passed (33)",
    "Tests  30 passed | 3 failed (33)"). Returns
    {"suite", "passed", "failed", "total"} with all three None if no
    recognized summary line is found."""
    # vitest's summary line is distinctively prefixed with "Tests" (as
    # opposed to the "Test Files" line above it, which has its own,
    # different pass/fail counts) -- match that whole line first so its
    # counts aren't shadowed by "Test Files"'s.
    vitest_line = re.search(
        r"^\s*Tests\s+(\d+)\s+passed(?:\s*\|\s*(\d+)\s+failed)?\s*\((\d+)\)", output, re.MULTILINE
    )
    if vitest_line:
        passed = int(vitest_line.group(1))
        failed = int(vitest_line.group(2) or 0)
        total = int(vitest_line.group(3))
        return {"suite": suite, "passed": passed, "failed": failed, "total": total}

    # pytest's real summary is the LAST line of the form "... N passed ... in
    # 12.3s". Text earlier in the output (a failing test's assertion diff, a
    # printed fixture) can contain "N passed"/"N failed" too, so searching the
    # whole output for the first match misread a failing 544-test run as 7
    # passed / 4 failed (found 2026-10-01). Restrict to that line when present;
    # fall back to the whole output only if no such line exists.
    summary_lines = [
        line for line in output.splitlines()
        if re.search(r"\bin \d+(?:\.\d+)?s\b", line) and re.search(r"\d+\s+(?:passed|failed)", line)
    ]
    scope = summary_lines[-1] if summary_lines else output
    passed_match = re.search(r"(\d+)\s+passed", scope)
    failed_match = re.search(r"(\d+)\s+failed", scope)
    if not passed_match and not failed_match:
        return {"suite": suite, "passed": None, "failed": None, "total": None}

    passed = int(passed_match.group(1)) if passed_match else 0
    failed = int(failed_match.group(1)) if failed_match else 0
    return {"suite": suite, "passed": passed, "failed": failed, "total": passed + failed}


# macOS gives launchd children (the ticket-pipeline webhook server) and some
# interactive shells a 256-file soft limit, which a full pytest run exhausts
# ("OSError: Too many open files"). That turned ~10 unrelated tests into
# failures and made every ticket's baseline read 0 passed / 11 failed, so no
# ticket could register as "improved". Raise the *child's* floor here, the one
# choke point every measure()/evidence run goes through.
MIN_NOFILE_SOFT_LIMIT = 4096


def _raise_nofile_limit() -> None:
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    target = MIN_NOFILE_SOFT_LIMIT if hard == resource.RLIM_INFINITY else min(MIN_NOFILE_SOFT_LIMIT, hard)
    if soft < target:
        resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))


class TestTimedOut(RuntimeError):
    """Test command exceeded timeout_s and was killed. Machine did not fail;
    the test suite ran out of time. Do not count as a failure of the ticket."""

    def __init__(self, command: list[str], timeout_s: int, partial_output: str):
        self.command = command
        self.timeout_s = timeout_s
        self.partial_output = partial_output
        last_line = [l.strip() for l in partial_output.splitlines() if l.strip()][-1:][0] if partial_output.strip() else ""
        cmd_hint = last_line or " ".join(command)
        super().__init__(f"timed out after {timeout_s}s running {cmd_hint}")


# marvin#1113: how long a run may wait in line for this machine's test slot before the pipeline gives up. Merges go
# first (#940) and a burst of them can hold the slot a long time, so this is generous; the tests' own timeout never
# includes it.
SLOT_WAIT_CAP_S = 7200


class SlotWaitTimedOut(TestTimedOut):
    """The run waited longer than the cap for the test slot and never started its tests. The machine was busy; the
    ticket did nothing wrong. A TestTimedOut, so every caller treats it as the machine's time (run_ticket.py), with
    its own message so the breaker signs it apart from a slow test (failure_breaker.signature: slot-busy)."""

    def __init__(self, command: list[str], cap_s: float, partial_output: str):
        self.command = command
        self.timeout_s = cap_s
        self.partial_output = partial_output
        RuntimeError.__init__(self, f"waited {cap_s:g}s for the test slot (this machine was busy with merges or other "
                                    f"test runs) and gave up before the tests started")


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_timed(cmd: list[str], cwd=None, env: dict | None = None, timeout_s: float = 1200,
              slot_wait_cap_s: float | None = None, preexec_fn=None) -> tuple[int, str]:
    """Run cmd and return (returncode, stdout + stderr). Raises TestTimedOut when the run takes longer than timeout_s,
    not counting any time it spends waiting for this machine's test slot (marvin#1113): the slot says on stderr when
    a run starts waiting and when it takes the slot (test_slot.WAITING_RE / TOOK_RE), and the clock stops in between.
    A wait longer than slot_wait_cap_s (default SLOT_WAIT_CAP_S) raises SlotWaitTimedOut. Either way the whole process
    group is killed. Event-driven: the deadline is re-read whenever a slot line arrives or the process ends."""
    cap = SLOT_WAIT_CAP_S if slot_wait_cap_s is None else slot_wait_cap_s
    import host_os
    original_cmd = cmd
    cmd = host_os.low_priority_cmd(cmd)
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True, preexec_fn=preexec_fn)
    out: list[bytes] = []
    err: list[bytes] = []
    wake = threading.Event()
    lock = threading.Lock()
    state = {"waiting_since": None, "waited": 0.0}

    def mark(text: str, whole_line: bool) -> None:
        now = time.monotonic()
        with lock:
            if state["waiting_since"] is None:
                if test_slot.WAITING_RE.search(text):
                    state["waiting_since"] = now
                    wake.set()
            elif whole_line and test_slot.TOOK_RE.search(text):
                state["waited"] += now - state["waiting_since"]
                state["waiting_since"] = None
                wake.set()

    def pump_out() -> None:
        for chunk in iter(lambda: proc.stdout.read1(65536), b""):
            out.append(chunk)

    def pump_err() -> None:
        decode = codecs.getincrementaldecoder("utf-8")(errors="replace")
        pending = ""
        for chunk in iter(lambda: proc.stderr.read1(65536), b""):
            err.append(chunk)
            pending += decode.decode(chunk)
            *lines, pending = pending.split("\n")
            for line in lines:
                mark(line, True)
            if pending:
                mark(pending, False)   # a wait line cut off mid-write (the run killed) still stops the clock
            pending = pending[-4096:]

    readers = [threading.Thread(target=pump_out, daemon=True), threading.Thread(target=pump_err, daemon=True)]
    for t in readers:
        t.start()
    threading.Thread(target=lambda: (proc.wait(), wake.set()), daemon=True).start()

    def output() -> str:
        for t in readers:
            t.join()
        return b"".join(out).decode("utf-8", "replace") + b"".join(err).decode("utf-8", "replace")

    start = time.monotonic()
    while proc.poll() is None:
        now = time.monotonic()
        with lock:
            waiting_since, waited = state["waiting_since"], state["waited"]
        if waiting_since is not None:
            left = cap - (now - waiting_since)
            if left <= 0:
                _kill_group(proc)
                proc.wait()
                raise SlotWaitTimedOut(original_cmd, cap, output())
        else:
            left = start + timeout_s + waited - now
            if left <= 0:
                _kill_group(proc)
                proc.wait()
                raise TestTimedOut(original_cmd, timeout_s, output())
        wake.wait(left)
        wake.clear()
    return proc.returncode, output()


def capture_test_results(worktree_path: Path, test_command: list[str], timeout_s: int = 1200, env: dict | None = None) -> dict:
    """Run the ticket's real test command inside worktree_path and parse
    its output. `test_command` is caller-supplied (e.g.
    ["pytest", "-q"] or ["npx", "vitest", "run"]) since different
    subsystems use different runners -- this module has no way to know
    which one a given ticket needs.

    Raises TestTimedOut if the tests run longer than timeout_s (time spent waiting for the test slot not counted),
    SlotWaitTimedOut if the wait for the slot passes SLOT_WAIT_CAP_S. `env` replaces the inherited environment."""
    _rc, output = run_timed(test_command, cwd=worktree_path, env=env, timeout_s=timeout_s, slot_wait_cap_s=SLOT_WAIT_CAP_S,
                            preexec_fn=_raise_nofile_limit)
    parsed = parse_test_output(" ".join(test_command), output)
    parsed["output_tail"] = output[-600:]
    return parsed


# UI-associated path prefixes for dev-evidence gating (ADR 0024). A direct
# check on the diff, not a general classifier -- the one narrow built-in
# exception to "every evidence section always required" in v1.
UI_PATH_PREFIXES = ("dashboard/src/", "dashboard/electron/")


def _is_ui_path(changed_file: str) -> bool:
    return any(changed_file.startswith(prefix) for prefix in UI_PATH_PREFIXES)


def ticket_touches_ui(worktree_path: Path, base_branch: str = "main") -> bool:
    """True if this ticket's change (against base_branch) includes any file
    under a UI-associated path: committed, uncommitted or new. run_ticket asks
    before mr_raiser commits the change, so the committed diff alone was empty
    and every dashboard change was reported as "no UI" (2026-11-12)."""
    names: list[str] = []
    for cmd in (["git", "diff", "--name-only", f"{base_branch}...HEAD"],      # committed on the branch
                ["git", "diff", "--name-only", "HEAD"],                        # staged or not, still uncommitted
                ["git", "ls-files", "--others", "--exclude-standard"]):        # new files, never added
        result = subprocess.run(cmd, cwd=worktree_path, capture_output=True, text=True)
        names += result.stdout.splitlines()
    return any(_is_ui_path(f) for f in names)


def _start_recording(popen, raw_mov: Path) -> subprocess.Popen:
    """Start xcrun simctl io booted recordVideo and return the process.
    Does not block; caller must call _stop_recording to complete the recording."""
    raw_mov.parent.mkdir(parents=True, exist_ok=True)
    return popen(
        ["xcrun", "simctl", "io", "booted", "recordVideo", str(raw_mov)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    )


def _stop_recording(proc: subprocess.Popen, sleep, raw_mov: Path, seconds: float) -> None:
    """Sleep for seconds while recording, then SIGINT and wait. Falls back to killing
    the process group if SIGINT doesn't work. Validates the result."""
    if seconds <= 0:
        raise ValueError(f"recording seconds must be positive, got {seconds}")
    try:
        sleep(seconds)
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _kill_group(proc)
            proc.wait()
    except Exception:
        _kill_group(proc)
        raise

    if not _looks_like_a_video(raw_mov):
        raise RuntimeError(f"simctl recordVideo did not produce a valid MOV file at {raw_mov}")


def _convert_recording(run, raw_mov: Path, gif_path: Path, mp4_path: Path) -> None:
    """Check ffmpeg is on PATH, convert raw MOV to both GIF (palette + paletteuse) and MP4,
    and enforce size caps. Raises RuntimeError if either conversion fails or file is too large."""
    # Check ffmpeg is available
    try:
        run(["ffmpeg", "-version"], capture_output=True, check=True)
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        raise RuntimeError(f"ffmpeg is not available on PATH") from e

    # Convert to MP4 first (simpler filter, no palette generation)
    _run_checked(run, [
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_mov),
        "-vf", "scale=720:-2:flags=lanczos", "-pix_fmt", "yuv420p",
        str(mp4_path)
    ])

    mp4_size = mp4_path.stat().st_size
    if mp4_size > MAX_MP4_BYTES:
        mp4_path.unlink(missing_ok=True)
        raise RuntimeError(f"MP4 output exceeded {MAX_MP4_BYTES} bytes: {mp4_size}")

    # Convert to GIF with palette (from merge_motion_evidence.mjs: palettegen + paletteuse)
    # Downscale before palette generation to keep output size under MAX_GIF_BYTES
    _run_checked(run, [
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_mov),
        "-filter_complex", "fps=20,scale=720:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=128:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle",
        str(gif_path)
    ])

    gif_size = gif_path.stat().st_size
    if gif_size > MAX_GIF_BYTES:
        gif_path.unlink(missing_ok=True)
        raise RuntimeError(f"GIF output exceeded {MAX_GIF_BYTES} bytes: {gif_size}")


def _default_capture_screenshot(worktree_path: Path) -> str:
    """Real default: builds the dashboard and drives it headlessly via
    dashboard/scripts/capture_screenshot.mjs (launches Electron itself and
    attaches over CDP with playwright-core; marvin#421 -- Playwright's own
    launcher rejected Electron's app-dir argument), saving the screenshot into the worktree
    itself so it rides along in mr_raiser._commit_and_push's existing
    `git add -A` rather than needing a separate upload mechanism. Returns
    the screenshot's path relative to worktree_path, suitable for a
    PR-body markdown image reference."""
    dashboard_dir = worktree_path / "dashboard"
    relative_output = Path("docs") / "evidence" / f"{worktree_path.name}.png"
    output_path = worktree_path / relative_output

    import node_modules_seed  # #687: seeded from the cache, so the install writes almost nothing
    node_modules_seed.npm_install(dashboard_dir, ["npm", "install"], capture_output=True).check_returncode()
    subprocess.run(["npm", "run", "build"], cwd=dashboard_dir, check=True, capture_output=True)
    subprocess.run(
        ["node", "scripts/capture_screenshot.mjs", str(output_path)],
        cwd=dashboard_dir, check=True, capture_output=True,
    )
    return str(relative_output)


# ── UI changes carry images (marvin #374) ────────────────────────────────────
# The same rules as dashboard/webhook-server/ui_evidence.js (which refuses Approve on a UI change with no image), so
# "the pipeline captured screenshots" and "the gate lets it merge" agree on what counts as a UI change. A project adds
# its own paths with evidence.ui_paths in its profile.
DEFAULT_UI_PATTERNS = (
    "dashboard/src/*", "dashboard/src/components/**", "dashboard/src/assets/**", "**/*.xcassets/**", "**/*.xcstrings", "**/*.storyboard", "**/*.xib",
    "**/*View.swift", "**/Views/**/*.swift", "**/*.jsx", "**/*.tsx", "**/*.css", "**/*.html",
)


def glob_to_regex(glob: str) -> re.Pattern:
    """'**/' matches zero or more folders, '**' anything, '*' anything but a slash; everything else is literal."""
    out, i = "", 0
    while i < len(glob):
        c = glob[i]
        if glob.startswith("**/", i):
            out += "(?:.*/)?"; i += 3; continue
        if glob.startswith("**", i):
            out += ".*"; i += 2; continue
        out += "[^/]*" if c == "*" else re.escape(c)
        i += 1
    return re.compile(f"^{out}$")


def ui_files(files, extra_patterns=()) -> list[str]:
    own = [p for p in (extra_patterns or []) if isinstance(p, str) and p]
    patterns = [glob_to_regex(p) for p in (*DEFAULT_UI_PATTERNS, *own)]
    return [f for f in (files or []) if isinstance(f, str) and f and any(r.match(f) for r in patterns)]


def changed_files(worktree_path: Path, base_branch: str = "main") -> list[str]:
    result = subprocess.run(["git", "diff", "--name-only", f"{base_branch}...HEAD"], cwd=worktree_path,
                            capture_output=True, text=True)
    return result.stdout.splitlines()


def _run_checked(run, cmd, cwd=None, **kw):
    try:
        return run(cmd, cwd=cwd, check=True, capture_output=True, text=True, **kw)
    except subprocess.CalledProcessError as e:
        detail = "\n".join(str(x) for x in (e.stderr, e.output) if x)
        lines = [l.strip() for l in detail.splitlines() if "error" in l.lower()] or [l.strip() for l in detail.splitlines() if l.strip()]
        raise RuntimeError(f"{cmd[0]} failed: {' / '.join(lines[-2:])[:300]}") from e


def _with_build_folder(prefix: str, capture):
    """Runs capture(derived_data_dir) and always removes the folder: each Xcode build is about 1 GB, and left in $TMPDIR
    they filled the Mini's disk until the merge gate's disk check refused (2026-10-27)."""
    import shutil
    import tempfile
    derived = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        return capture(derived)
    finally:
        shutil.rmtree(derived, ignore_errors=True)


def capture_ios_simulator(worktree_path: Path, cfg: dict, run=subprocess.run, sleep=None, popen=None) -> list[dict]:
    """Builds an iOS app for the simulator (signing off), launches each configured scene (launch arguments, e.g. a
    debug-only demo mode) in light and dark, and screenshots it into the worktree, so the images ride along in the
    pipeline's commit. Proven by hand on the Mac Mini on 2026-10-09. Returns [{path (relative), caption}]. Raises
    ValueError for an incomplete config and RuntimeError (with the tool's own error line) when a step fails.
    simctl cannot tap or rotate, so scenes are reached through launch arguments only."""
    import time
    sleep = sleep or time.sleep
    popen = popen or subprocess.Popen
    required = ("project_dir", "project", "scheme", "simulator", "bundle_id")
    if not isinstance(cfg, dict) or any(not cfg.get(k) for k in required) or not cfg.get("scenes"):
        raise ValueError(f"evidence.dev.ios_simulator needs {', '.join(required)} and at least one scene")

    # Validate recordings config if present
    recordings = cfg.get("recordings", [])
    if not isinstance(recordings, list):
        raise ValueError(f"evidence.dev.ios_simulator recordings must be a list, got {type(recordings).__name__}")
    configured_scene_names = {s["name"] for s in cfg.get("scenes", []) if isinstance(s, dict)}
    for rec in recordings:
        if not isinstance(rec, dict) or "scene" not in rec or "seconds" not in rec:
            raise ValueError(f"each recording must have 'scene' and 'seconds': {rec!r}")
        scene_name = rec["scene"]
        seconds = rec["seconds"]
        if not isinstance(scene_name, str) or not _SCENE_NAME.match(scene_name):
            raise ValueError(f"recording scene name must be letters, digits, - or _: {scene_name!r}")
        if scene_name not in configured_scene_names:
            raise ValueError(f"recording scene '{scene_name}' is not in configured scenes: {sorted(configured_scene_names)}")
        if not isinstance(seconds, (int, float)) or seconds <= 0:
            raise ValueError(f"recording seconds must be a positive number, got {seconds!r}")

    project_dir = Path(worktree_path) / cfg["project_dir"]
    for cmd in cfg.get("prepare", []):
        _run_checked(run, list(cmd), cwd=project_dir)
    return _with_build_folder("ios-evidence-", lambda derived: _capture_ios(worktree_path, cfg, project_dir, derived, run, sleep, popen))


def _capture_ios(worktree_path: Path, cfg: dict, project_dir: Path, derived: Path, run, sleep, popen) -> list[dict]:
    configuration = cfg.get("configuration", "Debug")
    _run_checked(run, ["xcodebuild", "-project", cfg["project"], "-scheme", cfg["scheme"],
                       "-destination", f"platform=iOS Simulator,name={cfg['simulator']}", "-configuration", configuration,
                       "CODE_SIGNING_ALLOWED=NO", "-derivedDataPath", str(derived), "build"], cwd=project_dir)
    apps = sorted((derived / "Build" / "Products" / f"{configuration}-iphonesimulator").glob("*.app"))
    if not apps:
        raise RuntimeError("xcodebuild failed: no .app was built for the simulator")
    try:
        run(["xcrun", "simctl", "boot", cfg["simulator"]], check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        # Already running is fine. simctl says so on a different line from its "error" line, so read all of it.
        if "current state: booted" not in f"{e.stderr or ''}\n{e.output or ''}".lower():
            _run_checked(run, ["xcrun", "simctl", "boot", cfg["simulator"]])
    _run_checked(run, ["xcrun", "simctl", "install", "booted", str(apps[0])])
    out_dir = Path("docs") / "evidence" / Path(worktree_path).name
    (Path(worktree_path) / out_dir).mkdir(parents=True, exist_ok=True)

    # Build a map of recording scenes for quick lookup
    recording_map = {rec["scene"]: rec for rec in cfg.get("recordings", [])}

    shots = []
    for appearance in cfg.get("appearances", ["light", "dark"]):
        _run_checked(run, ["xcrun", "simctl", "ui", "booted", "appearance", appearance])
        for scene in cfg["scenes"]:
            try:
                run(["xcrun", "simctl", "terminate", "booted", cfg["bundle_id"]], capture_output=True)
            except Exception:  # noqa: BLE001 -- not running is fine
                pass

            # Start recording before launch if this scene has recordings configured
            recording_proc = None
            raw_mov = None
            if scene["name"] in recording_map:
                rec_config = recording_map[scene["name"]]
                raw_mov = derived / f"{scene['name']}-{appearance}.mov"
                recording_proc = _start_recording(popen, raw_mov)

            # Launch and wait; recording captures the launch animation. If launch or the screenshot fails, the
            # recording is stopped here: left running it would hold the simulator's one recording slot.
            rel = out_dir / f"{scene['name']}-{appearance}.png"
            try:
                _run_checked(run, ["xcrun", "simctl", "launch", "booted", cfg["bundle_id"], *scene.get("args", [])])
                sleep(cfg.get("wait_s", 4))
                _run_checked(run, ["xcrun", "simctl", "io", "booted", "screenshot", str(Path(worktree_path) / rel)])
            except BaseException:
                if recording_proc is not None:
                    _kill_group(recording_proc)
                    raw_mov.unlink(missing_ok=True)
                raise
            shots.append({"path": str(rel), "caption": f"{scene['name']}, {appearance}"})

            # Stop and convert recording if one was started
            if recording_proc is not None:
                rec_config = recording_map[scene["name"]]
                gif_path = Path(worktree_path) / out_dir / f"{scene['name']}-{appearance}.gif"
                mp4_path = Path(worktree_path) / out_dir / f"{scene['name']}-{appearance}.mp4"

                try:
                    _stop_recording(recording_proc, sleep, raw_mov, rec_config["seconds"])
                    _convert_recording(run, raw_mov, gif_path, mp4_path)
                except Exception:
                    gif_path.unlink(missing_ok=True)
                    mp4_path.unlink(missing_ok=True)
                    raise
                finally:
                    raw_mov.unlink(missing_ok=True)

                gif_rel = out_dir / f"{scene['name']}-{appearance}.gif"
                mp4_rel = out_dir / f"{scene['name']}-{appearance}.mp4"
                shots.append({"path": str(gif_rel), "caption": f"{scene['name']}, {appearance} (GIF)"})
                shots.append({"path": str(mp4_rel), "caption": f"{scene['name']}, {appearance} (MP4)"})
    return shots


_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
_SCENE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
MAX_GIF_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_MP4_BYTES = 50 * 1024 * 1024  # 50 MB


def _looks_like_a_video(path: Path) -> bool:
    """Check if a file is a valid MOV/MP4 (starts with file size + 'ftyp' atom)."""
    try:
        data = path.read_bytes()
        if len(data) < 8:
            return False
        # MOV/MP4 format: 4-byte file size (big-endian) followed by 'ftyp'
        return data[4:8] == b"ftyp"
    except (OSError, ValueError):
        return False


def capture_macos_app(worktree_path: Path, cfg: dict, run=subprocess.run) -> list[dict]:
    """Builds a Mac app (xcodebuild for `project`+`scheme`, or `swift build` for `swiftpm_product`) and runs each
    configured scene with `-MarvinScreenshot <png> -MarvinAppearance <light|dark>` in light and dark (marvin #727). The
    app draws that scene into an off-screen window, writes the PNG and quits
    (config/onboarding/macos-screenshot/MarvinScreenshot.swift), so no Screen Recording permission or clicking is needed
    and a hidden screen is just another scene. Returns [{path (relative), caption}]. Raises ValueError for an incomplete
    config and RuntimeError when a step fails or the app doesn't keep the contract."""
    if not isinstance(cfg, dict) or not cfg.get("scenes"):
        raise ValueError("evidence.dev.macos_app needs at least one scene")
    xcode = bool(cfg.get("project") or cfg.get("scheme"))
    if xcode and not (cfg.get("project") and cfg.get("scheme")):
        raise ValueError("evidence.dev.macos_app needs both project and scheme for an Xcode app")
    if not xcode and not cfg.get("swiftpm_product"):
        raise ValueError("evidence.dev.macos_app needs project+scheme or swiftpm_product")
    for scene in cfg["scenes"]:
        if not isinstance(scene, dict) or not _SCENE_NAME.match(str(scene.get("name", ""))):
            raise ValueError(f"scene name must be letters, digits, - or _: {scene!r}")
    project_dir = Path(worktree_path) / cfg.get("project_dir", ".")
    for cmd in cfg.get("prepare", []):
        _run_checked(run, list(cmd), cwd=project_dir)
    if xcode:
        return _with_build_folder("macos-evidence-", lambda derived: _capture_macos(worktree_path, cfg, project_dir, run, derived))
    return _capture_macos(worktree_path, cfg, project_dir, run, None)


def _capture_macos(worktree_path: Path, cfg: dict, project_dir: Path, run, derived: Path | None) -> list[dict]:
    configuration = cfg.get("configuration", "Debug")
    if derived is not None:
        # Ad-hoc signed: pipeline machines have no signing identity, and an arm64 Mac won't run an unsigned binary.
        _run_checked(run, ["xcodebuild", "-project", cfg["project"], "-scheme", cfg["scheme"], "-destination", "platform=macOS",
                           "-configuration", configuration, "CODE_SIGN_IDENTITY=-", "DEVELOPMENT_TEAM=",
                           "-derivedDataPath", str(derived), "build"], cwd=project_dir)
        apps = sorted((derived / "Build" / "Products" / configuration).glob("*.app"))
        exes = sorted(p for p in (apps[0] / "Contents" / "MacOS").iterdir()) if apps else []
        if not exes:
            raise RuntimeError("xcodebuild failed: no .app was built for macOS")
        exe = exes[0]
    else:
        _run_checked(run, ["swift", "build", "--product", cfg["swiftpm_product"]], cwd=project_dir)
        exe = project_dir / ".build" / "debug" / cfg["swiftpm_product"]
    out_dir = Path("docs") / "evidence" / Path(worktree_path).name
    (Path(worktree_path) / out_dir).mkdir(parents=True, exist_ok=True)
    timeout = cfg.get("timeout_s", 60)
    shots = []
    for appearance in cfg.get("appearances", ["light", "dark"]):
        for scene in cfg["scenes"]:
            rel = out_dir / f"{scene['name']}-{appearance}.png"
            target = Path(worktree_path) / rel
            target.unlink(missing_ok=True)
            cmd = [str(exe), *scene.get("args", []), "-MarvinScreenshot", str(target.resolve()), "-MarvinAppearance", appearance]
            try:
                _run_checked(run, cmd, cwd=project_dir, timeout=timeout)
            except subprocess.TimeoutExpired as e:
                raise RuntimeError(f"the app did not finish scene {scene['name']} within {timeout} s") from e
            if not target.exists():
                raise RuntimeError(f"the app wrote no screenshot for scene {scene['name']}: does it call "
                                   "MarvinScreenshot.runIfRequested (the -MarvinScreenshot contract) before starting up?")
            if target.read_bytes()[:8] != _PNG_MAGIC:
                raise RuntimeError(f"the file the app wrote for scene {scene['name']} is not a PNG")
            shots.append({"path": str(rel), "caption": f"{scene['name']}, {appearance}"})
    return shots


def capture_dev_evidence(
    worktree_path: Path,
    touches_ui: bool,
    capture_screenshot: Callable[[Path], str] | None = None,
) -> dict:
    """For a UI-touching ticket, drive the app headlessly and capture a
    screenshot; for a non-UI ticket, return the explicit N/A case rather
    than a fabricated or omitted one (ADR 0024). Always returns a dict --
    never None -- so mr_raiser's formatting has exactly one shape to
    handle, with `na` distinguishing "legitimately not applicable" from
    a populated result."""
    if not touches_ui:
        return {"na": True, "reason": "no UI"}

    capture_screenshot = capture_screenshot or _default_capture_screenshot
    try:
        screenshot_path = capture_screenshot(worktree_path)
    except (subprocess.SubprocessError, OSError, RuntimeError) as e:
        # A broken screenshot driver must not fail the ticket: on 2026-10-07 it failed every UI ticket, tripped the
        # circuit breaker and stalled the pipeline. The PR says the screenshot is missing and why, so review sees it.
        detail = (getattr(e, "stderr", None) or getattr(e, "output", None) or str(e))
        detail = detail.decode() if isinstance(detail, bytes) else str(detail)
        last = [l.strip() for l in detail.splitlines() if l.strip() and not l.strip().startswith("at ")]
        return {"na": False, "error": "capture failed: " + (" / ".join(last[-2:]) if last else type(e).__name__)[:300]}
    return {
        "na": False,
        "screenshot_path": screenshot_path,
        "description": "Live screenshot captured from the running app.",
    }
