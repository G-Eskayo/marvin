"""MARVIN's voice server: recipes are checked, bad requests refused, and a failing engine says so (marvin #1818)."""
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import marvin_voice_out as vo  # noqa: E402


def test_a_recipe_is_filled_in_and_its_weights_sum_to_one():
    r = vo.clean_recipe({"mix": {"bm_george": 3, "am_michael": 1}, "depth": 2})
    assert r == {"mix": {"am_michael": 0.25, "bm_george": 0.75}, "lang": "b", "speed": 1.0, "depth": 2}


@pytest.mark.parametrize("bad", [[], {"mix": {}}, {"mix": {"../x": 1}}, {"mix": {"bm_george": 0}}, {"mix": {"bm_george": True}},
                                 {"lang": "z"}, {"speed": 9}, {"speed": "1"}, {"depth": -20}, {"pitch": 1}])
def test_a_bad_recipe_is_refused(bad):
    with pytest.raises(ValueError):
        vo.clean_recipe(bad)


def test_a_damaged_recipe_file_means_the_default_voice(tmp_path):
    p = tmp_path / "r.json"
    assert vo.load_recipe(p) == vo.clean_recipe({})
    p.write_text("{nope")
    assert vo.load_recipe(p) == vo.clean_recipe({})


def test_silence_round_a_sentence_is_trimmed():
    np = pytest.importorskip("numpy")
    x = np.concatenate([np.zeros(500), np.ones(100), np.zeros(500)])
    assert len(vo.trim(x, 1000)) == 20 + 100 + 149
    assert len(vo.trim(np.zeros(100), 1000)) == 0


class Engine:
    def __init__(self):
        self.asked = []

    def speak(self, text, recipe):
        self.asked.append((text, recipe["depth"]))
        if text == "boom":
            raise RuntimeError("gpu")
        if text != "...":
            yield b"\x01\x02"
        if text == "half":
            raise RuntimeError("gpu")


def test_over_http():
    eng = Engine()
    srv = vo.make_server(eng, port=0, recipe=lambda: vo.clean_recipe({}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"

    def post(body, path="/speak"):
        try:
            with urllib.request.urlopen(urllib.request.Request(base + path, data=body), timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as err:
            return err.code, err.read()
    assert post(json.dumps({"text": " Hi. ", "recipe": {"depth": 1}}).encode()) == (200, b"\x01\x02")
    assert eng.asked == [("Hi.", 1)]
    for body in (b"", b"[]", b'{"text": 5}', b'{"text": "  "}', b'{"text": "x", "recipe": {"speed": 50}}',
                 json.dumps({"text": "x" * 2001}).encode()):
        assert post(body)[0] == 400, body
    assert post(b'{"text": "half"}') == (200, b"\x01\x02")   # what was made is still heard
    assert post(b'{"text": "boom"}')[0] == 500 and post(b'{"text": "..."}')[0] == 500
    assert post(b"{}", "/other")[0] == 404
    assert json.loads(urllib.request.urlopen(base + "/health", timeout=5).read())["ok"] is True
    srv.shutdown()


def test_a_sampled_voice_needs_its_files_and_nothing_else(tmp_path):
    with pytest.raises(ValueError):
        vo.clean_recipe({"sample": str(tmp_path)})
    for f in ("sample.wav", "sample.txt"):
        (tmp_path / f).write_text("x")
    assert vo.clean_recipe({"sample": str(tmp_path)}) == {"sample": str(tmp_path)}
    with pytest.raises(ValueError):
        vo.clean_recipe({"sample": str(tmp_path), "speed": 1})


def test_the_engine_loads_only_the_voice_in_use_once_and_frees_itself_when_interrupted():
    made = []

    class Sampled:
        def __init__(self, folder):
            made.append(folder)

        def chunks(self, text):
            yield b"1"
            yield b"2"

    def kokoro():
        raise AssertionError("not asked for")
    e = vo.Engine(kokoro, Sampled)
    assert list(e.speak("x", {"sample": "a"})) == [b"1", b"2"]
    cut = e.speak("x", {"sample": "a"})
    next(cut)
    cut.close()
    assert list(e.speak("x", {"sample": "b"})) == [b"1", b"2"]   # would hang if the interrupted line kept the lock
    assert made == ["a", "b"] and len(e._loaded) == 1


def test_upsampling_in_chunks_matches_doing_it_whole():
    np = pytest.importorskip("numpy")
    pytest.importorskip("scipy")
    x = np.sin(np.arange(2400) / 24000 * 2 * np.pi * 440)
    whole = vo.Upsampler()(x)
    up = vo.Upsampler()
    assert np.allclose(np.concatenate([up(p) for p in np.array_split(x, 7)]), whole)
    assert len(whole) == 4800 and 0.95 < np.abs(whole[1000:3800]).max() < 1.05   # same loudness
