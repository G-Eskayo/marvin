"""Tests for marvin_satellite (marvin #1810). They try to break the turn: silence, noise, odd chunk sizes, every
failing step, a dead endpoint, a device that stops twice."""
import asyncio
import io
import json
import math
import struct
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import marvin_satellite as ms  # noqa: E402

RATE = ms.SAMPLE_RATE


def tone(ms_len, amp, freq=440):
    n = int(RATE * ms_len / 1000)
    return b"".join(struct.pack("<h", int(amp * math.sin(2 * math.pi * freq * i / RATE))) for i in range(n))


def silence(ms_len, amp=0):
    return tone(ms_len, amp) if amp else b"\x00\x00" * int(RATE * ms_len / 1000)


def chunks(pcm, size=1024):
    return [pcm[i:i + size] for i in range(0, len(pcm), size)]


def run(coro):
    return asyncio.run(coro)


# ── Endpointer ──────────────────────────────────────────────────────────────

def feed_all(ep, pcm, size=1024):
    states = [ep.feed(c) for c in chunks(pcm, size)]
    return states


def test_silence_alone_ends_as_no_speech():
    ep = ms.Endpointer()
    states = feed_all(ep, silence(7000, amp=40))
    assert "no_speech" in states
    assert "speech" not in states and ep.speech_started_ms is None


def test_speech_then_silence_ends_as_done_after_the_silence_window():
    ep = ms.Endpointer()
    states = feed_all(ep, silence(400, amp=40) + tone(1500, 6000) + silence(1000, amp=40))
    assert states.count("speech") == 1
    assert states[-1] == "done"
    assert ep.heard_ms >= 400 + 1500 + ep.silence_ms


def test_a_pause_shorter_than_the_window_does_not_end_the_turn():
    ep = ms.Endpointer()
    states = feed_all(ep, silence(400, amp=40) + tone(800, 6000) + silence(400, amp=40) + tone(800, 6000))
    assert "done" not in states


def test_endless_talking_is_cut_at_the_cap():
    ep = ms.Endpointer(max_ms=3000)
    states = feed_all(ep, silence(400, amp=40) + tone(5000, 6000))
    chunk_ms = 1024 / 2 / RATE * 1000
    first_done_ms = (states.index("done") + 1) * chunk_ms  # the satellite stops feeding at the first "done"
    assert 3000 <= first_done_ms <= 3000 + chunk_ms


def test_loud_room_raises_the_floor_so_steady_noise_is_not_speech():
    ep = ms.Endpointer()
    states = feed_all(ep, tone(7000, 2000, freq=120))  # steady hum from the start
    assert "speech" not in states and states[-1] == "no_speech"


