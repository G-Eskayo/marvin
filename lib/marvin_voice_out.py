"""MARVIN's voice out: text in, speech back, from a small local model kept warm (marvin #1813).

Two engines through mlx-audio, both Apache-2.0: Qwen3-TTS speaks from a sample of a voice we designed; Kokoro (82M) from
a blend of its stock voices. It runs in its own environment, because its libraries are large and pinned:

    marvin_voice_out.py setup          make ~/.local/share/marvin-satellite/kokoro/venv
    <that venv>/bin/python marvin_voice_out.py serve

    POST /speak {"text", "recipe"?}  ->  audio/L16, 48 kHz mono, little-endian (what the Dots play), as it's made
    GET  /health

Which voice: ~/.claude/marvin-voice-out.json
    {"sample": "~/.claude/marvin-voice"}             a folder with sample.wav (a few seconds) and sample.txt (its words).
                                                     Only a voice made from a description, or a consenting speaker's.
 or {"mix": {"bm_george": 0.6, "am_michael": 0.4},   the engine's own stock voices, weighted
     "lang": "a" | "b",                              American or British pronunciation
     "speed": 0.95,                                  pace
     "depth": 1.5}                                   semitones lower (0 = as made); pace is kept
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ENV = Path.home() / ".local" / "share" / "marvin-satellite" / "kokoro" / "venv"
RECIPE_PATH = Path.home() / ".claude" / "marvin-voice-out.json"
MODEL = "mlx-community/Kokoro-82M-bf16"
SAMPLED_MODEL = "mlx-community/Qwen3-TTS-12Hz-0.6B-Base-8bit"
CHUNK_S = 0.32          # how much speech the sampled voice hands over at a time
STEADINESS = 0.6        # sampling temperature: lower wavers less between lines
LEVEL = 0.7             # peak loudness, both engines
PACKAGES = ["mlx-audio==0.6.12", "misaki[en]==0.9.4", "torch==2.8.*", "scipy",
            "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/"
            "en_core_web_sm-3.8.0-py3-none-any.whl"]
HOST, PORT = "127.0.0.1", 8092
OUT_RATE = 48000
MAX_CHARS = 2000
# MLX keeps every buffer it ever frees, and each new sentence length needs new ones: uncapped, this grew to 11 GB in
# three minutes on the 16 GB Mini and pushed everything else into swap (2026-12-21).
CACHE_BYTES = 128 * 1024 * 1024
DEFAULT_RECIPE = {"mix": {"bm_george": 1.0}, "lang": "b", "speed": 1.0, "depth": 0.0}
VOICE_NAME = re.compile(r"^[a-z]{2}_[a-z]+$")


def clean_recipe(raw) -> dict:
    """A recipe with every field present and in range; raises ValueError naming what's wrong."""
    if not isinstance(raw, dict):
        raise ValueError("a recipe is a JSON object")
    if "sample" in raw:
        folder = Path(str(raw["sample"])).expanduser()
        if set(raw) != {"sample"}:
            raise ValueError("a sampled voice takes no other settings")
        if not (folder / "sample.wav").is_file() or not (folder / "sample.txt").is_file():
            raise ValueError(f"no sample.wav and sample.txt in {folder}")
        return {"sample": str(folder)}
    r = {**DEFAULT_RECIPE, **raw}
    if set(r) - set(DEFAULT_RECIPE):
        raise ValueError(f"unknown recipe fields: {sorted(set(r) - set(DEFAULT_RECIPE))}")
    mix = r["mix"]
    if not isinstance(mix, dict) or not mix or not all(VOICE_NAME.match(k) for k in mix):
        raise ValueError("mix must name at least one stock voice")
    if not all(isinstance(w, (int, float)) and not isinstance(w, bool) and w > 0 for w in mix.values()):
        raise ValueError("mix weights must be above 0")
    if r["lang"] not in ("a", "b"):
        raise ValueError("lang must be a or b")
    for k, lo, hi in (("speed", 0.5, 2.0), ("depth", -6.0, 6.0)):
        if isinstance(r[k], bool) or not isinstance(r[k], (int, float)) or not lo <= r[k] <= hi:
            raise ValueError(f"{k} must be from {lo} to {hi}")
    total = sum(mix.values())
    return {**r, "mix": {k: w / total for k, w in sorted(mix.items())}}


