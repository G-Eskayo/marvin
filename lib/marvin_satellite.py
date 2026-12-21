"""marvin-satellite: press a Dot's button, talk, and MARVIN answers from the Dot (marvin #1810, part of #1808).

The Dot runs emOS plus EchoMuse's device program. EchoMuse's controller offers each Dot as an ESPHome
voice-assistant satellite (plaintext native API, one port per device from 16001). That is the seat Home
Assistant normally takes; MARVIN takes it instead, as an aioesphomeapi client:

    button press -> RUN start, 16 kHz mono audio over the API
    -> our endpointer decides when Gil stopped talking
    -> speech to text (whisper.cpp's server, local)
    -> MARVIN's voice endpoint (ADR 0075, POST /voice, source "dot")
    -> the reply as speech (`say` to a file; the Mini plays nothing itself)
    -> TTS_END carries the file's URL; the controller fetches it and the Dot speaks it.

Every failure is spoken, never silent: no speech, nothing understood, MARVIN unreachable, speech synthesis down.
If even the fallback speech can't be made, the run ends with an ERROR event, which the Dot shows on its ring.

The turn logic (Endpointer, answer, turn_events) is pure and tested without a network; Satellite wires it to
aioesphomeapi, and main() runs one satellite per Dot from ~/.claude/marvin-satellite.json.
"""
from __future__ import annotations

import array
import asyncio
import io
import json
import logging
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import wave
from dataclasses import dataclass, field
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Awaitable, Callable

log = logging.getLogger("marvin.satellite")

SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2  # 16-bit mono, what the controller sends over API audio

CONFIG_PATH = Path.home() / ".claude" / "marvin-satellite.json"
TTS_DIR = Path.home() / ".local" / "share" / "marvin-satellite" / "tts"
TTS_KEEP = 20  # reply files kept for replays and debugging; older ones are deleted

# What the Dot says when a step fails. Short, plain, and never blames Gil.
SAY = {
    "no_speech": "I didn't hear anything. Press the button and try again.",
    "not_understood": "Sorry, I didn't catch that. Try again.",
    "brain_down": "I can't reach MARVIN right now. Try again in a minute.",
    "brain_error": "Something went wrong on my side. Try again.",
}


# ── Endpointing ──────────────────────────────────────────────────────────────

@dataclass
class Endpointer:
    """Decides when Gil has finished talking, from 16-bit mono PCM chunks.

    The first `floor_ms` of audio sets the room's noise floor. Speech is audio louder than `speech_ratio` times
    the floor (and at least `min_speech_rms`). The turn ends after `silence_ms` of quiet that follows speech, after
    `max_ms` in all, or after `no_speech_ms` with no speech at all.
    """
    floor_ms: int = 300
    speech_ratio: float = 3.0
    min_speech_rms: float = 300.0
    silence_ms: int = 800
    max_ms: int = 12000
    no_speech_ms: int = 6000

    heard_ms: float = 0.0
    floor: float | None = None
    speech_started_ms: float | None = None
    last_speech_ms: float | None = None
    _floor_sum: float = 0.0
    _floor_n: int = 0
    _pending: bytes = b""

    @staticmethod
    def rms(pcm: bytes) -> float:
        if len(pcm) < 2:
            return 0.0
        samples = array.array("h", pcm[: len(pcm) - len(pcm) % 2])
        return math.sqrt(sum(s * s for s in samples) / len(samples))

    def feed(self, chunk: bytes) -> str:
        """Returns "listening", "speech" (speech just started), "done" or "no_speech"."""
        data = self._pending + chunk
        usable = len(data) - len(data) % 2
        self._pending = data[usable:]
        data = data[:usable]
        if not data:
            return self.state()
        ms = len(data) / SAMPLE_WIDTH / SAMPLE_RATE * 1000
        level = self.rms(data)
        started_now = False
        if self.heard_ms < self.floor_ms:
            self._floor_sum += level
            self._floor_n += 1
        else:
            if self.floor is None:
                self.floor = self._floor_sum / max(self._floor_n, 1)
            if level >= max(self.floor * self.speech_ratio, self.min_speech_rms):
                if self.speech_started_ms is None:
                    self.speech_started_ms = self.heard_ms
                    started_now = True
                self.last_speech_ms = self.heard_ms + ms
        self.heard_ms += ms
        state = self.state()
        return "speech" if started_now and state == "listening" else state

    def state(self) -> str:
        if self.speech_started_ms is not None:
            if self.heard_ms - (self.last_speech_ms or 0) >= self.silence_ms or self.heard_ms >= self.max_ms:
                return "done"
            return "listening"
        if self.heard_ms >= min(self.no_speech_ms, self.max_ms):
            return "no_speech"
        return "listening"