def test_odd_sized_chunks_lose_no_samples():
    ep = ms.Endpointer()
    pcm = silence(400, amp=40) + tone(1000, 6000) + silence(1000, amp=40)
    feed_all(ep, pcm, size=333)  # odd: splits samples across chunks
    assert ep.heard_ms == pytest.approx(len(pcm) // 2 / RATE * 1000, abs=0.2)


def test_empty_chunk_is_harmless():
    ep = ms.Endpointer()
    assert ep.feed(b"") == "listening"
    assert ep.feed(b"\x01") == "listening"  # half a sample, held over


def test_wav_bytes_round_trip_and_trim_odd_byte():
    import io
    import wave
    data = ms.wav_bytes(b"\x01\x00\x02\x00\x03")
    with wave.open(io.BytesIO(data)) as w:
        assert (w.getframerate(), w.getnchannels(), w.getnframes()) == (RATE, 1, 2)


# ── speak_turn(): every failure is spoken ──────────────────────────────────

def fakes(stt_text="what time is it", reply="It's four o'clock.", stt_exc=None, ask_exc=None, say_exc=None):
    calls = {"stt": 0, "ask": [], "say": []}

    async def stt(wav):
        calls["stt"] += 1
        assert wav[:4] == b"RIFF"
        if stt_exc:
            raise stt_exc
        return stt_text

    async def ask(text):
        calls["ask"].append(text)
        for part in reply if isinstance(reply, list) else [reply]:
            yield part
        if ask_exc:
            raise ask_exc

    async def say(text):
        calls["say"].append(text)
        if say_exc:
            raise say_exc
        yield text.encode()

    return calls, dict(stt=stt, ask=ask, say=say)


def turn(pcm=None, heard_speech=True, heard=None, **kw):
    calls, f = fakes(**kw)
    out = []
    ans = run(ms.speak_turn(pcm or tone(500, 6000), heard_speech=heard_speech, heard=heard,
                            out=lambda h, s, p: out.append((h, s, p)), **f))
    return ans, calls, out


def test_normal_turn_speaks_the_brains_reply():
    ans, calls, out = turn()
    assert (ans.heard, ans.speech, ans.failure, ans.spoke) == ("what time is it", "It's four o'clock.", None, True)
    assert out == [("what time is it", "It's four o'clock.", b"It's four o'clock.")]


def test_each_sentence_goes_out_by_itself_even_when_they_arrive_together():
    ans, _, out = turn(reply=["Checking.", "It's 40 degrees now. Today, a high of 6.5. There's a warning."])
    assert [s for _, s, _ in out] == ["Checking.", "It's 40 degrees now.", "Today, a high of 6.5.", "There's a warning."]
    assert ans.speech.startswith("Checking. It's 40")


def test_text_already_transcribed_is_not_transcribed_again():
    ans, calls, _ = turn(heard="set a timer")
    assert calls["stt"] == 0 and calls["ask"] == ["set a timer"] and ans.heard == "set a timer"


def test_no_speech_skips_stt_and_the_brain():
    ans, calls, _ = turn(pcm=silence(500), heard_speech=False)
    assert ans.failure == "no_speech" and ans.speech == ms.SAY["no_speech"]
    assert calls["stt"] == 0 and calls["ask"] == []


@pytest.mark.parametrize("text", ["", "   ", "[BLANK_AUDIO]", "(wind blowing)", "*music*", "...", " [ Silence ] "])
def test_stt_non_speech_is_not_sent_to_the_brain(text):
    ans, calls, _ = turn(stt_text=text)
    assert ans.failure == "not_understood" and calls["ask"] == []


def test_stt_crash_is_not_understood_not_a_crash():
    ans, _, _ = turn(stt_exc=RuntimeError("whisper down"))
    assert ans.failure == "not_understood" and ans.spoke


def test_unreachable_brain_says_so():
    ans, _, _ = turn(reply=[], ask_exc=ms.BrainUnreachable("refused"))
    assert ans.failure == "brain_down" and ans.speech == ms.SAY["brain_down"] and ans.spoke


@pytest.mark.parametrize("reply,exc", [("", None), ("   ", None), ([], ValueError("bad json"))])
def test_brain_error_or_empty_reply_is_spoken(reply, exc):
    ans, _, _ = turn(reply=reply, ask_exc=exc)
    assert ans.failure == "brain_error" and ans.speech == ms.SAY["brain_error"]


def test_a_reply_that_breaks_off_says_so_after_what_was_said():
    ans, _, _ = turn(reply=["Checking."], ask_exc=RuntimeError("died"))
    assert ans.speech == "Checking. " + ms.SAY["brain_error"]


def test_tts_failure_never_raises():
    ans, _, out = turn(say_exc=OSError("say missing"))
    assert ans.spoke is False and out == [] and ans.speech == "It's four o'clock."


def test_event_values_are_strings_as_the_wire_wants():
    ev = ms.opening_events("hi", "Hello.", "http://h/a.wav") + ms.silent_events("hi")
    assert all(isinstance(v, str) for _, d in ev for v in d.values())


# ── voice_endpoint against a real local HTTP server ────────────────────────

class _Handler(BaseHTTPRequestHandler):
    responses = []
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.seen.append(body)
        status, payload = _Handler.responses.pop(0)
        raw = (payload if isinstance(payload, bytes) else b"".join(json.dumps(e).encode() + b"\n" for e in payload)
               if isinstance(payload, list) else json.dumps(payload).encode())
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


@pytest.fixture
def endpoint():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Handler.responses, _Handler.seen = [], []
    yield f"http://127.0.0.1:{srv.server_address[1]}/voice"
    srv.shutdown()


def asked(url, text="hi", **kw):
    async def go():
        return [x async for x in ms.voice_endpoint(url, **kw)(text)]
    return run(go())


def test_voice_endpoint_sends_source_and_yields_sentences(endpoint):
    _Handler.responses = [(200, [{"type": "turn", "brain": "deep"}, {"type": "sentence", "text": "Checking.", "holding": True},
                                 {"type": "sentence", "text": "Two."}, {"type": "done", "speech": "Checking. Two."}])]
    assert asked(endpoint, "what time") == ["Checking.", "Two."]
    assert _Handler.seen == [{"text": "what time", "source": "dot", "stream": True}]


def test_voice_endpoint_error_with_speech_is_spoken(endpoint):
    _Handler.responses = [(403, {"ok": False, "error": "unknown device: dot", "speech": "I don't know this device."})]
    assert asked(endpoint) == ["I don't know this device."]


@pytest.mark.parametrize("status,body", [(500, b"not json"), (200, b"not json"), (500, {"ok": False, "error": "x"})])
def test_voice_endpoint_error_without_speech_raises(endpoint, status, body):
    _Handler.responses = [(status, body)]
    with pytest.raises(RuntimeError):
        asked(endpoint)


def test_voice_endpoint_down_is_unreachable():
    with pytest.raises(ms.BrainUnreachable):
        asked("http://127.0.0.1:9/voice", timeout=2)


@pytest.mark.parametrize("status,body,want", [(200, {"ok": True, "data": {"ready": True}}, True), (500, b"x", False),
                                              (200, {"ok": True, "data": {"ready": False}}, False), (200, b"{}", False)])
def test_ready_check_is_false_when_in_doubt(endpoint, status, body, want):
    _Handler.responses = [(status, body)]
    assert run(ms.whole_question(endpoint, "dot")("what time is it")) is want


# ── Satellite turn flow with a fake ESPHome client ─────────────────────────

@pytest.fixture(autouse=True)
def talk_mode(monkeypatch):
    """Off unless a test ties a chat; never this machine's real talk mode."""
    def set_to(chat):
        monkeypatch.setattr(ms.marvin_talk, "current", lambda *a, **k: chat)
    set_to(None)
    return set_to


class FakeClient:
    def __init__(self):
        self.events = []

    def send_voice_assistant_event(self, et, data):
        self.events.append((et.name.replace("VOICE_ASSISTANT_", ""), data))


class FakeReplies:
    def __init__(self):
        self.made = []

    def new(self):
        self.made.append(ms.Reply())
        return self.made[-1]

    def url(self, reply):
        return f"http://h/{reply.id}.wav"


def satellite(wake_word=True, ready=None, judge=None, **kw):
    calls, f = fakes(**kw)
    sat = ms.Satellite("dot", "h", 1, wake_word=wake_word, ready=ready, judge=judge, replies=FakeReplies(),
                       mac_mic_in_use=lambda: False, **f)
    sat.client = FakeClient()
    return sat, calls


def names(sat):
    return [e for e, _ in sat.client.events]


def test_full_turn_from_button_to_reply():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()

    async def go():
        port = await sat.handle_start("c", 0, None, None)
        assert port == 0
        for c in chunks(silence(400, amp=40) + tone(1000, 6000) + silence(1000, amp=40)):
            await sat.handle_audio(c, None)
        await sat.handle_stop(False)  # the device stopping too must not run a second turn
    run(go())
    assert names(sat) == ["RUN_START", "STT_START", "STT_VAD_START", "STT_VAD_END", "STT_END", "INTENT_START",
                          "INTENT_END", "TTS_START", "TTS_END", "RUN_END"]
    assert calls["stt"] == 1 and len(calls["ask"]) == 1


def test_device_stop_before_our_endpointer_still_answers_once():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()

    async def go():
        await sat.handle_start("c", 0, None, None)
        for c in chunks(silence(400, amp=40) + tone(600, 6000)):
            await sat.handle_audio(c, None)
        await sat.handle_stop(False)
        await sat.handle_stop(False)
        await sat.handle_audio(tone(200, 6000), None)  # late audio after the turn closed is ignored
    run(go())
    assert names(sat).count("RUN_END") == 1 and calls["stt"] == 1


def test_abort_ends_the_run_without_asking_the_brain():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()

    async def go():
        await sat.handle_start("c", 0, None, None)
        await sat.handle_audio(tone(300, 6000), None)
        await sat.handle_stop(True)
    run(go())
    assert names(sat)[-1] == "RUN_END" and calls["stt"] == 0 and calls["ask"] == []


def test_audio_or_stop_with_no_turn_is_ignored():
    pytest.importorskip("aioesphomeapi")
    sat, _ = satellite()
    run(sat.handle_audio(tone(100, 6000), None))
    run(sat.handle_stop(False))
    assert sat.client.events == []


def test_silent_press_speaks_no_speech_line():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()

    async def go():
        await sat.handle_start("c", 0, None, None)
        for c in chunks(silence(7000, amp=40)):
            await sat.handle_audio(c, None)
    run(go())
    assert " ".join(calls["say"]) == ms.SAY["no_speech"] and names(sat)[-1] == "RUN_END"


# ── Finishing early, and drafts ─────────────────────────────────────────────

def talk(sat, *parts):
    """Plays audio in, letting drafts run between chunks as they do live."""
    async def go():
        await sat.handle_start("c", 0, None, None)
        for c in chunks(b"".join(parts)):
            await sat.handle_audio(c, None)
            while sat._turn and sat._turn["draft"] and not sat._turn["draft"].done():
                await asyncio.wait([sat._turn["draft"]])
    run(go())


def test_a_whole_question_is_answered_during_the_pause():
    pytest.importorskip("aioesphomeapi")
    checked = []

    async def ready(text):
        checked.append(text)
        return True
    sat, calls = satellite(ready=ready)
    talk(sat, silence(400, amp=40), tone(1000, 6000), silence(500, amp=40))   # never reaches the 800 ms wait
    assert names(sat)[-1] == "RUN_END" and calls["ask"] == ["what time is it"]
    assert checked == ["what time is it"] and calls["stt"] == 1


def test_an_unfinished_question_waits_and_is_transcribed_whole():
    pytest.importorskip("aioesphomeapi")

    async def ready(text):
        return False
    sat, calls = satellite(ready=ready)
    talk(sat, silence(400, amp=40), tone(600, 6000), silence(500, amp=40))
    assert "RUN_END" not in names(sat) and calls["ask"] == []
    talk(sat, silence(400, amp=40), tone(600, 6000), silence(500, amp=40), tone(600, 6000), silence(1000, amp=40))
    assert calls["ask"] == ["what time is it"]
    assert calls["stt"] == 3   # one draft in the first go; in the second, the pause's and the final, reused at the end


def test_talking_again_while_the_draft_is_checked_keeps_listening():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()

    async def ready(text):
        sat._turn["ep"].last_speech_ms += 100   # speech arrived while we asked
        return True
    sat.ready = ready
    talk(sat, silence(400, amp=40), tone(600, 6000), silence(320, amp=40))
    assert calls["ask"] == []


def test_a_failed_draft_is_tried_again_at_the_end():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()
    good, tries = sat.stt, []

    async def stt(wav):
        tries.append(1)
        if len(tries) == 1:
            raise OSError("busy")
        return await good(wav)
    sat.stt = stt
    talk(sat, silence(400, amp=40), tone(600, 6000), silence(1000, amp=40))
    assert calls["ask"] == ["what time is it"]


def test_the_link_goes_out_with_the_first_sentence_and_the_run_ends_after_the_last():
    pytest.importorskip("aioesphomeapi")
    sat, _ = satellite(reply=["Checking.", "Done."])
    talk(sat, silence(400, amp=40), tone(600, 6000), silence(1000, amp=40))
    assert names(sat).count("TTS_END") == 1 and names(sat)[-2:] == ["TTS_END", "RUN_END"]
    assert dict(sat.client.events)["STT_END"] == {"text": ""}   # the controller stores what it's sent
    assert list(sat.replies.made[0].read()) == [b"Checking.", b"Done."]


@pytest.mark.parametrize("reply,opens", [("Which one?", True), ("Done.", False), ("Which one? Never mind.", False)])
def test_a_reply_that_asks_something_reopens_the_mic(reply, opens):
    pytest.importorskip("aioesphomeapi")
    sat, _ = satellite(reply=reply)
    talk(sat, silence(400, amp=40), tone(600, 6000), silence(1000, amp=40))
    assert (("INTENT_END", {"continue_conversation": "1"}) in sat.client.events) is opens
    assert names(sat)[-1] == "RUN_END" and (sat._listen_until > 0) is opens


def test_when_nothing_can_be_spoken_the_dot_gets_an_error():
    pytest.importorskip("aioesphomeapi")
    sat, _ = satellite(say_exc=OSError("no voice"))
    talk(sat, silence(400, amp=40), tone(600, 6000), silence(1000, amp=40))
    assert names(sat)[-3:] == ["STT_END", "ERROR", "RUN_END"]


# ── Replies over real HTTP, and the voice's fallback ────────────────────────

def test_a_reply_can_be_fetched_while_it_is_being_made_and_again_after():
    import urllib.error
    import urllib.request
    replies = ms.Replies("127.0.0.1", 0, "http://x/")
    reply = replies.new()
    url = f"http://127.0.0.1:{replies.server.server_port}/{reply.id}.wav"
    reply.add(b"\x01\x00" * 10)
    resp = urllib.request.urlopen(url, timeout=5)
    head = resp.read(44)
    assert head == ms.WAV_OPEN and resp.read(20) == b"\x01\x00" * 10   # arrived before the reply was finished
    reply.add(b"\x02\x00")
    reply.end()
    assert resp.read() == b"\x02\x00"
    assert len(urllib.request.urlopen(url, timeout=5).read()) == 44 + 22
    for _ in range(ms.REPLIES_KEPT):
        replies.new()
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(url, timeout=5)
    replies.server.shutdown()


def test_voice_falls_back_to_the_mac_and_remembers_short_lines(endpoint):
    down = ms.Voice("http://127.0.0.1:9/speak", "Samantha", fallback=lambda t, v: f"{v}:{t}".encode())
    said = lambda v: run(joined(v("Hi.")))  # noqa: E731
    assert said(down) == b"Samantha:Hi." and down._made == {}   # the Mac's version isn't kept
    _Handler.responses = [(200, b"PCMx")]
    own = ms.Voice(endpoint)
    assert said(own) == b"PCMx" and said(own) == b"PCMx" and len(_Handler.seen) == 1
    _Handler.responses = [(500, b"x"), (200, b"")]
    broken = ms.Voice(endpoint, fallback=lambda t, v: b"mac!")
    assert said(broken) == b"mac!" and said(broken) == b"mac!"   # refused, then empty


async def joined(parts):
    return b"".join([p async for p in parts])


def test_a_line_starts_playing_before_it_is_finished_and_samples_stay_whole():
    import socket
    srv = socket.create_server(("127.0.0.1", 0))
    go_on = threading.Event()

    def serve():
        c, _ = srv.accept()
        c.recv(65536)
        c.sendall(b"HTTP/1.0 200 OK\r\n\r\nabc")   # one and a half samples
        go_on.wait(5)
        c.sendall(b"d")
        c.close()
    threading.Thread(target=serve, daemon=True).start()

    async def go():
        parts = ms.Voice(f"http://127.0.0.1:{srv.getsockname()[1]}/speak")("Hi.")
        first = await anext(parts)
        go_on.set()
        return first, [p async for p in parts]
    assert run(go()) == (b"ab", [b"cd"])


def test_config_file_overrides_defaults(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"voice_url": "http://x/voice", "devices": [{"name": "Kitchen", "port": 16002}]}))
    cfg = ms.load_config(p)
    assert cfg["voice_url"] == "http://x/voice" and cfg["devices"][0]["port"] == 16002
    assert cfg["whisper_url"] == ms.DEFAULTS["whisper_url"]