def load_recipe(path: Path = RECIPE_PATH) -> dict:
    try:
        return clean_recipe(json.loads(path.read_text()) if path.exists() else {})
    except ValueError as err:
        print(f"voice recipe ignored, using the default: {err}", file=sys.stderr, flush=True)
        return clean_recipe({})


def trim(x, rate: int, lead_s: float = 0.02, tail_s: float = 0.15, floor: float = 0.01):
    """Drops the silence the model puts round every sentence: at the front it is pure delay."""
    import numpy as np
    loud = np.flatnonzero(np.abs(x) > floor)
    if not loud.size:
        return x[:0]
    return x[max(0, loud[0] - int(lead_s * rate)): loud[-1] + int(tail_s * rate)]


class Kokoro:
    def __init__(self):
        import mlx.core as mx
        from mlx_audio.tts.utils import load_model
        mx.set_cache_limit(CACHE_BYTES)
        self.model = load_model(MODEL)
        self.lock = threading.Lock()   # one GPU, and the pipeline keeps state between calls
        self.packs: dict = {}

    def pcm(self, text: str, recipe: dict) -> bytes:
        import numpy as np
        from scipy.signal import resample_poly
        with self.lock:
            pipe = self.model._get_pipeline(recipe["lang"])
            for v in recipe["mix"]:
                if v not in self.packs:
                    self.packs[v] = pipe.load_single_voice(v)
            pipe.voices = {"marvin": sum(self.packs[v] * w for v, w in recipe["mix"].items())}
            # Lower by playing slower: make it that much quicker first, so the pace comes out as asked.
            slow = 2 ** (recipe["depth"] / 12)
            parts = [np.asarray(audio).reshape(-1)
                     for _, _, audio in pipe(text, voice="marvin", speed=recipe["speed"] * slow) if audio is not None]
        rate = self.model.config.sample_rate
        if not parts:
            return b""
        x = trim(np.concatenate(parts).astype(np.float64), rate)
        if not x.size:
            return b""
        x = resample_poly(x, round(OUT_RATE / rate * slow * 200), 200)
        x = x / max(np.abs(x).max(), 1e-6) * LEVEL
        return (x * 32767).astype("<i2").tobytes()


class Upsampler:
    """24 kHz to 48 kHz a chunk at a time, with no click where chunks meet."""

    def __init__(self):
        import numpy as np
        from scipy.signal import firwin
        self.taps = firwin(63, 0.5) * 2
        self.state = np.zeros(len(self.taps) - 1)

    def __call__(self, x):
        import numpy as np
        from scipy.signal import lfilter
        wide = np.zeros(len(x) * 2)
        wide[::2] = x
        out, self.state = lfilter(self.taps, 1.0, wide, zi=self.state)
        return out


