#!/usr/bin/env python3
# marvin: pack: core | summary: Say which calendar events are on there twice, and which copy to keep; never changes one
# side-effects: false
"""Which events are on the owner's calendar twice (#1856)? Reads a text dump, prints a report, changes nothing.

Events reach a calendar from email, text messages, Apple's and Google's suggestions and MARVIN itself, so some arrive
twice. This finds the likely doubles, says why, and suggests the copy to keep. The owner decides. How the dump is made:
docs/agents/calendar-duplicates.md.

The dump, one event per line (`granted true` and `CAL ...` lines are skipped):
  2026-12-22 Tue 10:00-11:00 | Easy cardio | Calendar / Google | repeats
  2026-12-25 Fri 00:00 all-day | Christmas Day | US Holidays / Subscribed

Two events are a likely double when their titles say the same thing AND their times overlap. "Almost certain" needs the
same title and start; a fuller title, a typo, a partial overlap or a title like "Busy" is a "maybe". Words that differ on
both sides ("Dentist: Alex", "Dentist: Sam") are never a double. Times are wall-clock times as the Calendar app shows
them, so a clock change needs no special care, and a copy shifted by a wrong time zone is not found.

CLI:
  calendar_dupes.py DUMP.txt [--keep "Calendar / Account"] [--reminders REMINDERS.json]
Exit codes: 0 the report was printed (doubles or not), 2 the input can't be used.
Cost: O(n log n + pairs that overlap in time) for the search; groups form by complete linkage over the matching pairs.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path


class DumpError(Exception):
    """The input can't be used; the message says why, for the owner."""


@dataclass(frozen=True)
class Event:
    start: datetime
    end: datetime
    all_day: bool
    title: str
    calendar: str
    account: str
    repeats: bool = False

    @property
    def label(self) -> str:
        return f"{self.calendar} / {self.account}" if self.account else self.calendar

    @property
    def order(self) -> tuple:
        return (self.start, self.all_day, self.end, self.title, self.label, self.repeats)


@dataclass(frozen=True)
class Todo:
    title: str
    list_name: str
    due: datetime | None = None
    has_time: bool = False


@dataclass
class Group:
    events: list[Event]
    kind: str               # copy | twice | found | holiday | birthday
    sure: bool
    keep: Event | None      # None: no reason to prefer one
    why_keep: str


# --- reading ----------------------------------------------------------------------------------------------------------

_WHEN = re.compile(r"(\d{4}-\d\d-\d\d) \S+ (?:(\d\d:\d\d)[-–](\d\d:\d\d)|(?:00:00 )?all-day)")
_HEADER = re.compile(r"granted true|CAL .*")


def _event(text: str) -> Event | None:
    # The title may hold " | " itself, so take the time from the left and the calendar (and "repeats") from the right.
    parts = re.split(r" \|(?= |$)", text)
    parts = [parts[0], *(p.strip() for p in parts[1:])]
    repeats = len(parts) > 3 and parts[-1] == "repeats"
    if repeats:
        parts.pop()
    when = _WHEN.fullmatch(parts[0].strip())
    if not when or len(parts) < 3 or not parts[-1]:
        return None
    day, first, last = when.groups()
    try:
        start = datetime.fromisoformat(f"{day}T{first or '00:00'}")
        end = datetime.fromisoformat(f"{day}T{last}") if last else start + timedelta(days=1)
    except ValueError:
        return None
    if end < start:         # the dump gives only the end's clock time: earlier than the start means the next day
        end += timedelta(days=1)
    calendar, slash, account = parts[-1].rpartition(" / ")
    if not slash:
        calendar, account = parts[-1], ""
    return Event(start, end, not first, " | ".join(parts[1:-1]), calendar, account, repeats)


def parse_dump(text: str) -> tuple[list[Event], list[int]]:
    """The events, and the numbers of the lines that couldn't be read."""
    events, skipped = [], []
    for number, raw in enumerate(text.removeprefix("\ufeff").split("\n"), 1):
        row = raw.strip()
        if row == "granted false":
            raise DumpError("the Calendar Check app has no permission to read the calendar, so there is nothing to check")
        if not row or _HEADER.fullmatch(row):
            continue
        event = _event(row)
        if event:
            events.append(event)
        else:
            skipped.append(number)
    return events, skipped


