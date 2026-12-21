"""lib/calendar_app.py: building and calling MARVIN Calendar.app. No test opens the real app or the real calendar."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import calendar_app as ca  # noqa: E402


def _fake_build(cmd, **_):
    if cmd[0] == "swiftc":
        Path(cmd[cmd.index("-o") + 1]).write_text("program")
    return subprocess.CompletedProcess(cmd, 0, "", "")


@pytest.fixture
def paths(tmp_path):
    src = tmp_path / "main.swift"
    src.write_text("one")
    return tmp_path / "Apps" / "MARVIN Calendar.app", src


def test_it_is_rebuilt_only_when_the_source_changes(paths):
    """Each rebuild makes macOS ask the owner for calendar access again."""
    app, src = paths
    assert ca.build(app, src, _fake_build) == "built"
    assert ca.build(app, src, lambda *a, **k: pytest.fail("rebuilt")) == "already built"
    src.write_text("two")
    assert not ca.built(app, src) and ca.build(app, src, _fake_build) == "built"


def test_a_failed_build_leaves_the_working_app_and_no_litter(paths):
    app, src = paths
    ca.build(app, src, _fake_build)
    src.write_text("broken")
    def fails(cmd, **_):
        raise subprocess.CalledProcessError(1, cmd, "", "error")
    with pytest.raises(subprocess.CalledProcessError):
        ca.build(app, src, fails)
    assert (app / "Contents" / "MacOS" / "marvin-calendar").read_text() == "program"
    assert [p.name for p in app.parent.iterdir()] == [app.name]


def test_the_app_says_why_it_wants_the_calendar(paths):
    import plistlib
    app, src = paths
    ca.build(app, src, _fake_build)
    info = plistlib.loads((app / "Contents" / "Info.plist").read_bytes())
    assert info["NSCalendarsFullAccessUsageDescription"] and info["CFBundleIdentifier"] == ca.BUNDLE_ID


def _app_says(text, seen=None):
    def run(cmd, **k):
        if seen is not None:
            seen.append((json.loads(Path(cmd[-2]).read_text()), k["timeout"], Path(cmd[-2])))
        if text is not None:
            Path(cmd[-1]).write_text(text)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    return run


def test_a_call_hands_over_the_request_and_leaves_no_file_behind(tmp_path):
    seen = []
    assert ca.call({"op": "add", "title": 'a "b" $(c)'}, tmp_path, _app_says('{"ok": true}', seen)) == {"ok": True}
    request, _, path = seen[0]
    assert request["title"] == 'a "b" $(c)' and not path.exists()


def test_asking_for_permission_waits_for_a_person(tmp_path):
    seen = []
    ca.call({"op": "ask"}, tmp_path, _app_says('{"ok": true}', seen))
    ca.call({"op": "status"}, tmp_path, _app_says('{"ok": true}', seen))
    assert seen[0][1] == ca.ASK_TIMEOUT_S and seen[1][1] == ca.TIMEOUT_S


@pytest.mark.parametrize("text", [None, "", "not json", "[]", "{}", '{"ok": "yes"}'])
def test_an_answer_that_makes_no_sense_is_a_failure(tmp_path, text):
    assert ca.call({"op": "status"}, tmp_path, _app_says(text)) == {"ok": False, "code": "failed"}


def test_no_app_a_slow_app_and_a_broken_one_are_told_apart(tmp_path):
    def raises(e):
        def run(*a, **k):
            raise e
        return run
    assert ca.call({"op": "status"}, tmp_path / "none.app")["code"] == "not-built"
    assert ca.call({"op": "status"}, tmp_path, raises(subprocess.TimeoutExpired("open", 8)))["code"] == "timeout"
    assert ca.call({"op": "status"}, tmp_path, raises(subprocess.CalledProcessError(1, "open")))["code"] == "failed"


def test_the_app_refuses_events_with_other_people_before_changing_anything():
    """The promise is kept in the app itself, whatever calls it."""
    src = ca.SOURCE.read_text()
    find = src[src.index("func find("):src.index("func perform(")]
    assert "hasAttendees" in find and "allowsContentModifications" in find
    for op in ("move", "remove"):
        case = src[src.index(f'case "{op}":'):]
        assert case.index("try find(r)") < case.index("try store.")
    assert ".futureEvents" not in src
