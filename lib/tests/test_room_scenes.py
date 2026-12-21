"""Room recordings: only by hand, only this tool's files, and scored against known lines (marvin #1830)."""
import asyncio
import sys
import threading
import urllib.request
import wave
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import marvin_satellite as ms  # noqa: E402
import room_scenes as rs  # noqa: E402
from test_marvin_talk import satellite  # noqa: E402
from wait_until import wait_until  # noqa: E402


def test_word_errors_count_changes_misses_and_inventions():
    assert rs.word_errors("a b c".split(), "a b c".split()) == 0
    assert rs.word_errors("a b c".split(), "a x c d".split()) == 2
    assert rs.word_errors("a b".split(), []) == 2


def test_a_clean_scene_scores_its_words_and_a_noisy_one_only_its_lines():
    said = " ".join(t for _, _, t in rs.SCENES["near"]["lines"])
    assert rs.score_scene("near", said) == {"scene": "near", "lines": 3, "forMarvin": 2, "notForMarvin": 1,
                                            "linesFound": 3, "linesSpoken": 3, "wordErrorPct": 0.0}
    noisy = rs.score_scene("over-tv", "previously on the show what did we finish yesterday and then he said nothing at all")
    assert noisy["linesFound"] == 1 and "wordErrorPct" not in noisy
    assert rs.score_scene("near", "")["wordErrorPct"] == 100.0
    assert rs.score_scene("tv", "some talking")["linesSpoken"] == 0


def test_every_scene_has_lines_and_says_what_was_meant_for_marvin():
    for name, sc in rs.SCENES.items():
        assert sc["setup"] and sc["lines"] and all(w in ("owner", "guest", "tv") and isinstance(m, bool) for w, m, _ in sc["lines"])
        assert bool(sc.get("second_person")) == any(w == "guest" for w, _, _ in sc["lines"]), name


def test_delete_touches_only_recordings_it_made(tmp_path):
    mine = rs.save("near", b"\0\0" * 10, 16000, tmp_path)
    assert oct(mine.stat().st_mode)[-3:] == "600"
    others = [tmp_path / "near-notes.wav", tmp_path / "holiday-20260101-000000.wav"]
    for p in others:
        p.write_bytes(b"x")
    assert rs.delete("all", tmp_path) == 1 and not mine.exists() and all(p.exists() for p in others)
    with pytest.raises(ValueError):
        rs.save("../x", b"", 16000, tmp_path)


def test_a_second_person_must_have_agreed(monkeypatch, capsys):
    monkeypatch.setattr(rs, "_record", lambda name: pytest.fail("recorded without asking"))
    assert rs.main(["record", "two"]) == 1 and "Ask them first" in capsys.readouterr().out
    monkeypatch.setattr(rs, "_record", lambda name: {"ok": True, "path": "/x.wav"})
    monkeypatch.setattr(rs, "_transcribe", lambda path: "")
    assert rs.main(["record", "two", "--agreed"]) == 0
    assert rs.main(["record", "nope"]) == 2


def test_a_take_that_stopped_early_names_the_lines_it_lost(monkeypatch, capsys):
    monkeypatch.setattr(rs, "_record", lambda name: {"ok": True, "path": "/x.wav"})
    first, second, third = (t for _, _, t in rs.SCENES["near"]["lines"])
    monkeypatch.setattr(rs, "_transcribe", lambda path: f"{first} {second}")
    assert rs.main(["record", "near"]) == 0
    after = capsys.readouterr().out.split("Not heard")[1]
    assert third in after and first not in after
    monkeypatch.setattr(rs, "_transcribe", lambda path: f"{first} {second} {third}")
    rs.main(["record", "near"])
    assert "Every line was heard" in capsys.readouterr().out


@pytest.fixture
def rooms(tmp_path, monkeypatch):
    real = rs.save
    monkeypatch.setattr(rs, "save", lambda n, p, r: real(n, p, r, tmp_path))
    return tmp_path


def test_a_take_is_saved_whole_and_never_answered(rooms):
    pytest.importorskip("aioesphomeapi")
    s = satellite()
    chunk = b"\x01\x00" * 1280

    async def go():
        take = asyncio.create_task(s.record_scene("near"))
        await asyncio.to_thread(wait_until, lambda: bool(s.client.said), 5)
        with pytest.raises(RuntimeError, match="already"):
            await s.record_scene("far")
        await s.handle_start("c", 0, None, None)
        for _ in range(rs.TAKE_S * 16000 // 1280 + 1):
            await s.handle_audio(chunk)
        return await take
    path = asyncio.run(go())
    with wave.open(str(path)) as w:
        assert w.getnframes() / w.getframerate() == pytest.approx(rs.TAKE_S, abs=0.1)
    assert "INTENT_START" not in s.client.events and s.client.events[-1] == "RUN_END"
    assert [t for t, _ in s.client.said] == ["Recording.", "Got it."] and s._scene is None


def test_a_silent_room_is_reported_as_nobody_speaking(rooms):
    pytest.importorskip("aioesphomeapi")
    s = satellite()

    async def go():
        take = asyncio.create_task(s.record_scene("far"))
        await asyncio.to_thread(wait_until, lambda: bool(s.client.said), 5)
        await s.handle_start("c", 0, None, None)
        await s.handle_stop(False)   # what the controller sends when its 5 s run out
        await take
    with pytest.raises(RuntimeError, match="heard nobody"):
        asyncio.run(go())
    assert list(rooms.iterdir()) == [] and s._scene is None


@pytest.mark.parametrize("scene,kept", [("tv", True), ("near", False)])
def test_a_short_burst_is_kept_only_where_nobody_reads(rooms, scene, kept):
    pytest.importorskip("aioesphomeapi")
    s = satellite()

    async def go():
        take = asyncio.create_task(s.record_scene(scene))
        await asyncio.to_thread(wait_until, lambda: bool(s.client.said), 5)
        await s.handle_start("c", 0, None, None)
        await s.handle_audio(b"\x01\x00" * 16000)
        await s.handle_stop(False)
        return await take
    if kept:
        assert asyncio.run(go()).exists()
    else:
        with pytest.raises(RuntimeError, match="almost at once"):
            asyncio.run(go())
    assert len(list(rooms.iterdir())) == int(kept)


def test_someone_using_the_wake_word_meanwhile_is_not_recorded(rooms):
    pytest.importorskip("aioesphomeapi")
    s = satellite()

    async def go():
        take = asyncio.create_task(s.record_scene("near"))
        await asyncio.to_thread(wait_until, lambda: bool(s.client.said), 5)
        await s.handle_start("c", 0, None, "hey_jarvis")
        assert not s._turn.get("scene")
        take.cancel()
    asyncio.run(go())
    assert list(rooms.iterdir()) == []


def test_no_recording_when_the_dot_could_not_say_so(rooms):
    s = satellite(ok=False)
    with pytest.raises(RuntimeError, match="couldn't speak"):
        asyncio.run(s.record_scene("near"))
    assert s._scene is None and list(rooms.iterdir()) == []


def test_the_port_refuses_unknown_scenes():
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    srv = ms.serve_talk(satellite(), loop, 0, chat=lambda: None)
    for body in (b"{}", b'{"scene": "../x"}', b'{"scene": 5}', b"nope"):
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/record", data=body,
                                                          headers={"Content-Type": "application/json"}), timeout=5)
        assert err.value.code == 400
    srv.shutdown()
