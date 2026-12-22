#!/usr/bin/env python3
# marvin: pack: core | summary: Proposes a realistic plan for one day from calendar and Reminders dumps; changes neither
"""day_planner.py — a realistic plan for one day, proposed and never applied (marvin#1857).

    day_planner.py --date 2026-12-22 cal.txt reminders.json     print the plan, write the changes file

In: the calendar dump (`2026-12-22 Tue 10:00-11:00 | Title | Calendar / Account [| repeats]`, or `00:00 all-day`) and
the JSON "MARVIN Reminders.app" writes. Out: the plan in plain words, and a changes file in that app's own format, to
run only after the owner says yes. Nothing here touches either app.

What it holds to:
  - Calendar events are fixed, workouts included: tasks go around them, and a clash between events is only reported.
  - Tasks can move. One turns hard when few days it could still be done on are left before its deadline ("by Jan 8").
    Weekends and public holidays don't count for a place that is closed then ("Mon-Fri 9-5").
  - A gap covers the whole change of place: a shower after a workout, the drive, and a breather. The dumps carry no
    travel times, so a length or drive not written in the task ("45 min", "20 min drive") is a default, and the plan
    says when a drive was guessed.
  - About three tasks a day. The rest get a day with room, so nothing piles up as overdue.
  - Moving to another day is counted in the task's note. The third move is a question instead.

Cost: each placement tries every order of at most MAX_TASKS tasks over a 5-minute grid of one day.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from itertools import permutations
from pathlib import Path

DAY_START, DAY_END = time(9), time(20)  # when tasks are placed, unless the owner gave one a time outside this
TASKS_A_DAY = 3
MAX_TASKS = 5  # only tasks on their last possible day may go past TASKS_A_DAY
MOVES_BEFORE_ASKING = 2
HARD_WITHIN_DAYS = 2  # this many usable days left after today, or fewer: a soft task is now hard
LOOK_AHEAD_DAYS = 14

STEP = timedelta(minutes=5)
TASK_MIN, TRAVEL_MIN = 30, 30
UNKNOWN_PLACE_MIN = 15  # a meeting whose place the dump doesn't say
BREATHER_MIN = 10
SHOWER_HOME_MIN, SHOWER_PUBLIC_MIN = 15, 30
FLIGHT_BEFORE_MIN, FLIGHT_AFTER_MIN = 120, 60


class PlanError(ValueError):
    """The input can't be planned from (a failed dump, a day already over)."""


@dataclass
class Entry:
    """Something with a time. `before`/`after` are minutes of travel to and from it."""
    title: str
    start: datetime
    end: datetime
    kind: str  # event | workout | task
    before: int = 0
    after: int = 0
    public: bool = True  # seen by other people, so a workout before it needs the full shower
    hard: bool = False
    why: str = ""

    @property
    def leave(self) -> datetime | None:
        return self.start - timedelta(minutes=self.before) if self.kind == "task" and self.before else None


@dataclass
class Task:
    title: str  # exactly as Reminders has it
    list: str
    notes: str
    due: date | None
    at: time | None
    minutes: int
    travel: int
    travel_guessed: bool
    hours: dict[int, list[tuple[int, int]]] | None
    deadline: date | None
    moves: int
    days_left: int | None = None  # usable days after the planned one, up to the deadline

    @property
    def name(self) -> str:
        return _plain(self.title)

    @property
    def hard(self) -> bool:
        return self.days_left is not None and self.days_left <= HARD_WITHIN_DAYS

    @property
    def last_day(self) -> bool:
        return self.days_left == 0


@dataclass
class Plan:
    day: date
    entries: list[Entry] = field(default_factory=list)
    all_day: list[str] = field(default_factory=list)
    moved: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    offers: list[str] = field(default_factory=list)  # undated Next tasks, when there is room
    ops: list[dict] = field(default_factory=list)


