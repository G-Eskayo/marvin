"""Talk mode: speech reaches the right chat, only while it's on, and never answers a prompt (marvin #1819)."""
import asyncio
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import marvin_satellite as ms  # noqa: E402
import marvin_talk as mt  # noqa: E402
import chat_send  # noqa: E402


def heard(text, path, result=None, ready=False):
    sent = []

    async def brain(t):
        yield "brain: " + t

    async def is_ready(t):
        return ready

    def send(chat, t):
        sent.append((chat, t))
        return result or {"ok": True}

    async def go():
        return [s async for s in mt.talking(brain, is_ready, send, path)(text)]
    return asyncio.run(go()), sent


@pytest.fixture
def st(tmp_path):
    return tmp_path / "talk.json"


def test_off_means_the_dot_works_as_usual(st):
    assert heard("fix the test", st) == (["brain: fix the test"], [])


def test_on_sends_speech_to_the_tied_chat(st):
    mt.tie("c1", st)
    assert heard("fix the test", st) == (["On it."], [("c1", "fix the test")])


def test_instant_questions_still_get_instant_answers(st):
    mt.tie("c1", st)
    assert heard("what time is it", st, ready=True) == (["brain: what time is it"], [])


@pytest.mark.parametrize("said", ["Stop talk mode.", "please end talk mode", "Turn off talk mode!"])
def test_said_stop_ends_it(st, said):
    mt.tie("c1", st)
    assert heard(said, st) == ([mt.LINES["off"]], [])
    assert mt.current(st) is None


def test_talking_about_stopping_does_not(st):
    mt.tie("c1", st)
    assert heard("explain how to stop talk mode when the chat closes", st)[1]


def test_it_goes_quiet_by_itself_and_damage_means_off(st):
    mt.tie("c1", st, now=lambda: 1000)
    assert mt.current(st, now=lambda: 1000 + mt.QUIET_S) == "c1"
    assert mt.current(st, now=lambda: 1001 + mt.QUIET_S) is None
    for bad in ("{", "[]", '{"chat": null, "at": 1}', '{"chat": "x", "at": "?"}'):
        st.write_text(bad)
        assert mt.current(st, now=lambda: 1) is None


class Wez:
    def __init__(self, screen=""):
        self.screen, self.typed = screen, []

    def get_text(self, pane, escapes=False):
        return self.screen

    def send_text(self, pane, text, paste):
        self.typed.append(text)


CHAT = {"id": "c", "state": "your-turn", "title": "✳ Echo Dot", "pane": 1}


@pytest.mark.parametrize("chat,screen,want", [
    (CHAT, "", "sent"), (CHAT, "Do you want to proceed?\n❯ 1. Yes", "prompt"), ({**CHAT, "state": "waiting"}, "", "prompt"),
    ({**CHAT, "state": "working"}, "", "busy"), ({**CHAT, "title": "◐ Echo Dot"}, "", "busy"), (None, "", "gone"),
    ({**CHAT, "unknown": True}, "", "gone")])
def test_what_the_dot_says_matches_what_the_real_sender_did(chat, screen, want):
    wez = Wez(screen)
    got = chat_send.send("c", "yes", find=lambda _: chat, wezterm_for=lambda _: wez, log=lambda _: None, note=mt.NOTE)
    assert mt.outcome(got) == want
    assert wez.typed == ([mt.NOTE + "yes", "\r"] if want == "sent" else [])


def test_a_closed_chat_ends_talk_mode(st):
    mt.tie("c1", st)
    assert heard("hi", st, {"ok": False, "why": "that chat isn't open on this Mac any more"})[0] == [mt.LINES["gone"]]
    assert mt.current(st) is None


def test_this_chat_is_the_one_in_this_tab():
    chats = [{"id": "a", "pane": 0, "socket": "s"}, {"id": "b", "pane": 1, "socket": "s"}, {"id": "x", "pane": 1, "socket": "t"}]
    assert mt.this_chat(chats, {"WEZTERM_PANE": "1", "WEZTERM_UNIX_SOCKET": "s"}) == "b"
    assert mt.this_chat(chats, {}) is None and mt.this_chat(chats, {"WEZTERM_PANE": "9"}) is None


def test_only_what_is_fit_to_be_heard():
    assert mt.speakable("**Done.** See [the page](http://x/y) or https://z.io/a.\n```py\nrm -rf\n```\nTwo `tests` failed.") \
        == "Done. See the page or Two tests failed."
    long = mt.speakable("One sentence here. " * 100)
    assert len(long) <= mt.MAX_SAY and long.endswith("here.")
    assert mt.speakable("```unclosed code") == ""


# ── the satellite's side ────────────────────────────────────────────────────

class Client:
    def __init__(self, ok=True):
        self.events, self.said, self.ok = [], [], ok

    def send_voice_assistant_event(self, et, data):
        self.events.append(et.name.replace("VOICE_ASSISTANT_", ""))

    async def send_voice_assistant_announcement_await_response(self, url, timeout, text, start_conversation):
        self.said.append((text, start_conversation))
        return SimpleNamespace(success=self.ok)


class Replies:
    def new(self):
        self.last = ms.Reply()
        return self.last

    def url(self, r):
        return "http://h/" + r.id


