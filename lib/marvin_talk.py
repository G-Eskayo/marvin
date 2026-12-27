"""Talk mode: speak to the open MARVIN chat through an Echo Dot; the terminal shows what's worth seeing (marvin #1819).

    marvin-talk on [--name "Echo Dot" --about "how the Dot listens and talks"]
                               connect the chat this is run in (typed there as /talk). Several can be connected: each part
                               of what's said goes to the chat it's about, and everyday things to MARVIN (lib/voice_desk.py)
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
NOTE = "[by voice, through the Dot] "
STOP = re.compile(r"^(please )?(stop|end|turn off|exit|leave) (talk mode|talking to the terminal|talking to the chat)( please)?$")

LINES = {
    "sent": "On it.",
    "off": "Okay. Talk mode is off.",
    "busy": "That chat is busy. I'll pass that on when it's free.",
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
    spot = {"pane": mine["pane"], "socket": mine.get("socket")} if mine.get("pane") else {}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"chat": chat, "at": now(), **spot, "chats": chats}))
    tmp.replace(path)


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


def held_file(path: Path = STATE) -> Path:
    """Where what's waiting for a busy chat is kept, beside the talk-mode file, so a restart loses none of it."""
    return path.with_name("held.json")


def the(name: str | None) -> str:
    """How the Dot names a chat in a sentence: "the garden chat", or "that chat" when it has no name."""
    return f"the {name} chat" if name and name != "the chat" else "that chat"


def _cap(line: str) -> str:
    return line[:1].upper() + line[1:]