def wav_bytes(pcm: bytes, rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(SAMPLE_WIDTH)
        w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) - len(pcm) % 2])
    return buf.getvalue()


# ── One turn: audio in, spoken reply out ─────────────────────────────────────

class BrainUnreachable(Exception):
    """MARVIN's voice endpoint couldn't be reached at all."""


@dataclass
class Answer:
    heard: str          # what speech-to-text made of it ("" when nothing)
    speech: str         # what the Dot will say
    failure: str | None  # a SAY key when a step failed, else None
    url: str | None      # the spoken reply's URL, None when it couldn't be made
    timings: dict = field(default_factory=dict)


SttFn = Callable[[bytes], Awaitable[str]]   # 16 kHz mono WAV bytes -> text
AskFn = Callable[[str], Awaitable[str]]     # text -> reply to speak
TtsFn = Callable[[str], Awaitable[str]]     # text -> URL of the spoken reply


async def answer(pcm: bytes, *, heard_speech: bool, stt: SttFn, ask: AskFn, tts: TtsFn) -> Answer:
    """Turns one button-press of audio into a reply URL. Never raises: every failure becomes spoken words."""
    t0 = time.monotonic()
    timings: dict = {}
    heard, failure, speech = "", None, ""
    if not heard_speech:
        failure = "no_speech"
    else:
        try:
            heard = (await stt(wav_bytes(pcm))).strip()
        except Exception as err:  # noqa: BLE001 - any STT failure is "didn't catch that"
            log.warning("speech to text failed: %s", err)
            heard = ""
        timings["sttMs"] = round((time.monotonic() - t0) * 1000)
        if not _meaningful(heard):
            failure = "not_understood"
        else:
            try:
                speech = (await ask(heard)).strip()
                if not speech:
                    failure = "brain_error"
            except BrainUnreachable as err:
                log.warning("voice endpoint unreachable: %s", err)
                failure = "brain_down"
            except Exception as err:  # noqa: BLE001
                log.warning("voice endpoint failed: %s", err)
                failure = "brain_error"
            timings["askMs"] = round((time.monotonic() - t0) * 1000) - timings["sttMs"]
    if failure:
        speech = SAY[failure]
    url = None
    try:
        url = await tts(speech)
    except Exception as err:  # noqa: BLE001
        log.error("text to speech failed: %s", err)
    timings["totalMs"] = round((time.monotonic() - t0) * 1000)
    return Answer(heard=heard, speech=speech, failure=failure, url=url, timings=timings)


# whisper marks non-speech with bracketed tags like "[BLANK_AUDIO]" or "(wind blowing)".
def _meaningful(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if (stripped[0], stripped[-1]) in {("[", "]"), ("(", ")"), ("*", "*")}:
        return False
    return any(ch.isalnum() for ch in stripped)


def turn_events(ans: Answer) -> list[tuple[str, dict]]:
    """The ESPHome voice-assistant events that report a finished turn to the controller, in order.

    RUN_START, STT_START and STT_VAD_* are sent live as the turn happens; these come after the audio.
    """
    events: list[tuple[str, dict]] = [("STT_END", {"text": ans.heard})]
    if ans.url is None:
        events.append(("ERROR", {"code": "tts-failed", "message": "MARVIN couldn't make its reply into speech"}))
        events.append(("RUN_END", {}))
        return events
    events += [
        ("INTENT_START", {}),
        ("INTENT_END", {}),
        ("TTS_START", {"text": ans.speech}),
        ("TTS_END", {"url": ans.url}),
        ("RUN_END", {}),
    ]
    return events


# ── The real STT, brain and TTS ──────────────────────────────────────────────

def _multipart(fields: dict[str, str], file_field: str, filename: str, data: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
        f"Content-Type: audio/wav\r\n\r\n".encode() + data + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def whisper_stt(server_url: str, timeout: float = 20.0) -> SttFn:
    """Speech to text through whisper.cpp's whisper-server (kept warm, so a turn doesn't pay the model load)."""
    async def stt(wav: bytes) -> str:
        body, ctype = _multipart({"response_format": "json", "temperature": "0"}, "file", "turn.wav", wav)
        req = urllib.request.Request(server_url.rstrip("/") + "/inference", data=body,
                                     headers={"Content-Type": ctype}, method="POST")
        raw = await asyncio.to_thread(lambda: urllib.request.urlopen(req, timeout=timeout).read())
        return json.loads(raw).get("text", "")
    return stt


def voice_endpoint(url: str, source: str = "dot", timeout: float = 30.0,
                   on_timers: Callable[[list[dict]], None] | None = None) -> AskFn:
    """MARVIN's voice endpoint (ADR 0075). Returns the speech to say; error replies carry their own speech.
    A turn that touched the timers also carries the device's whole list, which goes to `on_timers`."""
    async def ask(text: str) -> str:
        payload = json.dumps({"text": text, "source": source}).encode()
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"},
                                     method="POST")

        def call() -> dict:
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read())
            except urllib.error.HTTPError as err:  # 4xx/5xx still carry a spoken line
                try:
                    return json.loads(err.read())
                except ValueError:
                    raise RuntimeError(f"voice endpoint HTTP {err.code}") from err
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as err:
                raise BrainUnreachable(str(err)) from err

        body = await asyncio.to_thread(call)
        if body.get("ok"):
            data = body.get("data") or {}
            if on_timers and isinstance(data.get("timers"), list):
                on_timers(data["timers"])
            return data.get("speech", "")
        if body.get("speech"):
            return body["speech"]
        raise RuntimeError(body.get("error") or "voice endpoint refused the turn")
    return ask