def test_wake_word_turn_runs_when_wake_word_is_on():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite(wake_word=True)

    async def go():
        assert await sat.handle_start("c", 0, None, "hey_jarvis") == 0
        for c in chunks(silence(400, amp=40) + tone(1000, 6000) + silence(1000, amp=40)):
            await sat.handle_audio(c, None)
    run(go())
    assert names(sat)[0] == "RUN_START" and calls["stt"] == 1


def test_button_only_declines_wake_word_turns_without_listening():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite(wake_word=False)

    async def go():
        assert await sat.handle_start("c", 0, None, "hey_jarvis") is None
        await sat.handle_audio(tone(500, 6000), None)  # stray audio after a decline is ignored
        await sat.handle_stop(False)
    run(go())
    assert names(sat) == ["RUN_END"] and calls["stt"] == 0 and calls["say"] == []


def test_button_only_still_answers_the_button():
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite(wake_word=False)

    async def go():
        assert await sat.handle_start("c", 0, None, None) == 0
    run(go())
    assert names(sat)[:2] == ["RUN_START", "STT_START"]


def test_config_can_turn_the_wake_word_off_per_device(tmp_path):
    p = tmp_path / "c.json"
    p.write_text(json.dumps({"wake_word": True, "devices": [{"name": "Kitchen", "port": 16002, "wake_word": False}]}))
    cfg = ms.load_config(p)
    assert cfg["wake_word"] is True and cfg["devices"][0]["wake_word"] is False