def satellite(ok=True):
    async def say(t):
        yield t.encode()

    async def stt(w):
        return "yes"

    async def ask(t):
        yield "ok"
    s = ms.Satellite("dot", "h", 1, mac_mic_in_use=lambda: False, stt=stt, ask=ask, say=say, replies=Replies())
    s.client, s.connected = Client(ok), True
    return s


def test_an_unanswered_question_ends_without_a_word_but_a_silent_press_does_not():
    pytest.importorskip("aioesphomeapi")
    s = satellite()

    async def silent_turn():
        await s.handle_start("c", 0, None, None)
        for _ in range(90):
            await s.handle_audio(b"\0" * 2560)

    async def go():
        await s.announce("Which one? Say a number.", listen=True)
        assert list(s.replies.last.read()) == [b"Which one?", b"Say a number."]
        await silent_turn()
        assert s.client.said == [("Which one? Say a number.", True)]
        assert s.client.events[-1] == "RUN_END" and "TTS_START" not in s.client.events
        await silent_turn()   # this one was a button press
        assert "TTS_START" in s.client.events
    asyncio.run(go())


def test_a_question_that_never_played_does_not_mark_the_next_turn():
    s = satellite(ok=False)
    assert asyncio.run(s.announce("Which?", listen=True)) is False and s._listen_until == 0


def test_say_is_refused_unless_talk_mode_is_on():
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    s, on = satellite(), {"chat": None}
    srv = ms.serve_talk(s, loop, 0, chat=lambda: on["chat"])
    url = f"http://127.0.0.1:{srv.server_port}/say"
    assert mt._say("Hi.", False, url) == {"ok": False, "why": "talk mode is off"}
    on["chat"] = "c"
    assert mt._say("Hi.", True, url) == {"ok": True}
    asyncio.run_coroutine_threadsafe(s.announce("Next."), loop).result(5)   # waits its turn behind the first
    assert s.client.said == [("Hi.", True), ("Next.", False)]
    s.connected = False
    assert mt._say("Hi.", False, url)["ok"] is False
    for body, kind in ((b"{}", "application/json"), (json.dumps({"text": "x"}).encode(), "text/plain")):
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(urllib.request.Request(url, data=body, headers={"Content-Type": kind}), timeout=5)
    srv.shutdown()
    assert mt._say("Hi.", False, "http://127.0.0.1:9/say")["ok"] is False


# ── Said while the chat was busy ─────────────────────────────────────────────

BUSY = {"ok": False, "why": "the chat is working, so it isn't waiting for you"}


def while_busy(st, lines, chat_states, sends):
    """Says each line to a busy chat, then lets the held ones through. Returns what was spoken and what was sent."""
    mt.tie("c1", st)
    sent, states, results = [], list(chat_states), list(sends)

    def send(chat, text):
        sent.append(text)
        return results.pop(0) if results else {"ok": True}

    async def brain(t):
        yield "brain"

    async def go():
        ask = mt.talking(brain, None, send, st, free=lambda c: states.pop(0) if states else True, every_s=0.001)
        said = [[s async for s in ask(line)] for line in lines]
        waiting = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        if waiting:
            await asyncio.wait(waiting, timeout=5)
        return said, ask.held.lines("c1")
    said, left = asyncio.run(go())
    return said, sent, left


def test_what_is_said_while_busy_is_kept_and_sent_once_in_order(st):
    said, sent, left = while_busy(st, ["where are we with Kaggle", "and the GPU"], [False, False], [BUSY])
    assert said == [[mt.LINES["busy"]]] * 2
    assert sent == ["where are we with Kaggle", "where are we with Kaggle\nand the GPU"] and left == []


def test_a_chat_that_gets_busy_again_just_before_delivery_loses_nothing(st):
    _, sent, left = while_busy(st, ["hello"], [], [BUSY, BUSY])
    assert sent == ["hello"] * 3 and left == []


def test_a_question_on_screen_holds_it_too(st):
    said, sent, _ = while_busy(st, ["yes do it"], [False], [{"ok": False, "why": "a permission or question prompt is on the chat's screen"}])
    assert said == [[mt.LINES["prompt"]]] and sent[-1] == "yes do it"


def test_a_chat_that_closed_stops_the_waiting(st):
    _, sent, left = while_busy(st, ["hello"], [None], [BUSY])
    assert sent == ["hello"] and left == []


def test_ready_says_gone_busy_or_free():
    assert chat_send.ready("x", find=lambda c: None) is None
    assert chat_send.ready("x", find=lambda c: {**CHAT, "state": "working"}) is False
    assert chat_send.ready("x", find=lambda c: CHAT, wezterm_for=lambda c: Wez()) is True


def test_a_half_typed_message_holds_what_was_said(st):
    said, sent, left = while_busy(st, ["and the GPU"], [False], [{"ok": False, "why": "something is half-typed in that chat, and this would be joined to it"}])
    assert said == [[mt.LINES["typing"]]] and sent == ["and the GPU"] * 2 and left == []


def test_tests_never_see_this_machines_real_talk_mode():
    assert mt.current() is None and mt.where() is None