class Held:
    """What was said while a chat was busy, until it can take it: on disk, in order, delivered as one message
    (marvin #1870). It goes only when delivered, when the owner says to drop it, or when the chat closes, and the Dot
    says so for the last two. A permission prompt is never typed into: chat_send refuses, and this waits."""

    TRIES = 3                  # sends refused for a reason that isn't "busy" before the words are said back instead
    SLOW_AFTER_S = 600         # after ten minutes of waiting, it looks less often
    SLOW_EVERY_S = 15.0

    def __init__(self, send, ready, path: Path, every_s: float = 2.0, tell=None):
        self._send, self._ready, self._path, self._file = send, ready, path, held_file(path)
        self._every = every_s
        self.tell = tell                         # how the Dot speaks up by itself; without one, the next turn says it
        self.news: list[str] = []
        self._names: dict[str, str] = {}
        self._lines: dict[str, list[str]] = self._load()
        self._tasks: dict[str, object] = {}
        self._sending: set[str] = set()
        self._order: list[str] = list(self._lines)   # the chat something was last held for, last

    def _load(self) -> dict[str, list[str]]:
        try:
            chats = json.loads(self._file.read_text()).get("chats")
        except (OSError, ValueError, AttributeError):
            return {}
        out = {}
        for cid, c in (chats.items() if isinstance(chats, dict) else ()):
            lines = c.get("lines") if isinstance(c, dict) else None
            kept = [x for x in lines if isinstance(x, str) and x.strip()] if isinstance(lines, list) else []
            if kept:
                out[str(cid)] = kept
                if isinstance(c.get("name"), str):
                    self._names[str(cid)] = c["name"]
        return out

    def _save(self) -> None:
        body = {"chats": {cid: {"name": self._names.get(cid), "lines": lines}
                          for cid, lines in self._lines.items() if lines}}
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._file.with_suffix(".tmp")
            tmp.write_text(json.dumps(body))
            tmp.replace(self._file)
        except OSError:
            pass   # in memory it still waits; the disk copy is for a restart

    def lines(self, chat: str) -> list[str]:
        return self._lines.get(chat, [])

    def waiting(self) -> dict[str, list[str]]:
        return {cid: list(lines) for cid, lines in self._lines.items() if lines}

    def last(self) -> str | None:
        """The chat something was most recently held for."""
        return next((c for c in reversed(self._order) if self._lines.get(c)), None)

    def drop(self, chat: str, text: str) -> bool:
        """Takes back something not delivered yet. False if the chat already has it."""
        if text not in self._lines.get(chat, []):
            return False
        self._lines[chat].remove(text)
        self._save()
        return True

    def forget(self, chat: str) -> list[str]:
        """Drops everything waiting for a chat, because the owner said to."""
        if chat in self._sending:
            return []      # already on its way into the chat: it can't be taken back, so say nothing was dropped
        gone = self._lines.pop(chat, [])
        if gone:
            self._save()
            if (task := self._tasks.pop(chat, None)) is not None:
                task.cancel()
        return gone

    def keep(self, chat: str, text: str, name: str | None = None) -> None:
        self._lines.setdefault(chat, []).append(text)
        if name:
            self._names[chat] = name
        self._order = [c for c in self._order if c != chat] + [chat]
        self._save()
        self._start(chat)

    def resume(self) -> None:
        """Starts delivering what a previous run left waiting. Needs a running event loop; without one it waits."""
        import asyncio
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        for chat in list(self._lines):
            self._start(chat)

    def _start(self, chat: str) -> None:
        import asyncio
        if chat not in self._tasks:
            self._tasks[chat] = asyncio.create_task(self._deliver(chat))

    def _speak(self, line: str) -> None:
        import asyncio
        said = self.tell(line) if self.tell else None
        if asyncio.iscoroutine(said):
            asyncio.ensure_future(said)
        elif not self.tell:
            self.news.append(line)

    def _end(self, chat: str, line: str) -> None:
        self._lines.pop(chat, None)
        self._save()
        self._speak(line)

    async def _deliver(self, chat: str) -> None:
        """Looks at the chat's state only while something is held; it ends with the last line delivered. Cancelled
        (the program stopping), what's waiting stays on disk for the next run."""
        import asyncio
        started, tries = time.monotonic(), 0
        try:
            while self._lines.get(chat):
                slow = time.monotonic() - started > self.SLOW_AFTER_S
                await asyncio.sleep(max(self._every, self.SLOW_EVERY_S) if slow else self._every)
                free = await asyncio.to_thread(self._ready, chat)
                if free is None:
                    return self._end(chat, _cap(f"{the(self._names.get(chat))} closed before I could pass on what you said for it."))
                if not free:
                    continue
                now = list(self._lines.get(chat, []))
                if not now:
                    return
                self._sending.add(chat)
                try:
                    did = outcome(await asyncio.to_thread(self._send, chat, "\n".join(now)))
                finally:
                    self._sending.discard(chat)
                if did == "sent":
                    del self._lines[chat][:len(now)]
                    self._save()
                    if current(self._path) == chat:
                        tie(chat, self._path)
                elif did == "gone":
                    return self._end(chat, _cap(f"{the(self._names.get(chat))} closed before I could pass on what you said for it."))
                elif did not in HOLDS:
                    tries += 1
                    if tries >= self.TRIES:
                        words = " ".join(" ".join(now).split())[:200]
                        return self._end(chat, f"I couldn't pass on what you said for {the(self._names.get(chat))}. It was: {words}")
        finally:
            if self._tasks.get(chat) is asyncio.current_task():
                self._tasks.pop(chat, None)
            if not self._lines.get(chat):
                self._lines.pop(chat, None)


_HELD: dict = {}


def _held_for(path: Path, make: Callable[[], Held]) -> Held:
    """One Held per waiting file in a running program, so two Dots never deliver the same thing twice. What the last
    run left waiting goes on its way when it's made."""
    import asyncio
    try:
        key = (str(held_file(path)), id(asyncio.get_running_loop()))
    except RuntimeError:
        return make()
    if key not in _HELD:
        for old in [k for k in _HELD if k[1] != key[1]]:
            del _HELD[old]                 # a new event loop is a new run: an old one's Held is done with
        _HELD[key] = make()
        _HELD[key].resume()
    return _HELD[key]