# ── Waiting for the rest of a thought ───────────────────────────────────────


@pytest.mark.parametrize("text", [
    "Remind me to call the bank because...", "I want to see the brief and", "So,", "I was thinking that we could.",
    "Change the", "It should be more, um.", "What I want is—", "If", "Can you look at my"])
def test_a_line_that_stops_mid_thought_sounds_unfinished(text):
    assert ms.sounds_unfinished(text)


@pytest.mark.parametrize("text", [
    "What time is it?", "Turn that on.", "What is it for?", "Who are you going with?", "Yes.", "Stop.", "", "...",
    "Go to the next one.", "Thank you so much."])
def test_a_finished_line_does_not(text):
    assert not ms.sounds_unfinished(text)


def quiet_needed(sat, *lead):
    """How much quiet, in ms, ends the turn after `lead`."""
    async def go():
        await sat.handle_start("c", 0, None, None)
        turn = sat._turn
        for c in chunks(b"".join(lead) + silence(6000, amp=40), size=640):
            await sat.handle_audio(c, None)
            while turn["draft"] and not turn["draft"].done():
                await asyncio.wait([turn["draft"]])
            if turn["closed"]:
                return round(turn["ep"].quiet_ms)
    return asyncio.run(go())


@pytest.mark.parametrize("chat, text, wait", [
    (None, "what time is it", 800), (None, "remind me to", 2000),
    ("abc", "I want it to feel natural.", 1800), ("abc", "and then I want the", 3000)])
