"""marvin-satellite: press a Dot's button, talk, and MARVIN answers from the Dot (marvin #1810, part of #1808).

The Dot runs emOS plus EchoMuse's device program. EchoMuse's controller offers each Dot as an ESPHome
voice-assistant satellite (plaintext native API, one port per device from 16001). That is the seat Home
Assistant normally takes; MARVIN takes it instead, as an aioesphomeapi client:

    button press -> RUN start, 16 kHz mono audio over the API
    -> our endpointer decides when Gil stopped talking
    -> speech to text (whisper.cpp's server, local)
    -> MARVIN's voice endpoint (ADR 0075, POST /voice, source "dot")
    -> each sentence as speech (lib/marvin_voice_out.py, or macOS `say` if that's down; the Mini plays nothing itself)
    -> TTS_END goes out with the first sentence. Its URL stays open and fills as the rest is written.

Every failure is spoken, never silent: no speech, nothing understood, MARVIN unreachable, speech synthesis down.
If even the fallback speech can't be made, the run ends with an ERROR event, which the Dot shows on its ring.

The turn logic (Endpointer, speak_turn) is pure and tested without a network; Satellite wires it to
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
import re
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import listen_judge  # noqa: E402
import live_words  # noqa: E402
import mac_mic  # noqa: E402
import marvin_talk  # noqa: E402
import room_scenes  # noqa: E402

log = logging.getLogger("marvin.satellite")

SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2  # 16-bit mono, what the controller sends over API audio

CONFIG_PATH = Path.home() / ".claude" / "marvin-satellite.json"
OUT_RATE = 48000  # what the Dot plays, so the controller passes it straight through
REPLIES_KEPT = 8  # spoken replies held in memory; the controller fetches one within a second
DRAFT_QUIET_MS = 300  # after this much quiet, transcribe what there is and see whether it's already a whole question
DRAFT_LIMIT_MS = 1600  # how long a turn is held open for that transcription, when it's slow

# How long a pause may last before the turn ends, by whether the line sounds finished. Talking to a chat is thinking
# out loud, and its answer takes seconds anyway, so there it waits longer after every line. The Dot also ends a turn by
# itself after its "Silence gate" (0.9 s unless raised in the controller, 2 s at most): a longer wait needs it raised.
WAIT_MS = {"finished": 800, "unfinished": 2000}
TALK_WAIT_MS = {"finished": 1800, "unfinished": 3000}
TALK_MAX_MS = 60000
LIVE_STEP_MS = 600     # live words: how much new sound is worth another reading
LIVE_PAUSE_MS = 600    # quiet this long settles the words before it
HOLD_TONGUE_S = 60     # how long the Dot waits to speak while the owner dictates; after that the line is dropped
MIC_CHECK_S = 0.5
HUSH_CHECK_S = 0.1     # while it speaks: how soon it goes silent once the owner presses the voice button
SPEAKER_KEY = 1        # the Dot's speaker, as the controller numbers it
STILL_LISTENING = 2    # in talk mode, how many times the mic reopens when a question gets no answer (5 s each time)

# What the Dot says when a step fails. Short, plain, and never blames Gil.
SAY = {
    "no_speech": "I didn't hear anything. Press the button and try again.",
    "not_understood": "Sorry, I didn't catch that. Try again.",
    "brain_down": "I can't reach MARVIN right now. Try again in a minute.",
    "brain_error": "Something went wrong on my side. Try again.",
}


# ── Endpointing ──────────────────────────────────────────────────────────────

# Words a line doesn't end on. The second set can end a question ("what is it for?") or a short statement, so they only
# count without a question mark. Particles ("turn it on") are left out: waiting on those would slow plain commands.
_NEVER_LAST = frozenset("and but or because if the a an my your our their um uh er hmm".split())
_RARELY_LAST = frozenset("to of for with from than so which when while about".split())
# "Why the chat has been?": a question that never got to its verb. "Where have you been?" is whole.
_OPEN_QUESTION = re.compile(r"\b(?:why|how|what|when|where|who|if) (?:the|a|an|my|your|this|that|it|he|she|they|we|you|i)\b.*\b(?:has|have|had|been|being)$")
_OPEN_TAIL = re.compile(r"\b(we|i|you|they|it|he|she) (could|should|would|can|might|want|need)$")


def sounds_unfinished(text: str) -> bool:
    """Whether a line stops mid-thought. Speech recognition often puts a full stop on a fragment, so the last words
    decide; a trailing comma, dash or "..." does too."""
    line = text.strip().lower()
    words = re.findall(r"[a-z']+", line)
    if not words:
        return False
    if re.search(r"(,|\.\.\.|…|-|–|—)$", line) or words[-1] in _NEVER_LAST:
        return True
    if line.endswith("?"):
        return bool(_OPEN_QUESTION.search(" ".join(words)))
    return words[-1] in _RARELY_LAST or bool(_OPEN_TAIL.search(" ".join(words)))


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

    @property
    def quiet_ms(self) -> float:
        """How long it has been quiet since the last speech; 0 before any."""
        return 0.0 if self.last_speech_ms is None else self.heard_ms - self.last_speech_ms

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
    speech: str         # what the Dot was given to say
    failure: str | None  # a SAY key when a step failed, else None
    spoke: bool         # False when not one sentence could be made into sound
    timings: dict = field(default_factory=dict)


SttFn = Callable[[bytes], Awaitable[str]]        # 16 kHz mono WAV bytes -> text
AskFn = Callable[[str], AsyncIterator[str]]      # text -> the reply, a sentence at a time
SayFn = Callable[[str], AsyncIterator[bytes]]    # a sentence -> 48 kHz mono 16-bit PCM, as it is made

SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z])")


async def speak_turn(pcm: bytes, *, heard_speech: bool, stt: SttFn, ask: AskFn, say: SayFn,
                     out: Callable[[str, str, bytes], None], heard: str | None = None) -> Answer:
    """One turn: audio in, sentences of speech to `out(heard, sentence, pcm)` as each is ready. Never raises: every failure
    becomes spoken words. `heard` is the text when the audio was transcribed already."""
    t0 = time.monotonic()
    since = lambda: round((time.monotonic() - t0) * 1000)  # noqa: E731
    timings: dict = {}
    said: list[str] = []
    spoke = False
    failure = None

    async def speak(text: str) -> None:
        nonlocal spoke
        for sentence in SENTENCE_END.split(text.strip()):
            if not sentence:
                continue
            said.append(sentence)
            try:
                async for sound in say(sentence):
                    timings.setdefault("firstSoundMs", since())
                    spoke = True
                    out(heard, sentence, sound)
            except Exception as err:  # noqa: BLE001 - lose a sentence, not the reply
                log.error("text to speech failed: %s", err)

    if not heard_speech:
        heard, failure = "", "no_speech"
    else:
        if heard is None:
            try:
                heard = await stt(wav_bytes(pcm))
            except Exception as err:  # noqa: BLE001 - any STT failure is "didn't catch that"
                log.warning("speech to text failed: %s", err)
                heard = ""
        heard = heard.strip()
        timings["sttMs"] = since()
        if not _meaningful(heard):
            failure = "not_understood"
        else:
            try:
                async for text in ask(heard):
                    if text.strip():
                        timings.setdefault("firstWordsMs", since())
                        await speak(text)
                if not said:
                    failure = "brain_error"
            except BrainUnreachable as err:
                log.warning("voice endpoint unreachable: %s", err)
                failure = "brain_down"
            except Exception as err:  # noqa: BLE001
                log.warning("voice endpoint failed: %s", err)
                failure = "brain_error"
    if failure:
        await speak(SAY[failure])
    timings["totalMs"] = since()
    return Answer(heard=heard, speech=" ".join(said), failure=failure, spoke=spoke, timings=timings)


# whisper marks non-speech with bracketed tags like "[BLANK_AUDIO]" or "(wind blowing)".
def _meaningful(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    if (stripped[0], stripped[-1]) in {("[", "]"), ("(", ")"), ("*", "*")}:
        return False
    return any(ch.isalnum() for ch in stripped)


def opening_events(heard: str, first_sentence: str, url: str) -> list[tuple[str, dict]]:
    """Sent with the first sentence: TTS_END is what makes the controller fetch the URL, which is still filling.
    RUN_START, STT_START and STT_VAD_* went out live as the turn happened; RUN_END follows the last sentence."""
    return [("STT_END", {"text": ""}), ("INTENT_START", {}), ("INTENT_END", {}),   # no words: the controller stores them
            ("TTS_START", {"text": ""}), ("TTS_END", {"url": url})]


def silent_events(heard: str) -> list[tuple[str, dict]]:
    """Not one sentence could be spoken: the Dot shows an error on its ring."""
    return [("STT_END", {"text": ""}),
            ("ERROR", {"code": "tts-failed", "message": "MARVIN couldn't make its reply into speech"})]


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
        # It starts a new line wherever its own timing segments end, often mid-sentence; those aren't the speaker's.
        return " ".join(json.loads(raw).get("text", "").split())
    return stt


def voice_endpoint(url: str, source: str = "dot", timeout: float = 60.0,
                   on_timers: Callable[[list[dict]], None] | None = None) -> AskFn:
    """MARVIN's voice endpoint (ADR 0075), streamed: yields each sentence as it is written. Error replies carry their
    own speech. A turn that touched the timers also carries the device's whole list, which goes to `on_timers`."""
    async def ask(text: str) -> AsyncIterator[str]:
        payload = json.dumps({"text": text, "source": source, "stream": True}).encode()
        req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"},
                                     method="POST")
        loop = asyncio.get_running_loop()
        lines: asyncio.Queue = asyncio.Queue()

        def read() -> None:
            put = lambda item: loop.call_soon_threadsafe(lines.put_nowait, item)  # noqa: E731
            try:
                try:
                    with urllib.request.urlopen(req, timeout=timeout) as resp:
                        for line in resp:
                            if line.strip():
                                put(json.loads(line))
                except urllib.error.HTTPError as err:  # 4xx/5xx still carry a spoken line
                    try:
                        put(json.loads(err.read()))
                    except ValueError:
                        put(RuntimeError(f"voice endpoint HTTP {err.code}"))
                except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as err:
                    put(BrainUnreachable(str(err)))
                except ValueError as err:
                    put(RuntimeError(f"voice endpoint sent something that isn't JSON: {err}"))
            finally:
                put(None)

        reading = loop.run_in_executor(None, read)
        while (item := await lines.get()) is not None:
            if isinstance(item, Exception):
                raise item
            if item.get("type") == "sentence":
                yield item.get("text", "")
            elif item.get("type") == "done":
                if on_timers and isinstance(item.get("timers"), list):
                    on_timers(item["timers"])
            elif "ok" in item:   # a refusal: one JSON object, not a stream
                if not item.get("speech"):
                    raise RuntimeError(item.get("error") or "voice endpoint refused the turn")
                yield item["speech"]
        await reading
    return ask


