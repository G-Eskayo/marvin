"""Live words: right as they come, never kept, only while talk mode is on, and never in the way of the keyboard."""
import asyncio
import io
import json
import logging
import re
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import live_words as lw  # noqa: E402
import marvin_satellite as ms  # noqa: E402
import marvin_talk as mt  # noqa: E402
import wezterm_cli  # noqa: E402
from test_marvin_satellite import chunks, satellite, silence, tone  # noqa: E402

plain = lambda s: re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", s)  # noqa: E731


def test_words_settle_when_two_readings_agree_and_for_good_at_a_pause():
    w = lw.Words()
    w.hear("I want")
    assert (w.settled, w.open) == ("", "I want")
    w.hear("i want two see")
    assert (w.settled, w.open) == ("i want", "two see")
    w.hear("I want to see the brief.")
    assert (w.settled, w.open) == ("I want", "to see the brief.")
    w.hear("I want to see the brief.", pause=True)
    w.hear("And then")
    assert (w.settled, w.open) == ("I want to see the brief.", "And then")


@pytest.mark.parametrize("text", ["", "one"])
def test_a_shorter_or_empty_reading_never_breaks(text):
    w = lw.Words()
    for t in ("one two three", "one two three", text):
        w.hear(t)
    assert w.settled.split() + w.open.split() == text.split()


def test_the_newest_words_always_show_and_nothing_is_wider_than_the_strip():
    now = {"state": "open", "settled": " ".join(f"w{i}" for i in range(200)), "open": "newest words", "note": ""}
    rows = plain(lw.draw(now, 40, 5)).split("\r\n")
    assert len(rows) == 5 and "Listening" in rows[0] and rows[-1].endswith("newest words")
    assert all(len(r) <= 40 for r in rows)


def test_settled_and_open_words_look_different():
    s = lw.draw({"state": "open", "settled": "done words", "open": "maybe"}, 80, 5)
    assert f"{lw.WHITE}done words" in s and f"{lw.GREY}maybe" in s


def test_what_was_said_cant_send_terminal_codes():
    s = lw.draw({"state": "open", "settled": "a\x1b]0;x\x07b\x9bc", "open": "\x1b[2J", "note": "\x1b[31m"}, 80, 5)
    assert "\x1b]0" not in s and "\x1b[2J" not in s and "\x9b" not in s and "\x1b[31m" not in s


def test_the_strip_closes_after_the_line_is_sent_but_not_before():
    t = {"now": 0.0}
    lines = [{"state": "open", "settled": "", "open": "hi", "note": ""}] * 20 + [
        {"state": "sent", "settled": "hi", "open": "", "note": ""}] * 20
    read = []

    class Feed(io.BytesIO):
        def readline(self, *a):
            t["now"] += 1
            read.append(1)
            return json.dumps(lines[len(read) - 1]).encode() + b"\n"
    out = io.StringIO()
    assert lw.strip(out=out, clock=lambda: t["now"], connect=Feed) == 0
    assert len(read) == 25 and "Sent to the chat" in out.getvalue()   # the repeats don't keep it open


def test_no_program_to_follow_just_closes():
    def refused():
        raise OSError("refused")
    assert lw.strip(connect=refused, out=io.StringIO()) == 0


def test_opening_the_strip_gives_the_keyboard_back():
    did = []

    class Wez:
        def split_pane(self, pane, program, **kw):
            did.append(("split", pane, kw, program[-1]))
            return 9

        def focus_above(self, pane):
            did.append(("focus", pane))
    assert lw.open_strip(3, "sock", Wez())
    assert did == [("split", 3, {"direction": "bottom", "cells": lw.ROWS}, "strip"), ("focus", 9)]


def test_a_strip_that_cant_open_is_not_a_crash():
    class Wez:
        def split_pane(self, *a, **k):
            raise wezterm_cli.WeztermError("no such pane")
    assert lw.open_strip(3, None, Wez()) is False


# ── In the Dot's program ─────────────────────────────────────────────────────

@pytest.fixture
def talking(monkeypatch):
    pytest.importorskip("aioesphomeapi")
    on = {"chat": "abc"}
    monkeypatch.setattr(mt, "current", lambda *a, **k: on["chat"])
    monkeypatch.setattr(mt, "where", lambda *a, **k: (3, "sock"))
    return on


def said(sat, *sound):
    """One turn; returns every state put on the strip."""
    shown = []
    put = sat.live.put

    def record(state, settled="", open="", note=""):
        shown.append((state, settled, open, note))
        put(state, settled, open, note)
    sat.live.put = record
    opened = []
    sat.open_strip = lambda *a: opened.append(a)

    async def go():
        await sat.handle_start("c", 0, None, "hey_jarvis")
        turn = sat._turn
        for c in chunks(b"".join(sound), size=1280):
            await sat.handle_audio(c, None)
            for task in (turn["draft"], (turn.get("live") or {}).get("task")):
                if task and not task.done():
                    await asyncio.wait([task])
            if turn["closed"]:
                break
    asyncio.run(go())
    return shown, opened


