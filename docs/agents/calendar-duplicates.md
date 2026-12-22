# Checking the calendar for doubles: `calendar_dupes.py`

Events reach Gil's calendar from email, text messages, Apple's and Google's suggestions and MARVIN, so some arrive
twice. `lib/calendar_dupes.py` reads a text dump of the calendar and says which events are likely doubles, why, and
which copy to keep. **It never changes the calendar.** It has no access to it: it reads a file and prints. Gil decides
what goes (marvin#1856).

```
~/.agents/venv/bin/python ~/.agents/lib/calendar_dupes.py DUMP.txt [--keep "Calendar / Account"] [--reminders FILE.json]
```

- `--keep`: the calendar MARVIN writes to. That copy is the one it suggests keeping. Without it, it prefers a calendar
  Gil can edit over a subscribed one or one "Found in Mail", then a timed event, then the fuller title.
- `--reminders`: also list to-dos that are on the calendar too (often on purpose) or on the to-do lists twice.
- Exit codes: 0 the report was printed, with or without doubles. 2 the file can't be used, including `granted false`,
  so a missing permission never reads as "no doubles".

## How the laptop app feeds it

macOS lets only an app with its own calendar permission read events, not a script in a terminal. So
`MARVIN Calendar Check.app` on Gil's laptop reads them and writes the dump, and this command reads the dump. One event
per line:

```
granted true
CAL Work | Google | writable true
2027-03-02 Tue 10:00-11:00 | Dentist | Work / Google
2027-03-02 Tue 18:00-19:00 | Piano | Home / iCloud | repeats
2027-05-31 Mon 00:00 all-day | Memorial Day | US Holidays / Subscribed
```

The `granted true` and `CAL` lines are skipped. A line it can't read is named in the report. The reminders file is the
JSON that `MARVIN Reminders.app` writes: `{"granted": true, "results": [...], "lists": {"Today": [...], "Next": [...]}}`.

Dumps hold private events: keep them out of this repo, and use made-up ones in tests.

## What counts as a double

- **Almost certain:** the same title (ignoring case, accents and punctuation) and the same start, on two calendars; or
  the exact same event twice on one calendar; or one person's birthday twice.
- **Holidays** from two holiday calendars, even under two names (Presidents' Day, Washington's Birthday). These are told
  together, because hiding one calendar fixes them all.
- **Maybe:** one title says more than the other, a typo, times that only partly overlap, one copy all day and the other
  timed, or a title that says nothing ("Busy").
- **Never:** the same title on another day or later the same day, back-to-back events, or titles that differ on both
  sides ("Dentist: Alex", "Dentist: Sam").

It can't see a copy shifted by a wrong time zone (the times no longer overlap), or that an event lasts several days,
because the dump gives only a start date and clock times.
