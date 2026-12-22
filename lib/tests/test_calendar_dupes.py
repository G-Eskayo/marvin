"""calendar_dupes.py (#1856): a read-only report of events that are on the calendar twice.

Adversarial: near-miss titles, two people's similar events, all-day against timed, back-to-back, overnight, clock-change
nights, the same title on other days, one vague title that could match two different events, titles holding the dump's own
separators, half-written and hostile lines. Every event here is made up.
Run: ~/.agents/venv/bin/python -m pytest lib/tests/test_calendar_dupes.py -v"""
from __future__ import annotations

import ast
import json
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import calendar_dupes as cd  # noqa: E402

WORK, HOME = "Work / Google", "Home / iCloud"
US, FED = "US Holidays / Subscribed", "Holidays in United States / Google"
BDAY = "Birthdays / Other"


def line(title, cal, when="10:00-11:00", day="2027-03-02 Tue", repeats=False):
    return f"{day} {when} | {title} | {cal}" + (" | repeats" if repeats else "")


def allday(title, cal, day="2027-03-02 Tue", repeats=False):
    return line(title, cal, "00:00 all-day", day, repeats)


def groups(*lines, keep=None):
    events, skipped = cd.parse_dump("\n".join(lines))
    assert not skipped
    return cd.find_dupes(events, keep=keep)


def only(*lines, keep=None):
    found = groups(*lines, keep=keep)
    assert len(found) == 1, found
    return found[0]


# --- reading the dump -------------------------------------------------------------------------------------------------

def test_header_lines_are_skipped_and_fields_read():
    events, skipped = cd.parse_dump(
        "granted true\nCAL Work | Google | writable true\nCAL US Holidays | Subscribed | writable false\n\n"
        "2026-12-22 Tue 10:00-11:00 | Easy cardio | Work / Google | repeats\n"
        "2026-12-25 Fri 00:00 all-day | Christmas Day | US Holidays / Subscribed\n")
    assert skipped == []
    a, b = events
    assert (a.title, a.calendar, a.account, a.repeats, a.all_day) == ("Easy cardio", "Work", "Google", True, False)
    assert (a.start.hour, a.end.hour) == (10, 11)
    assert (b.title, b.calendar, b.account, b.repeats, b.all_day) == \
        ("Christmas Day", "US Holidays", "Subscribed", False, True)


@pytest.mark.parametrize("title", ["Sync | budget | plan", "repeats", "CAL review", "granted true", "A / B test", ""])
def test_titles_that_look_like_the_format_survive(title):
    events, skipped = cd.parse_dump(line(title, WORK))
    assert not skipped
    assert (events[0].title, events[0].calendar, events[0].repeats) == (title, "Work", False)


def test_all_day_without_a_clock_time_and_windows_line_ends_and_bom():
    events, skipped = cd.parse_dump("\ufeffgranted true\r\n2027-03-02 Tue all-day | Offsite | Work / Google\r\n")
    assert not skipped and events[0].all_day and events[0].account == "Google"


def test_calendar_with_a_slash_or_no_account():
    events, _ = cd.parse_dump(line("X", "Kids / School / Google") + "\n" + line("X", "Local"))
    assert (events[0].calendar, events[0].account) == ("Kids / School", "Google")
    assert (events[1].calendar, events[1].account) == ("Local", "")


@pytest.mark.parametrize("bad", ["2027-02-30 Tue 10:00-11:00 | X | Work / Google", "2027-03-02 Tue 25:00-26:00 | X | Work",
                                 "2027-03-02 Tue 10:00-11:00", "2027-03-02 Tue 10:00-11:00 | X", "second line of a title"])
def test_unreadable_lines_are_reported_not_dropped_silently(bad):
    events, skipped = cd.parse_dump(line("Fine", WORK) + "\n" + bad)
    assert len(events) == 1 and skipped == [2]


def test_no_calendar_permission_is_an_error_not_a_clean_bill():
    with pytest.raises(cd.DumpError, match="permission"):
        cd.parse_dump("granted false\n")


# --- what is a double -------------------------------------------------------------------------------------------------