def parse_reminders(text: str) -> list[Todo]:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise DumpError(f"the reminders file isn't JSON: {exc}") from exc
    if not isinstance(data, dict) or data.get("granted") is not True or not isinstance(data.get("lists"), dict):
        raise DumpError("the reminders file has no lists, or the app had no permission to read them")
    todos = []
    for name, items in data["lists"].items():
        for item in items if isinstance(items, list) else [None]:
            if not isinstance(item, dict):
                raise DumpError(f"the reminders list {name!r} isn't a list of to-dos")
            due, raw = None, str(item.get("due") or "")
            try:
                due = datetime.fromisoformat(raw)
                if due.tzinfo:
                    due = due.astimezone().replace(tzinfo=None)
            except ValueError:
                pass        # no date, or one we can't read: the to-do still counts, just undated
            todos.append(Todo(str(item.get("title") or ""), name, due, len(raw) > 10))
    return todos


# --- titles -----------------------------------------------------------------------------------------------------------

_SMALL = {"a", "an", "the"}
# Titles that say nothing about which event it is: the same one twice is only a maybe.
_VAGUE = {"", "busy", "meeting", "call", "event", "new event", "appointment", "hold", "blocked", "tentative", "untitled"}
# One title has this word and the other doesn't: a different thing to do, not a fuller title.
_OTHER_THING = {"no", "not", "cancelled", "canceled", "prep", "prepare", "drive", "travel", "commute", "leave", "pack",
                "buy", "book", "confirm", "before", "after", "pre", "post", "followup", "debrief", "eve"}
_BIRTHDAY = {"birthday", "bday"}
_BIRTHDAY_FILLER = _BIRTHDAY | {"happy", "my", "is", "turn", "turns"}
_BIRTHDAY_PLANS = _OTHER_THING | {"party", "dinner", "lunch", "brunch", "breakfast", "drinks", "gift", "gifts", "present",
                                  "presents", "card", "cake", "call", "plan", "trip", "weekend", "celebration", "order"}
_HOLIDAY_FILLER = {"day", "of", "observed", "holiday", "federal", "public", "regional", "jr"}


@lru_cache(maxsize=None)
def words(title: str) -> tuple[str, ...]:
    """The title's words: no case, accents, punctuation, possessive 's or articles."""
    t = unicodedata.normalize("NFKD", title.replace("’", "'")).casefold()
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\bb-day\b", "bday", t)
    t = re.sub(r"'s\b|'", "", t)
    found = tuple(w for w in (w.lstrip("#") for w in re.findall(r"[\w+#]+", t)) if w and w not in _SMALL)
    return found or tuple(t.split())        # a title of only emoji or only "The" still has to differ from another


def _typo(a: str, b: str) -> bool:
    """One letter dropped, doubled or swapped inside a long word. The ends must match: Marian isn't Marina."""
    if min(len(a), len(b)) < 6 or a[0] != b[0] or a[-1] != b[-1] or any(c.isdigit() for c in a + b):
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]]
    short, long = sorted((a, b), key=len)
    return len(long) == len(short) + 1 and any(long[:i] + long[i + 1:] == short for i in range(1, len(long) - 1))


def _title_match(a: str, b: str) -> str | None:
    """'same', 'similar' (one says more, or the order differs), 'typo', or None."""
    wa, wb = words(a), words(b)
    if wa == wb:
        return "same"
    sa, sb = set(wa), set(wb)
    if not sa or not sb or (sa ^ sb) & _OTHER_THING:
        return None
    if sa <= sb or sb <= sa:
        return "similar"
    only_a, only_b = sa - sb, sb - sa
    if len(only_a) == len(only_b) == 1 and _typo(*only_a, *only_b):
        return "typo"
    return None


def _holiday_words(title: str) -> frozenset[str]:
    # "Veterans", "Veteran's" and "Veterans'" are one word here, so a final s goes too.
    return frozenset(w.removesuffix("s") for w in words(title) if w not in _HOLIDAY_FILLER)


_ONE_HOLIDAY = [{_holiday_words(name) for name in names} for names in (
    ("Presidents' Day", "Washington's Birthday"),
    ("Martin Luther King Jr. Day", "MLK Day"),
    ("Independence Day", "4th of July", "Fourth of July"),
    ("Columbus Day", "Indigenous Peoples' Day"),
)]


def _same_holiday(a: str, b: str) -> bool:
    ha, hb = _holiday_words(a), _holiday_words(b)
    if not ha or not hb:
        return words(a) == words(b)
    if (ha ^ hb) & _OTHER_THING:
        return False
    return ha <= hb or hb <= ha or any(ha in names and hb in names for names in _ONE_HOLIDAY)


