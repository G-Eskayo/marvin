"""The Echo Dot's three programs run as always-on jobs on the Mini, and agree with each other on ports and paths."""
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
import health_checks as hc  # noqa: E402
import job_units as ju  # noqa: E402
import marvin_satellite as ms  # noqa: E402

JOBS = ["dot-satellite", "dot-speech-to-text", "dot-voice", "dot-voice-out"]


@pytest.mark.parametrize("name", JOBS)
def test_starts_at_login_and_comes_back_when_it_exits(name):
    p = ju.plist_dict(ju.load(name), "/Users/x")
    assert p["RunAtLoad"] is True and p["KeepAlive"] is True
    assert p["ProcessType"] == "Interactive"   # throttled, the voice fell behind real time while tests ran
    assert not any("~" in a for a in p["ProgramArguments"])


@pytest.mark.parametrize("name", JOBS)
def test_the_repo_files_it_runs_exist(name):
    for arg in ju.load(name)["command"]:
        if arg.startswith("~/.agents/") and "/venv/" not in arg:
            assert (ROOT / arg.removeprefix("~/.agents/")).is_file(), arg


@pytest.mark.parametrize("name", JOBS)
def test_mini_only_and_health_notices_when_it_is_missing(name, tmp_path):
    out = ju.install([name], os_name="macos", home=tmp_path, run=lambda c: 0, uid=1, role="laptop")
    assert out[0]["skipped"] == "placed on the mini only"
    mini = [j for j, w in hc.JOB_PLACEMENT.items() if w in ("both", "mini") and j != name]
    sev, detail = hc.evaluate_job_placement(mini, "mini")
    assert sev == "yellow" and name in detail


def test_speech_to_text_listens_where_the_satellite_looks_and_only_on_this_machine():
    cmd = ju.load("dot-speech-to-text")["command"]
    url = urlparse(ms.DEFAULTS["whisper_url"])
    assert cmd[cmd.index("--host") + 1] == url.hostname == "127.0.0.1"
    assert int(cmd[cmd.index("--port") + 1]) == url.port


def test_the_voice_endpoint_can_find_claude():
    assert "/Users/x/.local/bin" in ju.plist_dict(ju.load("dot-voice"), "/Users/x")["EnvironmentVariables"]["PATH"]
