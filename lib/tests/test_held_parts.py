"""What's said for a busy chat waits, on disk, and is delivered; the Dot says it's waiting (marvin #1870).

No timed sleeps: each test waits on what it's watching for (a delivery task ending, or a counted poll), with a timeout
that only fails a broken test.
"""
import asyncio
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import marvin_talk as mt  # noqa: E402
import voice_desk  # noqa: E402

BUSY = {"ok": False, "why": "the chat is working, so it isn't waiting for you"}
PROMPT = {"ok": False, "why": "a permission or question prompt is on the chat's screen"}
FAILED = {"ok": False, "why": "WezTerm refused: no such pane"}


@pytest.fixture
def st(tmp_path):
    return tmp_path / "talk.json"


def on_disk(st):
    f = mt.held_file(st)
    return json.loads(f.read_text()) if f.exists() else None


class Chat:
    """A fake chat: `states` are what ready() says, in turn (then free); `results` what each send gets (then ok)."""

    def __init__(self, states=(), results=(), polls_to_watch=None):
        self.states, self.results, self.sent = list(states), list(results), []
        self.polls, self.watch, self.seen = 0, polls_to_watch, threading.Event()

    def free(self, chat):
        self.polls += 1
        if self.watch and self.polls >= self.watch:
            self.seen.set()
        return self.states.pop(0) if self.states else True

    def send(self, chat, text):
        self.sent.append((chat, text))
        return self.results.pop(0) if self.results else {"ok": True}


async def brain(t):
    yield "brain: " + t


def routed(st, chat, told=None):
    r = mt.talking(brain, None, chat.send, st, free=chat.free, every_s=0.001)
    if told is not None:
        r.held.tell = told.append
    return r


async def say(r, text):
    return [s async for s in r(text)]


async def settle():
    """Waits for every delivery task to end."""
    waiting = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
    if waiting:
        done, pending = await asyncio.wait(waiting, timeout=5)
        assert not pending, "a delivery never finished"


# ── kept, in order, on disk ─────────────────────────────────────────────────

def test_two_parts_for_a_busy_chat_wait_on_disk_and_arrive_in_order(st):
    mt.tie("c1", st)
    chat = Chat(states=[False, False], results=[BUSY])

    async def go():
        r = routed(st, chat)
        first = await say(r, "where are we with the tyres")
        second = await say(r, "and the spare")
        kept = on_disk(st)
        await settle()
        return first, second, kept
    first, second, kept = asyncio.run(go())
    assert kept["chats"]["c1"]["lines"] == ["where are we with the tyres", "and the spare"]
    assert chat.sent == [("c1", "where are we with the tyres"), ("c1", "where are we with the tyres\nand the spare")]
    assert on_disk(st)["chats"] == {}
    assert "pass that on when it's free" in first[0] and second == first


def test_with_several_chats_the_dot_names_the_busy_one(st):
    mt.tie("c1", st, name="garden", about="the beds")
    mt.tie("c2", st, name="car", about="the tyres")
    chat = Chat(states=[False], results=[BUSY])

    async def go():
        r = mt.talking(brain, None, chat.send, st, free=chat.free, every_s=0.001,
                       sort=lambda text, chats, last: [voice_desk.Part("c2", text)])
        said = await say(r, "the tyres are flat")
        await settle()
        return said
    assert asyncio.run(go()) == ["The car chat is busy. I'll pass that on when it's free."]


# ── a permission prompt is never typed into ─────────────────────────────────