def whole_question(voice_url: str, source: str, timeout: float = 1.0, finished: bool = False) -> Callable[[str], Awaitable[bool]]:
    """Asks the endpoint whether a half-heard question is already one it can answer at once. False when in doubt."""
    async def ready(text: str) -> bool:
        req = urllib.request.Request(voice_url.rstrip("/") + "/ready", method="POST",
                                     data=json.dumps({"text": text, "source": source, **({"finished": True} if finished else {})}).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            raw = await asyncio.to_thread(lambda: urllib.request.urlopen(req, timeout=timeout).read())
            return json.loads(raw)["data"]["ready"] is True
        except Exception as err:  # noqa: BLE001 - then the turn just waits out the usual silence
            log.debug("ready check failed: %s", err)
            return False
    return ready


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


def _mac_say(text: str, voice: str | None) -> bytes:
    """macOS `say`, to memory. Nothing plays on the Mini (the audio rule, feedback-mic-work-on-the-laptop)."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "say.wav"
        subprocess.run(["say", f"--data-format=LEI16@{OUT_RATE}", "-o", str(path), *(["-v", voice] if voice else []),
                        "--", text], check=True, capture_output=True, timeout=30)
        with wave.open(str(path)) as w:
            return w.readframes(w.getnframes())


class Voice:
    """Text to sound: MARVIN's own voice (lib/marvin_voice_out.py), or the Mac's if that isn't answering.
    Remembers recent lines, so "Timer set for 5 minutes." is made once."""

    def __init__(self, url: str | None, mac_voice: str | None = None, keep: int = 64,
                 fallback: Callable[[str, str | None], bytes] = _mac_say):
        self.url, self.mac_voice, self.keep, self.fallback = url, mac_voice, keep, fallback
        self._made: dict[str, bytes] = {}

    async def __call__(self, text: str) -> AsyncIterator[bytes]:
        if text in self._made:
            yield self._made[text]
            return
        if self.url:
            made: list[bytes] = []
            loop, got = asyncio.get_running_loop(), asyncio.Queue()
            put = lambda item: loop.call_soon_threadsafe(got.put_nowait, item)  # noqa: E731
            loop.run_in_executor(None, self._own, text, put)
            while isinstance(item := await got.get(), bytes):
                made.append(item)
                yield item
            if item is None and made:
                if len(text) <= 80:
                    self._made[text] = b"".join(made)
                    while len(self._made) > self.keep:
                        self._made.pop(next(iter(self._made)))
                return
            if made:   # cut off partway: starting over in another voice would be worse than a short line
                log.warning("own voice stopped mid-line: %s", item)
                return
            log.warning("own voice unavailable, using the Mac's: %s", item)
        yield await asyncio.to_thread(self.fallback, text, self.mac_voice)

    def _own(self, text: str, put: Callable[[bytes | Exception | None], None]) -> None:
        """Whole samples as they arrive, then None, or the error."""
        req = urllib.request.Request(self.url, data=json.dumps({"text": text}).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                odd = b""
                while part := resp.read1(65536):
                    part = odd + part
                    cut = len(part) & ~1
                    odd = part[cut:]
                    if cut:
                        put(part[:cut])
            put(None)
        except Exception as err:  # noqa: BLE001
            put(err)


class Reply:
    """A spoken reply that can be fetched while it is still being made."""

    def __init__(self):
        self.id = uuid.uuid4().hex
        self._chunks: list[bytes] = []
        self._ended = False
        self._more = threading.Condition()

    def add(self, sound: bytes) -> None:
        with self._more:
            self._chunks.append(sound)
            self._more.notify_all()

    def end(self) -> None:
        with self._more:
            self._ended = True
            self._more.notify_all()

    def read(self, patience_s: float = 120.0):
        """Every chunk from the start, waiting for the next until the end."""
        i = 0
        while True:
            with self._more:
                if not self._more.wait_for(lambda: len(self._chunks) > i or self._ended, patience_s):
                    return
                if len(self._chunks) <= i:
                    return
                chunk = self._chunks[i]
            i += 1
            yield chunk


# A WAV of unknown length: both sizes are the placeholder a streaming encoder writes.
WAV_OPEN = (b"RIFF\xff\xff\xff\xffWAVEfmt " + (16).to_bytes(4, "little") + (1).to_bytes(2, "little")
            + (1).to_bytes(2, "little") + OUT_RATE.to_bytes(4, "little") + (OUT_RATE * 2).to_bytes(4, "little")
            + (2).to_bytes(2, "little") + (16).to_bytes(2, "little") + b"data\xff\xff\xff\xff")


class Replies:
    """Serves replies to the controller at <base_url>/<id>.wav."""

    def __init__(self, host: str, port: int, base_url: str):
        self.base_url = base_url.rstrip("/")
        self._kept: dict[str, Reply] = {}
        kept = self._kept

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                reply = kept.get(self.path.strip("/").removesuffix(".wav"))
                if not reply:
                    return self.send_error(404)
                self.send_response(200)   # no length: the end of the reply is the end of the connection (HTTP/1.0)
                self.send_header("Content-Type", "audio/wav")
                self.end_headers()
                try:
                    self.wfile.write(WAV_OPEN)
                    for chunk in reply.read():
                        self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionResetError):
                    pass   # interrupted: the controller stopped listening

            def log_message(self, fmt, *args):
                log.debug("replies: " + fmt, *args)

        self.server = ThreadingHTTPServer((host, port), H)
        threading.Thread(target=self.server.serve_forever, name="replies", daemon=True).start()

    def new(self) -> Reply:
        reply = Reply()
        self._kept[reply.id] = reply
        while len(self._kept) > REPLIES_KEPT:
            self._kept.pop(next(iter(self._kept)))
        return reply

    def url(self, reply: Reply) -> str:
        return f"{self.base_url}/{reply.id}.wav"


# ── The satellite: one Dot, through the EchoMuse controller's ESPHome port ──

class Satellite:
    """Holds the Home Assistant seat on one Dot's ESPHome port and runs each button-press turn."""

    def __init__(self, name: str, host: str, port: int, *, stt: SttFn, ask: AskFn, say: SayFn, replies: Replies,
                 endpointer: Callable[[], Endpointer] = Endpointer, wake_word: bool = True,
                 timers: TimerClock | None = None,
                 ready: Callable[[str], Awaitable[bool]] | None = None,
                 judge: Callable[[str, str], Awaitable[tuple[str, str]]] | None = None,
                 open_strip: Callable[[int, str | None], bool] = live_words.open_strip,
                 mac_mic_in_use: Callable[[], bool] = mac_mic.in_use):
        self.mac_mic_in_use = mac_mic_in_use   # the owner is dictating, or on a call: not the time to speak up
        self._hushed = False
        self.open_strip = open_strip
        self.judge = judge                # says if a line was meant for MARVIN; None = no follow-ups without the wake word
        self._said = ""                   # MARVIN's last reply, which a follow-up is judged against
        self._followup_until = 0.0        # a turn that starts before this is one nobody asked for: judge it first
        self.name, self.host, self.port = name, host, port
        self.wake_word = wake_word  # False = button only: wake-word turns are declined at once
        self.stt, self.ask, self.say, self.replies, self.ready = stt, ask, say, replies, ready
        self.new_endpointer = endpointer
        self.timers = timers
        self.client = None
        self.connected = False
        self._turn: dict | None = None
        self._speaking = asyncio.Lock()   # one announcement at a time, in order
        self._scene: dict | None = None   # a room recording asked for at the keyboard (lib/room_scenes.py)
        self.live = live_words.Live()     # the words being said, for the strip under the chat in talk mode
        self._again = 0                   # how many more times to listen for an answer to the last question
        self._listen_until = 0.0          # a turn that starts before this answers a question we asked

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
        answering = not wake_word_phrase and time.monotonic() < self._listen_until
        followup = not wake_word_phrase and not answering and time.monotonic() < self._followup_until
        self._listen_until = self._followup_until = 0.0
        ep = self.new_endpointer()
        waits = WAIT_MS
        if marvin_talk.current():
            waits, ep.max_ms = TALK_WAIT_MS, TALK_MAX_MS
        ep.silence_ms = waits["finished"]
        self._turn = {"waits": waits, "answering": answering, "followup": followup, "pcm": bytearray(), "ep": ep,
                      "closed": False, "t0": time.monotonic(), "draft": None, "draft_at": None}
        self._send("RUN_START", {})
        self._send("STT_START", {})
        if answering and not self._scene and await asyncio.to_thread(self.mac_mic_in_use):
            # They're answering by dictation instead. Listening here too would put the same words in the chat twice.
            log.info("[%s] not listening: a microphone on this Mac is in use", self.name)
            self._turn, self._again = None, 0
            self._send("RUN_END", {})
            return None
        if marvin_talk.current() and not (answering and self._scene):
            self._turn["live"] = {"words": live_words.Words(), "from": 0, "read": 0, "task": None}
            self.live.put("open")
            if not self.live.followers and (spot := marvin_talk.where()):
                asyncio.get_running_loop().run_in_executor(None, self.open_strip, *spot)
        if answering and self._scene and not self._scene["done"].is_set():
            self._turn["scene"] = self._scene
            self._send("STT_VAD_START", {})   # or the controller gives up on a quiet room after 5 s
        return 0  # 0 = send the audio over the API connection, not UDP

    async def handle_audio(self, data: bytes, *rest) -> None:
        turn = self._turn
        if not turn or turn["closed"]:
            return
        turn["pcm"] += data
        if turn.get("scene"):
            if len(turn["pcm"]) >= room_scenes.TAKE_S * SAMPLE_RATE * SAMPLE_WIDTH:
                self._end_scene(turn)
            return
        state = turn["ep"].feed(data)
        if turn.get("live") and state in ("speech", "listening"):
            self._show_live(turn)
        if state == "speech":
            self._send("STT_VAD_START", {})
        elif state in ("done", "no_speech"):
            ep = turn["ep"]
            reading = turn["draft"] and not turn["draft"].done() and turn["draft_at"] == ep.last_speech_ms
            if state == "done" and reading and ep.quiet_ms < DRAFT_LIMIT_MS and ep.heard_ms < ep.max_ms:
                return   # what was said is still being read; it may turn out to be half a thought
            await self._finish(turn)
        elif (turn["ep"].quiet_ms >= DRAFT_QUIET_MS and turn["draft_at"] != turn["ep"].last_speech_ms
              and (turn["draft"] is None or turn["draft"].done())):   # one at a time: a long line takes a second
            turn["draft_at"] = turn["ep"].last_speech_ms
            turn["draft"] = asyncio.create_task(self._draft(turn, bytes(turn["pcm"]), turn["draft_at"]))

    def _show_live(self, turn: dict) -> None:
        """Reads the newest words when there's enough new sound, one reading at a time."""
        live, ep = turn["live"], turn["ep"]
        if ep.speech_started_ms is None or (live["task"] and not live["task"].done()):
            return
        byte = SAMPLE_RATE * SAMPLE_WIDTH // 1000
        spoken = int(ep.last_speech_ms) * byte
        pause = ep.quiet_ms >= LIVE_PAUSE_MS
        if spoken > live["from"] and (pause or (spoken > live["read"] and len(turn["pcm"]) - live["read"] >= LIVE_STEP_MS * byte)):
            live["task"] = asyncio.create_task(self._read_live(turn, len(turn["pcm"]), pause))

    async def _read_live(self, turn: dict, upto: int, pause: bool) -> None:
        live = turn["live"]
        live["read"] = upto
        try:
            text = await self.stt(wav_bytes(bytes(turn["pcm"][live["from"]:upto])))
        except Exception as err:  # noqa: BLE001 - only the picture of the words suffers; the turn has its own reading
            log.debug("live words failed: %s", err)
            text = ""
        if pause:
            live["from"] = upto
        live["words"].hear(text if _meaningful(text) else "", pause)
        if not turn["closed"]:
            self.live.put("waiting" if pause else "open", live["words"].settled, live["words"].open)

    async def _listen_again(self) -> None:
        """Opens the mic once more after a question nobody has answered yet, without saying anything."""
        try:
            await self.announce("", listen=True, again=True)
        except Exception as err:  # noqa: BLE001 - then it has simply stopped listening
            log.warning("[%s] couldn't keep listening: %s", self.name, err)

    async def _draft(self, turn: dict, pcm: bytes, at: float) -> str | None:
        """Transcribes during the pause. A question that's already complete is answered now; otherwise the text is
        kept, so the full wait doesn't transcribe again. Speech after the pause makes the draft worthless."""
        try:
            text = await self.stt(wav_bytes(pcm))
        except Exception as err:  # noqa: BLE001 - the normal path tries again and reports it
            log.debug("draft transcription failed: %s", err)
            turn["ep"].silence_ms = turn["waits"]["finished"]
            return None
        turn["ep"].silence_ms = turn["waits"]["unfinished" if sounds_unfinished(text) else "finished"]
        still = lambda: not turn["closed"] and turn["ep"].last_speech_ms == at  # noqa: E731
        if self.ready and still() and await self.ready(text) and still():
            await self._finish(turn, heard=text)
        return text

    async def handle_stop(self, abort: bool) -> None:
        turn = self._turn
        if not turn or turn["closed"]:
            return
        if turn.get("scene"):
            return self._end_scene(turn)
        if abort:
            turn["closed"] = True
            log.info("[%s] turn aborted by the device", self.name)
            self._send("RUN_END", {})
            return
        await self._finish(turn)

    async def _finish(self, turn: dict, heard: str | None = None) -> None:
        if turn["closed"]:
            return
        turn["closed"] = True
        self._send("STT_VAD_END", {})
        ep = turn["ep"]
        if (turn["answering"] or turn["followup"]) and ep.speech_started_ms is None:
            if turn["answering"]:
                log.info("[%s] asked, and nobody answered", self.name)   # nobody pressed anything: end without a word
            self._send("RUN_END", {})
            if turn["answering"] and self._again > 0 and marvin_talk.current():
                self._again -= 1
                asyncio.create_task(self._listen_again())
            elif turn.get("live"):
                self.live.put("over", note="Stopped listening. Say \"Hey Jarvis\" to go on.")
            return
        early = heard is not None
        if not early and turn["draft"] and turn["draft_at"] == ep.last_speech_ms:
            heard = await turn["draft"]
        if turn["followup"]:
            heard = await self._meant_for_marvin(turn, heard)
            if heard is None:
                return
        if turn.get("live"):
            self.live.put("sending", turn["live"]["words"].settled, turn["live"]["words"].open)
        reply = self.replies.new()
        opened = False

        def out(text: str, sentence: str, sound: bytes) -> None:
            nonlocal opened
            reply.add(sound)
            if not opened:
                opened = True
                for event, data in opening_events(text, sentence, self.replies.url(reply)):
                    self._send(event, data)

        try:
            ans = await speak_turn(bytes(turn["pcm"]), heard_speech=ep.speech_started_ms is not None, stt=self.stt,
                                   ask=self.ask, say=self.say, out=out, heard=heard)
        finally:
            reply.end()
        if turn.get("live"):
            sent = ans.speech == marvin_talk.LINES["sent"]
            held = ans.speech in [marvin_talk.LINES[k] for k in marvin_talk.HOLDS]
            went = getattr(self.ask, "went", [])
            if went and not ans.failure and (len(went) > 1 or not (sent or held)):   # who got which part
                self.live.put("over", "  ".join(f"→ {who}: {words}" for who, words in went), note=ans.speech)
            else:
                self.live.put("missed" if ans.failure else "sent" if sent else "held" if held else "over", ans.heard,
                              note="" if ans.failure or sent or held else ans.speech)
        if not ans.spoke:
            for event, data in silent_events(ans.heard):
                self._send(event, data)
        elif not ans.failure and ans.speech.rstrip().endswith("?"):
            # MARVIN asked something: the controller opens the mic when the speech ends, with no wake word.
            self._listen_until = time.monotonic() + 90
            self._send("INTENT_END", {"continue_conversation": "1"})
        elif not ans.failure and self.judge and not marvin_talk.current():
            # Not in talk mode: there, speech goes to a chat that can change things, so it always takes the wake word.
            self._said, self._followup_until = ans.speech, time.monotonic() + 90
            self._send("INTENT_END", {"continue_conversation": "1"})
        self._send("RUN_END", {})
        ans.timings.update(quietMs=round(ep.quiet_ms), early=early, turnMs=round((time.monotonic() - turn["t0"]) * 1000))
        log.info("[%s] heard %d words, said %d (%s) %s", self.name, len(ans.heard.split()), len(ans.speech.split()),
                 ans.failure or "ok", ans.timings)   # never the words themselves
        log.debug("[%s] heard %r -> %r", self.name, ans.heard, ans.speech)

    async def _meant_for_marvin(self, turn: dict, heard: str | None) -> str | None:
        """The question to answer, or None: then the turn has ended without a word, and what was heard is gone."""
        try:
            if heard is None:
                heard = await self.stt(wav_bytes(bytes(turn["pcm"])))
            verdict, question = await self.judge(self._said, heard.strip()) if _meaningful(heard) else listen_judge.QUIET
        except Exception as err:  # noqa: BLE001 - never speak up because something broke
            log.warning("[%s] couldn't judge a follow-up: %s", self.name, err)
            verdict, question = listen_judge.QUIET
        log.info("[%s] follow-up: %s", self.name, verdict)
        if verdict == "answer":
            return question
        self._send("STT_END", {"text": ""})
        self._send("INTENT_START", {})
        if verdict == "unsure":
            # The ring lights as the mic reopens: "I heard something". "Yes, you" now answers what was just asked.
            self._followup_until = time.monotonic() + 30
        self._send("INTENT_END", {"continue_conversation": "1"} if verdict == "unsure" else {})
        self._send("RUN_END", {})
        return None

    def _end_scene(self, turn: dict) -> None:
        turn["closed"] = True
        self._send("STT_VAD_END", {})
        self._send("RUN_END", {})
        turn["scene"]["pcm"] = bytes(turn["pcm"])
        turn["scene"]["done"].set()

    async def record_scene(self, name: str) -> Path:
        """One take of the room, exactly as this Dot hears it. It says so first, and the ring is lit throughout."""
        if self._scene:
            raise RuntimeError("already recording")
        scene = self._scene = {"done": asyncio.Event(), "pcm": b""}
        try:
            if not await self.announce("Recording.", listen=True):
                raise RuntimeError("the Dot couldn't speak, so it didn't start")
            await asyncio.wait_for(scene["done"].wait(), room_scenes.TAKE_S + 15)
        except asyncio.TimeoutError:
            raise RuntimeError("the Dot's mic didn't open") from None
        finally:
            self._scene = None
            self._listen_until = 0.0
        if not scene["pcm"]:
            raise RuntimeError("the Dot heard nobody speak in the first 5 seconds")
        # A read scene this short lost its lines; a scene nobody reads (the TV) is whatever got through, however short.
        read = any(text for _, _, text in room_scenes.SCENES[name]["lines"])
        if read and len(scene["pcm"]) < 2 * SAMPLE_RATE * SAMPLE_WIDTH:
            raise RuntimeError("the recording stopped almost at once")
        path = room_scenes.save(name, scene["pcm"], SAMPLE_RATE)
        await self.announce("Got it.")
        return path

    async def _hush_for_dictation(self) -> None:
        """Silences the Dot the moment the owner starts dictating, so MARVIN's voice doesn't end up in their words."""
        while not await asyncio.to_thread(self.mac_mic_in_use):
            await asyncio.sleep(HUSH_CHECK_S)
        self._hushed = True
        self._mute(True)
        log.info("[%s] went silent: a microphone on this Mac is in use", self.name)

    def _mute(self, on: bool) -> None:
        """The controller remembers the volume and puts it back."""
        from aioesphomeapi import MediaPlayerCommand
        try:
            self.client.media_player_command(SPEAKER_KEY, command=MediaPlayerCommand.MUTE if on else MediaPlayerCommand.UNMUTE)
        except Exception as err:  # noqa: BLE001 - a Dot that dropped off; never let it break a turn
            log.warning("[%s] couldn't %s: %s", self.name, "go silent" if on else "turn the sound back on", err)

    async def _nobody_dictating(self, patience_s: float) -> bool:
        """Waits for the owner to let go of the voice button. False if they were still going after `patience_s`."""
        give_up = time.monotonic() + patience_s
        while await asyncio.to_thread(self.mac_mic_in_use):
            if time.monotonic() >= give_up:
                log.info("[%s] not spoken: a microphone on this Mac is in use", self.name)
                return False
            await asyncio.sleep(MIC_CHECK_S)
        return True

    async def announce(self, text: str, listen: bool = False, again: bool = False) -> bool:
        """Says something nobody asked the Dot for just now; with `listen`, opens the mic straight after."""
        async with self._speaking:
            if not await self._nobody_dictating(0 if again else HOLD_TONGUE_S):
                self._again = 0
                if marvin_talk.current():
                    self.live.put("over", note="Not said out loud: you were using a microphone on this Mac.")
                return False
            if not again:
                self._again = STILL_LISTENING if listen else 0
            reply = self.replies.new()
            if again:
                reply.add(b"\0\0" * (OUT_RATE // 10))   # a tenth of a second of nothing: the mic opens after a sound
            for sentence in SENTENCE_END.split(text) if text else []:
                async for sound in self.say(sentence):
                    reply.add(sound)
            reply.end()
            if listen:
                self._listen_until = time.monotonic() + 90   # the controller opens the mic when the speech ends
            hush = asyncio.create_task(self._hush_for_dictation())
            try:
                done = await self.client.send_voice_assistant_announcement_await_response(
                    self.replies.url(reply), 90.0, text, start_conversation=listen)
            finally:
                hush.cancel()
                await asyncio.gather(hush, return_exceptions=True)
                hushed, self._hushed = self._hushed, False
                if hushed:
                    self._mute(False)
            if hushed and marvin_talk.current():
                self.live.put("over", note="I stopped talking: you started using a microphone on this Mac.")
            if not done.success:
                self._listen_until = 0.0
            return bool(done.success)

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
                self.connected = True
                if self.timers:
                    self.timers.connected.set()
                await disconnected.wait()
                log.warning("[%s] disconnected", self.name)
            except Exception as err:  # noqa: BLE001 - keep the seat: retry whatever failed
                log.warning("[%s] connect failed: %s (retrying in %.0fs)", self.name, err, delay)
            finally:
                self.connected = False
                if self.timers:
                    self.timers.connected.clear()
                try:
                    await self.client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60.0)


def serve_talk(sat: Satellite, loop: asyncio.AbstractEventLoop, port: int, chat: Callable[[], str | None] = None):
    """POST /say {"text", "listen"} from the chat in talk mode (lib/marvin_talk.py). This machine only, and only while
    talk mode is on. JSON only, so a web page can't post here without the browser asking first (and being refused)."""
    chat = chat or marvin_talk.current

    class H(BaseHTTPRequestHandler):
        def _reply(self, status: int, body: dict) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            """GET /live: the words being said, one JSON line per change, while talk mode is on (lib/live_words.py)."""
            if self.path != "/live" or not self.headers.get(live_words.HEADER):
                return self._reply(404, {"ok": False, "why": "not found"})
            if not chat():
                return self._reply(409, {"ok": False, "why": "talk mode is off"})
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            feed = sat.live.follow()
            try:
                for now in feed:
                    if not chat():
                        return
                    self.wfile.write(json.dumps(now).encode() + b"\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass   # the strip closed
            finally:
                feed.close()

        def do_POST(self):
            if self.path == "/record" and self.headers.get("Content-Type") == "application/json":
                return self._record()
            if self.path != "/say" or self.headers.get("Content-Type") != "application/json":
                return self._reply(404, {"ok": False, "why": "not found"})
            try:
                req = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536)))
                text = marvin_talk.speakable(req["text"])
            except (ValueError, KeyError, TypeError):
                return self._reply(400, {"ok": False, "why": "bad request"})
            if not text:
                return self._reply(400, {"ok": False, "why": "nothing to say"})
            if not chat():
                return self._reply(409, {"ok": False, "why": "talk mode is off"})
            if not sat.connected:
                return self._reply(503, {"ok": False, "why": "the Dot isn't connected"})
            # Answered as soon as it's queued: the chat gets on with its work while the Dot speaks.
            asyncio.run_coroutine_threadsafe(sat.announce(text, req.get("listen") is True), loop).add_done_callback(
                lambda f: f.exception() and log.error("[%s] couldn't speak: %s", sat.name, f.exception()))
            self._reply(200, {"ok": True})

        def _record(self):
            try:
                name = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536)))["scene"]
            except (ValueError, KeyError, TypeError):
                name = None
            if not isinstance(name, str) or name not in room_scenes.SCENES:
                return self._reply(400, {"ok": False, "why": "no such scene"})
            if not sat.connected:
                return self._reply(503, {"ok": False, "why": "the Dot isn't connected"})
            try:
                path = asyncio.run_coroutine_threadsafe(sat.record_scene(name), loop).result(60)
            except Exception as err:  # noqa: BLE001 - the keyboard hears why
                return self._reply(500, {"ok": False, "why": str(err) or type(err).__name__})
            self._reply(200, {"ok": True, "path": str(path)})

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=server.serve_forever, name="talk", daemon=True).start()
    return server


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
    "speak_url": "http://127.0.0.1:8092/speak",   # MARVIN's own voice; None = the Mac's
    "tts_voice": None,                            # which Mac voice, when that one is used
    "talk_port": 8095,                            # the chat in talk mode speaks through here (this machine only)
    # Wake-word turns ("Hey Jarvis" today, "MARVIN" later, #1808). False = the action button only.
    "wake_word": True,
    # An add-on that says whether something heard was meant for MARVIN (lib/listen_judge.py), as a command. With it, the
    # mic opens for a few seconds after each reply, with no wake word. None = off.
    "judge_command": None,
}


