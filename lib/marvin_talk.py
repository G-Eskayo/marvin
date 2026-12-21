"""Talk mode: speak to the open MARVIN chat through an Echo Dot; the terminal shows what's worth seeing (marvin #1819).

    marvin-talk on             tie the Dots to the chat this is run in (typed there as /talk)
    marvin-talk say [--ask] "Three tests failed."      speak; --ask listens for the answer straight after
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
    "busy": "I'm still working, but I've got that. You're next.",
    "prompt": "There's a question on the screen that needs you at the keyboard. I'll pass that on after.",
    "typing": "You've got something half typed there. I'll pass that on once it's sent or cleared.",
    "gone": "That chat has closed, so talk mode is off.",
    "failed": "I couldn't get that into the chat.",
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


def where(path: Path = STATE) -> tuple[int, str | None] | None:
    """The WezTerm pane and socket of the chat being talked to, for the live words under it."""
    try:
        st = json.loads(path.read_text())
        return int(st["pane"]), st.get("socket")
    except (OSError, ValueError, KeyError, TypeError):
        return None


def tie(chat: str, path: Path = STATE, now: Callable[[], float] = time.time, pane: str | None = None,
        socket: str | None = None) -> None:
    spot = {"pane": pane, "socket": socket} if pane else {}
    if not spot and current(path, now) == chat and (at := where(path)):
        spot = {"pane": at[0], "socket": at[1]}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"chat": chat, "at": now(), **spot}))
    tmp.replace(path)


def off(path: Path = STATE) -> None:
    path.unlink(missing_ok=True)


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
            free: Callable[[str], bool | None] = _ready, every_s: float = 2.0):
    """Wraps a Dot's brain: while talk mode is on, what it hears goes to the chat instead, unless `ready` says it's
    something MARVIN answers by itself at once."""
    import asyncio
    held = Held(send, free, path, every_s)

    async def routed(text: str) -> AsyncIterator[str]:
        chat = current(path)
        if chat and STOP.match(re.sub(r"[^a-z ]", "", text.lower()).strip()):
            off(path)
            yield LINES["off"]
            return
        if not chat or (ready and await ready(text)):
            async for sentence in ask(text):
                yield sentence
            return
        # Something already waiting goes first, so this joins it rather than overtaking it.
        did = "busy" if held.lines(chat) else outcome(await asyncio.to_thread(send, chat, text))
        if did in HOLDS:
            held.keep(chat, text)
            tie(chat, path)
        elif did == "gone":
            off(path)
        elif did == "sent":
            tie(chat, path)
        yield LINES[did]
    routed.held = held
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


def main(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "on" and not rest:
        import session_work
        chat = this_chat(session_work.list_chats())
        if not chat:
            print("This isn't a MARVIN chat in a WezTerm tab on this Mac, so there's nothing to talk to.")
            return 1
        tie(chat, pane=os.environ.get("WEZTERM_PANE"), socket=os.environ.get("WEZTERM_UNIX_SOCKET"))
        print("Talk mode is on: the Dot now talks to this chat.")
        return 0
    if cmd == "off" and not rest:
        off()
        print("Talk mode is off.")
        return 0
    if cmd == "status" and not rest:
        chat = current()
        print(f"on, chat {chat}" if chat else "off")
        return 0
    if cmd == "say":
        listen = rest[:1] == ["--ask"]
        text = speakable(" ".join(rest[1:] if listen else rest))
        chat = current()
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
