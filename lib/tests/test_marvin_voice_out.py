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

    def pcm(self, text, recipe):
        self.asked.append((text, recipe["depth"]))
        if text == "boom":
            raise RuntimeError("gpu")
        return b"" if text == "..." else b"\x01\x02"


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
    assert post(b'{"text": "boom"}')[0] == 500 and post(b'{"text": "..."}')[0] == 500
    assert post(b"{}", "/other")[0] == 404
    assert json.loads(urllib.request.urlopen(base + "/health", timeout=5).read())["ok"] is True
    srv.shutdown()
