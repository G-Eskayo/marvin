"""Live words: what the owner says in talk mode, shown as they say it, in a strip under the chat (marvin #1842).

    live_words.py strip      what runs inside the strip; the Dot's program opens it when a talk-mode turn starts

The Dot's program (lib/marvin_satellite.py) transcribes the turn so far a couple of times a second and puts the words
here; the strip follows them over GET /live on this machine and closes itself when the turn is over. The words live in
memory only: never logged, never written down. What reaches the chat is the full transcription at the end, not these.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import textwrap
import threading
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

URL = "http://127.0.0.1:8095/live"
HEADER = "X-Marvin-Live"   # a web page can't send this without asking first, and is refused
ROWS = 5                   # one for the state, the rest for words
LINGER_S = 4.0             # how long the finished line stays before the strip closes
QUIET_S = 40.0             # nothing at all for this long: close

# Each state is a mark and words, so colour is never the only sign.
STATES = {
    "open": "● Listening",
    "waiting": "… Waiting for you to go on",
    "sending": "→ Sending",
    "sent": "✓ Sent to the chat",
    "held": "✓ Kept. It goes to the chat as soon as it's free",
    "missed": "✕ Didn't catch that",
    "over": "✓ Done",
}
OVER = {"sent", "held", "missed", "over"}


def _same(a: str, b: str) -> bool:
    plain = lambda w: re.sub(r"\W", "", w).lower()  # noqa: E731
    return plain(a) == plain(b)


class Words:
    """What has been said so far: `settled` words, and `open` ones that may still change.

    Words settle for good at a pause. Until then, a word settles once two readings in a row agree on it and every
    word before it.
    """

    def __init__(self):
        self.kept = ""
        self._last: list[str] = []
        self._firm = 0

    def hear(self, text: str, pause: bool = False) -> None:
        now = text.split()
        if pause:
            self.kept = " ".join([self.kept, *now]).strip()
            self._last, self._firm = [], 0
            return
        agreed = 0
        for a, b in zip(self._last, now):
            if not _same(a, b):
                break
            agreed += 1
        self._firm = min(max(self._firm, agreed), len(now))
        self._last = now

    @property
    def settled(self) -> str:
        return " ".join([self.kept, *self._last[:self._firm]]).strip()

    @property
    def open(self) -> str:
        return " ".join(self._last[self._firm:])


class Live:
    """The one line being said right now, for whoever is following. Nothing older is kept."""

    def __init__(self):
        self._more = threading.Condition()
        self._now = {"state": "over", "settled": "", "open": "", "note": ""}
        self._n = 0
        self.followers = 0

    def put(self, state: str, settled: str = "", open: str = "", note: str = "") -> None:
        new = {"state": state, "settled": settled, "open": open, "note": note}
        with self._more:
            if new != self._now:
                self._now = new
                self._n += 1
                self._more.notify_all()

    def follow(self, patience_s: float = 1.0):
        """The state now, then every change. Repeats itself when nothing changes, so a closed strip is noticed."""
        with self._more:
            self.followers += 1
        seen = -1
        try:
            while True:
                with self._more:
                    self._more.wait_for(lambda: self._n != seen, patience_s)
                    now, seen = dict(self._now), self._n
                yield now
        finally:
            with self._more:
                self.followers -= 1


# ── The strip ────────────────────────────────────────────────────────────────

BLUE, WHITE, GREY, OFF = "\x1b[1;38;2;125;207;255m", "\x1b[1;38;2;255;255;255m", "\x1b[3;38;2;154;165;206m", "\x1b[0m"


def _clean(text: str) -> str:
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text)


def draw(now: dict, cols: int, rows: int) -> str:
    """The whole strip as one string. The newest words always show; older ones scroll off the top."""
    settled, loose = _clean(now.get("settled", "")).split(), _clean(now.get("open", "")).split()
    state = _clean(now.get("note") or STATES.get(now.get("state"), ""))[:max(cols - 2, 1)]
    lines = textwrap.wrap(" ".join(settled + loose), max(cols - 2, 10))
    left, out = len(settled), []
    for line in lines:
        words = line.split(" ")
        firm, soft = words[:max(left, 0)], words[max(left, 0):]
        left -= len(words)
        out.append(" " + (WHITE + " ".join(firm) + OFF if firm else "") + (" " if firm and soft else "")
                   + (GREY + " ".join(soft) + OFF if soft else ""))
    shown = out[-max(rows - 1, 1):]
    return "\x1b[?25l\x1b[H" + "\r\n".join(f"{x}\x1b[K" for x in [f" {BLUE}{state}{OFF}", *shown]) + "\x1b[J"


def strip(url: str = URL, out=sys.stdout, clock=time.monotonic, connect=None) -> int:
    connect = connect or (lambda: urllib.request.urlopen(urllib.request.Request(url, headers={HEADER: "1"}), timeout=5.0))
    ends, before = clock() + QUIET_S, None
    try:
        with connect() as feed:
            while clock() < ends:
                line = feed.readline()   # at least once a second
                if not line:
                    return 0   # the Dot's program stopped, or talk mode ended
                now = json.loads(line)
                size = shutil.get_terminal_size((80, ROWS))
                out.write(draw(now, size.columns, size.lines))
                out.flush()
                if now != before:
                    ends, before = clock() + (LINGER_S if now["state"] in OVER else QUIET_S), now
    except (OSError, ValueError, KeyboardInterrupt):
        pass
    return 0


def open_strip(pane: int, socket: str | None, wezterm=None) -> bool:
    """Opens the strip under the chat and hands the keyboard straight back to the chat. False if it couldn't."""
    import wezterm_cli
    wez = wezterm or wezterm_cli.Wezterm(socket=socket or None)
    try:
        new = wez.split_pane(pane, [sys.executable, str(Path(__file__).resolve()), "strip"], direction="bottom", cells=ROWS)
        wez.focus_above(new)
        return True
    except (wezterm_cli.WeztermError, ValueError, OSError):
        return False


if __name__ == "__main__":
    os._exit(strip()) if sys.argv[1:] == ["strip"] else print(__doc__)