# ── Timers ───────────────────────────────────────────────────────────────────

class TimerClock:
    """Counts down one Dot's timers and tells the Dot when each ends (marvin #1816). The voice endpoint remembers
    them; the Dot's controller makes the sound and handles stopping it (button, or the wake word and any word).

    `send(event, timer)` reports STARTED, CANCELLED or FINISHED to the Dot, or raises if it isn't connected.
    `rang(id)` tells the endpoint to forget one. A timer that ends while the Dot is away rings when it's back.
    """

    def __init__(self, send: Callable[[str, dict], None], rang: Callable[[str], Awaitable[None]],
                 now: Callable[[], float] = time.time):
        self.send, self.rang, self.now = send, rang, now
        self.connected = asyncio.Event()
        self._tasks: dict[str, asyncio.Task] = {}
        self._done: set[str] = set()   # rung already, in case the endpoint missed being told

    def update(self, timers: list[dict]) -> None:
        """Takes the device's whole list: starts what is new and drops what is gone."""
        want = {t["id"]: t for t in timers}
        for gone in [i for i in self._tasks if i not in want]:
            self._tasks.pop(gone).cancel()
            self._try_send("CANCELLED", {"id": gone, "seconds": 0, "endsAt": 0})
        for tid, t in want.items():
            if tid not in self._tasks and tid not in self._done:
                self._tasks[tid] = asyncio.get_running_loop().create_task(self._count(t))
                self._try_send("STARTED", t)

    def _try_send(self, event: str, timer: dict) -> None:
        try:
            self.send(event, timer)
        except Exception as err:  # noqa: BLE001 - only the ring itself matters; the countdown goes on
            log.debug("timer %s not reported: %s", event, err)

    async def _count(self, t: dict) -> None:
        # In short steps against the wall clock, so a Mac that slept rings on waking instead of late by the nap.
        while (left := t["endsAt"] / 1000 - self.now()) > 0:
            await asyncio.sleep(min(left, 30))
        while True:
            await self.connected.wait()
            try:
                self.send("FINISHED", t)
                break
            except Exception as err:  # noqa: BLE001 - the link dropped under us: ring when it's back
                log.warning("timer couldn't ring yet: %s", err)
                await asyncio.sleep(1)
        log.info("timer rang: %s s %s", t["seconds"], t.get("name") or "")
        self._done.add(t["id"])
        self._tasks.pop(t["id"], None)
        try:
            await self.rang(t["id"])
        except Exception as err:  # noqa: BLE001 - it rang; the endpoint drops it by itself in ten minutes
            log.warning("couldn't tell the voice endpoint a timer rang: %s", err)