FORGET = re.compile(r"^(?:no,? |okay,? |ok,? |actually,? )?(?:never mind|forget (?:it|that|about (?:it|that))|"
                    r"(?:drop|scrap|cancel) (?:it|that)|don'?t (?:send|pass on|pass) (?:it|that|that on))"
                    r"(?: (?:on )?(?:for|to) (?P<who>.+?))?(?: please)?$")


def held_status(path: Path = STATE) -> list[str]:
    """For `status`: what's waiting for which chat."""
    held = Held(lambda c, t: {}, lambda c: None, path)
    names = {cid: c.get("name") for cid, c in connected(path).items()}
    return [f"  {len(lines)} {'thing' if len(lines) == 1 else 'things'} waiting to be passed on to "
            f"{the(names.get(cid) or held._names.get(cid))}" for cid, lines in held.waiting().items()]


def talking(ask: Callable[[str], AsyncIterator[str]], ready: Callable[[str], Awaitable[bool]] | None,
            send: Callable[[str, str], dict] = _send, path: Path = STATE,
            free: Callable[[str], bool | None] = _ready, every_s: float = 2.0, sort=None, clock=time.monotonic):
    """Wraps a Dot's brain: while talk mode is on, each part of what it hears goes to the chat it's about, and MARVIN
    answers the everyday parts itself. After each turn, `went` holds who got what, for the strip."""
    import asyncio
    import voice_desk
    sort = sort or voice_desk.sort
    held = _held_for(path, lambda: Held(send, free, path, every_s))
    unsure = {"words": "", "until": 0.0}      # a part nobody could place, until the owner says whose it is
    last: dict = {}                           # the last part sent to a chat, in case it was the wrong one

    names: dict[str, str] = {}                # kept after a chat closes, to be able to say which one did

    def name(chat: str) -> str:
        names.update({cid: c["name"] for cid, c in connected(path).items() if c.get("name")})
        return names.get(chat, "the chat")

    async def deliver(chat: str, words: str) -> str:
        # Something already waiting goes first, so this joins it rather than overtaking it.
        did = "busy" if held.lines(chat) else outcome(await asyncio.to_thread(send, chat, words))
        if did in HOLDS:
            held.keep(chat, words, names.get(chat))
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
        return {"sent": f"{name(chat)} has that.", "busy": _cap(f"{the(name(chat))} is busy. I'll pass that on when it's free."),
                "typing": f"{name(chat)} gets that once what you've typed there is sent or cleared.",
                "prompt": f"{name(chat)} needs you at the keyboard first. I'll pass that on after.",
                "gone": f"{name(chat)} has closed."}.get(did, f"I couldn't get that to {name(chat)}.")

    async def routed(text: str) -> AsyncIterator[str]:
        routed.went = []
        chat = current(path)
        while held.news:                       # what happened to something waiting, when the Dot couldn't say it then
            yield held.news.pop(0)
        if chat and STOP.match(re.sub(r"[^a-z ]", "", text.lower()).strip()):
            off(path)
            yield LINES["off"]
            return
        if chat and (drop := FORGET.match(voice_desk._plain(text).replace(" t ", "t "))) and held.last():
            chats = connected(path)
            whose = voice_desk.named(drop["who"], chats) if drop["who"] else held.last()
            if whose and held.forget(whose):
                yield f"Okay. I won't pass that on to {the(name(whose))}." if drop["who"] else "Okay. I won't pass that on."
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


def status(path: Path = STATE) -> list[str]:
    """Each connected chat and what it's about, then what's waiting to be passed on."""
    chat = current(path)
    if not chat:
        return ["off"]
    return [f"on, chat {chat}"] + [
        f"  {c.get('name') or 'no name'} ({cid}): {c.get('about') or 'has not said what it is about'}"
        for cid, c in connected(path).items()] + held_status(path)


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
