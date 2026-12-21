"""MARVIN in front of the chats: one thing said out loud can hold parts for several places (marvin #1842).

"Make the strip taller, oh and what's the weather, and the brief is too long" is one ramble with three parts. Each part
goes only where it belongs: to the chat whose work it's about, or to MARVIN itself for anything everyday. A chat never
gets words about something else.

The words are cut into pieces here and a small model on this machine only labels the pieces, so it can't lose, reword or
invent any. When it's slow, missing or answers nonsense, everything goes to the chat last talked to, as one message.
"""
from __future__ import annotations

import json
import re
import urllib.request
from dataclasses import dataclass
from typing import Callable

MODEL = "qwen2.5:3b"   # the voice's fast brain, which stays loaded: a second model would push it out
URL = "http://127.0.0.1:11434/api/chat"
LIMIT_S = 3.0
MARVIN, UNSURE = "marvin", "unsure"
MAX_CHATS = 6

# A new sentence, or a joining word that starts another request.
_CUT = re.compile(r"(?<=[.?!])\s+|,?\s+(?=(?:(?:and|but|oh|then),? )+(?:also|oh|tell|can you|could you|what's|what is|how's|remind|"
                  r"ask|add|move|set)\b)|,\s+(?=(?:also|oh)\b)", re.I)
# Two kinds need no model. Asked of MARVIN itself, whatever they mention:
_LEAD = r"^(?:(?:and|but|oh|then|also|so|okay|ok|hey|marvin|please|can you|could you|would you) )*"
_EVERYDAY = re.compile(_LEAD + r"(?:remind me\b|set (?:a|an|another|me a) (?:[a-z0-9]+ ){0,3}(?:timer|alarm)\b|(?:add|put) .* (?:on|to) (?:my|the) "
                       r"(?:shopping |grocery |to do |todo )?(?:list|calendar)\b|(?:whats|what s|what is|hows|how s|how is) the weather\b)")
# "Push it", with nothing before it: no telling which chat's.
_NO_CLUE = re.compile(_LEAD + r"(?:go ahead and |go )?(?:is |are )?(?:(?:do|push|merge|ship|send|run|fix|try|undo|redo|finish|start|stop|commit|close|open|"
                      r"check|delete) )?(?:it|that|this|that one|this one|them|those)(?: (?:done|ready|finished|working|again|now|yet|please|too|up))*$")
_JOINS = {"and", "but", "oh", "then", "also", "and oh", "and then", "oh and", "but oh", "and also"}
_OTHER = re.compile(r"^(?:no,? )?(?:not that one,? )?(?:i meant |that was for |send (?:it|that) to )?(?:the )?other (?:one|chat|tab)$")


@dataclass
class Part:
    who: str        # a chat's id, MARVIN or UNSURE
    words: str


def pieces(text: str) -> list[str]:
    out: list[str] = []
    for p in (p.strip() for p in _CUT.split(text)):
        if out and _plain(out[-1]) in _JOINS:      # cut between "and" and "oh": one joining phrase, so back together
            out[-1] += " " + p
        elif p:
            out.append(p)
    return out


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", text.lower())).strip()


def named(text: str, chats: dict[str, dict]) -> str | None:
    """The one chat this names, as in "tell the Echo Dot chat ..." or just "Echo Dot"."""
    said = f" {_plain(text)} "
    hits = [cid for cid, c in chats.items() if (n := _plain(c.get("name") or ""))
            and (said.strip() in (n, f"the {n}", f"{n} chat", f"the {n} chat", f"the {n} one")
                 or re.search(rf" (?:tell|ask|for|to) (?:the )?{re.escape(n)} | {re.escape(n)} (?:chat|tab) ", said))]
    return hits[0] if len(hits) == 1 else None


def other(text: str) -> bool:
    return bool(_OTHER.match(_plain(text)))


def _prompt(chats: list[dict]) -> str:
    keys = [chr(65 + i) for i in range(len(chats))]
    lines = [f"{k} = the {c['name']} work: {c['about']}" for k, c in zip(keys, chats)]
    either = " or ".join(keys)
    return "\n".join([
        "Each numbered piece is something a person said out loud. Label who it is for.", *lines,
        "M = everyday things: weather, time, facts, calendar events, reminders, workouts, timers, shopping, small talk",
        *([f'? = a request about work that could be {either} and gives no clue which ("merge that", "run the tests")'] if len(chats) > 1 else []),
        f"Talking about how the tools behave or should be built is {either}, not M. A piece that continues the one before gets the same label.",
        _MANY if len(chats) > 1 else _ONE])


# A worked example lifts a small model from 16 to 21 of 23 rambles sorted right. It's about neither chat on purpose.
_ONE = """Example, for another chat (A = the garden work: beds, watering):
1. The tomatoes need more water. 2. what is the weather tomorrow 3. the beds dry out, that should not happen 4. move my run to six
{"labels":["A","M","A","M"]}"""
_MANY = """Example, for other chats (A = the garden work: beds, watering; B = the car work: engine, tyres):
1. The tomatoes need more water. 2. what is the weather tomorrow 3. the tyres are worn, that should not happen 4. move my run to six 5. remind me to check the tyres 6. go ahead and do it
{"labels":["A","M","B","M","M","?"]}"""


def ask_model(system: str, user: str, labels: list[str], count: int, timeout: float = LIMIT_S) -> list[str]:
    schema = {"type": "object", "required": ["labels"], "properties": {"labels": {
        "type": "array", "minItems": count, "maxItems": count, "items": {"enum": labels}}}}
    body = {"model": MODEL, "stream": False, "keep_alive": "60m", "format": schema, "options": {"temperature": 0, "num_predict": 20 + 8 * count},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.loads(json.loads(urllib.request.urlopen(req, timeout=timeout).read())["message"]["content"])["labels"]


def sort(text: str, chats: dict[str, dict], last: str, model: Callable[..., list[str]] = ask_model) -> list[Part]:
    """What was said, as one part per place it belongs, in the order first mentioned. `last` is the chat last talked to."""
    if (one := named(text, chats)) and len(pieces(text)) == 1:
        return [Part(one, text)]
    known = {cid: c for cid, c in chats.items() if c.get("name") and c.get("about")}
    said = pieces(text)
    if last not in known or len(known) > MAX_CHATS or not said:
        return [Part(last, text)]    # the chat in use hasn't said what it's about: nothing to sort by
    keys = {chr(65 + i): cid for i, cid in enumerate(known)}
    labels = [*keys, "M", *(["?"] if len(known) > 1 else [])]
    try:
        got = model(_prompt(list(known.values())), " ".join(f"{i}. {p}" for i, p in enumerate(said, 1)), labels, len(said))
        if len(got) != len(said) or not set(got) <= set(labels):
            raise ValueError("labels don't fit")
    except Exception:  # noqa: BLE001 - whatever broke, nothing said may be lost
        return [Part(last, text)]
    parts: dict[str, list[str]] = {}
    for i, (piece, label) in enumerate(zip(said, got)):
        if _EVERYDAY.match(_plain(piece)):
            label = "M"
        elif i == 0 and len(said) == 1 and len(known) > 1 and _NO_CLUE.match(_plain(piece)):
            label = "?"
        elif label == "M" and _NO_CLUE.match(_plain(piece)):   # "do it" is about work, never small talk
            label = "?" if len(known) > 1 else next(k for k, c in keys.items() if c == last)
        who = named(piece, chats) or keys.get(label) or (MARVIN if label == "M" else UNSURE)
        parts.setdefault(who, []).append(piece)
    return [Part(who, " ".join(words)) for who, words in parts.items()]
