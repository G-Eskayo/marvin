"""Talk mode: speak to the open MARVIN chat through an Echo Dot; the terminal shows what's worth seeing (marvin #1819).

    marvin-talk on [--name "Echo Dot" --about "how the Dot listens and talks"]
                               connect the chat this is run in (typed there as /talk). Several can be connected: each part
                               of what's said goes to the chat it's about, and everyday things to MARVIN (lib/voice_desk.py).
                               Without --about, what it's about comes from its own work, and follows it (lib/chat_topic.py)
    marvin-talk say [--ask] "Three tests failed."      speak; --ask listens for the answer straight after
    marvin-talk leave          disconnect just this chat
    marvin-talk off | status

While it's on, what a Dot hears is pasted into that chat, unless it's a question with an instant answer ("what time is
it"). It goes through lib/chat_send.py, so never into a permission prompt and only while the chat waits for the owner.
The chat decides what to say aloud and calls `say`; nothing is read out by itself.

It ends with `off`, "stop talk mode" said to the Dot, the chat closing, or QUIET_S without a word either way.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import AsyncIterator, Awaitable, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

STATE = Path.home() / ".local" / "share" / "marvin-satellite" / "talk.json"   # this machine's own, never synced
SAY_URL = "http://127.0.0.1:8095/say"
QUIET_S = 30 * 60
MAX_SAY = 700
TOPICS_EVERY_S = 60     # how often the Dot brings each chat's topic up to date, at most
NOTE = "[by voice, through the Dot] "
STOP = re.compile(r"^(please )?(stop|end|turn off|exit|leave) (talk mode|talking to the terminal|talking to the chat)( please)?$")

LINES = {
    "sent": "On it.",
    "off": "Okay. Talk mode is off.",
    "busy": "I'm still working, but I've got that. You're next.",
    "prompt": "There's a question on the screen that needs you at the keyboard. I'll pass that on after.",
    "typing": "You've got something half typed there. I'll pass that on once it's sent or cleared.",
    "gone": "That chat has closed, so talk mode is off.",
    "failed": "I couldn't get that into the chat.",
    "lost": "I'm not sure which one you meant, so I've left it.",
}


HOLDS = ("busy", "prompt", "typing")   # not now, but later: what was said is kept until then


def current(path: Path = STATE, now: Callable[[], float] = time.time) -> str | None:
    """The chat being talked to, or None: off, damaged, or quiet for too long."""
    try:
        st = json.loads(path.read_text())
        age = now() - float(st["at"])
        return str(st["chat"]) if st["chat"] and 0 <= age <= QUIET_S else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def connected(path: Path = STATE) -> dict[str, dict]:
    """Every chat that's connected: id -> name, about, pane, socket."""
    try:
        chats = json.loads(path.read_text()).get("chats")
        return {str(k): v for k, v in chats.items() if isinstance(v, dict)} if isinstance(chats, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def where(path: Path = STATE) -> tuple[int, str | None] | None:
    """The WezTerm pane and socket of the chat being talked to, for the live words under it."""
    try:
        st = json.loads(path.read_text())
        return int(st["pane"]), st.get("socket")
    except (OSError, ValueError, KeyError, TypeError):
        return None


def tie(chat: str, path: Path = STATE, now: Callable[[], float] = time.time, pane: str | None = None,
        socket: str | None = None, name: str | None = None, about: str | None = None) -> None:
    """Makes this the chat last talked to, and connects it if it wasn't. The others stay connected."""
    chats = connected(path) if current(path, now) else {}
    mine = chats.setdefault(chat, {})
    if pane:
        mine.update(pane=pane, socket=socket)
    mine.update({k: v for k, v in (("name", name), ("about", about)) if v})
    if name or about:
        mine.update(topic_from="given", topic_at=now(), topic_key=None)
    spot = {"pane": mine["pane"], "socket": mine.get("socket")} if mine.get("pane") else {}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"chat": chat, "at": now(), **spot, "chats": chats}))
    tmp.replace(path)


