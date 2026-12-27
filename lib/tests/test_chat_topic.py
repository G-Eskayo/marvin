"""Each chat on the Dot says what it's about by itself, and keeps it current (marvin #1868).

Names in these fixtures are made up on purpose: this repo is public, and a topic can name a real person.
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import chat_topic as ct  # noqa: E402
import marvin_talk as mt  # noqa: E402
import session_work as sw  # noqa: E402

TITLES = {("acme/tools", 41): "Garden: the beds dry out by noon, water them earlier",
          ("acme/tools", 77): "Car: tyre pressure warning shows on a cold start"}


def titles(repo, number):
    return TITLES.get((repo, number))


def work(**kw):
    return {"cwd": "/w/x", "repo": "acme/tools", "branch": None, "ticket": None, "first": [], **kw}


# ── deriving a topic, in order: ticket title, branch, first messages ────────

def test_a_ticket_on_the_branch_gives_its_title():
    t = ct.derive(work(branch="41-watering"), titles)
    assert t.source == "ticket" and "beds dry out" in t.about
    assert t.name == "watering"            # the branch is the short, sayable name; the title is the line


def test_the_ticket_wins_over_the_first_messages():
    t = ct.derive(work(branch="41-watering", first=["let's talk about tyres"]), titles)
    assert t.source == "ticket"


def test_a_branch_without_a_number_still_names_the_work():
    t = ct.derive(work(branch="voice/chat-topics"), titles)
    assert (t.source, t.name) == ("branch", "chat topics")
    assert "chat topics" in t.about


def test_an_open_pr_for_the_branch_supplies_the_ticket():
    t = ct.derive(work(branch="garden/beds"), titles, ticket_of_branch=lambda repo, b: 41)
    assert t.source == "ticket" and "beds dry out" in t.about and t.name == "beds"


def test_a_ticket_with_no_known_title_falls_back_to_the_branch():
    t = ct.derive(work(branch="999-mystery-thing"), titles)
    assert (t.source, t.name) == ("branch", "mystery thing")


@pytest.mark.parametrize("branch", ["main", "master", "HEAD", "", None])
def test_main_is_not_a_topic(branch):
    assert ct.derive(work(branch=branch), titles) is None


def test_first_message_naming_one_ticket_gives_that_ticket():
    t = ct.derive(work(branch="main", first=["please build #77 today"]), titles)
    assert t.source == "ticket" and "tyre pressure" in t.about


def test_first_messages_when_nothing_else():
    t = ct.derive(work(cwd="/home/someone", repo=None, first=["Help me plan the shed roof repair this weekend"]), titles)
    assert t.source == "messages"
    assert t.name == "shed roof repair"
    assert t.about.startswith("plan the shed roof repair")


@pytest.mark.parametrize("junk", ["[by voice, through the Dot] what's the weather", "/talk", "<command-name>x",
                                  "   ", "ok", "yes please", "[from the MARVIN dashboard] hi"])
def test_messages_that_say_nothing_about_the_work_are_skipped(junk):
    assert ct.derive(work(cwd="/home/someone", repo=None, first=[junk]), titles) is None


def test_a_chat_in_the_home_folder_with_nothing_said_has_no_topic():
    assert ct.derive(work(cwd=str(Path.home()), repo=None), titles) is None


def test_a_long_title_is_one_short_line():
    long = {("acme/tools", 5): "Fix " + "everything about the watering schedule and " * 20}
    t = ct.derive(work(branch="5-water"), lambda r, n: long.get((r, n)))
    assert len(t.about) <= ct.MAX_ABOUT and "\n" not in t.about and not t.about.endswith(" ")


def test_a_title_with_odd_characters_is_spoken_plainly():
    odd = {("acme/tools", 6): "Beds: `water_at` → 6am\nand **not** noon"}
    t = ct.derive(work(branch="6-beds"), lambda r, n: odd.get((r, n)))
    assert "`" not in t.about and "*" not in t.about and "\n" not in t.about


def test_a_broken_title_lookup_falls_back_rather_than_failing():
    def broken(repo, n):
        raise OSError("feed unreadable")
    t = ct.derive(work(branch="41-watering"), broken)
    assert (t.source, t.name) == ("branch", "watering")


# ── two chats, one name each ────────────────────────────────────────────────

def test_two_chats_on_the_same_ticket_get_different_names():
    a = ct.derive(work(cwd="/w/a", branch="41-watering"), titles)
    b = ct.derive(work(cwd="/w/b", branch="41-watering"), titles)
    names = ct.distinct({"c1": {"name": a.name, "topic_from": a.source, "cwd": "/w/a"},
                         "c2": {"name": b.name, "topic_from": b.source, "cwd": "/w/b"}})
    assert names["c1"] != names["c2"]
    assert names["c1"] == "watering"       # the one connected first keeps the plain name


def test_a_given_name_is_never_the_one_renamed():
    names = ct.distinct({"c1": {"name": "watering", "topic_from": "branch", "cwd": "/w/a"},
                         "c2": {"name": "Watering!", "topic_from": "given", "cwd": "/w/b"}})
    assert names["c2"] == "Watering!" and names["c1"] != "watering"


def test_three_chats_with_one_name_all_differ():
    names = ct.distinct({f"c{i}": {"name": "watering", "topic_from": "branch", "cwd": "/w/same"} for i in range(3)})
    assert len({mt_plain(n) for n in names.values()}) == 3


def mt_plain(n):
    import voice_desk
    return voice_desk._plain(n)


# ── the talk file: filled in, kept current, asked once ──────────────────────

@pytest.fixture
def st(tmp_path):
    return tmp_path / "talk.json"


def state(path):
    return json.loads(path.read_text())


def test_connecting_without_about_fills_it_in(st):
    mt.tie("c1", st)
    asks = mt.refresh(st, work=lambda cid: work(branch="41-watering"), titles=titles, now=lambda: 1000.0)
    c = mt.connected(st)["c1"]
    assert (c["name"], c["topic_from"]) == ("watering", "ticket") and "beds dry out" in c["about"]
    assert c["topic_at"] == 1000.0 and asks == []


def test_the_topic_follows_the_chat_to_new_work(st):
    mt.tie("c1", st)
    where = {"branch": "41-watering"}
    mt.refresh(st, work=lambda cid: work(**where), titles=titles, now=lambda: 1000.0)
    where["branch"] = "77-tyres"
    mt.refresh(st, work=lambda cid: work(**where), titles=titles, now=lambda: 2000.0)
    c = mt.connected(st)["c1"]
    assert c["name"] == "tyres" and "tyre pressure" in c["about"] and c["topic_at"] == 2000.0


def test_unchanged_work_keeps_the_topic_and_its_age(st):
    mt.tie("c1", st)
    mt.refresh(st, work=lambda cid: work(branch="41-watering"), titles=titles, now=lambda: 1000.0)
    mt.refresh(st, work=lambda cid: work(branch="41-watering"), titles=titles, now=lambda: 5000.0)
    assert mt.connected(st)["c1"]["topic_at"] == 1000.0


def test_a_given_topic_stays_until_the_work_changes(st):
    mt.tie("c1", st, name="Echo Dot", about="how the Dot listens")
    where = {"branch": "41-watering"}
    mt.refresh(st, work=lambda cid: work(**where), titles=titles, now=lambda: 1000.0)
    assert mt.connected(st)["c1"]["name"] == "Echo Dot"
    where["branch"] = "77-tyres"
    mt.refresh(st, work=lambda cid: work(**where), titles=titles, now=lambda: 2000.0)
    assert mt.connected(st)["c1"]["name"] == "tyres"


def test_a_chat_with_no_topic_is_asked_about_once(st):
    mt.tie("c1", st)
    home = lambda cid: work(cwd=str(Path.home()), repo=None)  # noqa: E731
    first = mt.refresh(st, work=home, titles=titles, now=lambda: 1000.0)
    again = mt.refresh(st, work=home, titles=titles, now=lambda: 2000.0)
    assert len(first) == 1 and "home folder" in first[0] and again == []
    assert "#" not in first[0] and "/" not in first[0]          # heard, so no paths or numbers


def test_a_chat_that_has_closed_is_left_alone(st):
    mt.tie("c1", st)
    assert mt.refresh(st, work=lambda cid: None, titles=titles, now=lambda: 1000.0) == []
    assert "topic_from" not in mt.connected(st)["c1"]


def test_refresh_with_talk_mode_off_writes_nothing(st):
    assert mt.refresh(st, work=lambda cid: work(branch="41-watering"), titles=titles) == []
    assert not st.exists()


def test_two_connected_chats_on_one_ticket_get_told_apart(st):
    mt.tie("c1", st)
    mt.tie("c2", st)
    mt.refresh(st, work=lambda cid: work(cwd=f"/w/{cid}", branch="41-watering"), titles=titles, now=lambda: 1.0)
    names = [c["name"] for c in mt.connected(st).values()]
    assert len(set(names)) == 2


def test_refresh_keeps_who_is_being_talked_to(st):
    mt.tie("c1", st)
    mt.tie("c2", st)
    mt.refresh(st, work=lambda cid: work(branch="41-watering"), titles=titles)
    assert mt.current(st) == "c2"


def test_the_sorter_can_use_a_derived_topic(st):
    import voice_desk
    mt.tie("c1", st)
    mt.tie("c2", st)
    mt.refresh(st, work=lambda cid: work(branch={"c1": "41-watering", "c2": "77-tyres"}[cid]), titles=titles)
    seen = {}

    def model(system, user, labels, count):
        seen["system"] = system
        return ["A"] * count
    voice_desk.sort("the beds are dry", mt.connected(st), "c1", model=model)
    assert "beds dry out" in seen["system"] and "tyre pressure" in seen["system"]


def test_status_shows_the_topic_and_how_old_it_is(st, monkeypatch):
    mt.tie("c1", st)
    mt.tie("c2", st)
    mt.refresh(st, work=lambda cid: work(branch="41-watering") if cid == "c1" else work(cwd=str(Path.home()), repo=None),
               titles=titles, now=lambda: __import__("time").time() - 180)
    monkeypatch.setattr(mt, "refresh", lambda *a, **k: [])
    out = "\n".join(mt.status(st))
    assert "watering" in out and "from its ticket" in out and "3 min" in out
    assert "nothing says what it is about" in out


# ── where the work comes from: this Mac's own session list, no network ──────

def test_work_reads_the_chat_record_and_its_session(tmp_path, monkeypatch):
    rec = {"mac": "m", "socket": "/s", "pane": 3, "tty": "ttys003", "session": "S1", "cwd": "/old",
           "repo": "acme/tools", "branch": "old", "ticket": None}
    key = sw.chat_key(rec)
    f = tmp_path / "sessions-active.json"
    f.write_text(json.dumps({"chats": {key: rec}, "sessions": {"S1": {"request": "latest", "first": ["the first"],
                                                                      "cwd": "/new"}}}))
    monkeypatch.setattr(sw, "STATE_PATH", f)
    got = ct.work(sw.chat_id(key), git=lambda cwd: ("acme/tools", "77-tyres") if cwd == "/new" else (None, None))
    assert got["cwd"] == "/new" and got["branch"] == "77-tyres" and got["ticket"] == 77 and got["first"] == ["the first"]


def test_work_for_an_unknown_chat_is_none(tmp_path, monkeypatch):
    f = tmp_path / "sessions-active.json"
    f.write_text("{not json")
    monkeypatch.setattr(sw, "STATE_PATH", f)
    assert ct.work("nope", git=lambda cwd: (None, None)) is None


def test_the_session_keeps_its_first_messages_and_folder():
    st = {}
    for i, p in enumerate(["", "/talk", "build the watering timer", "and the tyres", "third", "fourth"]):
        sw.record_prompt(st, "S", p, float(i), cwd="/w/x")
    s = st["sessions"]["S"]
    assert s["first"] == ["build the watering timer", "and the tyres", "third"] and s["cwd"] == "/w/x"
    assert s["request"] == "fourth"


def test_titles_come_from_the_local_feed(tmp_path):
    feed = tmp_path / "feed.json"
    feed.write_text(json.dumps({"repos": {"acme/tools": {
        "board": {"value": {"issues": [{"number": 41, "title": "Garden: beds", "state": "CLOSED"}]}},
        "prs": {"value": [{"number": 9, "headRefName": "garden/beds", "body": "Closes #41\n"}]}}}}))
    assert ct.feed_title("acme/tools", 41, path=feed) == "Garden: beds"
    assert ct.feed_title("acme/tools", 42, path=feed) is None
    assert ct.feed_ticket_of_branch("acme/tools", "garden/beds", path=feed) == 41
    assert ct.feed_ticket_of_branch("acme/tools", "other", path=feed) is None
    feed.write_text("{half")
    assert ct.feed_title("acme/tools", 41, path=feed) is None


# ── in conversation: the Dot keeps topics current and asks once ─────────────

def turn(path, text, topics, clock=lambda: 0.0):
    import asyncio

    async def brain(t):
        yield "brain: " + t

    sent = []

    def send(chat, t):
        sent.append((chat, t))
        return {"ok": True}

    routed = mt.talking(brain, None, send, path, topics=topics, clock=clock)

    async def go():
        return [s async for s in routed(text)]
    return asyncio.run(go()), sent


def test_the_dot_refreshes_topics_before_sorting_and_says_the_ask(st):
    mt.tie("c1", st)
    calls = []

    def topics(path):
        calls.append(path)
        return ["One of your chats, the one in the home folder, hasn't said what it's about."]
    said, sent = turn(st, "fix the test", topics)
    assert calls == [st] and sent == [("c1", "fix the test")]
    assert said[-1].startswith("One of your chats")


def test_the_dot_refreshes_at_most_once_a_minute(st):
    import asyncio
    mt.tie("c1", st)
    calls, now = [], {"t": 0.0}

    async def brain(t):
        yield t
    routed = mt.talking(brain, None, lambda c, t: {"ok": True}, st, topics=lambda p: calls.append(p) or [],
                        clock=lambda: now["t"])

    async def go(text):
        return [s async for s in routed(text)]
    for t in (0.0, 30.0, 59.0, 61.0):
        now["t"] = t
        asyncio.run(go("fix it now please"))
    assert len(calls) == 2


def test_a_broken_refresh_never_loses_what_was_said(st):
    mt.tie("c1", st)

    def topics(path):
        raise RuntimeError("git hung")
    said, sent = turn(st, "fix the test", topics)
    assert sent == [("c1", "fix the test")] and said == ["On it."]


def test_with_talk_mode_off_no_refresh_happens(st):
    calls = []
    said, sent = turn(st, "what's the weather", lambda p: calls.append(p) or [])
    assert calls == [] and said == ["brain: what's the weather"]


def test_a_damaged_talk_file_is_left_as_it_is(st):
    st.write_text('{"chat": "c1", "at": ')
    assert mt.refresh(st, work=lambda cid: work(branch="41-watering"), titles=titles) == []
    assert st.read_text() == '{"chat": "c1", "at": '


def test_a_chat_that_left_during_a_refresh_is_not_brought_back(st):
    mt.tie("c1", st)
    mt.tie("c2", st)

    def work_then_leave(cid):
        if cid == "c2":
            mt.leave("c1", st)
        return work(branch="41-watering")
    mt.refresh(st, work=work_then_leave, titles=titles)
    assert list(mt.connected(st)) == ["c2"]


def test_a_branch_of_only_symbols_or_numbers_does_not_crash():
    for b in ("///", "1234", "---", "ü/ß", "feature/🙂"):
        t = ct.derive(work(branch=b), titles)
        assert t is None or (t.name and "\n" not in t.about)