def test_same_title_same_time_other_calendar():
    g = only(line("Dentist", WORK), line("dentist!", HOME))
    assert g.sure and g.kind == "copy"


def test_accents_and_the_words_the_and_a_dont_hide_a_double():
    assert only(line("Café with José", WORK), line("The cafe with Jose", HOME)).sure


def test_fuller_title_is_a_maybe():
    assert not only(line("Dentist", WORK), line("Dentist appointment, Dr. Example", HOME)).sure


@pytest.mark.parametrize("a,b", [
    ("Dentist: Alex", "Dentist: Sam"), ("Lunch with Alex", "Lunch with Sam"), ("Flight to Denver", "Flight from Denver"),
    ("Week 1 review", "Week 2 review"), ("Physics 101", "Physics 102"), ("C++ class", "C# class"),
    ("Interview", "Prep for interview"), ("Dentist", "Drive to dentist"), ("Standup", "No standup"),
    ("Daniel piano", "Daniela piano"), ("Marian piano", "Marina piano"), ("", "Dentist"), ("🎸", "🏀"),
])
def test_near_miss_titles_are_not_doubles(a, b):
    assert groups(line(a, WORK), line(b, HOME)) == []


def test_a_typo_is_a_maybe_only_at_the_same_time():
    assert not only(line("Orthodontist visit", WORK), line("Orthodntist visit", HOME)).sure
    assert groups(line("Orthodontist visit", WORK), line("Orthodntist visit", HOME, "10:30-11:30")) == []


def test_same_words_in_another_order_is_only_a_maybe():
    assert not only(line("Alex calls Sam", WORK), line("Sam calls Alex", HOME)).sure


@pytest.mark.parametrize("title", ["Busy", "Meeting", ""])
def test_titles_that_say_nothing_are_only_a_maybe(title):
    assert not only(line(title, WORK), line(title, HOME)).sure


def test_same_title_on_other_days_is_not_a_double():
    assert groups(line("Gym", WORK), line("Gym", HOME, day="2027-03-03 Wed")) == []
    assert groups(allday("Offsite", WORK), allday("Offsite", HOME, day="2027-03-03 Wed")) == []


def test_second_chance_later_the_same_day_is_not_a_double():
    assert groups(line("Workout", WORK), line("Workout", WORK, "17:00-18:00"), line("Workout", HOME, "17:00-18:00",
                  day="2027-03-04 Thu")) == []


def test_back_to_back_is_not_overlapping():
    assert groups(line("Tutoring", WORK), line("Tutoring", HOME, "11:00-12:00")) == []


def test_partly_overlapping_same_title_is_a_maybe():
    assert not only(line("Focus time", WORK, "09:00-12:00"), line("Focus time", HOME, "11:00-14:00")).sure


def test_similar_title_needs_most_of_the_time_in_common():
    assert groups(line("Workshop", WORK, "09:00-17:00"), line("Workshop lunch", HOME, "12:00-13:00")) == []


def test_all_day_against_timed_needs_the_same_title_and_is_a_maybe():
    assert not only(allday("Conference", WORK), line("Conference", HOME)).sure
    assert groups(allday("Conference", WORK), line("Conference dinner", HOME)) == []


def test_overnight_doubles_match_and_do_not_leak_into_the_next_all_day():
    assert only(line("Red-eye flight", WORK, "23:00-05:00"), line("Red-eye flight", HOME, "23:00-05:00")).sure
    assert only(line("Red-eye flight", WORK, "23:00-05:00"),
                line("Red-eye flight", HOME, "00:30-05:00", day="2027-03-03 Wed"))
    assert groups(line("Red-eye flight", WORK, "23:00-05:00"), allday("Red-eye flight", HOME, day="2027-03-03 Wed")) == []


@pytest.mark.parametrize("day,when", [("2026-11-01 Sun", "01:30-01:10"), ("2027-03-14 Sun", "02:30-03:30"),
                                      ("2027-03-14 Sun", "01:30-03:00")])
def test_clock_change_nights(day, when):
    assert only(line("Night shift", WORK, when, day), line("Night shift", HOME, when, day)).sure