def _write(path: Path, st: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(path)


def refresh(path: Path = STATE, work: Callable[[str], dict | None] | None = None, titles=None,
            now: Callable[[], float] = time.time, ticket_of_branch=None) -> list[str]:
    """Fills in what each connected chat is about from its own work, and again when that work changes (marvin #1868).
    A topic the chat gave itself (`on --about`) stays until its work changes. Returns what the Dot should say, once per
    chat, about chats nothing here can name."""
    import chat_topic
    if not current(path):
        return []
    work = work or chat_topic.work
    titles = titles or chat_topic.feed_title
    ticket_of_branch = ticket_of_branch or chat_topic.feed_ticket_of_branch
    chats, asks = connected(path), []
    for cid, c in chats.items():
        w = work(cid)
        if w is None:
            continue    # closed, or the session list can't be read: keep what it had
        key = json.dumps([w.get("cwd"), w.get("branch"), w.get("ticket")])
        if c.get("topic_from") == "given" and c.get("topic_key") in (None, key):
            c["topic_key"] = key
            continue
        if c.get("topic_key") == key and c.get("topic_from"):
            continue
        t = chat_topic.derive(w, titles, ticket_of_branch)
        c.update(cwd=w.get("cwd"), topic_key=key)
        if t:
            c.update(name=t.name, about=t.about, topic_from=t.source, topic_at=now())
        else:
            for k in ("name", "about", "topic_from", "topic_at"):
                c.pop(k, None)
            if not c.get("asked"):
                c["asked"] = True
                asks.append(f"One of your chats, {chat_topic.where(w)}, hasn't said what it's about. "
                            "Tell it what it's for, and I'll know what to pass it.")
    for cid, name in chat_topic.distinct(chats).items():
        if name:
            chats[cid]["name"] = name
    try:
        st = json.loads(path.read_text())
    except (OSError, ValueError):
        return []
    st["chats"] = {**(st.get("chats") or {}), **{k: v for k, v in chats.items() if k in (st.get("chats") or {})}}
    _write(path, st)
    return asks


def off(path: Path = STATE) -> None:
    path.unlink(missing_ok=True)


def leave(chat: str, path: Path = STATE, now: Callable[[], float] = time.time) -> None:
    """Disconnects one chat. Talk mode ends with the last one."""
    try:
        st = json.loads(path.read_text())
    except (OSError, ValueError):
        return
    chats = {k: v for k, v in connected(path).items() if k != chat}
    if not chats:
        return off(path)
    if st.get("chat") == chat:
        st["chat"] = next(reversed(chats))
    st.update(chats=chats, **{k: chats[st["chat"]].get(k) for k in ("pane", "socket")})
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(st))
    tmp.replace(path)


def this_chat(chats: list[dict], env=os.environ) -> str | None:
    """The live chat in the WezTerm tab this runs in."""
    pane, socket = env.get("WEZTERM_PANE"), env.get("WEZTERM_UNIX_SOCKET")
    return next((c["id"] for c in chats if pane and str(c.get("pane")) == pane and not c.get("unknown")
                 and (not socket or c.get("socket") == socket)), None)


def outcome(result: dict) -> str:
    """Which LINES key says what chat_send did."""
    if result.get("ok"):
        return "sent"
    why = result.get("why") or ""
    if "prompt is on" in why or "chat is waiting" in why:
        return "prompt"
    if "half-typed" in why:
        return "typing"
    if "isn't open" in why or "can't be reached" in why:
        return "gone"
    if "isn't waiting for you" in why or "says it's working" in why or "chat changed" in why:
        return "busy"
    return "failed"


def _send(chat: str, text: str) -> dict:
    import chat_send
    return chat_send.send(chat, text, note=NOTE)


def _ready(chat: str) -> bool | None:
    import chat_send
    return chat_send.ready(chat)


class Held:
    """What was said while the chat was busy, in memory, until the chat can take it: in order, as one message."""

    def __init__(self, send, ready, path: Path, every_s: float = 2.0, patience_s: float = 6 * 3600):
        self._send, self._ready, self._path = send, ready, path
        self._every, self._patience = every_s, patience_s
        self._lines: dict[str, list[str]] = {}
        self._tasks: dict[str, object] = {}

    def lines(self, chat: str) -> list[str]:
        return self._lines.get(chat, [])

    def drop(self, chat: str, text: str) -> bool:
        """Takes back something not delivered yet. False if the chat already has it."""
        if text not in self._lines.get(chat, []):
            return False
        self._lines[chat].remove(text)
        return True

    def keep(self, chat: str, text: str) -> None:
        import asyncio
        self._lines.setdefault(chat, []).append(text)
        if chat not in self._tasks:
            self._tasks[chat] = asyncio.create_task(self._deliver(chat))

    async def _deliver(self, chat: str) -> None:
        """Looks at the chat's state only while something is held; it ends with the last line delivered."""
        import asyncio
        give_up = time.monotonic() + self._patience
        try:
            while self._lines.get(chat) and time.monotonic() < give_up:
                await asyncio.sleep(self._every)
                free = await asyncio.to_thread(self._ready, chat)
                if free is None:
                    return   # the chat has closed
                if not free:
                    continue
                now = list(self._lines[chat])
                did = outcome(await asyncio.to_thread(self._send, chat, "\n".join(now)))
                if did == "sent":
                    del self._lines[chat][:len(now)]
                    if current(self._path) == chat:
                        tie(chat, self._path)
                elif did not in HOLDS:
                    return
        finally:
            self._lines.pop(chat, None)
            self._tasks.pop(chat, None)


