"""One ramble, several places: each part goes only where it belongs, and nothing said is lost."""
import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import marvin_talk as mt  # noqa: E402
import voice_desk as vd  # noqa: E402

CHATS = {"e": {"name": "Echo Dot", "about": "the strip"}, "h": {"name": "Daily hub", "about": "the brief"}}
RAMBLE = "The strip is small, make it taller, and oh what's the weather, and also the brief is too long. Make the strip blue too."


def says(*labels):
    return lambda system, user, allowed, count, **k: list(labels)


def test_a_ramble_splits_by_what_each_part_is_about():
    assert vd.sort(RAMBLE, CHATS, "e", says("A", "M", "B", "A")) == [
        vd.Part("e", "The strip is small, make it taller Make the strip blue too."),
        vd.Part("marvin", "and oh what's the weather"), vd.Part("h", "and also the brief is too long.")]


@pytest.mark.parametrize("text", [RAMBLE, "one", "Dr. Smith said 3.5 is fine, and also, no.", "a, oh b, also c", "  spaced   out.  "])
def test_cutting_never_loses_a_word(text):
    letters = lambda t: "".join(t.replace(",", "").split())  # noqa: E731
    assert letters("".join(vd.pieces(text))) == letters(text)


def broken(*a, **k):
    raise TimeoutError


@pytest.mark.parametrize("model", [broken, says("A"), says("A", "M", "Z", "A"), says(*"AMBAAA"), lambda *a, **k: None])
def test_a_model_that_fails_or_talks_nonsense_sends_it_all_to_the_last_chat(model):
    assert vd.sort(RAMBLE, CHATS, "h", model) == [vd.Part("h", RAMBLE)]


def test_a_chat_that_never_said_what_it_is_about_gets_everything_as_before():
    assert vd.sort(RAMBLE, {"e": {}}, "e", broken) == [vd.Part("e", RAMBLE)]


@pytest.mark.parametrize("text, label, want", [
    ("Remind me tomorrow to test the Dot.", "A", "marvin"), ("Can you add milk to my shopping list?", "B", "marvin"),
    ("Push it.", "M", "unsure"), ("Go ahead and merge that one.", "A", "unsure"), ("Is it done yet?", "M", "unsure"),
    ("Push it to the left of the strip.", "A", "e"), ("That should never happen.", "B", "h"), ("Stop.", "A", "e")])
def test_what_needs_no_model_is_not_left_to_one(text, label, want):
    assert [p.who for p in vd.sort(text, CHATS, "e", says(label))] == [want]


def test_with_one_chat_do_it_means_that_chat():
    assert vd.sort("Do it.", {"e": CHATS["e"]}, "e", says("M")) == [vd.Part("e", "Do it.")]


def test_a_name_beats_the_model():
    assert vd.sort("Tell the Daily Hub chat the strip is fine.", CHATS, "e", broken) == [vd.Part("h", "Tell the Daily Hub chat the strip is fine.")]
    assert [p.who for p in vd.sort("Tell the daily hub to stop. The strip is fine.", CHATS, "e", says("A", "A"))] == ["h", "e"]


@pytest.mark.parametrize("text, want", [("Echo Dot.", "e"), ("the daily hub one", "h"), ("Is the echo dot plugged in?", None),
                                        ("tell the Echo Dot and ask the daily hub", None), ("", None)])
def test_which_chat_is_named(text, want):
    assert vd.named(text, CHATS) == want


# ── through the Dot ──────────────────────────────────────────────────────────