def test_event_with_no_length():
    assert only(line("Take bins out", WORK, "10:00-10:00"), line("Take bins out", HOME, "10:00-10:30")).sure


def test_same_calendar_only_when_everything_is_the_same():
    assert only(line("Dentist", WORK), line("Dentist", WORK)).kind == "twice"
    assert groups(line("Dentist", WORK), line("Dentist appointment", WORK)) == []
    assert groups(line("Dentist", WORK), line("Dentist", WORK, "10:30-11:30")) == []


def test_copy_found_in_mail_or_messages():
    for cal in ("Found in Mail / Other", "Found in Messages / Other", "Siri Suggestions / Other"):
        g = only(line("Dinner at Example Bistro", cal), line("Dinner at Example Bistro", HOME))
        assert g.kind == "found" and g.keep.calendar == "Home"


def test_three_copies_are_one_group():
    assert len(only(line("Dentist", WORK), line("Dentist", HOME), line("Dentist", "Found in Mail / Other")).events) == 3


def test_one_vague_title_never_glues_two_different_events_together():
    lines = [line("Lunch with Alex", WORK), line("Lunch", HOME), line("Lunch with Sam", "Family / iCloud")]
    for order in (lines, lines[::-1]):
        g = only(*order)
        assert len(g.events) == 2


# --- holidays and birthdays -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("a,b", [
    ("Christmas Day", "Christmas"), ("Martin Luther King Jr. Day", "Martin Luther King, Jr. Day"),
    ("Martin Luther King Jr. Day", "MLK Day"), ("Presidents' Day", "Washington's Birthday"),
    ("Presidents’ Day", "President's Day"), ("Juneteenth", "Juneteenth National Independence Day"),
    ("Independence Day", "4th of July"), ("Columbus Day", "Indigenous Peoples' Day"),
    ("Veterans Day", "Veteran's Day (observed)"),
])
def test_one_holiday_under_two_names(a, b):
    g = only(allday(a, US), allday(b, FED))
    assert g.kind == "holiday" and g.sure


def test_different_holidays_on_one_day_stay_apart():
    assert groups(allday("Christmas", US), allday("Christmas Eve", FED)) == []
    assert groups(allday("Columbus Day", US), allday("Indigenous Peoples' Day", US)) == []
    both = groups(allday("Columbus Day", US), allday("Indigenous Peoples' Day", US), allday("Columbus Day", FED))
    assert [sorted(e.title for e in g.events) for g in both] == [["Columbus Day", "Columbus Day"]]


@pytest.mark.parametrize("a,b,sure", [
    ("Alex Example's 40th Birthday", "Alex Example birthday 🎂", True), ("Alex’s Birthday", "Alex's bday", True),
    ("Alex's Birthday", "Alex Example's Birthday", False), ("Happy birthday!", "Alex Example's Birthday", False),
])
def test_birthday_twice(a, b, sure):
    g = only(allday(a, BDAY), allday(b, HOME))
    assert g.kind == "birthday" and g.sure is sure


def test_two_contact_cards_give_a_birthday_twice_on_one_calendar():
    assert only(allday("Alex Example's 40th Birthday", BDAY), allday("Alex Example's Birthday", BDAY)).kind == "birthday"


@pytest.mark.parametrize("a,b", [("Alex's Birthday", "Sam's Birthday"), ("Alex Example's Birthday", "Alex Sample's Birthday"),
                                 ("Alex's Birthday", "Buy Alex's birthday gift"), ("Alex's Birthday", "Alex birthday party")])
def test_not_the_same_birthday(a, b):
    assert groups(allday(a, BDAY), allday(b, HOME)) == []


def test_a_nameless_birthday_never_glues_two_people_together():
    g = only(allday("Alex's Birthday", BDAY), allday("Happy birthday!", HOME), allday("Sam's Birthday", BDAY))
    assert len(g.events) == 2


# --- which copy to keep -----------------------------------------------------------------------------------------------

def test_keeps_the_copy_on_marvins_calendar_even_against_a_fuller_title():
    g = only(line("Dentist", WORK), line("Dentist, Dr. Example", HOME), keep="work / google")
    assert g.keep.calendar == "Work" and "MARVIN" in g.why_keep