def test_an_open_prompt_is_never_typed_into(st):
    mt.tie("c1", st)
    chat = Chat(states=[False] * 1000, results=[PROMPT], polls_to_watch=20)

    async def go():
        r = routed(st, chat)
        said = await say(r, "yes do it")
        assert await asyncio.to_thread(chat.seen.wait, 5)       # it kept looking, twenty times
        for t in [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
            t.cancel()
        return said
    said = asyncio.run(go())
    assert chat.sent == [("c1", "yes do it")]                   # the one try, which chat_send refused: nothing typed since
    assert said == [mt.LINES["prompt"]]
    assert on_disk(st)["chats"]["c1"]["lines"] == ["yes do it"]  # still waiting, after the delivery was stopped


# ── a restart loses nothing ─────────────────────────────────────────────────

def test_a_restart_with_a_part_held_delivers_it_afterwards(st):
    mt.tie("c1", st)
    before = Chat(states=[False] * 1000, results=[BUSY], polls_to_watch=3)

    async def first_run():
        r = routed(st, before)
        await say(r, "check the spare tyre")
        assert await asyncio.to_thread(before.seen.wait, 5)
    asyncio.run(first_run())                                    # the program stops: its tasks are cancelled
    assert on_disk(st)["chats"]["c1"]["lines"] == ["check the spare tyre"]

    after = Chat()

    async def second_run():
        routed(st, after)                                       # starting again picks up what was waiting
        await settle()
    asyncio.run(second_run())
    assert after.sent == [("c1", "check the spare tyre")] and on_disk(st)["chats"] == {}


def test_a_restart_with_a_part_for_a_chat_that_closed_meanwhile_says_so(st):
    mt.tie("c1", st, name="garden", about="the beds")
    mt.held_file(st).write_text(json.dumps({"chats": {"c1": {"name": "garden", "lines": ["water at six"]}}}))
    told, gone = [], Chat(states=[None])

    async def go():
        routed(st, gone, told)
        await settle()
    asyncio.run(go())
    assert gone.sent == [] and on_disk(st)["chats"] == {}
    assert told == ["The garden chat closed before I could pass on what you said for it."]


@pytest.mark.parametrize("junk", ["{half", "[]", '{"chats": 3}', '{"chats": {"c1": {"lines": "not a list"}}}',
                                  '{"chats": {"c1": {"lines": [1, null, "ok"]}}}'])
def test_a_damaged_held_file_never_stops_the_dot(st, junk):
    mt.tie("c1", st)
    mt.held_file(st).write_text(junk)
    chat = Chat()

    async def go():
        r = routed(st, chat)
        said = await say(r, "hello there")
        await settle()
        return said
    said = asyncio.run(go())
    assert said and any("hello there" in text for _, text in chat.sent)


# ── dropped only when the chat closes, or Gil says so ───────────────────────

def test_the_chat_closing_with_a_part_held_drops_it_and_says_so(st):
    mt.tie("c1", st)
    chat, told = Chat(states=[None], results=[BUSY]), []

    async def go():
        r = routed(st, chat, told)
        await say(r, "hello")
        await settle()
    asyncio.run(go())
    assert chat.sent == [("c1", "hello")] and on_disk(st)["chats"] == {}
    assert told == ["That chat closed before I could pass on what you said for it."]


def test_without_a_voice_to_tell_it_the_next_turn_says_it(st):
    mt.tie("c1", st)
    mt.tie("c2", st)
    chat = Chat(states=[None], results=[BUSY])

    async def go():
        r = mt.talking(brain, None, chat.send, st, free=chat.free, every_s=0.001,
                       sort=lambda text, chats, last: [voice_desk.Part("c1", text)])
        await say(r, "hello")
        await settle()
        return await say(r, "what's next")
    said = asyncio.run(go())
    assert "closed before I could pass on what you said" in said[0] and len(said) > 1


@pytest.mark.parametrize("words", ["never mind", "Forget that.", "no, don't send that", "scrap that"])
def test_gil_saying_never_mind_drops_what_was_waiting(st, words):
    mt.tie("c1", st)
    chat = Chat(states=[False] * 1000, results=[BUSY], polls_to_watch=3)

    async def go():
        r = routed(st, chat)
        await say(r, "push the branch")
        assert await asyncio.to_thread(chat.seen.wait, 5)
        said = await say(r, words)
        await settle()
        return said
    said = asyncio.run(go())
    assert said == ["Okay. I won't pass that on."]
    assert chat.sent == [("c1", "push the branch")] and on_disk(st)["chats"] == {}


def test_never_mind_for_a_named_chat_drops_only_that_one(st):
    mt.tie("c1", st, name="garden", about="the beds")
    mt.tie("c2", st, name="car", about="the tyres")
    mt.held_file(st).write_text(json.dumps({"chats": {"c1": {"name": "garden", "lines": ["water at six"]},
                                                      "c2": {"name": "car", "lines": ["check the spare"]}}}))
    chat = Chat(states=[False] * 1000, polls_to_watch=6)

    async def go():
        r = routed(st, chat)
        assert await asyncio.to_thread(chat.seen.wait, 5)
        said = await say(r, "forget that for the garden chat")
        for t in [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
            t.cancel()
        return said
    said = asyncio.run(go())
    assert said == ["Okay. I won't pass that on to the garden chat."]
    assert on_disk(st)["chats"] == {"c2": {"name": "car", "lines": ["check the spare"]}}


def test_never_mind_with_nothing_waiting_goes_to_the_chat_as_usual(st):
    mt.tie("c1", st)
    chat = Chat()

    async def go():
        return await say(routed(st, chat), "never mind")
    assert asyncio.run(go()) == [mt.LINES["sent"]] and chat.sent == [("c1", "never mind")]


def test_a_send_that_keeps_failing_is_said_back_rather_than_lost(st):
    mt.tie("c1", st)
    chat, told = Chat(states=[False], results=[BUSY, FAILED, FAILED, FAILED]), []

    async def go():
        r = routed(st, chat, told)
        await say(r, "rename the tyre file")
        await settle()
    asyncio.run(go())
    assert len(chat.sent) == 1 + mt.Held.TRIES and on_disk(st)["chats"] == {}
    assert told == ["I couldn't pass on what you said for that chat. It was: rename the tyre file"]


# ── status ──────────────────────────────────────────────────────────────────

def test_status_shows_what_is_waiting(st):
    mt.tie("c1", st, name="garden", about="the beds")
    mt.held_file(st).write_text(json.dumps({"chats": {"c1": {"name": "garden", "lines": ["water at six", "and the roses"]}}}))
    assert any("2 things waiting to be passed on" in line and "garden" in line for line in mt.status(st))


def test_status_with_nothing_waiting_says_nothing_about_it(st):
    mt.tie("c1", st, name="garden", about="the beds")
    assert not any("waiting" in line for line in mt.status(st))


def test_two_dots_on_one_machine_deliver_what_was_waiting_once(st):
    mt.tie("c1", st)
    mt.held_file(st).write_text(json.dumps({"chats": {"c1": {"name": None, "lines": ["check the spare"]}}}))
    chat = Chat()

    async def go():
        a, b = routed(st, chat), routed(st, chat)
        assert a.held is b.held
        await settle()
    asyncio.run(go())
    assert chat.sent == [("c1", "check the spare")]


def test_never_mind_while_it_is_already_being_typed_in_is_not_claimed_as_dropped(st):
    mt.tie("c1", st)
    typing, release = threading.Event(), threading.Event()
    sent = []

    def send(chat, text):
        sent.append(text)
        if len(sent) == 2:          # the delivery, not the first try
            typing.set()
            release.wait(5)
        return BUSY if len(sent) == 1 else {"ok": True}

    async def go():
        r = mt.talking(brain, None, send, st, free=lambda c: True, every_s=0.001)
        await say(r, "push the branch")
        assert await asyncio.to_thread(typing.wait, 5)
        said = await say(r, "never mind")
        release.set()
        await settle()
        return said
    said = asyncio.run(go())
    assert said != ["Okay. I won't pass that on."]
    assert "never mind" in sent[-1]
