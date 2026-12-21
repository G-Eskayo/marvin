"""Room recordings through the Dot's own mic: the test every listening change must pass (marvin #1830).

    room_scenes.py list                          the scenes, and which are recorded
    room_scenes.py record <scene> [--agreed]     lines to read appear here; the Dot says when to start
    room_scenes.py score                         words heard right, and replies MARVIN would have given wrongly
    room_scenes.py delete <scene>|all

Each scene is lines to read out, so what was said, by whom, and whether it was meant for MARVIN is known beforehand.
Recordings stay on this machine, in ~/.local/share/marvin-satellite/rooms/: never uploaded, never in git. Nothing is
recorded except by this command, and the Dot says so first. A scene with a second person needs --agreed: they said yes.
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.error
import urllib.request
import wave
from pathlib import Path
from typing import Callable

ROOMS = Path.home() / ".local" / "share" / "marvin-satellite" / "rooms"
RECORD_URL = "http://127.0.0.1:8095/record"
WHISPER_URL = "http://127.0.0.1:8091"
TAKE_S = 18   # the Dot's controller closes the mic at 20 s, and the Dot itself after about a second of quiet

# (who, meant for MARVIN, words). "tv" is whatever the TV says: its words aren't known, only that they aren't ours.
SCENES: dict[str, dict] = {
    "near": {"setup": "You, about a metre from the Dot. Quiet room.", "lines": [
        ("owner", True, "What's the weather going to be tomorrow afternoon?"),
        ("owner", True, "And what about the day after that?"),
        ("owner", False, "I should probably take the bins out before it rains.")]},
    "far": {"setup": "You, across the room, in your normal voice.", "lines": [
        ("owner", True, "How long until my next meeting?"),
        ("owner", False, "Where did I leave my keys this time?"),
        ("owner", True, "Set a timer for twenty minutes.")]},
    "tv": {"setup": "Just the TV, at your usual volume, with people talking. Say nothing.", "lines": [("tv", False, None)]},
    "over-tv": {"setup": "The same show still on. You, from where you'd normally sit.", "lines": [
        ("tv", False, None), ("owner", True, "What did we finish yesterday?"),
        ("owner", False, "I've seen this one before."), ("owner", True, "Read me my list for today.")]},
    "about": {"setup": "You, talking about MARVIN, not to it. As if to a friend.", "lines": [
        ("owner", False, "Marvin finally sounds like a person now."),
        ("owner", False, "I told Marvin to stop doing that last week."),
        ("owner", True, "Marvin, what's on my calendar today?")]},
    "two": {"setup": "You and someone else, talking to each other.", "second_person": True, "lines": [
        ("owner", False, "What do you want to do for dinner?"), ("guest", False, "Something quick, I'm starving."),
        ("owner", True, "What's open near here right now?"), ("guest", False, "Ask it if they deliver.")]},
    "music": {"setup": "Music playing, with singing.", "lines": [
        ("owner", True, "Turn it down a little."), ("owner", False, "I love this song.")]},
    "languages": {"setup": "You, switching languages the way you naturally would.", "lines": [
        ("owner", True, "¿Qué tiempo hace hoy?"), ("owner", True, "How do you say good morning in Hebrew?"),
        ("owner", False, "Boker tov.")]},
}


def words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+(?:'[^\W_]+)?", (text or "").lower().replace("’", "'"))


def word_errors(said: list[str], heard: list[str]) -> int:
    """Words changed, missed or made up (edit distance)."""
    row = list(range(len(heard) + 1))
    for i, a in enumerate(said, 1):
        prev, row[0] = row[0], i
        for j, b in enumerate(heard, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (a != b))
    return row[-1]


def missing(name: str, heard: str) -> list[str]:
    """The lines that can't be found in what was heard (up to a third of a line's words may differ)."""
    got, out = words(heard), []
    for _, _, text in SCENES[name]["lines"]:
        line = words(text)
        n = len(line)
        if n and min((word_errors(line, got[i:i + n]) for i in range(max(1, len(got) - n + 1))), default=n) > n * 0.34:
            out.append(text)
    return out


def score_scene(name: str, heard: str) -> dict:
    """How well the words came through. Not possible while a TV or music adds words of its own: then it counts only
    how many of the spoken lines can be found in what was heard."""
    lines = SCENES[name]["lines"]
    spoken = [words(t) for _, _, t in lines if t]
    got = words(heard)
    out: dict = {"scene": name, "lines": len(lines), "forMarvin": sum(1 for _, m, _ in lines if m),
                 "notForMarvin": sum(1 for _, m, _ in lines if not m)}
    out["linesFound"], out["linesSpoken"] = len(spoken) - len(missing(name, heard)), len(spoken)
    if spoken and name not in ("over-tv", "music"):
        said = [w for line in spoken for w in line]
        out["wordErrorPct"] = round(100 * word_errors(said, got) / len(said), 1)
    return out


def recorded(name: str, root: Path = ROOMS) -> list[Path]:
    return sorted(root.glob(f"{name}-*.wav"))


def delete(name: str, root: Path = ROOMS) -> int:
    """Only this tool's own recordings: a known scene's name, a dash, and the time it was made."""
    names = list(SCENES) if name == "all" else [name]
    gone = 0
    for n in names:
        for p in recorded(n, root):
            if re.fullmatch(re.escape(n) + r"-\d{8}-\d{6}\.wav", p.name):
                p.unlink()
                gone += 1
    return gone


def save(name: str, pcm: bytes, rate: int, root: Path = ROOMS, now: Callable[[], time.struct_time] = time.localtime) -> Path:
    if name not in SCENES:
        raise ValueError(f"no scene called {name!r}")
    root.mkdir(parents=True, exist_ok=True)
    root.chmod(0o700)
    path = root / f"{name}-{time.strftime('%Y%m%d-%H%M%S', now())}.wav"
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm[: len(pcm) & ~1])
    path.chmod(0o600)
    return path


def _transcribe(path: Path) -> str:
    edge = b"marvinroomscene"
    body = (b"--" + edge + b'\r\nContent-Disposition: form-data; name="response_format"\r\n\r\njson\r\n--' + edge
            + b'\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'
            + path.read_bytes() + b"\r\n--" + edge + b"--\r\n")
    req = urllib.request.Request(WHISPER_URL + "/inference", data=body, method="POST",
                                 headers={"Content-Type": "multipart/form-data; boundary=" + edge.decode()})
    return json.loads(urllib.request.urlopen(req, timeout=60).read()).get("text", "")


def _record(name: str) -> dict:
    req = urllib.request.Request(RECORD_URL, data=json.dumps({"scene": name}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        return json.loads(urllib.request.urlopen(req, timeout=60).read())
    except urllib.error.HTTPError as err:
        return json.loads(err.read())
    except (OSError, ValueError) as err:
        return {"ok": False, "why": f"the Dot's program isn't answering ({err})"}


def main(argv: list[str]) -> int:
    cmd, rest = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "list" and not rest:
        for n, sc in SCENES.items():
            print(f"{n:10} {len(recorded(n))} recorded   {sc['setup']}")
        return 0
    if cmd == "record" and rest and rest[0] in SCENES:
        name, scene = rest[0], SCENES[rest[0]]
        if scene.get("second_person") and "--agreed" not in rest:
            print("This scene records someone else. Ask them first, then add --agreed.")
            return 1
        print(f"\n{scene['setup']}\nWhen the Dot says \"Recording\", read these with a short breath between them.\n"
              f"It stops when you pause for about a second, or after {TAKE_S} seconds:\n")
        for who, _, text in scene["lines"]:
            if text:
                print(f"  {'You' if who == 'owner' else 'Them'}:  {text}")
        out = _record(name)
        if not out.get("ok"):
            print(f"\nNot recorded: {out.get('why')}")
            return 1
        print(f"\nSaved: {out['path']}")
        missed = missing(name, _transcribe(Path(out["path"])))
        if missed:
            print("Not heard (a long pause ends the recording early; noise can hide a line). Record it again if you like:")
            for text in missed:
                print(f"  {text}")
        elif any(t for _, _, t in scene["lines"]):
            print("Every line was heard.")
        return 0
    if cmd == "score" and not rest:
        rows = [(score_scene(n, heard), heard) for n in SCENES for p in recorded(n)[-1:] for heard in [_transcribe(p)]]
        if not rows:
            print("Nothing recorded yet.")
            return 1
        for r, heard in rows:
            errs = f"{r['wordErrorPct']}% of words wrong" if "wordErrorPct" in r else "other voices in the recording"
            print(f"{r['scene']:10} {r['linesFound']} of {r['linesSpoken']} lines came through, {errs}\n           heard: {heard.strip()[:200]}")
        wrong = sum(r["notForMarvin"] for r, _ in rows)
        print(f"\nToday MARVIN treats every line as meant for it, so {wrong} of {sum(r['lines'] for r, _ in rows)} would get a reply they shouldn't.")
        return 0
    if cmd == "delete" and len(rest) == 1 and (rest[0] == "all" or rest[0] in SCENES):
        print(f"Deleted {delete(rest[0])}.")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