def test_keep_by_calendar_name_alone():
    assert only(line("Dentist", WORK), line("Dentist", HOME), keep="Home").keep.calendar == "Home"


def test_same_named_calendars_on_two_accounts_need_the_account():
    events, _ = cd.parse_dump(line("Dentist", "Calendar / Google") + "\n" + line("Dentist", "Calendar / iCloud"))
    with pytest.raises(cd.DumpError, match="Calendar / iCloud"):
        cd.find_dupes(events, keep="Calendar")
    assert cd.find_dupes(events, keep="Calendar / iCloud")[0].keep.account == "iCloud"


def test_own_calendar_beats_a_subscribed_one():
    assert only(allday("Christmas Day", US), allday("Christmas Day", HOME)).keep.calendar == "Home"


def test_no_reason_to_prefer_one_leaves_it_to_the_owner():
    assert only(line("Dentist", WORK), line("Dentist", HOME)).keep is None


# --- the whole result -------------------------------------------------------------------------------------------------

def test_order_of_lines_never_changes_the_report():
    lines = [line("Lunch", HOME), line("Lunch with Sam", WORK), line("Lunch with Alex", "Family / iCloud"),
             line("Dentist", WORK), line("Dentist", HOME), allday("Christmas", US), allday("Christmas Day", FED),
             line("Dentist", "Found in Mail / Other", "10:15-11:00")]
    want = cd.report(cd.parse_dump("\n".join(lines))[0])
    for seed in range(20):
        random.Random(seed).shuffle(lines)
        assert cd.report(cd.parse_dump("\n".join(lines))[0]) == want


def test_an_event_is_in_at_most_one_group():
    found = groups(*[line(t, c) for t in ("Lunch", "Lunch with Sam", "Lunch Sam", "Lunch with Alex") for c in (WORK, HOME)])
    ids = [id(e) for g in found for e in g.events]
    assert len(ids) == len(set(ids))


def test_a_repeating_double_is_told_once():
    lines = [line("Piano", c, day=d, repeats=True) for d in ("2027-03-02 Tue", "2027-03-09 Tue", "2027-03-16 Tue")
             for c in (WORK, HOME)]
    text = cd.report(cd.parse_dump("\n".join(lines))[0])
    assert text.count("Piano") == 1 and "3 days" in text and "1 event" in text


def test_seven_holidays_make_one_item_and_say_to_hide_a_calendar():
    names = ["New Year's Day", "MLK Day", "Presidents' Day", "Memorial Day", "Juneteenth", "Labor Day", "Christmas Day"]
    lines = [allday(n, c, day=f"2027-0{i + 1}-05 Mon") for i, n in enumerate(names) for c in (US, FED)]
    text = cd.report(cd.parse_dump("\n".join(lines))[0])
    assert "7 holidays" in text and US in text and FED in text and "Hide one" in text
    assert all(n in text for n in names)


def test_nothing_doubled():
    assert "No doubles" in cd.report(cd.parse_dump(line("Dentist", WORK))[0])


def test_a_year_of_full_days_is_quick():
    lines = [line(f"Thing {i} on {m}", c, f"{h:02}:00-{h:02}:50", f"2027-{m:02}-{d:02} Mon")
             for m in range(1, 13) for d in range(1, 29) for h in range(8, 20) for i, c in enumerate((WORK, HOME))]
    events, _ = cd.parse_dump("\n".join(lines))
    t = time.process_time()
    cd.find_dupes(events)
    assert time.process_time() - t < 10


# --- the to-do list ---------------------------------------------------------------------------------------------------

def todos(today=(), nxt=()):
    return cd.parse_reminders(json.dumps({"granted": True, "results": [], "lists": {"Today": list(today), "Next": list(nxt)}}))


def test_todo_that_is_also_on_the_calendar_is_told_but_never_called_a_double():
    events, _ = cd.parse_dump(line("Call the bank", WORK))
    text = cd.report(events, todos([{"title": "Call the bank", "due": "2027-03-02T10:00", "notes": "", "url": None}]))
    assert "No doubles" in text and "to-do list and your calendar" in text and "Call the bank" in text


