"""What each chat on the Dot is about, worked out on this machine, with no model asked (marvin #1868).

The ramble sorter (lib/voice_desk.py) can only send a part to the chat it's about if every chat says what it's about.
On 12-27 a chat was connected as "no name", so every part went to MARVIN or the one chat. Now a chat's topic comes from
its own work, first found of:

  1. its ticket's title: the number in its branch ("1857-day-planner"), the open PR for its branch ("Closes #N"), or
     the one ticket its first messages name. Titles come from the GitHub feed file already on this Mac.
  2. its branch ("voice/chat-topics" is "chat topics")
  3. its first messages ("help me plan the shed roof repair" is "shed roof repair")

The short name is what's said out loud ("chat topics has that"); the line is what the sorter reads. Nothing here reads
the network: the chat's folder and first messages are what the session hooks already keep (lib/session_work.py), the
branch is read from that folder, and titles from the feed file.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

FEED = Path.home() / ".claude" / "logs" / "github-feed.json"   # shared_github_state.FEED_PATH
MAX_ABOUT = 110
MAX_NAME_WORDS = 3
NOT_WORK = {"main", "master", "head", "develop", "trunk"}
_STOP = set("a an the and or but of to for in on at by with is are be it its it's this that these those my our your "
            "me i we you so then also just from into about what which when where how why can could would should will "
            "please let's lets let us need want some any each every all more less get got do does did going".split())
_VERBS = set("plan build make fix add write help look check work update finish start set try figure sort review change "
             "move create improve tidy clean debug test run ship see find show tell explain".split())
_ASKING = re.compile(r"^(?:(?:hey|hi|ok|okay|so|marvin|claude|please|can you|could you|would you|help me|i want to|"
                     r"i need to|i'd like to|let's|lets|we need to|we should|go ahead and)[\s,]+)+", re.I)
_SKIP = re.compile(r"^\s*(?:\[|/|<|$)")
_ORDINALS = ["two", "three", "four", "five", "six", "seven", "eight", "nine"]


@dataclass
class Topic:
    name: str        # said out loud: a few plain words
    about: str       # one line, for the sorter and for status
    source: str      # ticket, branch or messages


def ticket_of(branch: str | None) -> int | None:
    """The ticket a branch is named for: "1857-day-planner", "ticket/12-x", "fix #12"."""
    import session_work
    if n := session_work.ticket_from_branch(branch):
        return n
    m = re.search(r"(?:^|/)(\d+)(?:-|$)", branch or "")
    return int(m.group(1)) if m else None


def _plain_line(text: str) -> str:
    """Fit to be read out and shown on one line: no markdown, code marks or line breaks."""
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[`*_#|>~\[\]{}<]+", " ", text).replace("→", "to")
    text = re.sub(r"\s+", " ", text).strip(" .,:;-")
    if len(text) <= MAX_ABOUT:
        return text
    return text[:MAX_ABOUT].rsplit(" ", 1)[0].rstrip(" ,;:-")


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z']*", text.lower())


def _name(words: list[str]) -> str:
    keep = [w for w in words if w not in _STOP]
    while keep and keep[0] in _VERBS:
        keep = keep[1:]
    return " ".join(keep[:MAX_NAME_WORDS])


def _branch_words(branch: str) -> tuple[list[str], list[str]]:
    """(the last part's words, every part's words), numbers and "ticket" left out."""
    parts = [p for p in branch.split("/") if p]
    each = [[w for w in _words(p.replace("-", " ").replace("_", " ")) if w != "ticket"] for p in parts]
    return (each[-1] if each else []), [w for p in each for w in p]


def derive(work: dict, titles: Callable[[str, int], str | None],
           ticket_of_branch: Callable[[str, str], int | None] | None = None) -> Topic | None:
    """The chat's topic from its work, or None when nothing here says what it's about."""
    import session_work
    branch = str(work.get("branch") or "")
    branch = "" if branch.lower() in NOT_WORK else branch
    repo = work.get("repo")
    firsts = [m for m in (str(x) for x in work.get("first") or []) if not _SKIP.match(m)]
    last, every = _branch_words(branch) if branch else ([], [])

    def title(n: int | None) -> str | None:
        if not (repo and n):
            return None
        try:
            return titles(repo, n)
        except Exception:  # noqa: BLE001 - a broken lookup means the next clue, never a failure
            return None

    number = work.get("ticket") or ticket_of(branch)
    if not number and branch and repo and ticket_of_branch:
        try:
            number = ticket_of_branch(repo, branch)
        except Exception:  # noqa: BLE001
            number = None
    if not number:
        number = next((n for n in (session_work.ticket_in(m) for m in firsts) if n), None)
    if (said := title(number)):
        line = _plain_line(said)
        rest = line.split(":", 1)[-1]
        name = _name(last) or _name(_words(rest)) or _name(_words(line))
        if name:
            return Topic(name, line, "ticket")
    if (name := _name(last)):
        return Topic(name, _plain_line(f"the work on the {' '.join(every)} branch"), "branch")
    for m in firsts:
        line = _plain_line(_ASKING.sub("", m))
        if len([w for w in _words(line) if w not in _STOP]) >= 2 and (name := _name(_words(line))):
            return Topic(name, " ".join(line.split()[:15]), "messages")
    return None


def distinct(chats: dict[str, dict]) -> dict[str, str]:
    """A name per chat that no other connected chat shares. A name the chat gave itself is never changed; of the rest,
    the one connected first keeps the plain name, and the others get their folder's name or a number word."""
    import voice_desk
    plain = voice_desk._plain
    out: dict[str, str] = {}
    taken = {plain(c["name"]) for c in chats.values() if c.get("name") and c.get("topic_from") == "given"}
    for cid, c in chats.items():
        name = c.get("name") or ""
        if not name or c.get("topic_from") == "given":
            out[cid] = name
            continue
        if plain(name) in taken:
            folder = " ".join(_words(Path(str(c.get("cwd") or "")).name))
            tries = ([f"{name} {folder}"] if folder else []) + [f"{name} {o}" for o in _ORDINALS]
            name = next(t for t in tries if plain(t) not in taken)
        taken.add(plain(name))
        out[cid] = name
    return out