def _birthday_of(title: str) -> frozenset[str] | None:
    """Whose birthday (empty when the title doesn't say), or None when it isn't one."""
    w = set(words(title))
    if not w & _BIRTHDAY or w & _BIRTHDAY_PLANS:
        return None
    return frozenset(x for x in w - _BIRTHDAY_FILLER if not x[0].isdigit())


# --- calendars --------------------------------------------------------------------------------------------------------

def _is_holidays(e: Event) -> bool:
    return e.all_day and "holiday" in e.calendar.casefold()


def _is_found(e: Event) -> bool:
    return e.calendar.casefold().startswith(("found in ", "siri"))


def _is_someone_elses(e: Event) -> bool:
    """A calendar the owner can't edit: subscribed, or filled from Contacts."""
    name = e.calendar.casefold()
    return e.account.casefold().startswith("subscribed") or "holiday" in name or name == "birthdays"


def _keep_labels(events: list[Event], keep: str | None) -> set[str]:
    if not keep:
        return set()
    want = keep.strip().casefold()
    labels = {e.label for e in events}
    exact = {lb for lb in labels if lb.casefold() == want}
    named = exact or {e.label for e in events if e.calendar.casefold() == want}
    if len(named) > 1:
        raise DumpError(f"more than one calendar is called {keep!r}; say which: {', '.join(sorted(named))}")
    return named


# --- matching ---------------------------------------------------------------------------------------------------------

def _match(a: Event, b: Event) -> int | None:
    """How alike two events that touch in time are: 0 almost certain, 1 and 2 maybe (2 weaker), None not a double."""
    same_start, same_time = a.start == b.start, (a.start, a.end) == (b.start, b.end)
    if a.all_day and b.all_day:
        if _is_holidays(a) and _is_holidays(b) and a.label != b.label:
            return 0 if _same_holiday(a.title, b.title) else None
        who_a, who_b = _birthday_of(a.title), _birthday_of(b.title)
        if who_a is not None and who_b is not None:
            if who_a == who_b:
                return 0 if who_a else 1
            return 2 if who_a <= who_b or who_b <= who_a else None
        if (who_a is None) != (who_b is None):
            return None
    alike = _title_match(a.title, b.title)
    vague = " ".join(words(a.title)) in _VAGUE
    if a.label == b.label:
        return (1 if vague else 0) if alike == "same" and same_time and a.all_day == b.all_day else None
    if a.all_day != b.all_day:
        return 2 if alike == "same" and not vague else None
    if alike == "same":
        return 0 if same_start and not vague else 1
    if alike == "similar":
        shared = min(a.end, b.end) - max(a.start, b.start)
        whole = max(a.end, b.end) - min(a.start, b.start)
        return 2 if same_start or shared * 2 >= whole else None
    return 2 if alike == "typo" and same_time else None


def _touching(events: list[Event]):
    """Index pairs of events that overlap in time; an all-day event touches only what starts on its own day."""
    timed = [i for i, e in enumerate(events) if not e.all_day]      # events are sorted by start
    by_day = defaultdict(list)
    for i, e in enumerate(events):
        if e.all_day:
            by_day[e.start.date()].append(i)
    for n, i in enumerate(timed):
        for j in by_day.get(events[i].start.date(), ()):
            yield i, j
        for j in timed[n + 1:]:
            if events[j].start >= events[i].end and events[j].start != events[i].start:
                break
            yield i, j
    for day in by_day.values():
        for n, i in enumerate(day):
            for j in day[n + 1:]:
                yield i, j


def _kind(events: list[Event]) -> str:
    if any(_is_found(e) for e in events):
        return "found"
    if all(_is_holidays(e) for e in events):
        return "holiday"
    if all(e.all_day and _birthday_of(e.title) is not None for e in events):
        return "birthday"
    return "twice" if len({e.label for e in events}) == 1 else "copy"


def _choose(events: list[Event], marvins: set[str]) -> tuple[Event | None, str]:
    """The copy to keep and why; None when the best two are equally good."""
    reasons = ("it's the calendar MARVIN writes to", "the other was only spotted in a message",
               "it's a calendar you can edit", "it has a time", "its title says more")

    def rank(e: Event) -> tuple:
        return (e.label in marvins, not _is_found(e), not _is_someone_elses(e), not e.all_day, len(set(words(e.title))))

    best, second = sorted(events, key=rank, reverse=True)[:2]
    for reason, x, y in zip(reasons, rank(best), rank(second)):
        if x != y:
            return best, reason
    return None, ""