class Room:
    def __init__(self, path, parts=(), result=None):
        self.path, self.parts, self.result, self.sent, self.asked, self.now = path, list(parts), result or {}, [], [], 0.0
        mt.tie("h", path, pane="0", name="Daily hub", about="the brief")
        mt.tie("e", path, pane="1", name="Echo Dot", about="the strip")

        async def brain(text):
            self.asked.append(text)
            yield "Sunny."

        def send(chat, text):
            self.sent.append((chat, text))
            return self.result.get(chat, {"ok": True})
        self.routed = mt.talking(brain, None, send, path, free=lambda c: False, every_s=0.001,
                                 sort=lambda *a: self.parts, clock=lambda: self.now)

    async def say(self, text, *parts):
        self.parts = [vd.Part(*p) for p in parts]
        return " ".join([s async for s in self.routed(text)])


@pytest.fixture
def room(tmp_path):
    return Room(tmp_path / "talk.json")


BUSY = {"ok": False, "why": "the chat is working, so it isn't waiting for you"}


def test_every_part_reaches_only_its_own_place(room):
    said = asyncio.run(room.say("...", ("e", "taller"), ("marvin", "weather?"), ("h", "shorter")))
    assert room.sent == [("e", "taller"), ("h", "shorter")] and room.asked == ["weather?"]
    assert said == "Echo Dot has that. Sunny. Daily hub has that."
    assert room.routed.went == [("Echo Dot", "taller"), ("MARVIN", "weather?"), ("Daily hub", "shorter")]


def test_an_unclear_part_is_asked_about_and_the_clear_ones_go_ahead(room):
    async def go():
        first = await room.say("...", ("e", "taller"), ("unsure", "merge it"))
        assert first.endswith("?") and room.sent == [("e", "taller")]
        return await room.say("the daily hub one")
    assert asyncio.run(go()) == "Daily hub has that." and room.sent[-1] == ("h", "merge it")


def test_an_unclear_part_is_never_guessed_later(room):
    async def go():
        await room.say("...", ("unsure", "merge it"))
        a = await room.say("make it blue", ("e", "make it blue"))
        await room.say("...", ("unsure", "delete it"))
        room.now = 91
        await room.say("Daily hub", ("h", "Daily hub"))
        return a
    assert asyncio.run(go()) == mt.LINES["lost"] + " Echo Dot has that."
    assert room.sent == [("e", "make it blue"), ("h", "Daily hub")]


def test_no_the_other_one_moves_it(room):
    async def go():
        await room.say("...", ("e", "shorter"))
        return await room.say("No, the other one.")
    assert asyncio.run(go()) == "Daily hub has that. Echo Dot had already seen it." and room.sent == [("e", "shorter"), ("h", "shorter")]


def test_the_other_one_takes_back_what_was_still_waiting(room):
    room.result = {"e": BUSY}

    async def go():
        await room.say("...", ("e", "shorter"))
        out = await room.say("the other one")
        left = room.routed.held.lines("e")
        return out, left
    assert asyncio.run(go()) == ("Daily hub has that.", [])


def test_one_chat_closing_leaves_the_other_connected(room):
    room.result = {"e": {"ok": False, "why": "that chat isn't open on this Mac any more"}}
    assert asyncio.run(room.say("...", ("e", "x"))) == "Echo Dot has closed."
    assert mt.current(room.path) == "h" and list(mt.connected(room.path)) == ["h"] and mt.where(room.path) == (0, None)


def test_the_strip_follows_the_chat_last_talked_to(room):
    assert mt.where(room.path) == (1, None)
    asyncio.run(room.say("...", ("h", "x")))
    assert mt.where(room.path) == (0, None) and mt.connected(room.path)["e"]["name"] == "Echo Dot"


def test_leaving_the_last_chat_ends_talk_mode(room):
    mt.leave("e", room.path)
    mt.leave("h", room.path)
    assert mt.current(room.path) is None and not room.path.exists()


def test_old_and_damaged_state_still_works(tmp_path):
    st = tmp_path / "talk.json"
    st.write_text(json.dumps({"chat": "c", "at": 9e9}))
    assert mt.connected(st) == {}
    for bad in ('{"chats": []}', "[]", "{", '{"chats": {"a": 1}}'):
        st.write_text(bad)
        assert mt.connected(st) == {}
