"""MARVIN's voice out: text in, speech back, from a small local model kept warm (marvin #1813).

Kokoro (82M, Apache-2.0) through mlx-audio. It runs in its own environment, because its libraries are large and pinned:

    marvin_voice_out.py setup          make ~/.local/share/marvin-satellite/kokoro/venv
    <that venv>/bin/python marvin_voice_out.py serve

    POST /speak {"text", "recipe"?}  ->  audio/L16, 48 kHz mono, little-endian (what the Dots play)
    GET  /health

A voice is a recipe, not a recording: ~/.claude/marvin-voice-out.json
    {"mix": {"bm_george": 0.6, "am_michael": 0.4},   the engine's own stock voices, weighted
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
        x = x / max(np.abs(x).max(), 1e-6) * 0.7
        return (x * 32767).astype("<i2").tobytes()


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
            try:
                pcm = engine.pcm(text, r)
            except Exception as err:  # noqa: BLE001 - the caller falls back to `say`
                return self._fail(500, f"{type(err).__name__}: {err}")
            if not pcm:
                return self._fail(500, "no speech came out")
            print(f"spoke {len(text)} chars, {len(pcm) / 2 / OUT_RATE:.1f} s of audio, in {time.monotonic() - t0:.2f} s", flush=True)
            self._send(200, pcm, f"audio/L16;rate={OUT_RATE}")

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
    engine = Kokoro()
    engine.pcm("Ready.", load_recipe())   # compiles the model now, not on the first question
    server = make_server(engine)
    print(f"voice out on http://{HOST}:{PORT}/speak", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