def find_dupes(events: list[Event], keep: str | None = None) -> list[Group]:
    """Groups of likely doubles, in calendar order. An event is in at most one group, and every two events in a group
    match each other, so one vague title ("Lunch") can't tie two different lunches together."""
    marvins = _keep_labels(events, keep)
    events = sorted(events, key=lambda e: e.order)
    strength = {}
    for i, j in _touching(events):
        s = _match(events[i], events[j])
        if s is not None:
            strength[min(i, j), max(i, j)] = s
    group_of = {i: [i] for pair in strength for i in pair}
    for i, j in sorted(strength, key=lambda p: (strength[p], p)):
        a, b = group_of[i], group_of[j]
        if a is not b and all((min(x, y), max(x, y)) in strength for x in a for y in b):
            a.extend(b)
            for x in b:
                group_of[x] = a
    out = []
    for i, members in sorted(group_of.items()):
        if len(members) < 2 or i != min(members):
            continue
        members.sort()
        chosen = [events[x] for x in members]
        sure = all(strength[x, y] == 0 for n, x in enumerate(members) for y in members[n + 1:])
        out.append(Group(chosen, _kind(chosen), sure, *_choose(chosen, marvins)))
    return out


# --- the report -------------------------------------------------------------------------------------------------------

def _clean(text: str) -> str:
    """No control characters: a title comes from anyone who can send an invitation."""
    return "".join(c for c in text if unicodedata.category(c) not in ("Cc", "Cf") or c == "\u200d") or "(no title)"


def _day(d: datetime) -> str:
    return f"{d:%a %b} {d.day}, {d.year}"


def _clock(e: Event) -> str:
    return "all day" if e.all_day else f"{e.start:%H:%M} to {e.end:%H:%M}"


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" if n == 1 else f"{n} {noun}s"


def _why(g: Group) -> str:
    alike = len({words(e.title) for e in g.events}) == 1
    if len({e.all_day for e in g.events}) > 1:
        when = "one is all day and the other has a time"
    elif len({(e.start, e.end) for e in g.events}) == 1:
        when = "at the same time"
    else:
        when = "at times that overlap"
    if g.kind == "birthday":
        return "the same birthday" if g.sure else "birthdays on the same day, and the names could be the same person"
    if g.kind == "twice":
        return "added twice to one calendar"
    text = f"{'the same title' if alike else 'titles that nearly match'}, {when}"
    return text + ("; one copy was spotted in an email or text message" if g.kind == "found" else "")


def _advice(g: Group) -> str:
    if g.keep is None:
        if len({(e.start, e.end) for e in g.events}) > 1:
            return "The times differ, so check which is right."
        return "Keep either one; nothing here makes one better."
    text = f"Keep the one on {_clean(g.keep.label)}: {g.why_keep}."
    if any(len(set(words(e.title))) > len(set(words(g.keep.title))) for e in g.events):
        text += " Another copy's title says more, so carry that over first."
    return text


def _item(same: list[Group]) -> list[str]:
    """One double, or one repeating double told once with its days."""
    g = same[0]
    titles, times = {e.title for e in g.events}, {_clock(e) for e in g.events}
    days = [_day(x.events[0].start) for x in same]
    when = days[0] if len(days) == 1 else \
        f"{len(days)} days ({'; '.join(days[:3])}{f'; and {len(days) - 3} more' if len(days) > 3 else ''})"
    head = f"- {_clean(g.events[0].title)}, {when}" + (f", {times.pop()}" if len(times) == 1 else "")
    copies = []
    for e in g.events:
        extra = ([f'"{_clean(e.title)}"'] if len(titles) > 1 else []) + ([_clock(e)] if times else []) + \
            (["repeats"] if e.repeats else [])
        copies.append(_clean(e.label) + (f" ({', '.join(extra)})" if extra else ""))
    return [head, f"    On: {'; '.join(copies)}", f"    Why: {_why(g)}.", f"    {_advice(g)}"]


def _holidays(found: list[Group]) -> list[str]:
    by_calendars = defaultdict(list)
    for g in found:
        by_calendars[tuple(sorted({_clean(e.label) for e in g.events}))].append(g)
    out = []
    for labels, gs in sorted(by_calendars.items()):
        out.append(f"{_count(len(gs), 'holiday')} shown twice")
        out += [f"- {_clean(g.events[0].title)}, {_day(g.events[0].start)}" for g in gs]
        if len(labels) == 1:
            out.append(f"    Why: they are all on {labels[0]}. You may have two calendars with that name. Hide one.")
        else:
            out.append(f"    Why: you have {len(labels)} holiday calendars: {'; '.join(labels)}. Hide one"
                       f"{'' if len(labels) == 2 else ' or more'} and these go away.")
        out.append("")
    return out


