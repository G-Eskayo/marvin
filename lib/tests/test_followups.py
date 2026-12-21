"""Follow-ups without the wake word: judged first, silent when in doubt, and no words left behind."""
import asyncio
import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import listen_judge as lj  # noqa: E402
import marvin_satellite as ms  # noqa: E402
import marvin_talk  # noqa: E402
from test_marvin_satellite import chunks, names, satellite, silence, tone  # noqa: E402

pytest.importorskip("aioesphomeapi")
CONTINUE = ("INTENT_END", {"continue_conversation": "1"})


@pytest.fixture(autouse=True)
def no_talk_mode(monkeypatch):
    monkeypatch.setattr(marvin_talk, "current", lambda *a, **k: None)


def judge_of(*verdicts):
    asked, left = [], list(verdicts)

    async def judge(said, heard):
        asked.append((said, heard))
        v = left.pop(0)
        if isinstance(v, Exception):
            raise v
        return v
    judge.asked = asked
    return judge


async def line(sat, wake=None, speech=True):
    await sat.handle_start("c", 0, None, wake)
    sound = silence(400, amp=40) + (tone(1000, 6000) if speech else b"") + silence(1000, amp=40)
    for c in chunks(sound):
        await sat.handle_audio(c, None)
    await sat.handle_stop(False)


def play(sat, *lines):
    """The first line is asked with the wake word; the rest are whatever the mic hears after."""
    async def go():
        await line(sat, "hey_jarvis")
        for speech in lines:
            await line(sat, speech=speech)
    asyncio.run(go())


def test_off_by_default_the_mic_closes_after_a_reply():
    sat, calls = satellite(reply="Windy.")
    play(sat)
    assert CONTINUE not in sat.client.events and ms.DEFAULTS["judge_command"] is None


def test_a_follow_up_is_answered_and_judged_against_the_reply():
    judge = judge_of(("answer", "and tomorrow?"))
    sat, calls = satellite(reply="Windy.", judge=judge)
    play(sat, True)
    assert judge.asked == [("Windy.", "what time is it")]
    assert calls["ask"] == ["what time is it", "and tomorrow?"] and sat.client.events.count(CONTINUE) == 2


@pytest.mark.parametrize("verdict", [("quiet", ""), RuntimeError("broke")])
def test_not_for_marvin_ends_without_a_word_and_closes_the_mic(verdict):
    sat, calls = satellite(reply="Windy.", judge=judge_of(verdict))
    play(sat, True)
    assert len(calls["ask"]) == 1 and names(sat).count("TTS_END") == 1
    assert names(sat)[-3:] == ["INTENT_START", "INTENT_END", "RUN_END"] and sat.client.events.count(CONTINUE) == 1
    assert sat._followup_until == 0


def test_unsure_says_nothing_but_listens_once_more_for_yes_you():
    sat, calls = satellite(reply="Windy.", judge=judge_of(("unsure", ""), ("answer", "do I need a coat?")))
    play(sat, True, True)
    assert calls["ask"] == ["what time is it", "do I need a coat?"] and names(sat).count("TTS_END") == 2
    assert sat.client.events.count(CONTINUE) == 3


def test_silence_after_a_reply_ends_quietly_and_is_not_judged():
    judge = judge_of()
    sat, calls = satellite(reply="Windy.", judge=judge)
    play(sat, False)
    assert judge.asked == [] and len(calls["ask"]) == 1 and names(sat)[-1] == "RUN_END"


def test_the_wake_word_never_waits_for_a_judgement():
    judge = judge_of()
    sat, calls = satellite(reply="Windy.", judge=judge)

    async def go():
        await line(sat, "hey_jarvis")
        await line(sat, "hey_jarvis")
    asyncio.run(go())
    assert judge.asked == [] and len(calls["ask"]) == 2


def test_never_in_talk_mode_where_speech_reaches_a_chat_that_can_change_things(monkeypatch):
    monkeypatch.setattr(marvin_talk, "current", lambda *a, **k: "chat")
    sat, _ = satellite(reply="On it.", judge=judge_of())
    play(sat)
    assert CONTINUE not in sat.client.events and sat._followup_until == 0


def test_no_words_in_the_log_or_sent_to_the_controller(caplog):
    caplog.set_level(logging.INFO)
    sat, _ = satellite(reply="Windy secret.", judge=judge_of(("quiet", "")))
    play(sat, True)
    left = caplog.text + repr(sat.client.events)
    assert "what time" not in left and "secret" not in left and "heard 4 words" in left


# ── The add-on's program ────────────────────────────────────────────────────

FAKE = r'''
import json, sys, time
print("noise"); print(json.dumps({"ready": True}), flush=True)
for l in sys.stdin:
    q = json.loads(l); h = q["heard"]
    if h == "die": sys.exit(1)
    if h == "hang": continue
    if h == "late":
        print(json.dumps({"id": q["id"] - 1, "verdict": "answer", "question": "someone else's"}), flush=True)
    r = {"odd": {"verdict": "shout"}, "empty": {"verdict": "answer", "question": " "}, "maybe": {"verdict": "unsure"}}
    print(json.dumps({"id": q["id"], **r.get(h, {"verdict": "answer", "question": h.upper()})}), flush=True)
'''


def with_program(go, **kw):
    async def run():
        judge = lj.Judge([sys.executable, "-c", FAKE], **{"timeout_s": 5.0, **kw})
        try:
            await judge.open()
            async with asyncio.timeout(10):
                while not judge.ready:
                    await asyncio.wait({judge._reader}, timeout=0.02)
            return await go(judge)
        finally:
            await judge.close()
    return asyncio.run(run())


def test_the_program_answers_and_anything_odd_is_quiet():
    async def go(judge):
        return [await judge("s", h) for h in ("hi", "maybe", "odd", "empty", "late")]
    assert with_program(go) == [("answer", "HI"), ("unsure", ""), lj.QUIET, lj.QUIET, ("answer", "LATE")]


def test_a_hung_program_is_quiet_and_a_dead_one_is_not_restarted_in_a_loop():
    async def go(judge):
        judge.timeout_s = 0.2
        hung = await judge("s", "hang")
        judge.timeout_s = 5.0
        dead = await judge("s", "die")
        pid = judge._proc.pid
        return hung, dead, await judge("s", "hi"), judge._proc.pid == pid, judge.ready
    assert with_program(go) == (lj.QUIET, lj.QUIET, lj.QUIET, True, False)


def test_a_missing_program_is_quiet():
    async def go():
        judge = lj.Judge(["/nowhere/marvin-voice", "listen"])
        await judge.open()
        return await judge("s", "hi")
    assert asyncio.run(go()) == lj.QUIET