def test_how_long_it_waits_after_a_pause(talk_mode, chat, text, wait):
    pytest.importorskip("aioesphomeapi")
    talk_mode(chat)
    sat, _ = satellite(stt_text=text)
    got = quiet_needed(sat, silence(400, amp=40), tone(1000, 6000))
    assert wait <= got <= wait + 60


def test_an_instant_question_is_still_answered_at_once_in_talk_mode(talk_mode):
    pytest.importorskip("aioesphomeapi")
    talk_mode("abc")

    async def ready(text):
        return True
    sat, _ = satellite(ready=ready)
    assert quiet_needed(sat, silence(400, amp=40), tone(1000, 6000)) < 400


def test_a_long_wait_does_not_outlive_the_unfinished_part(talk_mode):
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()
    said = ["remind me to", "remind me to call the bank."]

    async def stt(wav):
        return said.pop(0)
    sat.stt = stt
    got = quiet_needed(sat, silence(400, amp=40), tone(600, 6000), silence(1500, amp=40), tone(600, 6000))
    assert 800 <= got <= 860 and calls["ask"] == ["remind me to call the bank."]


def test_a_slow_transcription_does_not_cut_off_an_unfinished_thought(talk_mode):
    pytest.importorskip("aioesphomeapi")
    sat, calls = satellite()

    async def go():
        gate = asyncio.Event()

        async def stt(wav):
            await gate.wait()
            return "remind me to"
        sat.stt = stt
        await sat.handle_start("c", 0, None, None)
        turn = sat._turn
        for c in chunks(silence(400, amp=40) + tone(600, 6000) + silence(1000, amp=40)):
            await sat.handle_audio(c, None)
            if turn["draft"]:
                await asyncio.wait([turn["draft"]], timeout=0)   # lets it start; it's held at the gate
        assert not turn["closed"]
        gate.set()
        await turn["draft"]
        for c in chunks(silence(500, amp=40)):
            await sat.handle_audio(c, None)
        assert not turn["closed"]
    asyncio.run(go())