def test_words_show_while_speaking_and_end_as_what_was_sent(talking):
    sat, _ = satellite(stt_text="show me the brief", reply=mt.LINES["sent"])
    shown, opened = said(sat, silence(400, amp=40), tone(3000, 6000), silence(2500, amp=40))
    assert opened == [(3, "sock")]
    assert shown[0][0] == "open" and ("open", "", "show me the brief", "") in shown
    assert ("waiting", "show me the brief", "", "") in shown
    assert shown[-1] == ("sent", "show me the brief", "", "")


@pytest.mark.parametrize("reply, state, note", [
    (mt.LINES["busy"], "held", ""), (mt.LINES["failed"], "over", mt.LINES["failed"])])
def test_a_line_that_did_not_reach_the_chat_is_not_called_sent(talking, reply, state, note):
    sat, _ = satellite(reply=reply)
    shown, _ = said(sat, silence(400, amp=40), tone(1000, 6000), silence(2500, amp=40))
    assert shown[-1][0] == state and shown[-1][3] == note


def test_outside_talk_mode_nothing_is_shown_or_read_twice(talking):
    talking["chat"] = None
    sat, calls = satellite()
    shown, opened = said(sat, silence(400, amp=40), tone(3000, 6000), silence(1500, amp=40))
    assert shown == [] and opened == [] and calls["stt"] == 1


def test_a_failed_reading_only_loses_the_picture(talking):
    sat, calls = satellite(reply=mt.LINES["sent"])
    good = sat.stt

    async def stt(wav):
        if len(wav) < 90000:
            raise OSError("busy")
        return await good(wav)
    sat.stt = stt
    shown, _ = said(sat, silence(400, amp=40), tone(3000, 6000), silence(2500, amp=40))
    assert shown[-1][0] == "sent" and calls["ask"] == ["what time is it"]


def test_the_words_are_never_logged(talking, caplog):
    caplog.set_level(logging.INFO)
    sat, _ = satellite(stt_text="my secret plan", reply=mt.LINES["sent"])
    said(sat, silence(400, amp=40), tone(3000, 6000), silence(2500, amp=40))
    assert "secret" not in caplog.text


def test_an_unanswered_question_keeps_listening_a_few_times_then_says_so(talking):
    sat, _ = satellite()
    heard = []

    async def spoken(url, timeout, text, start_conversation):
        heard.append((text, start_conversation))
        return SimpleNamespace(success=True)
    sat.client.send_voice_assistant_announcement_await_response = spoken
    sat.open_strip = lambda *a: None

    async def go():
        await sat.announce("Which one?", listen=True)
        for _ in range(ms.STILL_LISTENING + 1):
            await sat.handle_start("c", 0, None, None)
            await sat.handle_stop(False)
            others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            if others:
                await asyncio.wait(others)
    asyncio.run(go())
    assert heard == [("Which one?", True)] + [("", True)] * ms.STILL_LISTENING
    assert next(sat.live.follow())["note"].startswith("Stopped listening")


# ── The way there ────────────────────────────────────────────────────────────

@pytest.fixture
def served():
    on, sat = {"chat": "abc"}, SimpleNamespace(live=lw.Live(), connected=True, name="dot")
    loop = asyncio.new_event_loop()
    srv = ms.serve_talk(sat, loop, 0, chat=lambda: on["chat"])
    yield on, sat, f"http://127.0.0.1:{srv.server_address[1]}/live"
    srv.shutdown()
    loop.close()


def get(url, **headers):
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=5)


def test_the_feed_carries_each_change(served):
    on, sat, url = served
    with get(url, **{lw.HEADER: "1"}) as feed:
        feed.readline()
        threading.Timer(0.05, sat.live.put, ("open", "", "hello")).start()
        assert any(json.loads(feed.readline())["open"] == "hello" for _ in range(3))


@pytest.mark.parametrize("chat, headers, status", [("abc", {}, 404), (None, {lw.HEADER: "1"}, 409)])
def test_the_feed_is_refused_to_web_pages_and_outside_talk_mode(served, chat, headers, status):
    on, _, url = served
    on["chat"] = chat
    with pytest.raises(urllib.error.HTTPError) as err:
        get(url, **headers)
    assert err.value.code == status


def test_talk_mode_remembers_where_the_chat_is(tmp_path):
    p = tmp_path / "talk.json"
    mt.tie("c1", p, pane="7", socket="s")
    mt.tie("c1", p)
    assert mt.where(p) == (7, "s")
    mt.tie("c2", p)
    assert mt.where(p) is None