def talking(ask: Callable[[str], AsyncIterator[str]], ready: Callable[[str], Awaitable[bool]] | None,
            send: Callable[[str, str], dict] = _send, path: Path = STATE,
            free: Callable[[str], bool | None] = _ready, every_s: float = 2.0, sort=None, clock=time.monotonic,
            topics: Callable[[Path], list[str]] | None = None):
    """Wraps a Dot's brain: while talk mode is on, each part of what it hears goes to the chat it's about, and MARVIN
    answers the everyday parts itself. After each turn, `went` holds who got what, for the strip."""
    import asyncio
    import voice_desk
    sort = sort or voice_desk.sort
    held = Held(send, free, path, every_s)
    unsure = {"words": "", "until": 0.0}      # a part nobody could place, until the owner says whose it is
    last: dict = {}                           # the last part sent to a chat, in case it was the wrong one

    names: dict[str, str] = {}                # kept after a chat closes, to be able to say which one did
    topics = topics or refresh
    checked = {"at": None}                    # when the chats' topics were last brought up to date

    async def keep_current() -> list[str]:
        """What each chat is about, brought up to date before sorting, at most once a minute (marvin #1868)."""
        if checked["at"] is not None and clock() - checked["at"] < TOPICS_EVERY_S:
            return []
        checked["at"] = clock()
        try:
            return list(await asyncio.to_thread(topics, path))
        except Exception:  # noqa: BLE001 - a topic that can't be read never stops what was said from going on
            return []

    def name(chat: str) -> str:
        names.update({cid: c["name"] for cid, c in connected(path).items() if c.get("name")})
        return names.get(chat, "the chat")

    async def deliver(chat: str, words: str) -> str:
        # Something already waiting goes first, so this joins it rather than overtaking it.
        did = "busy" if held.lines(chat) else outcome(await asyncio.to_thread(send, chat, words))
        if did in HOLDS:
            held.keep(chat, words)
        if did in HOLDS or did == "sent":
            tie(chat, path)
            last.update(chat=chat, words=words, did=did)
        elif did == "gone":
            leave(chat, path)
        return did

    def told(chat: str, did: str, others: bool) -> str:
        """What the Dot says about one part. With one chat connected, no name is needed."""
        if not others:
            return LINES[did]
        return {"sent": f"{name(chat)} has that.", "busy": f"{name(chat)} is busy, so that's next.",
                "typing": f"{name(chat)} gets that once what you've typed there is sent or cleared.",
                "prompt": f"{name(chat)} needs you at the keyboard first. I'll pass that on after.",
                "gone": f"{name(chat)} has closed."}.get(did, f"I couldn't get that to {name(chat)}.")

    async def routed(text: str) -> AsyncIterator[str]:
        routed.went = []
        chat = current(path)
        if chat and STOP.match(re.sub(r"[^a-z ]", "", text.lower()).strip()):
            off(path)
            yield LINES["off"]
            return
        waiting, unsure["words"] = (unsure["words"] if clock() < unsure["until"] else ""), ""
        if not chat or (not waiting and ready and await ready(text)):
            async for sentence in ask(text):
                yield sentence
            return
        chats = connected(path) or {chat: {}}
        name(chat)
        both = len(chats) > 1
        if waiting:
            if (whose := voice_desk.named(text, chats)) and len(voice_desk.pieces(text)) == 1:
                routed.went = [(name(whose), waiting)]
                yield told(whose, await deliver(whose, waiting), both)
                return
            yield LINES["lost"]                # they went on to something else; that's what this turn is about
        elif voice_desk.other(text) and last and len(chats) == 2 and last["chat"] in chats:
            wrong, words = last["chat"], last["words"]
            right = next(c for c in chats if c != wrong)
            took_back = held.drop(wrong, words)
            routed.went = [(name(right), words)]
            line = told(right, await deliver(right, words), both)
            yield line if took_back else f"{line} {name(wrong)} had already seen it."
            return
        asks = await keep_current()            # only here: a turn that ends above has asked nothing of its own
        chats = connected(path) or chats
        for part in await asyncio.to_thread(sort, text, chats, chat):
            if part.who == voice_desk.MARVIN:
                routed.went.append(("MARVIN", part.words))
                async for sentence in ask(part.words):
                    yield sentence
            elif part.who == voice_desk.UNSURE:
                unsure["words"] = part.words
            else:
                routed.went.append((name(part.who), part.words))
                yield told(part.who, await deliver(part.who, part.words), both)
        for line in asks:
            yield line
        if unsure["words"]:
            unsure["until"] = clock() + 90
            routed.went.append(("?", unsure["words"]))
            all_of = [name(c) for c in chats if chats[c].get("name")]
            yield f"Which one is that for: {', '.join(all_of[:-1])} or {all_of[-1]}?"   # a question reopens the mic
    routed.held, routed.went = held, []
    return routed