class Sampled:
    """Speaks in the voice of one short sample, so every line is the same voice."""

    def __init__(self, folder: str):
        import mlx.core as mx
        import numpy as np
        from mlx_audio.tts.utils import load_model
        from mlx_audio.utils import load_audio
        mx.set_cache_limit(CACHE_BYTES)
        self.model = load_model(SAMPLED_MODEL)
        if self.model.sample_rate * 2 != OUT_RATE:
            raise RuntimeError(f"the model speaks at {self.model.sample_rate} Hz, not {OUT_RATE // 2}")
        self.sample = load_audio(str(Path(folder) / "sample.wav"), sample_rate=self.model.sample_rate)
        self.words = (Path(folder) / "sample.txt").read_text().strip()
        self.gain = LEVEL / max(float(np.abs(np.array(self.sample)).max()), 1e-6)

    def chunks(self, text: str):
        import mlx.core as mx
        import numpy as np
        mx.random.seed(7)   # the same line comes out the same way
        up, started = Upsampler(), False
        # About 13 codes a second; speech runs near 15 letters a second. This stops a runaway, never a real line.
        limit = 60 + 4 * len(text)
        for r in self.model.generate(text=text, ref_audio=self.sample, ref_text=self.words, lang_code="English", stream=True,
                                     streaming_interval=CHUNK_S, temperature=STEADINESS, max_tokens=limit):
            x = np.array(r.audio).reshape(-1).astype(np.float64) * self.gain
            if not started:   # silence before the first word is pure delay
                loud = np.flatnonzero(np.abs(x) > 0.02)
                if not loud.size:
                    continue
                x, started = x[max(0, loud[0] - self.model.sample_rate // 50):], True
            yield (np.clip(up(x), -1, 1) * 32767).astype("<i2").tobytes()


class Engine:
    """Whichever engine the recipe asks for, loaded once. One line at a time: there's one GPU."""

    def __init__(self, kokoro=Kokoro, sampled=Sampled):
        self._make, self._loaded, self._lock = {"mix": kokoro, "sample": sampled}, {}, threading.Lock()

    def speak(self, text: str, recipe: dict):
        with self._lock:
            if "sample" in recipe:
                key = ("sample", recipe["sample"])
                if key not in self._loaded:
                    self._loaded = {k: v for k, v in self._loaded.items() if k[0] != "sample"}
                    self._loaded[key] = self._make["sample"](recipe["sample"])
                yield from self._loaded[key].chunks(text)
            else:
                if ("mix",) not in self._loaded:
                    self._loaded[("mix",)] = self._make["mix"]()
                pcm = self._loaded[("mix",)].pcm(text, recipe)
                if pcm:
                    yield pcm


def make_server(engine, host: str = HOST, port: int = PORT, recipe=load_recipe) -> ThreadingHTTPServer:
    class H(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _fail(self, status: int, why: str) -> None:
            self._send(status, json.dumps({"ok": False, "error": why}).encode())

        def do_GET(self):
            if self.path != "/health":
                return self._fail(404, "not found")
            self._send(200, json.dumps({"ok": True, "recipe": recipe()}).encode())

        def do_POST(self):
            if self.path != "/speak":
                return self._fail(404, "not found")
            try:
                req = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 65536)))
                text = req["text"].strip()
                r = clean_recipe(req["recipe"]) if req.get("recipe") else recipe()
            except (ValueError, KeyError, TypeError, AttributeError) as err:
                return self._fail(400, str(err) or "bad request")
            if not text or len(text) > MAX_CHARS:
                return self._fail(400, f"text must be 1 to {MAX_CHARS} characters")
            t0 = time.monotonic()
            speech = engine.speak(text, r)
            try:
                chunk = next(speech, None)
            except Exception as err:  # noqa: BLE001 - the caller falls back to `say`
                return self._fail(500, f"{type(err).__name__}: {err}")
            if not chunk:
                return self._fail(500, "no speech came out")
            first, size = time.monotonic() - t0, 0
            self.send_response(200)   # no length: the end of the speech is the end of the connection
            self.send_header("Content-Type", f"audio/L16;rate={OUT_RATE}")
            self.end_headers()
            try:
                while chunk:
                    self.wfile.write(chunk)
                    size += len(chunk)
                    chunk = next(speech, None)
            except (BrokenPipeError, ConnectionResetError):
                pass   # interrupted
            except Exception as err:  # noqa: BLE001 - the line is cut short; the next one starts clean
                print(f"stopped mid-line: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
            finally:
                speech.close()   # frees the engine for the next line
            print(f"spoke {len(text)} chars, {size / 2 / OUT_RATE:.1f} s of audio, first sound {first:.2f} s, all in "
                  f"{time.monotonic() - t0:.2f} s", flush=True)

        def log_message(self, *a):
            pass

    return ThreadingHTTPServer((host, port), H)


def setup() -> int:
    ENV.parent.mkdir(parents=True, exist_ok=True)
    if not ENV.exists():
        subprocess.run(["uv", "venv", "--python", "3.11", str(ENV)], check=True)
    return subprocess.run(["uv", "pip", "install", "--python", str(ENV / "bin" / "python"), *PACKAGES]).returncode


def main(argv: list[str]) -> int:
    if argv == ["setup"]:
        return setup()
    if argv != ["serve"]:
        print(__doc__)
        return 2
    engine = Engine()
    for _ in engine.speak("Ready when you are.", load_recipe()):   # compiles the model now, not on the first question
        pass
    server = make_server(engine)
    print(f"voice out on http://{HOST}:{PORT}/speak", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