# ── words ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _plain(text: str) -> str:
    """One printable line: a title from an email can hold newlines or terminal control characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _clock(t: datetime | time) -> str:
    return f"{t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def _date(d: date) -> str:
    return f"{d:%b} {d.day}"


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


_DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_DAY = r"(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs?(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)s?"
_DASH = r"\s*(?:-|–|—|to|through)\s*"
_SPAN = rf"(?:weekdays|weekends|daily|every\s?day|{_DAY}(?:{_DASH}{_DAY})?(?:(?:\s*,\s*|\s*(?:&|and)\s*){_DAY})*)"
_TIME = r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?"
_HOURS = re.compile(rf"\b({_SPAN})\s*[:,]?\s*{_TIME}{_DASH}{_TIME}(?![\d:])", re.I)
_OPEN_DAYS = re.compile(rf"\bopen\s+({_SPAN})\b|\b({_SPAN})\s+only\b", re.I)


def _days_in(span: str) -> set[int]:
    span = span.lower()
    if span.startswith("weekday"):
        return set(range(5))
    if span.startswith("weekend"):
        return {5, 6}
    if span.startswith(("daily", "every")):
        return set(range(7))
    out: set[int] = set()
    for part in re.split(r"\s*(?:,|&|\band\b)\s*", span):
        ends = [_DAYS.index(d[:3]) for d in re.findall(_DAY, part)]
        if len(ends) == 2:
            out |= {(ends[0] + i) % 7 for i in range((ends[1] - ends[0]) % 7 + 1)}
        else:
            out |= set(ends)
    return out


def _clock_range(h1: str, m1: str | None, ap1: str | None, h2: str, m2: str | None, ap2: str | None) -> tuple[int, int] | None:
    """Minutes since midnight. "9-5" is a working day and "1-5pm" an afternoon: the reading that runs forward wins."""
    def minute(h: str, m: str | None, half: str | None) -> int | None:
        hour, mins = int(h), int(m or 0)
        if mins > 59 or hour > 24 or (half and not 1 <= hour <= 12):
            return None
        if half:
            hour = hour % 12 + (12 if half[0].lower() == "p" else 0)
        return hour * 60 + mins

    end = minute(h2, m2, ap2)
    start = minute(h1, m1, ap1)
    if start is None or end is None:
        return None
    if not ap1 and ap2 and int(h1) <= 12:
        same_half = minute(h1, m1, ap2) if int(h1) else None
        if same_half is not None and same_half < end:
            start = same_half
    elif not ap1 and not ap2 and int(h1) < 7 and len(h1) == 1:
        start += 720
    if not ap2 and end <= start and end <= 720:
        end += 720
    return (start, end) if start < end <= 1440 else None


def business_hours(text: str) -> dict[int, list[tuple[int, int]]] | None:
    """Opening times per weekday (0 is Monday) in minutes, [] when closed; None when the text gives none."""
    found: dict[int, list[tuple[int, int]]] = {}
    for m in _HOURS.finditer(text):
        span = _clock_range(*m.groups()[1:])
        for d in _days_in(m[1]) if span else ():
            if span not in found.setdefault(d, []):
                found[d].append(span)
    if not found:
        for m in _OPEN_DAYS.finditer(text):
            if not _HOURS.match(text, m.start(1) if m[1] else m.start(2)) and not re.match(r"\s*\d", text[m.end():]):
                found.update({d: [(540, 1020)] for d in _days_in(m[1] or m[2])})
    return {d: sorted(found.get(d, [])) for d in range(7)} if found else None


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
          r"|nov(?:ember)?|dec(?:ember)?)")
_DEADLINE = re.compile(
    rf"\b(by|before|deadline(?:\s+is)?|due(?:\s+(?:by|on))?|no later than|expires(?:\s+on)?|closes(?:\s+on)?)\s*:?\s*"
    rf"(?:{_DAY}\.?,?\s+)?(?:(\d{{4}})-(\d{{2}})-(\d{{2}})(?!\d)|({_MONTH})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?(?!\w)(?:,?\s*(\d{{4}})\b)?)",
    re.I)


def deadline(text: str, day: date) -> date | None:
    """The earliest deadline written in the text. A date with no year is the one coming up, or just gone by."""
    found = []
    for m in _DEADLINE.finditer(text):
        word, iy, im, idd, month, md, my = m.groups()
        try:
            if iy:
                d = date(int(iy), int(im), int(idd))
            else:
                year, mon = int(my or day.year), _MONTHS.index(month[:3].lower()) + 1
                options = [date(y, mon, int(md)) for y in ([year] if my else [year - 1, year, year + 1])
                           if not (mon == 2 and int(md) == 29) or y % 4 == 0]
                d = next((o for o in options if my or o >= day - timedelta(days=60)), None)
        except ValueError:
            continue
        if d:
            found.append(d - timedelta(days=1) if word.lower() == "before" else d)
    return min(found, default=None)


_MOVED = re.compile(r"\bmoved from\b[^\n(]*(?:\((\d+)(?:st|nd|rd|th) move\))?", re.I)


def _moves(notes: str) -> int:
    marks = _MOVED.findall(notes)
    return max([len(marks), *(int(n) for n in marks if n)])


_LENGTH = re.compile(r"(?:\d+\s*(?:-|–|to)\s*)?(\d+(?:\.\d+)?)\s*(hours?|hrs?|h|minutes?|mins?)\b(?:\s*(?:and\s*)?(\d+)\s*(?:minutes?|mins?)\b)?", re.I)
_DRIVE = re.compile(r"(?:\d+\s*(?:-|–|to)\s*)?(\d+)\s*(?:minutes?|mins?)\s+(?:drive|walk|ride|travel|away|each way|by (?:car|bus|train|bike))\b"
                    r"|\b(?:drive|travel(?: time)?)\s*[:=]?\s*(?:\d+\s*(?:-|–|to)\s*)?(\d+)\s*(?:minutes?|mins?)\b", re.I)


def _length(text: str) -> int | None:
    for m in _LENGTH.finditer(text):
        if re.search(r"\b(?:within|in|every|for the next|after)\s+(?:about\s+)?$", text[:m.start()], re.I) or \
                re.match(r"\s*(?:before|after|ago|early|notice)\b", text[m.end():], re.I):
            continue  # "within 24 hours", "30 min before": not how long it takes
        mins = float(m[1]) * (60 if m[2].lower().startswith("h") else 1) + int(m[3] or 0)
        if 5 <= mins <= 480:
            return round(mins)
    return None


_AT_HOME = re.compile(r"^\W*(?:call|phone|ring|email|e-mail|text|message)\b|\b(?:online|website|web ?site)\b", re.I)
_GO_OUT = re.compile(r"\b(?:visit|go to|pick up|drop off|drive to|return .* to|in person)\b", re.I)
_MAPS = re.compile(r"https?://(?:maps\.|(?:www\.)?google\.[a-z.]+/maps|goo\.gl/maps)", re.I)
_ADDRESS = re.compile(r"\b\d+\s+(?:[NSEW]\.?\s+)?(?:[A-Z0-9][\w'.]*\s+){1,4}(?:St|Street|Ave|Avenue|Blvd|Boulevard|Rd|Road|Dr|Drive|Ln|Lane"
                      r"|Way|Pkwy|Parkway|Ct|Court|Pl|Place|Hwy)\b")


def _travel(title: str, notes: str, url: str) -> tuple[int, bool]:
    """(minutes each way, whether that is a guess). 0 is a task done at home."""
    if m := _DRIVE.search(notes):
        return min(int(m[1] or m[2]), 240), False
    if _AT_HOME.search(title):
        return 0, False
    out = _MAPS.search(f"{url} {notes}") or _ADDRESS.search(f"{title}\n{notes}") or _GO_OUT.search(title)
    return (TRAVEL_MIN, True) if out else (0, False)


# ── the dumps ─────────────────────────────────────────────────────────────────────────────────────────────────

_WHEN = re.compile(r"(\d{4}-\d{2}-\d{2})\s+\w{3}\s+(?:(\d{2}:\d{2})-(\d{2}:\d{2})|(?:\d{2}:\d{2}\s+)?all-day)$")
_WORKOUT = re.compile(r"\b(?:gym|workout|cardio|ruck|kettlebells?|yoga|swim|jog|dog walk|second chance|strength training"
                      r"|(?:easy|long|morning|evening|trail|tempo) run)\b|^\s*run\s*$|^\s*recovery\b", re.I)
_ONLINE = re.compile(r"\b(?:zoom|call|online|webinar|virtual|video|phone|google meet|teams)\b", re.I)
_OUT_EVENT = re.compile(r"\b(?:dentist|doctor|dr|clinic|appointment|appt|haircut|lunch|dinner|brunch|breakfast|visit|interview"
                        r"|concert|party|church|vet|movie)\b", re.I)
_FLIGHT = re.compile(r"\bflight\b", re.I)
_AWAY_ALL_DAY = re.compile(r"\b(?:trip|travel|travell?ing|vacation|out of town|away)\b", re.I)
_CLOSED = re.compile(r"(?:new year'?s day|(?:martin luther king|mlk).*|president'?s'? day|washington'?s birthday|memorial day|juneteenth"
                     r"|independence day|labor day|columbus day|indigenous peoples'? day|veterans day|thanksgiving(?: day)?|christmas(?: day)?)"
                     r"(?:\s*\(?observed\)?)?", re.I)


@dataclass
class _Calendar:
    timed: list[Entry]
    all_day: list[tuple[date, str]]
    last: date | None
    unread: int

    def on(self, day: date) -> list[Entry]:
        lo = datetime.combine(day, time())
        return [e for e in self.timed if e.start < lo + timedelta(days=1) and e.end > lo]

    def closed(self, day: date) -> bool:
        return any(d == day and _CLOSED.fullmatch(t.replace("’", "'").strip()) for d, t in self.all_day)


def _event(title: str, start: datetime, end: datetime) -> Entry:
    if _WORKOUT.search(title):
        return Entry(title, start, end, "workout")
    if _FLIGHT.search(title):
        return Entry(title, start, end, "event", FLIGHT_BEFORE_MIN, FLIGHT_AFTER_MIN)
    travel = 0 if _ONLINE.search(title) else TRAVEL_MIN if _OUT_EVENT.search(title) else UNKNOWN_PLACE_MIN
    return Entry(title, start, end, "event", travel, travel)


def _read_calendar(text: str) -> _Calendar:
    cal = _Calendar([], [], None, 0)
    seen = set()
    for line in text.lstrip("\ufeff").splitlines():
        line = line.strip()
        if not line or line.startswith("CAL ") or line.lower() == "granted true":
            continue
        if line.lower().startswith("granted"):
            raise PlanError("The calendar dump has no permission to read the calendar, so the day can't be planned.")
        parts = line.split(" | ")
        when = _WHEN.match(parts[0].strip())
        rest = parts[1:-1] if len(parts) > 3 and parts[-1].strip() == "repeats" else parts[1:]
        try:
            if not when or len(rest) < 2:
                raise ValueError
            day = date.fromisoformat(when[1])
            title = _plain(" | ".join(rest[:-1])) or "(no title)"
            if when[2]:
                start, end = (datetime.combine(day, time.fromisoformat(t)) for t in when.group(2, 3))
        except ValueError:
            cal.unread += 1
            continue
        cal.last = max(cal.last or day, day)
        key = (when[0], title.casefold())
        if key in seen:
            continue  # the same event on two calendars
        seen.add(key)
        if when[2]:
            cal.timed.append(_event(title, start, end if end >= start else end + timedelta(days=1)))
        else:
            cal.all_day.append((day, title))
    cal.timed.sort(key=lambda e: (e.start, e.end))
    return cal


def _read_tasks(data: object, day: date, cal: _Calendar, plan: Plan) -> list[Task]:
    if not isinstance(data, dict) or data.get("granted") is not True or not isinstance(data.get("lists"), dict):
        raise PlanError("The Reminders dump has no lists in it (no permission, or the export failed), so the day can't be planned.")
    out, untitled = [], 0
    for name in ("Today", "Next"):
        for raw in data["lists"].get(name) or []:
            raw = raw if isinstance(raw, dict) else {}
            title, notes, due, url = (raw.get(k) if isinstance(raw.get(k), str) else "" for k in ("title", "notes", "due", "url"))
            if not title.strip():
                untitled += 1
                continue
            on = at = None
            if due:
                try:
                    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?", due):
                        raise ValueError
                    on, at = date.fromisoformat(due[:10]), time.fromisoformat(due[11:]) if len(due) > 10 else None
                except ValueError:
                    on = at = None
                    plan.notes.append(f"“{_plain(title)}” has a due date that can't be read ({_plain(due)}), so it was treated as undated.")
            text = f"{title}\n{notes}"
            travel, guessed = _travel(title, notes, url)
            t = Task(title, name, notes, on, at, _length(_DRIVE.sub(" ", notes)) or _length(title) or TASK_MIN, travel, guessed,
                     business_hours(text), deadline(text, day), _moves(notes))
            if t.deadline:
                ahead = (day + timedelta(days=i) for i in range(1, min((t.deadline - day).days, LOOK_AHEAD_DAYS) + 1))
                t.days_left = sum(bool(_open(t, d, cal)) for d in ahead)
            out.append(t)
    if untitled:
        plan.notes.append(f"{untitled} reminder{'s have' if untitled > 1 else ' has'} no title and {'were' if untitled > 1 else 'was'} left out.")
    return out


# ── finding room ──────────────────────────────────────────────────────────────────────────────────────────────

def _open(task: Task, day: date, cal: _Calendar) -> list[tuple[int, int]]:
    """When the task can be done on that day, in minutes since midnight."""
    if task.hours is None:
        return [(0, 1440)]
    return [] if cal.closed(day) else task.hours[day.weekday()]


def _gap(a: Entry, b: Entry) -> timedelta:
    """The time needed between the end of a and the start of b."""
    shower = 0
    if a.kind == "workout" and b.kind != "workout":
        shower = SHOWER_PUBLIC_MIN if b.public else SHOWER_HOME_MIN
    return timedelta(minutes=max(BREATHER_MIN, max(a.after, b.before) + shower))


def _apart(a: Entry, b: Entry) -> bool:
    return b.start - a.end >= _gap(a, b) or a.start - b.end >= _gap(b, a)


def _slot(task: Task, day: date, busy: list[Entry], cal: _Calendar, now: datetime | None) -> Entry | None:
    """The free time nearest to the one the owner chose, or the earliest when there is none."""
    midnight = datetime.combine(day, time())
    length = timedelta(minutes=task.minutes)
    wanted = datetime.combine(day, task.at) if task.at else None
    starts = []
    s = datetime.combine(day, DAY_START)
    while s + length <= datetime.combine(day, DAY_END):
        starts.append(s)
        s += STEP
    starts.sort(key=lambda s: abs(s - wanted) if wanted else s)
    for start in ([wanted] if wanted else []) + starts:
        e = Entry(task.name, start, start + length, "task", task.travel, task.travel, bool(task.travel), task.hard)
        if now and start - timedelta(minutes=task.travel) < now:
            continue
        if any(midnight + timedelta(minutes=o) <= e.start and e.end <= midnight + timedelta(minutes=c) for o, c in _open(task, day, cal)) \
                and all(_apart(e, b) for b in busy):
            return e
    return None


def _fit(chosen: list[Task], day: date, busy: list[Entry], cal: _Calendar, now: datetime | None) -> list[Entry] | None:
    """Every chosen task placed, in the order that disturbs the owner's own times least; None when they don't all fit."""
    best = None
    for order in permutations(range(len(chosen))):
        placed: dict[int, Entry] = {}
        for i in order:
            e = _slot(chosen[i], day, busy + list(placed.values()), cal, now)
            if e is None:
                break
            placed[i] = e
        else:
            shift = sum((abs(e.start - datetime.combine(day, chosen[i].at)) for i, e in placed.items() if chosen[i].at), timedelta())
            cost = (shift, sum((e.start - datetime.combine(day, time()) for e in placed.values()), timedelta()))
            if best is None or cost < best[0]:
                best = (cost, [placed[i] for i in range(len(chosen))])
    return best[1] if best else None


# ── the plan ──────────────────────────────────────────────────────────────────────────────────────────────────

def plan_day(day: date, calendar: str, reminders: object, now: datetime | None = None) -> Plan:
    """The proposed plan. `now` keeps a day already under way from being planned in the past."""
    if now and day < now.date():
        raise PlanError(f"{_date(day)} is in the past, so there is nothing to plan.")
    if now and now.date() == day:
        now = now.replace(second=0, microsecond=0)
    plan = Plan(day)
    cal = _read_calendar(calendar)
    if cal.unread:
        plan.notes.append(f"{cal.unread} calendar line{'s' if cal.unread > 1 else ''} couldn't be read, so an event may be missing.")
    if cal.last is None or cal.last < day:
        plan.notes.append("The calendar dump has nothing on or after this day. Check that it covers the day before trusting the free time.")
    everything = _read_tasks(reminders, day, cal, plan)
    fixed = cal.on(day)
    plan.all_day = [t for d, t in cal.all_day if d == day]
    plan.questions += [f"“{t}” runs all day. Are you home and free for tasks?" for t in plan.all_day if _AWAY_ALL_DAY.search(t)]
    _note_clashes(plan, fixed)

    due = [t for t in everything if (t.due <= day if t.due else t.list == "Today" or t.hard)]
    due.sort(key=lambda t: (t.days_left if t.hard else HARD_WITHIN_DAYS + 1, t.due is None))  # stable: list order after that
    chosen: list[Task] = []
    placed: list[Entry] = []
    waiting: list[tuple[Task, str]] = []
    for t in due:
        if t.due and t.due < day and t.moves >= MOVES_BEFORE_ASKING:
            plan.questions.append(_third_move(t))
            continue
        if not _open(t, day, cal):
            waiting.append((t, f"closed on {day:%A}" if not cal.closed(day) else "closed for the holiday"))
        elif len(chosen) >= (MAX_TASKS if t.last_day else TASKS_A_DAY):
            waiting.append((t, "the day is full enough"))
        elif (tried := _fit(chosen + [t], day, fixed, cal, now)) is None:
            waiting.append((t, "no gap is long enough"))
        else:
            chosen, placed = chosen + [t], tried
    if len(chosen) > TASKS_A_DAY:
        plan.notes.append(f"That's {len(chosen)} tasks, more than the usual {TASKS_A_DAY}, because today is the last day each of the extra ones can be done.")

    for t, e in zip(chosen, placed):
        slipped = t.due is not None and t.due < day
        e.why = _why(t, e, slipped)
        if t.travel_guessed:
            plan.notes.append(f"“{t.name}” assumes {TRAVEL_MIN} min each way. Its note doesn't say how far it is.")
        if t.deadline and t.deadline < day:
            plan.notes.append(f"“{t.name}” had a deadline of {_date(t.deadline)}, which has passed.")
        if slipped or t.due is None or t.at != e.start.time():
            _change(plan, everything, t, e.start, "Today", slipped)
    plan.entries = sorted(fixed + placed, key=lambda e: (e.start, e.end))

    later = [t for t in everything if t.due and t.due > day]
    for t, reason in waiting:
        _defer(plan, everything, later, t, reason, day, cal)

    if len(chosen) < TASKS_A_DAY:
        plan.offers = [t.name for t in everything if t.list == "Next" and t.due is None and not t.hard]
    return plan


def _note_clashes(plan: Plan, fixed: list[Entry]) -> None:
    for i, a in enumerate(fixed):
        for b in fixed[i + 1:]:
            workouts = [a.kind, b.kind].count("workout")
            both_out = min(a.after, b.before) >= TRAVEL_MIN
            if _apart(a, b) or workouts == 2 or not (workouts or both_out or b.start < a.end):
                continue
            if b.start < a.end:
                plan.notes.append(f"“{a.title}” and “{b.title}” overlap on the calendar.")
            else:
                need = int(_gap(a, b).total_seconds() // 60)
                have = int((b.start - a.end).total_seconds() // 60)
                plan.notes.append(f"Only {have} min between “{a.title}” and “{b.title}”; about {need} is realistic (shower, travel or a breather).")


def _why(t: Task, e: Entry, slipped: bool) -> str:
    bits = []
    if t.hard:
        bits.append(f"must: deadline {_date(t.deadline)}")
    if slipped:
        bits.append(f"left over from {_date(t.due)}")
    if t.at and t.at != e.start.time():
        bits.append(f"was {_clock(t.at)}")
    if t.list == "Next":
        bits.append("from Next")
    return ", ".join(bits)


def _third_move(t: Task) -> str:
    return (f"“{t.name}” was due {_date(t.due)} and has already moved {t.moves} times. "
            "Do it on this day, make it smaller, or let it go?")


def _defer(plan: Plan, everything: list[Task], later: list[Task], t: Task, reason: str, day: date, cal: _Calendar) -> None:
    """A task that got no time on the day: a new day, or a question when moving is not the answer."""
    if t.last_day:
        plan.questions.append(f"“{t.name}” can't wait past this day (deadline {_date(t.deadline)}), but {reason}. What should give way?")
        return
    if t.due is None:
        plan.notes.append(f"“{t.name}” gets no time on this day ({reason}). It stays on {t.list}.")
        return
    if t.moves >= MOVES_BEFORE_ASKING:
        plan.questions.append(_third_move(t))
        return
    for i in range(1, LOOK_AHEAD_DAYS + 1):
        new = day + timedelta(days=i)
        if t.deadline and new > t.deadline:
            break
        there = [o for o in later if o.due == new]
        busy = cal.on(new) + [Entry(o.name, s, s + timedelta(minutes=o.minutes), "task", o.travel, o.travel, bool(o.travel))
                              for o in there if o.at for s in [datetime.combine(new, o.at)]]
        if len(there) >= TASKS_A_DAY or not (e := _slot(t, new, busy, cal, None)):
            continue
        done = _change(plan, everything, t, e.start, "Next", True)
        plan.moved.append(f"{t.name} → {new:%a} {_date(new)}, {_clock(e.start)} ({_ordinal(t.moves + 1)} move): {reason}"
                          + ("" if done else ". Move it by hand"))
        if cal.last is None or new > cal.last:
            plan.notes.append(f"The calendar dump doesn't reach {_date(new)}, so “{t.name}” may meet an event there.")
        later.append(Task(**{**t.__dict__, "due": new, "at": e.start.time()}))
        return
    plan.questions.append(f"“{t.name}” doesn't fit on this day ({reason}) or on any day "
                          + (f"up to its deadline ({_date(t.deadline)})" if t.deadline else "in the next two weeks")
                          + ". Make it smaller, or let it go?")


def _change(plan: Plan, everything: list[Task], t: Task, when: datetime, to: str, count_move: bool) -> bool:
    """Add the Reminders change for t, unless the app could apply it to a different reminder: it changes the first
    open one whose title starts with `match`."""
    key = unicodedata.normalize("NFC", t.title)
    if any(o is not t and unicodedata.normalize("NFC", o.title).startswith(key) for o in everything):
        plan.notes.append(f"“{t.name}” can't be changed safely, because another reminder starts with the same words. Change it by hand.")
        return False
    op = {"op": "update", "list": t.list, "match": t.title, "due": when.strftime("%Y-%m-%dT%H:%M")}
    if count_move:
        op["appendNote"] = f"Moved from {_date(t.due)} ({_ordinal(t.moves + 1)} move)"
    if t.list != to:
        op["moveTo"] = to
    plan.ops.append(op)
    return True


def render(plan: Plan) -> str:
    out = [f"Plan for {plan.day:%a} {_date(plan.day)}", ""]
    out += [f"  All day: {t}" for t in plan.all_day]
    for e in plan.entries:
        extra = [x for x in (f"leave {_clock(e.leave)}" if e.leave else "", e.why) if x]
        kind = {"task": "task", "workout": "workout", "event": "calendar"}[e.kind]
        out.append(f"  {_clock(e.start):>8} – {_clock(e.end):<8}  {e.title}  [{kind}]" + (f"  ({'; '.join(extra)})" if extra else ""))
    if not plan.entries:
        out.append("  Nothing planned.")
    for heading, lines in (("Moved to another day", plan.moved), ("Questions for you", plan.questions), ("Worth knowing", plan.notes),
                           ("Room for more, if you want one from Next", plan.offers)):
        if lines:
            out += ["", heading, *(f"  - {line}" for line in lines)]
    n = len(plan.ops)
    out += ["", f"{n} change{'' if n == 1 else 's'} to Reminders proposed. Nothing has been changed." if n else "No changes to Reminders needed."]
    return "\n".join(out)


def _write(path: Path, ops: list[dict]) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    tmp.write_text(json.dumps(ops, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="day_planner.py", description="Propose a realistic plan for one day. Changes nothing.")
    ap.add_argument("--date", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    ap.add_argument("--ops", type=Path, help="where to write the proposed changes (default: day-plan-ops-<date>.json beside the reminders file)")
    ap.add_argument("--now", type=datetime.fromisoformat, default=None, help="plan as if it were this time (default: the clock)")
    ap.add_argument("calendar", type=Path)
    ap.add_argument("reminders", type=Path)
    args = ap.parse_args(argv)
    ops = args.ops or args.reminders.with_name(f"day-plan-ops-{args.date}.json")
    if ops.resolve() in (args.calendar.resolve(), args.reminders.resolve()):
        print("The changes file can't be one of the input files.", file=sys.stderr)
        return 2
    try:
        plan = plan_day(args.date, args.calendar.read_text(encoding="utf-8"), json.loads(args.reminders.read_text(encoding="utf-8")),
                        now=(args.now or datetime.now()).replace(tzinfo=None))
    except (PlanError, OSError, ValueError) as e:
        print(f"No plan made: {e}", file=sys.stderr)
        if ops.exists():
            _write(ops, [])  # changes left from an earlier run must not be applied as if they were this one's
        return 2
    _write(ops, plan.ops)
    print(render(plan))
    print(f"Changes file: {ops}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
