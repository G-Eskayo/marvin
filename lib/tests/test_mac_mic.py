"""MARVIN doesn't speak over someone dictating, and never goes quiet for good because of it."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mac_mic  # noqa: E402
import marvin_satellite as ms  # noqa: E402
from test_marvin_satellite import names, satellite  # noqa: E402


@pytest.mark.parametrize("taking, want", [({}, False), ({7: [0], 8: []}, False), ({7: [0], 8: [1]}, True)])
def test_in_use_when_any_program_is_recording(taking, want):
    assert mac_mic.in_use(lambda obj, what: list(taking) if what == "prs#" else taking[obj]) is want


def test_not_being_able_to_tell_means_no():
    def broken(*a):
        raise OSError("no CoreAudio")
    assert mac_mic.in_use(broken) is False


@pytest.fixture
def dot(monkeypatch):
    pytest.importorskip("aioesphomeapi")
    monkeypatch.setattr(ms, "MIC_CHECK_S", 0.001)
    sat, _ = satellite()
    sat.spoken = []

    async def speak(url, timeout, text, start_conversation):
        sat.spoken.append(text)
        return SimpleNamespace(success=True)
    sat.client.send_voice_assistant_announcement_await_response = speak
    return sat


def test_it_waits_until_the_button_is_let_go_then_speaks(dot):
    busy = [True, True, True, False]
    dot.mac_mic_in_use = lambda: busy.pop(0)
    assert asyncio.run(dot.announce("Done.")) and dot.spoken == ["Done."] and busy == []


def test_a_long_call_drops_the_line_instead_of_saving_it_up(dot, monkeypatch):
    monkeypatch.setattr(ms, "HOLD_TONGUE_S", 0.01)
    dot.mac_mic_in_use = lambda: True
    assert asyncio.run(dot.announce("Done.", listen=True)) is False
    assert dot.spoken == [] and dot._listen_until == 0.0


def test_an_answer_being_dictated_is_not_also_heard_by_the_dot(dot):
    async def go():
        await dot.announce("Which one?", listen=True)
        dot.mac_mic_in_use = lambda: True
        return await dot.handle_start("c", 0, None, None)
    assert asyncio.run(go()) is None and names(dot)[-1] == "RUN_END" and dot._turn is None


def test_the_wake_word_always_works(dot):
    dot.mac_mic_in_use = lambda: True
    assert asyncio.run(dot.handle_start("c", 0, None, "hey_jarvis")) == 0


@pytest.fixture
def muting(dot, monkeypatch):
    monkeypatch.setattr(ms, "HUSH_CHECK_S", 0.001)
    dot.muted = []
    dot.client.media_player_command = lambda key, command: dot.muted.append(command.name)
    return dot


def speaking_until(dot, over):
    async def speak(url, timeout, text, start_conversation):
        dot.spoken.append(text)
        await asyncio.wait_for(over(), 5)
        return SimpleNamespace(success=True)
    dot.client.send_voice_assistant_announcement_await_response = speak


def test_it_goes_silent_mid_sentence_and_the_volume_comes_back(muting):
    muted = asyncio.Event()

    def command(key, command):
        muting.muted.append(command.name)
        muted.set()
    muting.client.media_player_command = command
    speaking_until(muting, muted.wait)
    looks = [False, False, True]     # before it speaks, just after, then the button goes down
    muting.mac_mic_in_use = lambda: looks.pop(0)
    assert asyncio.run(muting.announce("A long story.")) and muting.muted == ["MUTE", "UNMUTE"]


def test_speech_nobody_interrupts_never_touches_the_volume(muting):
    speaking_until(muting, lambda: asyncio.sleep(0.02))
    assert asyncio.run(muting.announce("Done.")) and muting.muted == []


def test_the_volume_comes_back_even_when_the_speech_fails(muting):
    muted = asyncio.Event()

    def command(key, command):
        muting.muted.append(command.name)
        muted.set()
    muting.client.media_player_command = command

    async def broken(*a, **k):
        await asyncio.wait_for(muted.wait(), 5)
        raise ConnectionError("gone")
    muting.client.send_voice_assistant_announcement_await_response = broken
    looks = [False, True]
    muting.mac_mic_in_use = lambda: looks.pop(0)
    with pytest.raises(ConnectionError):
        asyncio.run(muting.announce("Done."))
    assert muting.muted == ["MUTE", "UNMUTE"]


@pytest.mark.parametrize("line, want", [
    ("Can you answer why the chat has been?", True), ("Do you know what the ring has?", True),
    ("Where have you been?", False), ("How has it been?", False), ("What time is it?", False),
    ("Do you know where it is?", False), ("What is it for?", False)])
def test_a_question_mark_alone_does_not_finish_a_question(line, want):
    assert ms.sounds_unfinished(line) is want
