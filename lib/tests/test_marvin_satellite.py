"""Tests for marvin_satellite (marvin #1810). They try to break the turn: silence, noise, odd chunk sizes, every
failing step, a dead endpoint, a device that stops twice."""
import asyncio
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


# ── answer(): every failure is spoken ──────────────────────────────────────

def fakes(stt_text="what time is it", reply="It's four o'clock.", stt_exc=None, ask_exc=None, tts_exc=None):
    calls = {"stt": 0, "ask": [], "tts": []}

    async def stt(wav):
        calls["stt"] += 1
        assert wav[:4] == b"RIFF"
        if stt_exc:
            raise stt_exc
        return stt_text

    async def ask(text):
        calls["ask"].append(text)
        if ask_exc:
            raise ask_exc
        return reply

    async def tts(text):
        calls["tts"].append(text)
        if tts_exc:
            raise tts_exc
        return "http://h/r.wav"

    return calls, dict(stt=stt, ask=ask, tts=tts)


def test_normal_turn_speaks_the_brains_reply():
    calls, f = fakes()
    ans = run(ms.answer(tone(500, 6000), heard_speech=True, **f))
    assert (ans.heard, ans.speech, ans.failure, ans.url) == ("what time is it", "It's four o'clock.", None, "http://h/r.wav")
    assert calls["ask"] == ["what time is it"] and calls["tts"] == ["It's four o'clock."]


def test_no_speech_skips_stt_and_the_brain():
    calls, f = fakes()
    ans = run(ms.answer(silence(500), heard_speech=False, **f))
    assert ans.failure == "no_speech" and ans.speech == ms.SAY["no_speech"]
    assert calls["stt"] == 0 and calls["ask"] == []


@pytest.mark.parametrize("text", ["", "   ", "[BLANK_AUDIO]", "(wind blowing)", "*music*", "...", " [ Silence ] "])
def test_stt_non_speech_is_not_sent_to_the_brain(text):
    calls, f = fakes(stt_text=text)
    ans = run(ms.answer(tone(500, 6000), heard_speech=True, **f))
    assert ans.failure == "not_understood" and calls["ask"] == []


def test_stt_crash_is_not_understood_not_a_crash():
    calls, f = fakes(stt_exc=RuntimeError("whisper down"))
    ans = run(ms.answer(tone(500, 6000), heard_speech=True, **f))
    assert ans.failure == "not_understood" and ans.url


def test_unreachable_brain_says_so():
    _, f = fakes(ask_exc=ms.BrainUnreachable("refused"))
    ans = run(ms.answer(tone(500, 6000), heard_speech=True, **f))
    assert ans.failure == "brain_down" and ans.speech == ms.SAY["brain_down"] and ans.url


@pytest.mark.parametrize("reply,exc", [("", None), ("   ", None), ("x", ValueError("bad json"))])
def test_brain_error_or_empty_reply_is_spoken(reply, exc):
    _, f = fakes(reply=reply, ask_exc=exc)
    ans = run(ms.answer(tone(500, 6000), heard_speech=True, **f))
    assert ans.failure == "brain_error" and ans.speech == ms.SAY["brain_error"]


def test_tts_failure_leaves_no_url_and_never_raises():
    _, f = fakes(tts_exc=OSError("say missing"))
    ans = run(ms.answer(tone(500, 6000), heard_speech=True, **f))
    assert ans.url is None and ans.speech == "It's four o'clock."


# ── turn_events ─────────────────────────────────────────────────────────────

def test_events_for_a_good_turn_end_with_tts_url_then_run_end():
    ev = ms.turn_events(ms.Answer("hi", "Hello.", None, "http://h/a.wav"))
    names = [e for e, _ in ev]
    assert names == ["STT_END", "INTENT_START", "INTENT_END", "TTS_START", "TTS_END", "RUN_END"]
    assert ev[0][1] == {"text": "hi"} and ev[4][1] == {"url": "http://h/a.wav"}
    assert all(isinstance(v, str) for _, d in ev for v in d.values())  # the wire wants string values


def test_events_without_audio_report_an_error_then_end():
    ev = ms.turn_events(ms.Answer("hi", "Hello.", None, None))
    assert [e for e, _ in ev] == ["STT_END", "ERROR", "RUN_END"]


# ── voice_endpoint against a real local HTTP server ────────────────────────

class _Handler(BaseHTTPRequestHandler):
    responses = []
    seen = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Handler.seen.append(body)
        status, payload = _Handler.responses.pop(0)
        raw = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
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


def test_voice_endpoint_sends_source_and_returns_speech(endpoint):
    _Handler.responses = [(200, {"ok": True, "data": {"speech": "Four o'clock.", "turnId": "t"}})]
    assert run(ms.voice_endpoint(endpoint)("what time")) == "Four o'clock."
    assert _Handler.seen == [{"text": "what time", "source": "dot"}]


def test_voice_endpoint_error_with_speech_is_spoken(endpoint):
    _Handler.responses = [(403, {"ok": False, "error": "unknown device: dot", "speech": "I don't know this device."})]
    assert run(ms.voice_endpoint(endpoint)("hi")) == "I don't know this device."


def test_voice_endpoint_error_without_speech_raises(endpoint):
    _Handler.responses = [(500, b"not json")]
    with pytest.raises(RuntimeError):
        run(ms.voice_endpoint(endpoint)("hi"))


def test_voice_endpoint_down_is_unreachable():
    with pytest.raises(ms.BrainUnreachable):
        run(ms.voice_endpoint("http://127.0.0.1:9/voice", timeout=2)("hi"))


# ── Satellite turn flow with a fake ESPHome client ─────────────────────────

class FakeClient:
    def __init__(self):
        self.events = []

    def send_voice_assistant_event(self, et, data):
        self.events.append((et.name.replace("VOICE_ASSISTANT_", ""), data))


def satellite(wake_word=True, **kw):
    calls, f = fakes(**kw)
    sat = ms.Satellite("dot", "h", 1, wake_word=wake_word, **f)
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
    assert calls["tts"] == [ms.SAY["no_speech"]] and names(sat)[-1] == "RUN_END"


# ── TtsFiles prunes old replies ─────────────────────────────────────────────

def test_tts_prune_keeps_the_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(ms.shutil, "which", lambda t: "/bin/" + t)
    t = ms.TtsFiles(tmp_path, "http://h:1/", keep=2)
    for i in range(4):
        (tmp_path / f"2026-0{i}.wav").write_bytes(b"x")
    t._prune()
    assert sorted(p.name for p in tmp_path.glob("*.wav")) == ["2026-02.wav", "2026-03.wav"]
    assert t.base_url == "http://h:1"


def test_tts_refuses_to_start_without_its_tools(tmp_path, monkeypatch):
    monkeypatch.setattr(ms.shutil, "which", lambda t: None)
    with pytest.raises(RuntimeError):
        ms.TtsFiles(tmp_path, "http://h")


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
    assert names(sat) == ["RUN_END"] and calls["stt"] == 0 and calls["tts"] == []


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