@pytest.mark.parametrize("todo", [{"title": "Call the bank"}, {"title": "Call the bank", "due": None},
                                  {"title": "Call the bank", "due": "2027-03-03T10:00"}, {"title": "Call the bank", "due": "soon"},
                                  {"title": "Call the bank", "due": "2027-03-02T16:00"}, {"title": "Call Alex", "due": "2027-03-02T10:00"}])
def test_todo_elsewhere_or_undated_is_not_matched_to_the_calendar(todo):
    events, _ = cd.parse_dump(line("Call the bank", WORK))
    assert "to-do list and your calendar" not in cd.report(events, todos([todo]))


def test_same_todo_on_both_lists():
    text = cd.report([], todos([{"title": "Renew passport", "due": "2027-03-02T12:00"}], [{"title": "renew passport"}]))
    assert "Today and Next" in text
    text = cd.report([], todos([{"title": "Gym", "due": "2027-03-02T12:00"}], [{"title": "Gym", "due": "2027-03-04T12:00"}]))
    assert "Today and Next" not in text


@pytest.mark.parametrize("bad", ["not json", "[]", '{"granted": false}', '{"granted": true}', '{"granted":true,"lists":{"Today":["x"]}}'])
def test_bad_reminders_file(bad):
    with pytest.raises(cd.DumpError):
        cd.parse_reminders(bad)


# --- the command ------------------------------------------------------------------------------------------------------

def run(*args):
    return subprocess.run([sys.executable, str(LIB / "calendar_dupes.py"), *map(str, args)], capture_output=True, text=True)


def test_cli_prints_the_report_and_leaves_the_files_alone(tmp_path):
    dump = tmp_path / "dump.txt"
    dump.write_text("granted true\n" + line("Dentist", WORK) + "\n" + line("Dentist", HOME) + "\nhalf a line\n", "utf-8")
    before = dump.read_bytes()
    r = run(dump, "--keep", WORK)
    assert r.returncode == 0, r.stderr
    assert "Dentist" in r.stdout and f"Keep the one on {WORK}" in r.stdout
    assert "line 4" in r.stdout and "Nothing was changed" in r.stdout
    assert dump.read_bytes() == before and list(tmp_path.iterdir()) == [dump]


def test_cli_says_when_the_keep_calendar_has_no_events(tmp_path):
    dump = tmp_path / "dump.txt"
    dump.write_text(line("Dentist", WORK) + "\n", "utf-8")
    r = run(dump, "--keep", "Wrok")
    assert r.returncode == 0 and "Wrok" in r.stdout


@pytest.mark.parametrize("content", [b"", b"granted false\n", b"nothing readable\n", b"\xff\xfe\x00bad"])
def test_cli_bad_dump_is_exit_2_never_no_doubles(tmp_path, content):
    dump = tmp_path / "dump.txt"
    dump.write_bytes(content)
    r = run(dump)
    assert r.returncode == 2 and "No doubles" not in r.stdout and r.stderr.startswith("calendar_dupes:")
    assert "Traceback" not in r.stderr


def test_cli_missing_file():
    assert run("/no/such/dump.txt").returncode == 2


def test_cli_an_empty_calendar_is_fine(tmp_path):
    dump = tmp_path / "dump.txt"
    dump.write_text("granted true\nCAL Work | Google | writable true\n", "utf-8")
    r = run(dump)
    assert r.returncode == 0 and "0 events" in r.stdout


def test_control_characters_in_a_title_never_reach_the_terminal():
    text = cd.report(cd.parse_dump(line("Den\x1b[31mtist", WORK) + "\n" + line("Den\x1b[31mtist", HOME))[0])
    assert "\x1b" not in text


def test_stdlib_only_and_nothing_that_can_write():
    tree = ast.parse((LIB / "calendar_dupes.py").read_text("utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert mods <= set(sys.stdlib_module_names)
    assert not mods & {"subprocess", "os", "shutil", "urllib", "http", "socket"}
    names = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)} | {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert not names & {"open", "write_text", "write_bytes", "unlink"}