def timer_calls(voice_url: str, source: str, timeout: float = 5.0):
    """(fetch, rang) against the voice endpoint's /voice/timers."""
    base = voice_url.rstrip("/") + "/timers"

    async def fetch() -> list[dict]:
        url = f"{base}?source={urllib.parse.quote(source)}"
        raw = await asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=timeout).read())
        return json.loads(raw)["data"]["timers"]

    async def rang(timer_id: str) -> None:
        req = urllib.request.Request(base + "/rang", data=json.dumps({"source": source, "id": timer_id}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        await asyncio.to_thread(lambda: urllib.request.urlopen(req, timeout=timeout).read())

    return fetch, rang


async def restore_timers(clock: TimerClock, fetch: Callable[[], Awaitable[list[dict]]], tries: int = 30) -> bool:
    """After a restart, picks the running timers back up. The voice endpoint may still be starting, so it retries."""
    for i in range(tries):
        try:
            clock.update(await fetch())
            return True
        except Exception as err:  # noqa: BLE001
            log.info("timers not read yet: %s", err)
            await asyncio.sleep(min(2.0 * 2 ** i, 30.0))
    log.error("could not read the timers from the voice endpoint; any set before the restart won't ring")
    return False


class TtsFiles:
    """Text to speech with macOS `say`, written as WAV files and served over HTTP for the controller to fetch.

    Nothing plays on the Mini: `say -o` only writes the file (the audio rule, feedback-mic-work-on-the-laptop).
    """

    def __init__(self, directory: Path, base_url: str, voice: str | None = None, keep: int = TTS_KEEP):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.base_url = base_url.rstrip("/")
        self.voice = voice
        self.keep = keep
        for tool in ("say", "ffmpeg"):
            if not shutil.which(tool):
                raise RuntimeError(f"{tool} not found on PATH")

    async def __call__(self, text: str) -> str:
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:8]}.wav"
        out = self.dir / name
        await asyncio.to_thread(self._render, text, out)
        self._prune()
        return f"{self.base_url}/{name}"

    def _render(self, text: str, out: Path) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            aiff = Path(tmp) / "say.aiff"
            cmd = ["say", "-o", str(aiff)] + (["-v", self.voice] if self.voice else []) + ["--", text]
            subprocess.run(cmd, check=True, capture_output=True, timeout=30)
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(aiff), "-ac", "1", "-ar", "48000",
                            str(out)], check=True, capture_output=True, timeout=30)

    def _prune(self) -> None:
        files = sorted(self.dir.glob("*.wav"))
        for old in files[: max(0, len(files) - self.keep)]:
            old.unlink(missing_ok=True)


def serve_directory(directory: Path, host: str, port: int) -> ThreadingHTTPServer:
    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, fmt, *args):  # noqa: D401 - keep the satellite's log readable
            log.debug("tts http: " + fmt, *args)

    server = ThreadingHTTPServer((host, port), partial(Quiet, directory=str(directory)))
    threading.Thread(target=server.serve_forever, name="tts-http", daemon=True).start()
    return server


# ── The satellite: one Dot, through the EchoMuse controller's ESPHome port ──