def load_config(path: Path = CONFIG_PATH) -> dict:
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text()))
    return cfg


async def amain(cfg: dict) -> None:
    replies = Replies(cfg["tts_bind"], int(cfg["tts_port"]), cfg["tts_base_url"])
    say = Voice(cfg.get("speak_url"), cfg.get("tts_voice"))
    stt = whisper_stt(cfg["whisper_url"])
    judge = listen_judge.Judge(cfg["judge_command"]) if cfg.get("judge_command") else None
    if judge:
        await judge.open()   # loading its model takes longer than a turn can wait
    jobs, sats = [], []
    for d in cfg["devices"]:
        # Each Dot can name its own `source`, so a timer rings on the one that was asked.
        source = d.get("source", cfg["source"])
        fetch, rang = timer_calls(cfg["voice_url"], source)
        clock = TimerClock(lambda event, timer: None, rang)
        ready = whole_question(cfg["voice_url"], source)
        brain = voice_endpoint(cfg["voice_url"], source=source, on_timers=clock.update)
        talk = marvin_talk.talking(brain, whole_question(cfg["voice_url"], source, finished=True))
        sat = Satellite(d["name"], cfg["controller_host"], int(d["port"]), stt=stt, say=say, replies=replies, timers=clock,
                        ready=ready, ask=talk, judge=judge, wake_word=bool(d.get("wake_word", cfg["wake_word"])))
        talk.held.tell = lambda line, sat=sat: sat.announce(line)   # "that chat closed before I could pass it on"
        clock.send = sat.send_timer
        sats.append(sat)
        jobs += [sat.run(), restore_timers(clock, fetch)]
    serve_talk(sats[0], asyncio.get_running_loop(), int(cfg["talk_port"]))   # the first Dot, until there are more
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