def where(work: dict) -> str:
    """Which chat, in words: by its folder."""
    cwd = Path(str(work.get("cwd") or ""))
    if not str(cwd) or cwd == Path.home():
        return "the one in the home folder"
    folder = " ".join(_words(cwd.name)) or "unnamed"
    return f"the one in the {folder} folder"


# ── what this Mac already knows: the session list and the GitHub feed ──────

def _feed(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(errors="replace"))
        return data.get("repos") or {} if isinstance(data, dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _value(entry, key):
    v = (entry or {}).get(key) if isinstance(entry, dict) else None
    return v.get("value") if isinstance(v, dict) else None


def feed_title(repo: str, number: int, path: Path = FEED) -> str | None:
    """A ticket's title from the feed file, open or recently closed. A stale feed is fine: titles rarely change."""
    board = _value(_feed(path).get(repo), "board")
    issues = board.get("issues") if isinstance(board, dict) else None
    hit = next((i for i in issues or [] if isinstance(i, dict) and i.get("number") == number), None)
    return str(hit["title"]) if hit and hit.get("title") else None


def feed_ticket_of_branch(repo: str, branch: str, path: Path = FEED) -> int | None:
    """The ticket the open PR for this branch closes."""
    import session_work
    prs = _value(_feed(path).get(repo), "prs")
    pr = next((p for p in prs or [] if isinstance(p, dict) and p.get("headRefName") == branch), None)
    m = re.findall(r"(?i)\b(?:closes|fixes|resolves)\s+#(\d+)", str((pr or {}).get("body") or ""))
    return int(m[0]) if len(set(m)) == 1 else session_work.ticket_in(str((pr or {}).get("title") or "")) if pr else None


def work(chat: str, git: Callable[[str], tuple[str | None, str | None]] | None = None) -> dict | None:
    """A connected chat's work, from the session list the hooks keep: its folder now, that folder's branch, and its
    first messages. None when the chat isn't in the list (it has closed, or the list can't be read)."""
    import session_work
    git = git or session_work._git_info
    try:
        st = json.loads(Path(session_work.STATE_PATH).read_text())
        recs = st.get("chats") or {}
        key, rec = next((k, r) for k, r in recs.items() if isinstance(r, dict) and session_work.chat_id(k) == chat)
    except (OSError, ValueError, AttributeError, StopIteration):
        return None
    sess = (st.get("sessions") or {}).get(str(rec.get("session") or "")) or {}
    cwd = str(sess.get("cwd") or rec.get("cwd") or "")
    repo, branch = git(cwd) if cwd else (None, None)
    return {"cwd": cwd, "repo": repo or rec.get("repo"), "branch": branch, "ticket": ticket_of(branch),
            "first": list(sess.get("first") or []) or ([sess["request"]] if sess.get("request") else [])}