class Satellite:
    """Holds the Home Assistant seat on one Dot's ESPHome port and runs each button-press turn."""

    def __init__(self, name: str, host: str, port: int, *, stt: SttFn, ask: AskFn, tts: TtsFn,
                 endpointer: Callable[[], Endpointer] = Endpointer, wake_word: bool = True,
                 timers: TimerClock | None = None):
        self.name, self.host, self.port = name, host, port
        self.wake_word = wake_word  # False = button only: wake-word turns are declined at once
        self.stt, self.ask, self.tts = stt, ask, tts
        self.new_endpointer = endpointer
        self.timers = timers
        self.client = None
        self._turn: dict | None = None

    def _send(self, event: str, data: dict) -> None:
        from aioesphomeapi import VoiceAssistantEventType as ET
        log.debug("[%s] -> %s %s", self.name, event, data)
        self.client.send_voice_assistant_event(getattr(ET, "VOICE_ASSISTANT_" + event), data)

    def send_timer(self, event: str, timer: dict) -> None:
        from aioesphomeapi import VoiceAssistantTimerEventType as TT
        left = max(0, round(timer["endsAt"] / 1000 - time.time()))
        self.client.send_voice_assistant_timer_event(
            getattr(TT, "VOICE_ASSISTANT_TIMER_" + event), timer["id"], timer.get("name"), int(timer["seconds"]),
            left, event == "STARTED")

    async def handle_start(self, conversation_id, flags, audio_settings, wake_word_phrase, *rest):
        # The controller names the wake word that fired, and sends none for a button press.
        trigger = f"wake word {wake_word_phrase!r}" if wake_word_phrase else "button"
        if wake_word_phrase and not self.wake_word:
            # RUN_END with no RUN_START is how the controller knows a run was declined: it frees the mic at once.
            log.info("[%s] declined a %s turn (button only)", self.name, trigger)
            self._turn = None
            self._send("RUN_END", {})
            return None
        log.info("[%s] turn started (%s)", self.name, trigger)
        self._turn = {"pcm": bytearray(), "ep": self.new_endpointer(), "closed": False, "t0": time.monotonic()}
        self._send("RUN_START", {})
        self._send("STT_START", {})
        return 0  # 0 = send the audio over the API connection, not UDP

    async def handle_audio(self, data: bytes, *rest) -> None:
        turn = self._turn
        if not turn or turn["closed"]:
            return
        turn["pcm"] += data
        state = turn["ep"].feed(data)
        if state == "speech":
            self._send("STT_VAD_START", {})
        elif state in ("done", "no_speech"):
            await self._finish(turn)

    async def handle_stop(self, abort: bool) -> None:
        turn = self._turn
        if not turn or turn["closed"]:
            return
        if abort:
            turn["closed"] = True
            log.info("[%s] turn aborted by the device", self.name)
            self._send("RUN_END", {})
            return
        await self._finish(turn)

    async def _finish(self, turn: dict) -> None:
        if turn["closed"]:
            return
        turn["closed"] = True
        self._send("STT_VAD_END", {})
        heard_speech = turn["ep"].speech_started_ms is not None
        ans = await answer(bytes(turn["pcm"]), heard_speech=heard_speech, stt=self.stt, ask=self.ask, tts=self.tts)
        ans.timings["turnMs"] = round((time.monotonic() - turn["t0"]) * 1000)
        log.info("[%s] heard %r -> %r (%s) %s", self.name, ans.heard, ans.speech, ans.failure or "ok", ans.timings)
        for event, data in turn_events(ans):
            self._send(event, data)

    async def run(self) -> None:
        """Connects, subscribes, and reconnects with backoff for as long as the process runs."""
        from aioesphomeapi import APIClient
        delay = 1.0
        while True:
            self.client = APIClient(self.host, self.port, password=None, client_info="marvin-satellite")
            disconnected = asyncio.Event()
            try:
                await self.client.connect(on_stop=lambda expected: _set(disconnected), login=True)
                info = await self.client.device_info()
                self.client.subscribe_voice_assistant(handle_start=self.handle_start, handle_stop=self.handle_stop,
                                                      handle_audio=self.handle_audio)
                log.info("[%s] connected to %s (%s:%d)", self.name, info.name, self.host, self.port)
                delay = 1.0
                if self.timers:
                    self.timers.connected.set()
                await disconnected.wait()
                log.warning("[%s] disconnected", self.name)
            except Exception as err:  # noqa: BLE001 - keep the seat: retry whatever failed
                log.warning("[%s] connect failed: %s (retrying in %.0fs)", self.name, err, delay)
            finally:
                if self.timers:
                    self.timers.connected.clear()
                try:
                    await self.client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60.0)


async def _set(event: asyncio.Event) -> None:
    event.set()


# ── Entry point ──────────────────────────────────────────────────────────────

DEFAULTS = {
    "controller_host": "127.0.0.1",
    "devices": [{"name": "MARVIN", "port": 16001}],
    "whisper_url": "http://127.0.0.1:8091",
    "voice_url": "http://127.0.0.1:7881/voice",
    "source": "dot",
    "tts_bind": "0.0.0.0",
    "tts_port": 8094,
    # Where the controller fetches replies from. It runs in Docker Desktop, which reaches the Mac this way.
    "tts_base_url": "http://host.docker.internal:8094",
    "tts_voice": None,
    # Wake-word turns ("Hey Jarvis" today, "MARVIN" later, #1808). False = the action button only.
    "wake_word": True,
}


def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text()))
    return cfg


async def amain(cfg: dict) -> None:
    TTS_DIR.mkdir(parents=True, exist_ok=True)
    serve_directory(TTS_DIR, cfg["tts_bind"], int(cfg["tts_port"]))
    tts = TtsFiles(TTS_DIR, cfg["tts_base_url"], voice=cfg.get("tts_voice"))
    stt = whisper_stt(cfg["whisper_url"])
    jobs = []
    for d in cfg["devices"]:
        # Each Dot can name its own `source`, so a timer rings on the one that was asked.
        source = d.get("source", cfg["source"])
        fetch, rang = timer_calls(cfg["voice_url"], source)
        clock = TimerClock(lambda event, timer: None, rang)
        sat = Satellite(d["name"], cfg["controller_host"], int(d["port"]), stt=stt, tts=tts, timers=clock,
                        ask=voice_endpoint(cfg["voice_url"], source=source, on_timers=clock.update),
                        wake_word=bool(d.get("wake_word", cfg["wake_word"])))
        clock.send = sat.send_timer
        jobs += [sat.run(), restore_timers(clock, fetch)]
    await asyncio.gather(*jobs)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=os.environ.get("MARVIN_SATELLITE_LOG", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = load_config()
    log.info("marvin-satellite starting: %d device(s), voice endpoint %s", len(cfg["devices"]), cfg["voice_url"])
    try:
        asyncio.run(amain(cfg))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