def test_a_transcription_that_hangs_still_ends_the_turn(talk_mode):
    pytest.importorskip("aioesphomeapi")
    sat, _ = satellite()

    async def go():
        gate = asyncio.Event()

        async def stt(wav):
            await gate.wait()
            return "what time is it"
        sat.stt = stt
        await sat.handle_start("c", 0, None, None)
        turn = sat._turn
        asyncio.get_running_loop().call_later(0.2, gate.set)
        for c in chunks(silence(400, amp=40) + tone(600, 6000) + silence(ms.DRAFT_LIMIT_MS + 200, amp=40)):
            await sat.handle_audio(c, None)
        assert turn["closed"] and turn["ep"].quiet_ms < ms.DRAFT_LIMIT_MS + 100
    asyncio.run(go())


@pytest.mark.parametrize("chat, cap", [(None, 12000), ("abc", 60000)])
def test_talk_mode_allows_a_minute(talk_mode, chat, cap):
    pytest.importorskip("aioesphomeapi")
    talk_mode(chat)
    sat, _ = satellite()

    async def go():
        await sat.handle_start("c", 0, None, None)
        assert sat._turn["ep"].max_ms == cap
    asyncio.run(go())


def test_line_breaks_from_speech_recognition_are_not_the_speakers(monkeypatch):
    said = {"text": " what else do we have to work on for\n this?\n Probably that.\n"}
    monkeypatch.setattr(ms.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(said).encode()))
    heard = asyncio.run(ms.whisper_stt("http://h")(b"RIFF"))
    assert heard == "what else do we have to work on for this? Probably that."