def speakable(text: str) -> str:
    """What's fit to be heard: no code, links or markdown."""
    text = re.sub(r"```.*?(```|$)", " ", text, flags=re.S)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[*_`#|>~]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= MAX_SAY:
        return text
    cut = text[:MAX_SAY]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    return cut[:end + 1] if end > 0 else cut.rsplit(" ", 1)[0]


def _say(text: str, listen: bool, url: str = SAY_URL) -> dict:
    req = urllib.request.Request(url, data=json.dumps({"text": text, "listen": listen}).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        return json.loads(urllib.request.urlopen(req, timeout=30).read())
    except urllib.error.HTTPError as err:
        try:
            return json.loads(err.read())
        except ValueError:
            return {"ok": False, "why": f"HTTP {err.code}"}
    except (OSError, ValueError) as err:
        return {"ok": False, "why": f"the Dot's program isn't answering ({err})"}


FROM = {"ticket": "from its ticket", "branch": "from its branch", "messages": "from its first messages",
        "given": "as it said itself"}


def _age(c: dict, now: Callable[[], float] = time.time) -> str:
    if not c.get("topic_from"):
        return ", and the Dot has asked you to name it" if c.get("asked") else ""
    mins = max(0, int((now() - float(c.get("topic_at") or now())) // 60))
    return f" ({FROM.get(c['topic_from'], c['topic_from'])}, {'just now' if mins < 1 else f'{mins} min old'})"


def status(path: Path = STATE) -> list[str]:
    """Each connected chat, what it's about, where that came from and how old it is."""
    chat = current(path)
    if not chat:
        return ["off"]
    refresh(path)
    return [f"on, chat {chat}"] + [
        f"  {c.get('name') or 'no name'} ({cid}): {c.get('about') or 'nothing says what it is about'}{_age(c)}"
        for cid, c in connected(path).items()]


def main(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "on":
        import argparse
        import session_work
        opts = argparse.ArgumentParser(prog="marvin-talk on")
        opts.add_argument("--name", help="what to call this chat out loud")
        opts.add_argument("--about", help="one line on the work in it, to tell its words from another chat's")
        given = opts.parse_args(rest)
        chat = this_chat(session_work.list_chats())
        if not chat:
            print("This isn't a MARVIN chat in a WezTerm tab on this Mac, so there's nothing to talk to.")
            return 1
        tie(chat, pane=os.environ.get("WEZTERM_PANE"), socket=os.environ.get("WEZTERM_UNIX_SOCKET"), name=given.name, about=given.about)
        for line in refresh():
            _say(line, False)
        mine = connected().get(chat, {})
        if mine.get("about"):
            print(f"It knows this chat as {mine.get('name')}: {mine['about']}{_age(mine)}.")
        others = [c.get("name") or "another chat" for k, c in connected().items() if k != chat]
        print("Talk mode is on: the Dot now talks to this chat" + (f", and to {' and '.join(others)}." if others else "."))
        return 0
    if cmd == "leave" and not rest:
        import session_work
        chat = this_chat(session_work.list_chats())
        if chat:
            leave(chat)
        print("This chat is disconnected from the Dot." if chat else "This isn't a MARVIN chat in a WezTerm tab on this Mac.")
        return 0 if chat else 1
    if cmd == "off" and not rest:
        off()
        print("Talk mode is off.")
        return 0
    if cmd == "status" and not rest:
        print("\n".join(status()))
        return 0
    if cmd == "say":
        listen = rest[:1] == ["--ask"]
        text = speakable(" ".join(rest[1:] if listen else rest))
        chat = current()
        if chat and text and len(chats := connected()) > 1:
            import session_work
            me = this_chat(session_work.list_chats())
            if me in chats:      # with several connected, each says who it is; an answer to it comes back to it
                chat, text = me, f"{chats[me].get('name') or 'One of your chats'}: {text}"
        if not chat or not text:
            print("Not spoken: " + ("nothing fit to be heard." if chat else "talk mode is off."))
            return 1
        out = _say(text, listen)
        if not out.get("ok"):
            print(f"Not spoken: {out.get('why')}")
            return 1
        tie(chat)
        print("Spoken.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
