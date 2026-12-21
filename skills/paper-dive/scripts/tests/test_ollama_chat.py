"""ollama_chat builds Ollama's /api/chat body: format top-level, other options under "options". No network."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ollama_chat as oc  # noqa: E402


@pytest.fixture
def sent(monkeypatch):
    calls = []

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"message": {"content": "hi"}}).encode()

    def fake_urlopen(req, timeout):
        calls.append({"body": json.loads(req.data), "timeout": timeout, "url": req.full_url})
        return Resp()

    monkeypatch.setattr(oc.urllib.request, "urlopen", fake_urlopen)
    return calls


MSGS = [{"role": "user", "content": "x"}]


def test_no_options_sends_the_plain_body_not_streamed(sent):
    assert oc.ollama_chat("m", MSGS) == "hi"
    assert sent == [{"body": {"model": "m", "messages": MSGS, "stream": False}, "timeout": 60, "url": oc.OLLAMA_URL}]


@pytest.mark.parametrize("options,extra", [
    ({}, {}),
    ({"temperature": 0.2, "num_predict": 64}, {"options": {"temperature": 0.2, "num_predict": 64}}),
    ({"format": "json"}, {"format": "json"}),
    ({"format": "json", "temperature": 0}, {"format": "json", "options": {"temperature": 0}}),
    ({"format": None, "temperature": 0.5}, {"options": {"temperature": 0.5}}),
    ({"format": ""}, {}),
])
def test_options_split_into_format_and_options(sent, options, extra):
    before = dict(options)
    oc.ollama_chat("m", MSGS, timeout=5, options=options)
    assert sent[0]["body"] == {"model": "m", "messages": MSGS, "stream": False, **extra}
    assert sent[0]["timeout"] == 5
    assert options == before, "the caller's dict is not changed"