def _todo_lines(events: list[Event], todos: list[Todo]) -> list[str]:
    by_day = defaultdict(list)
    for e in sorted(events, key=lambda e: e.order):
        by_day[e.start.date()].append(e)
    both, twice = [], []
    for t in todos:
        for e in by_day.get(t.due.date(), ()) if t.due else ():
            now = e.all_day or not t.has_time or t.due == e.start or e.start <= t.due < e.end
            if now and _title_match(t.title, e.title) in ("same", "similar"):
                both.append(f"- {_clean(t.title)} ({_clean(t.list_name)}), {_day(e.start)}: "
                            f"\"{_clean(e.title)}\" on {_clean(e.label)}, {_clock(e)}")
                break
    by_title = defaultdict(list)
    for t in todos:
        by_title[words(t.title)].append(t)
    for same in by_title.values():
        dated = {t.due.date() for t in same if t.due}
        if len(same) > 1 and len(dated) < 2:
            lists = list(dict.fromkeys(_clean(t.list_name) for t in same))
            twice.append(f"- {_clean(same[0].title)}: " + (f"on {' and '.join(lists)}" if len(lists) > 1
                                                           else f"{len(same)} times on {lists[0]}"))
    out = []
    if both:
        out += ["On your to-do list and your calendar (fine if you meant it)", *both, ""]
    if twice:
        out += ["On your to-do lists more than once", *twice, ""]
    return out


def report(events: list[Event], todos: list[Todo] = (), skipped: list[int] = (), keep: str | None = None) -> str:
    found = find_dupes(events, keep)
    out = [f"Checked {_count(len(events), 'event')}" + (
        f", {_day(min(e.start for e in events))} to {_day(max(e.start for e in events))}." if events else ".")]
    if keep and not _keep_labels(events, keep):
        out.append(f"No event here is on a calendar called {_clean(keep)}, so it didn't decide which copy to keep.")
    if skipped:
        shown = ", ".join(map(str, skipped[:5])) + (f" and {len(skipped) - 5} more" if len(skipped) > 5 else "")
        out.append(f"Couldn't read {'line' if len(skipped) == 1 else 'lines'} {shown} of the file, so a double could hide there.")
    out.append("")
    if not found:
        out += ["No doubles found.", ""]
    for sure, heading in ((True, "Almost certainly on there twice"), (False, "Maybe the same event, worth a look")):
        told = {}
        for g in found:
            if g.kind != "holiday" and g.sure is sure:
                told.setdefault(tuple((e.title, e.label, _clock(e), e.repeats) for e in g.events), []).append(g)
        if told:
            out.append(f"{heading}: {_count(len(told), 'event')}")
            for same in told.values():
                out += _item(same)
            out.append("")
    out += _holidays([g for g in found if g.kind == "holiday"])
    out += _todo_lines(events, list(todos))
    out.append("Nothing was changed; you decide what goes." + (
        " Notes, addresses and guests aren't in this file, so open both copies before you remove one." if found else ""))
    return "\n".join(out)


def _read(path: str) -> str:
    try:
        return Path(path).expanduser().read_bytes().decode("utf-8")
    except OSError as exc:
        raise DumpError(f"can't read {path}: {exc.strerror}") from exc
    except UnicodeDecodeError as exc:
        raise DumpError(f"{path} isn't a UTF-8 text file") from exc


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="calendar_dupes",
                                description="Say which calendar events are on there twice. It never changes one.")
    p.add_argument("dump", help="the text file the Calendar Check app writes")
    p.add_argument("--keep", metavar="CALENDAR", help='the calendar MARVIN writes to, as "Calendar / Account" or its name')
    p.add_argument("--reminders", metavar="FILE", help="the to-do lists (JSON) to compare with the calendar")
    a = p.parse_args(argv)
    try:
        text = _read(a.dump)
        events, skipped = parse_dump(text)
        if not events and (skipped or not text.strip()):
            raise DumpError(f"{a.dump} holds no events this can read")
        print(report(events, parse_reminders(_read(a.reminders)) if a.reminders else [], skipped, a.keep))
    except DumpError as exc:
        print(f"calendar_dupes: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
