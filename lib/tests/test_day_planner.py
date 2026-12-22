"""The day planner (marvin#1857). It proposes one realistic day and the Reminders changes that would make it so; it
never writes either app. Every event, task and place here is made up.

2026-12-22 is a Tuesday; 12-25 is a Friday and Christmas; 12-26 a Saturday; 12-28 a Monday."""
import json
import os
import random
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import day_planner as dp  # noqa: E402

LIB = Path(__file__).resolve().parents[1]
TUE = date(2026, 12, 22)
CARDIO = "2026-12-22 Tue 10:00-11:00 | Easy cardio | Calendar / Google | repeats"
SECOND = "2026-12-22 Tue 17:00-17:45 | Second chance | Calendar / Google | repeats"
LATER = "2027-02-01 Mon 09:00-09:30 | Far away call | Calendar / Google"  # so the dump covers every test's day


def task(title, notes="", due=None, url=None):
    t = {"title": title, "notes": notes}
    if due:
        t["due"] = due
    if url:
        t["url"] = url
    return t


def plan(today=(), next_=(), cal=(), day=TUE, now=None, granted=True):
    text = "\n".join(["granted true", "CAL Calendar | Google | writable true", *cal, LATER])
    return dp.plan_day(day, text, {"granted": granted, "results": [], "lists": {"Today": list(today), "Next": list(next_)}},
                       now=now)


def tasks(p):
    return {e.title: (e.start.strftime("%H:%M"), e.end.strftime("%H:%M")) for e in p.entries if e.kind == "task"}


def op_for(p, title):
    found = [o for o in p.ops if o["match"] == title]
    assert len(found) <= 1
    return found[0] if found else None


def minutes(a, b):
    return (b - a).total_seconds() / 60


# ── nothing to plan ───────────────────────────────────────────────────────────────────────────────────────────

def test_empty_lists_and_an_empty_day_is_a_calm_plan_with_no_changes():
    p = plan()
    assert p.entries == [] and p.ops == [] and p.questions == []
    assert "Nothing planned" in dp.render(p)


@pytest.mark.parametrize("lists", [{}, {"Today": None, "Next": None}, {"Groceries": [{"title": "Milk"}]}])
def test_missing_or_null_lists_are_empty_and_other_lists_are_never_touched(lists):
    p = dp.plan_day(TUE, "granted true\n" + CARDIO, {"granted": True, "lists": lists})
    assert tasks(p) == {} and p.ops == []


# ── a failed dump must never look like a free day ─────────────────────────────────────────────────────────────

def test_a_calendar_dump_without_permission_is_refused():
    with pytest.raises(dp.PlanError, match="(?i)calendar"):
        dp.plan_day(TUE, "granted false\n", {"granted": True, "lists": {}})


@pytest.mark.parametrize("bad", [{"granted": False, "error": "no"}, {"granted": True}, [], None, {"granted": True, "lists": []}])
def test_a_reminders_dump_that_failed_is_refused(bad):
    with pytest.raises(dp.PlanError, match="(?i)reminders"):
        dp.plan_day(TUE, "granted true\n" + CARDIO, bad)


def test_an_empty_calendar_dump_says_the_calendar_may_be_missing():
    p = dp.plan_day(TUE, "", {"granted": True, "lists": {}})
    assert any("calendar" in n.lower() for n in p.notes)


def test_a_dump_that_stops_before_the_day_says_so():
    p = dp.plan_day(date(2026, 12, 24), "granted true\n" + CARDIO, {"granted": True, "lists": {}})
    assert any("calendar" in n.lower() for n in p.notes)


def test_unreadable_calendar_lines_are_counted_not_silently_dropped():
    p = plan(cal=["2026-12-22 Tue 25:00-26:00 | Broken | C / A", "what is this", "2026-02-30 Mon 09:00-10:00 | No | C / A", CARDIO])
    assert any("3" in n and "calendar" in n.lower() for n in p.notes)
    assert [e.title for e in p.entries] == ["Easy cardio"]


# ── calendar lines ────────────────────────────────────────────────────────────────────────────────────────────

def test_a_title_with_a_pipe_in_it_survives():
    p = plan(cal=["2026-12-22 Tue 13:00-14:00 | Design | review | Work / Google | repeats"])
    assert [e.title for e in p.entries] == ["Design | review"]


def test_the_same_event_on_two_calendars_shows_once():
    p = plan(cal=["2026-12-22 Tue 13:00-14:00 | Haircut | Calendar / Google", "2026-12-22 Tue 13:00-14:00 | haircut | Home / iCloud"])
    assert len(p.entries) == 1


def test_all_day_events_are_shown_but_take_no_time():
    p = plan([task("Write letter", due="2026-12-22T12:00")], cal=["2026-12-22 Tue 00:00 all-day | Parcel week | Home / iCloud"])
    assert p.all_day == ["Parcel week"]
    assert tasks(p) == {"Write letter": ("12:00", "12:30")}


def test_an_event_past_midnight_blocks_the_next_morning():
    p = plan([task("Write letter")], cal=["2026-12-21 Mon 22:00-10:30 | Night shift | Work / Google"])
    assert tasks(p)["Write letter"][0] >= "10:45"


# ── times ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_task_that_already_fits_keeps_its_time_and_needs_no_change():
    p = plan([task("Write letter", due="2026-12-22T12:00")], cal=[CARDIO, SECOND])
    assert tasks(p) == {"Write letter": ("12:00", "12:30")} and p.ops == []


def test_a_task_with_only_a_date_gets_a_time_without_counting_as_a_move():
    p = plan([task("Write letter", due="2026-12-22")])
    assert op_for(p, "Write letter") == {"op": "update", "list": "Today", "match": "Write letter", "due": "2026-12-22T09:00"}


def test_a_time_clash_moves_the_task_within_the_day_not_the_event():
    p = plan([task("Write letter", due="2026-12-22T13:00")], cal=["2026-12-22 Tue 12:30-13:30 | Zoom call | Work / Google"])
    start, end = tasks(p)["Write letter"]
    assert end <= "12:20" or start >= "13:40"
    assert "appendNote" not in op_for(p, "Write letter")


def test_the_stated_length_is_used_and_the_drive_is_not_mistaken_for_it():
    p = plan([task("Visit the tailor", "20 min drive. Takes 1.5 hours", due="2026-12-22T12:00")])
    assert tasks(p) == {"Visit the tailor": ("12:00", "13:30")}
    assert [minutes(e.leave, e.start) for e in p.entries] == [20]


def test_nothing_is_planned_in_the_past_when_the_day_has_started():
    p = plan([task("Write letter", due="2026-12-22T10:00")], now=datetime(2026, 12, 22, 14, 3))
    assert tasks(p)["Write letter"][0] == "14:05"


def test_travel_is_not_planned_in_the_past_either():
    p = plan([task("Visit the tailor", due="2026-12-22T10:00")], now=datetime(2026, 12, 22, 14, 0))
    assert all(e.leave >= datetime(2026, 12, 22, 14, 0) for e in p.entries)


def test_a_day_that_is_over_is_refused():
    with pytest.raises(dp.PlanError, match="(?i)past"):
        plan(now=datetime(2026, 12, 23, 8, 0))


# ── travel, showers, workouts ─────────────────────────────────────────────────────────────────────────────────

def test_going_out_after_a_workout_leaves_time_to_shower_and_travel():
    p = plan([task("Visit the tailor", "15 min drive", due="2026-12-22T11:00")], cal=[CARDIO])
    e = next(e for e in p.entries if e.kind == "task")
    assert e.start == datetime(2026, 12, 22, 11, 45) and e.leave == datetime(2026, 12, 22, 11, 30)


def test_a_task_at_home_after_a_workout_still_gets_a_short_shower_gap():
    p = plan([task("Write letter", due="2026-12-22T11:00")], cal=[CARDIO])
    assert tasks(p)["Write letter"][0] == "11:15"


def test_the_way_home_counts_before_a_workout():
    p = plan([task("Visit the tailor", "25 min drive. 30 min", due="2026-12-22T09:30")], cal=[CARDIO])
    start, end = tasks(p)["Visit the tailor"]
    assert end <= "09:35" or start >= "11:55"


def test_nothing_is_put_over_the_second_chance_workout():
    p = plan([task("Write letter", "45 min", due="2026-12-22T17:00")], cal=[CARDIO, SECOND])
    start, end = tasks(p)["Write letter"]
    assert end <= "16:50" or start >= "18:00"
    assert "Second chance" in [e.title for e in p.entries]


def test_the_second_chance_stays_after_the_morning_workout_is_over():
    p = plan([task("Write letter", due="2026-12-22T17:00")], cal=[CARDIO, SECOND], now=datetime(2026, 12, 22, 15, 0))
    assert "Second chance" in [e.title for e in p.entries]
    assert not "16:50" < tasks(p)["Write letter"][1] < "18:00"


def test_a_workout_squeezed_between_meetings_is_pointed_out_and_left_alone():
    p = plan(cal=["2026-12-22 Tue 09:00-09:55 | Planning meeting | Work / Google", CARDIO,
                  "2026-12-22 Tue 11:05-12:00 | Review meeting | Work / Google"])
    assert any("Easy cardio" in n and "Review meeting" in n for n in p.notes)
    assert len(p.entries) == 3 and p.ops == []


def test_an_event_right_on_top_of_a_workout_is_pointed_out():
    p = plan(cal=["2026-12-22 Tue 17:15-18:00 | Dentist | Home / iCloud", SECOND])
    assert any("Second chance" in n and "Dentist" in n for n in p.notes)


def test_two_errands_have_the_drive_between_them():
    p = plan([task("Visit the tailor", "20 min drive", due="2026-12-22T12:00"),
              task("Pick up parcel", "25 min drive", due="2026-12-22T12:30")])
    a, b = sorted((e for e in p.entries if e.kind == "task"), key=lambda e: e.start)
    assert minutes(a.end, b.start) >= 25


def test_a_maps_link_or_street_address_means_going_out_and_a_guessed_drive_is_admitted():
    for t in (task("Passport photo", url="https://www.google.com/maps/search/?api=1&query=example"),
              task("Passport photo", "100 Example Street, Springfield")):
        p = plan([t])
        assert p.entries[0].leave is not None
        assert any("Passport photo" in n and "30 min" in n for n in p.notes)


def test_a_flight_keeps_hours_clear_before_it():
    p = plan([task("Write letter", due="2026-12-22T13:00")], cal=["2026-12-22 Tue 14:00-16:00 | Flight to Springfield | Home / iCloud"])
    start, end = tasks(p)["Write letter"]
    assert end <= "12:00" or start >= "17:00"


# ── business hours ────────────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,weekday,expected", [
    ("open Mon-Fri 9-5", 0, [(540, 1020)]), ("Open Mon–Fri 9 AM – 5 PM", 4, [(540, 1020)]), ("open Mon-Fri 9-5", 5, []),
    ("Mon-Fri 9-5, Sat 10-2", 5, [(600, 840)]), ("Mon to Fri 08:30-16:30", 2, [(510, 990)]), ("weekdays 1-5pm", 1, [(780, 1020)]),
    ("Tue, Thu 9-12", 3, [(540, 720)]), ("Tue, Thu 9-12", 2, []), ("Sat-Mon 11-1pm", 6, [(660, 780)]),
    ("daily 10am-10pm", 6, [(600, 1320)]), ("open weekdays", 6, []), ("open weekdays", 0, [(540, 1020)]),
    ("Mon-Fri 9-12, Mon-Fri 1-5", 0, [(540, 720), (780, 1020)]),
])
def test_business_hours_as_people_write_them(text, weekday, expected):
    assert dp.business_hours(text)[weekday] == expected


@pytest.mark.parametrize("text", ["", "Moved from Mon Dec 21 (1st move)", "chapters 9-5", "3 sun hats", "sat with 9-5 people",
                                  "Mon-Fri 99-5", "the wedding is Sat"])
def test_text_that_only_looks_like_hours_is_not(text):
    assert dp.business_hours(text) is None


def test_a_task_is_only_planned_while_the_place_is_open():
    p = plan([task("Visit the bank", "Open Mon-Fri 9-5. 45 min. 10 min drive", due="2026-12-22T16:45")])
    assert tasks(p)["Visit the bank"] == ("16:15", "17:00")


def test_a_weekday_office_on_a_saturday_goes_to_monday():
    p = plan([task("Visit the bank", "Open Mon-Fri 9-5", due="2026-12-26T10:00")], day=date(2026, 12, 26))
    assert tasks(p) == {}
    op = op_for(p, "Visit the bank")
    assert op["due"].startswith("2026-12-28T") and op["appendNote"] == "Moved from Dec 26 (1st move)" and op["moveTo"] == "Next"


def test_a_weekday_office_is_closed_on_a_public_holiday_but_not_on_the_eve():
    cal = ["2026-12-24 Thu 00:00 all-day | Christmas Eve | US Holidays / Subscribed",
           "2026-12-25 Fri 00:00 all-day | Christmas Day | US Holidays / Subscribed"]
    bank = "Open Mon-Fri 9-5"
    assert tasks(plan([task("Visit the bank", bank, due="2026-12-24T10:00")], cal=cal, day=date(2026, 12, 24)))
    p = plan([task("Visit the bank", bank, due="2026-12-25T10:00")], cal=cal, day=date(2026, 12, 25))
    assert tasks(p) == {} and op_for(p, "Visit the bank")["due"].startswith("2026-12-28")


# ── three a day, no overdue pile ──────────────────────────────────────────────────────────────────────────────

def test_a_fourth_soft_task_goes_to_another_day():
    p = plan([task(f"Task {n}", due="2026-12-22") for n in "ABCD"])
    assert set(tasks(p)) == {"Task A", "Task B", "Task C"}
    assert op_for(p, "Task D")["due"].startswith("2026-12-23T")


def test_a_pile_is_spread_out_not_dumped_on_tomorrow():
    p = plan([task(f"Task {n}", due="2026-12-22") for n in "ABCDEFGHI"])
    days = [o["due"][:10] for o in p.ops]
    assert max(days.count(d) for d in days) <= 3


def test_no_free_time_moves_the_task_instead_of_squeezing_it_in():
    p = plan([task("Write letter", due="2026-12-22T12:00")], cal=["2026-12-22 Tue 08:00-21:00 | Conference | Work / Google"])
    assert tasks(p) == {} and op_for(p, "Write letter")["due"].startswith("2026-12-23T")
    assert "Write letter" in dp.render(p)


def test_a_moved_task_avoids_events_on_the_new_day():
    p = plan([task("Write letter", due="2026-12-22T12:00")], cal=["2026-12-22 Tue 08:00-21:00 | Conference | Work / Google",
                                                                   "2026-12-23 Wed 08:00-21:00 | Conference | Work / Google"])
    assert op_for(p, "Write letter")["due"].startswith("2026-12-24T")


def test_a_task_left_from_yesterday_is_planned_with_its_move_counted():
    p = plan([task("Write letter", due="2026-12-21T12:00")])
    assert op_for(p, "Write letter") == {"op": "update", "list": "Today", "match": "Write letter", "due": "2026-12-22T12:00",
                                         "appendNote": "Moved from Dec 21 (1st move)"}


def test_the_second_move_counts_on_from_the_first():
    p = plan([task("Write letter", "Moved from Dec 20 (1st move)", due="2026-12-21T12:00")])
    assert op_for(p, "Write letter")["appendNote"] == "Moved from Dec 21 (2nd move)"


@pytest.mark.parametrize("notes", ["Moved from Dec 19 (1st move)\n\nMoved from Dec 20 (2nd move)", "moved from 2026-12-20 (2nd move)",
                                   "Moved from Dec 1\nMoved from Dec 2", "Moved from Dec 1 (7th move)"])
def test_the_third_move_is_a_question_not_a_move(notes):
    p = plan([task("Write letter", notes, due="2026-12-21T12:00")])
    assert tasks(p) == {} and p.ops == []
    assert len(p.questions) == 1 and "Write letter" in p.questions[0] and p.questions[0].endswith("?")


def test_a_task_moved_twice_but_due_today_is_just_planned():
    p = plan([task("Write letter", "Moved from Dec 20 (2nd move)", due="2026-12-22T12:00")])
    assert tasks(p) and p.questions == [] and p.ops == []


def test_a_task_due_later_is_left_alone():
    p = plan([task("Write letter", due="2026-12-24T12:00")], [task("Paint", due="2026-12-29")])
    assert tasks(p) == {} and p.ops == []


def test_a_due_date_that_makes_no_sense_is_reported():
    p = plan([task("Write letter", due="2026-02-30")])
    assert "Write letter" in tasks(p) and any("Write letter" in n for n in p.notes)


# ── deadlines: soft turns hard ────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("Finish by Jan 8", date(2027, 1, 8)), ("deadline: 2026-12-23", date(2026, 12, 23)), ("before December 24th", date(2026, 12, 23)),
    ("Due by Wed, Dec 23, 2026", date(2026, 12, 23)), ("by Dec 20", date(2026, 12, 20)), ("by Feb 30", None),
    ("Moved from Dec 21 (1st move)", None), ("stand by the door", None), ("by Dec 2026", None), ("by Jul 1", date(2027, 7, 1)),
    ("by Jan 9, or by Dec 30 at best", date(2026, 12, 30)),
])
def test_deadlines_as_people_write_them(text, expected):
    assert dp.deadline(text, TUE) == expected


def test_a_near_deadline_beats_soft_tasks_and_is_marked():
    p = plan([task(f"Task {n}", due="2026-12-22") for n in "ABC"] + [task("Send form", "by Dec 23", due="2026-12-22")])
    assert "Send form" in tasks(p) and len(tasks(p)) == 3
    assert next(e for e in p.entries if e.title == "Send form").hard


def test_a_far_deadline_stays_soft():
    p = plan([task("Send form", "by Jan 20", due="2026-12-22")])
    assert not p.entries[0].hard


def test_a_weekend_deadline_for_a_weekday_office_is_hard_on_the_last_open_day():
    p = plan([task("Visit the bank", "Open Mon-Fri 9-5. By Dec 27", due="2026-12-24")], day=date(2026, 12, 24),
             cal=["2026-12-25 Fri 00:00 all-day | Christmas Day | US Holidays / Subscribed"])
    assert p.entries[-1].hard


def test_a_next_task_whose_deadline_is_close_is_pulled_into_today():
    p = plan(next_=[task("Send form", "by Dec 23"), task("Paint")])
    assert set(tasks(p)) == {"Send form"}
    assert op_for(p, "Send form") == {"op": "update", "list": "Next", "match": "Send form", "due": "2026-12-22T09:00", "moveTo": "Today"}
    assert "Paint" in dp.render(p)  # offered, never scheduled


def test_a_task_is_never_moved_past_its_deadline():
    p = plan([task("Send form", "by Dec 22", due="2026-12-22T12:00")], cal=["2026-12-22 Tue 08:00-21:00 | Conference | Work / Google"])
    assert p.ops == [] and len(p.questions) == 1 and "Send form" in p.questions[0]


def test_a_fourth_task_on_its_last_day_is_kept_and_the_full_day_is_admitted():
    p = plan([task(f"Form {n}", "by Dec 22", due="2026-12-22") for n in "ABCD"])
    assert len(tasks(p)) == 4 and any("4 tasks" in n for n in p.notes)


# ── the changes are safe to run ───────────────────────────────────────────────────────────────────────────────

def test_a_title_that_starts_another_title_gets_no_change_that_could_hit_the_wrong_one():
    p = plan([task("Call", due="2026-12-21"), task("Call the plumber", due="2026-12-22T12:00")])
    assert op_for(p, "Call") is None and any("“Call”" in n for n in p.notes)


def test_two_tasks_with_one_title_get_no_change():
    p = plan([task("Call", due="2026-12-22"), task("Call", due="2026-12-22")])
    assert p.ops == [] and p.notes


def test_an_untitled_task_never_becomes_a_change_that_matches_everything():
    p = plan([task("", due="2026-12-21"), task("   ", due="2026-12-21"), {"notes": None}, "junk", task("Write letter", due="2026-12-21")])
    assert [o["match"] for o in p.ops] == ["Write letter"]


def test_the_match_is_the_exact_title_even_with_odd_spaces():
    p = plan([task(" Write\nletter ", due="2026-12-22")])
    assert p.ops[0]["match"] == " Write\nletter "
    assert "Write letter" in dp.render(p)


def test_planning_again_after_the_changes_are_applied_changes_nothing():
    today = [task("Visit the tailor", due="2026-12-21"), task("Write letter", due="2026-12-22"), task("Read", due="2026-12-22T17:00")]
    p = plan(today, cal=[CARDIO, SECOND])
    assert len(p.ops) == 3
    for op in p.ops:
        t = next(t for t in today if t["title"] == op["match"])
        t["due"] = op["due"]
        t["notes"] = (t["notes"] + "\n\n" + op.get("appendNote", "")).strip()
    again = plan(today, cal=[CARDIO, SECOND])
    assert again.ops == [] and tasks(again) == tasks(p)


def test_random_days_never_break_the_promises():
    rng = random.Random(1857)
    notes = ["", "45 min", "20 min drive. 1 hour", "Open Mon-Fri 9-5. 15 min drive", "by Dec 23", "by Dec 22", "by Jan 20",
             "Moved from Dec 20 (1st move)", "Moved from Dec 20 (2nd move)", "3 hours", "Open Sat 10-12"]
    dues = [None, "2026-12-20", "2026-12-21T16:00", "2026-12-22", "2026-12-22T10:30", "2026-12-22T17:15", "2026-12-23T09:00"]
    names = ["Zoom call", "Dentist", "Planning meeting", "Easy cardio", "Second chance", "Flight to Springfield"]
    for _ in range(250):
        cal = []
        for d in ("2026-12-22 Tue", "2026-12-23 Wed", "2026-12-24 Thu"):
            for _ in range(rng.randint(0, 4)):
                h, n = rng.randint(7, 20), rng.randint(1, 3)
                cal.append(f"{d} {h:02d}:{rng.choice(['00', '20'])}-{h + n:02d}:15 | {rng.choice(names)} | C / A")
        made = {"Today": [], "Next": []}
        for i in range(rng.randint(0, 8)):
            made[rng.choice(["Today", "Today", "Next"])].append(task(f"{rng.choice(['Visit', 'Write'])} {i}", rng.choice(notes), rng.choice(dues)))
        now = rng.choice([None, datetime(2026, 12, 22, 13, 7)])
        p = plan(made["Today"], made["Next"], cal=cal, now=now)
        text, placed = dp.render(p), [e for e in p.entries if e.kind == "task"]
        assert len(placed) <= dp.MAX_TASKS and sum(not e.hard for e in placed) <= 3
        for e in placed:
            assert not now or (e.leave or e.start) >= now
            for o in p.entries:
                if o is not e:
                    apart = minutes(o.end, e.start) if o.start < e.start else minutes(e.end, o.start)
                    travel = max(o.after, e.before) if o.start < e.start else max(e.after, o.before)
                    assert apart >= max(10, travel), (e, o)
        assert len({o["match"] for o in p.ops}) == len(p.ops)
        for name, items in made.items():
            for t in items:
                due, op = (t.get("due") or "")[:10], op_for(p, t["title"])
                if "2026-12-20" <= due <= "2026-12-22" or (name == "Today" and not due):
                    assert t["title"] in text, "a task the day should have dealt with was silently dropped"
                if due == "2026-12-23":
                    assert op is None
                if op and "by Dec 2" in t["notes"]:
                    assert op["due"][:10] <= f"2026-12-{t['notes'][-2:]}"
                if op and "2nd move" in t["notes"]:
                    assert "appendNote" not in op


# ── the words, and the exact edges ────────────────────────────────────────────────────────────────────────────

def test_a_whole_day_reads_exactly_like_this():
    p = plan([task("Visit the bank", "Open Mon-Fri 9-5. 20 min drive, 45 min.", due="2026-12-22T11:00"),
              task("Send the club form", "By Dec 23", due="2026-12-21T13:00"),
              task("Pick up the parcel", due="2026-12-22T15:00"),
              task("Sort the photos", "1 hour", due="2026-12-22"),
              task("Fix the shelf", "Moved from Dec 18 (1st move)\n\nMoved from Dec 19 (2nd move)", due="2026-12-21")],
             [task("Paint the fence")],
             cal=[CARDIO, SECOND, "2026-12-22 Tue 13:30-14:00 | Zoom call with the club | Calendar / Google",
                  "2026-12-23 Wed 10:00-11:15 | Gym | Calendar / Google | repeats"])
    assert dp.render(p) == """Plan for Tue Dec 22

  10:00 AM – 11:00 AM  Easy cardio  [workout]
  11:50 AM – 12:35 PM  Visit the bank  [task]  (leave 11:30 AM; was 11:00 AM)
   1:30 PM – 2:00 PM   Zoom call with the club  [calendar]
   2:10 PM – 2:40 PM   Send the club form  [task]  (must: deadline Dec 23, left over from Dec 21, was 1:00 PM)
   3:10 PM – 3:40 PM   Pick up the parcel  [task]  (leave 2:40 PM; was 3:00 PM)
   5:00 PM – 5:45 PM   Second chance  [workout]

Moved to another day
  - Sort the photos → Wed Dec 23, 11:30 AM (1st move): the day is full enough

Questions for you
  - “Fix the shelf” was due Dec 21 and has already moved 2 times. Do it on this day, make it smaller, or let it go?

Worth knowing
  - “Pick up the parcel” assumes 30 min each way. Its note doesn't say how far it is.

4 changes to Reminders proposed. Nothing has been changed."""


def test_a_quiet_day_reads_exactly_like_this():
    p = plan([task("Write letter", due="2026-12-22T12:00")], [task("Paint the fence")])
    assert dp.render(p) == """Plan for Tue Dec 22

  12:00 PM – 12:30 PM  Write letter  [task]

Room for more, if you want one from Next
  - Paint the fence

No changes to Reminders needed."""


def test_one_change_is_not_one_changes():
    text = dp.render(plan(next_=[task("Send form", "by Dec 23")]))
    assert "1 change to Reminders" in text and "from Next" in text


@pytest.mark.parametrize("n,word", [(1, "1st"), (2, "2nd"), (3, "3rd"), (4, "4th"), (10, "10th"), (11, "11th"), (12, "12th"), (13, "13th"),
                                    (20, "20th"), (21, "21st"), (111, "111th")])
def test_ordinals(n, word):
    assert dp._ordinal(n) == word


def test_midnight_and_noon():
    assert [dp._clock(datetime(2026, 1, 1, h, 5)) for h in (0, 11, 12, 23)] == ["12:05 AM", "11:05 AM", "12:05 PM", "11:05 PM"]


@pytest.mark.parametrize("text,open_days", [("open weekends 10-2", {5, 6}), ("every day 10-2", set(range(7))), ("Fri-Mon 10-2", {4, 5, 6, 0}),
                                            ("Wed 10-2", {2}), ("Mon-Fri only", set(range(5)))])
def test_open_days(text, open_days):
    assert {d for d, spans in dp.business_hours(text).items() if spans} == open_days


@pytest.mark.parametrize("text,expected", [("Mon 7-3", [(420, 900)]), ("Mon 6-9", [(1080, 1260)]), ("Mon 06:00-09:00", [(360, 540)]),
                                           ("Mon 12-5", [(720, 1020)]), ("Mon 12am-1am", [(0, 60)]), ("Mon 9:59-17:59", [(599, 1079)])])
def test_opening_time_readings(text, expected):
    assert dp.business_hours(text)[0] == expected


@pytest.mark.parametrize("text", ["Mon 9:60-10:00", "Mon 0am-5pm", "Mon 13pm-14pm", "Mon 20-25", "Mon 5pm-9am"])
def test_impossible_opening_times_are_ignored(text):
    assert dp.business_hours(text) is None


def test_a_leap_day_deadline():
    assert dp.deadline("by Feb 29", date(2028, 1, 5)) == date(2028, 2, 29)
    assert dp.deadline("by Feb 29", date(2027, 1, 5)) == date(2028, 2, 29)


@pytest.mark.parametrize("notes,length", [("reply within 24 hours", 30), ("within 2 hours", 30), ("be there 10 min before", 30),
                                          ("1 hour 20 min", 80), ("30-45 min", 45), ("2 min", 30), ("5 min", 5), ("8 hours", 480), ("9 hours", 30)])
def test_lengths(notes, length):
    p = plan([task("Write letter", notes, due="2026-12-22T09:00")])
    assert minutes(p.entries[0].start, p.entries[0].end) == length


def test_calls_and_websites_need_no_drive_even_with_an_address():
    p = plan([task("Call the clinic", "100 Example Street, Springfield"), task("Visit the club website")])
    assert all(e.leave is None for e in p.entries) and p.notes == []


@pytest.mark.parametrize("event,free_from", [("Zoom call", "12:10"), ("Planning meeting", "12:15"), ("Dentist", "12:30"),
                                             ("Flight to Springfield", "13:00"), ("Gym", "12:15")])
def test_the_gap_after_each_kind_of_event(event, free_from):
    p = plan([task("Write letter", "8 hours", due="2026-12-22T11:00"), ], cal=[f"2026-12-22 Tue 08:00-12:00 | {event} | C / A"])
    q = plan([task("Write letter", due="2026-12-22T11:00")], cal=[f"2026-12-22 Tue 08:00-12:00 | {event} | C / A"])
    assert tasks(q)["Write letter"][0] == free_from and tasks(p) == {}


def test_clash_notes_say_how_short_the_gap_is():
    p = plan(cal=[CARDIO, "2026-12-22 Tue 11:20-12:00 | Dentist | C / A", "2026-12-22 Tue 12:15-13:00 | Haircut | C / A"])
    assert p.notes == ["Only 20 min between “Easy cardio” and “Dentist”; about 60 is realistic (shower, travel or a breather).",
                       "Only 15 min between “Dentist” and “Haircut”; about 30 is realistic (shower, travel or a breather)."]


def test_ordinary_meetings_back_to_back_are_not_nagged_about_but_an_overlap_is():
    quiet = plan(cal=["2026-12-22 Tue 09:00-10:00 | Meeting A | C / A", "2026-12-22 Tue 10:00-11:00 | Meeting B | C / A"])
    assert quiet.notes == []
    p = plan(cal=["2026-12-22 Tue 09:00-10:00 | Meeting A | C / A", "2026-12-22 Tue 09:30-11:00 | Meeting B | C / A"])
    assert p.notes == ["“Meeting A” and “Meeting B” overlap on the calendar."]


def test_the_reason_for_a_move_is_the_real_one():
    bank = [task("Visit the bank", "Open Mon-Fri 9-5", due="2026-12-26")]
    assert "closed on Saturday" in plan(bank, day=date(2026, 12, 26)).moved[0]
    bank[0]["due"] = "2026-12-25"
    holiday = ["2026-12-25 Fri 00:00 all-day | Christmas Day | US Holidays / Subscribed"]
    assert "closed for the holiday" in plan(bank, cal=holiday, day=date(2026, 12, 25)).moved[0]


def test_no_room_for_two_weeks_or_before_a_deadline_is_a_question():
    full = [f"{date.fromordinal(TUE.toordinal() + i)} Xxx 08:00-21:00 | Conference | C / A" for i in range(15)]
    p = plan([task("Write letter", due="2026-12-22"), task("Send form", "by Dec 23", due="2026-12-22")], cal=full)
    assert p.ops == [] and len(p.questions) == 2
    assert any("up to its deadline (Dec 23)" in q for q in p.questions) and any("next two weeks" in q for q in p.questions)
    p = plan([task("Write letter", due="2026-12-22")], cal=full[:-1])
    assert op_for(p, "Write letter")["due"].startswith("2027-01-05")


def test_a_move_beyond_the_end_of_the_dump_says_so():
    busy = "granted true\n2026-12-22 Tue 08:00-21:00 | Conference | C / A"
    data = {"granted": True, "lists": {"Today": [task("Write letter", due="2026-12-22")]}}
    assert any("doesn't reach Dec 23" in n for n in dp.plan_day(TUE, busy, data).notes)
    data["lists"]["Today"][0]["due"] = "2026-12-22"
    assert dp.plan_day(TUE, busy + "\n2026-12-23 Wed 09:00-09:30 | Zoom call | C / A", data).notes == []


def test_a_move_that_must_be_done_by_hand_says_so():
    p = plan([task("Call", due="2026-12-22"), task("Call the plumber", due="2026-12-24")], cal=["2026-12-22 Tue 08:00-21:00 | Conference | C / A"])
    assert p.ops == [] and p.moved[0].endswith("Move it by hand")


def test_a_passed_deadline_is_said_and_the_last_day_itself_is_not_passed():
    assert any("Dec 20, which has passed" in n for n in plan([task("Send form", "by Dec 20", due="2026-12-22")]).notes)
    assert plan([task("Send form", "by Dec 22", due="2026-12-22")]).notes == []


def test_an_all_day_trip_asks_whether_the_day_is_free():
    assert plan(cal=["2026-12-22 Tue 00:00 all-day | Family trip | C / A"]).questions
    assert plan(cal=["2026-12-22 Tue 00:00 all-day | Parcel week | C / A"]).questions == []


def test_a_day_that_already_has_three_tasks_gets_no_fourth():
    p = plan([task("Write letter", due="2026-12-22")] + [task(f"Set {n}", due="2026-12-23") for n in "ABC"],
             cal=["2026-12-22 Tue 08:00-21:00 | Conference | C / A"])
    assert op_for(p, "Write letter")["due"].startswith("2026-12-24T")


def test_a_moved_task_keeps_clear_of_a_task_already_there():
    p = plan([task("Write letter", due="2026-12-22T12:00"), task("Read", "1 hour", due="2026-12-23T12:00")],
             cal=["2026-12-22 Tue 08:00-21:00 | Conference | C / A"])
    assert op_for(p, "Write letter")["due"] == "2026-12-23T11:20"


def test_even_last_day_tasks_stop_at_five_and_the_sixth_is_a_question():
    p = plan([task(f"Form {n}", "by Dec 22", due="2026-12-22") for n in "ABCDEF"])
    assert len(tasks(p)) == 5 and len(p.questions) == 1 and "Form F" in p.questions[0]


def test_hard_starts_at_two_usable_days_left():
    assert [plan([task("Send form", f"by Dec {d}", due="2026-12-22")]).entries[0].hard for d in (24, 25)] == [True, False]


def test_the_tightest_deadline_goes_first():
    made = [task(f"Form {n}", "by Dec 24", due="2026-12-22") for n in "ABC"] + [task("Form D", "by Dec 23", due="2026-12-22")]
    p = plan(made)
    assert set(tasks(p)) == {"Form D", "Form A", "Form B"} and op_for(p, "Form C")["due"] == "2026-12-23T09:00"


def test_a_dated_task_goes_before_an_undated_one_when_the_day_is_full():
    p = plan([task("Someday")] + [task(f"Task {n}", due="2026-12-22") for n in "ABC"])
    assert "Someday" not in tasks(p) and any("Someday" in n and "stays on Today" in n for n in p.notes)


# ── the command ───────────────────────────────────────────────────────────────────────────────────────────────

def run(tmp_path, *args, cal="granted true\n" + CARDIO + "\n" + LATER, rem=None):
    (tmp_path / "cal.txt").write_text(cal, encoding="utf-8")
    body = rem if rem is not None else json.dumps({"granted": True, "lists": {"Today": [task("Café list", due="2026-12-22")]}})
    (tmp_path / "rem.json").write_text(body, encoding="utf-8")
    return subprocess.run([sys.executable, str(LIB / "day_planner.py"), "--now", "2026-12-21T20:00", *args,
                           str(tmp_path / "cal.txt"), str(tmp_path / "rem.json")],
                          capture_output=True, text=True, env={**os.environ, "PYTHONIOENCODING": "utf-8"})


def test_the_command_prints_the_plan_and_writes_the_changes(tmp_path):
    r = run(tmp_path, "--date", "2026-12-22", "--ops", str(tmp_path / "ops.json"))
    assert r.returncode == 0, r.stderr
    assert "Tue Dec 22" in r.stdout and "Easy cardio" in r.stdout and "Café list" in r.stdout
    assert json.loads((tmp_path / "ops.json").read_text(encoding="utf-8"))[0]["match"] == "Café list"


def test_no_changes_still_replaces_an_old_changes_file(tmp_path):
    ops = tmp_path / "day-plan-ops-2026-12-22.json"
    ops.write_text('[{"op":"delete"}]')
    r = run(tmp_path, "--date", "2026-12-22", rem='{"granted": true, "lists": {}}')
    assert r.returncode == 0 and json.loads(ops.read_text()) == []


@pytest.mark.parametrize("args,rem", [(("--date", "2026-12-20"), None), (("--date", "2026-13-01"), None),
                                      (("--date", "2026-12-22"), "not json"), (("--date", "2026-12-22"), '{"granted": false}')])
def test_bad_input_fails_plainly_and_leaves_no_changes_to_run(tmp_path, args, rem):
    old = tmp_path / "ops.json"
    old.write_text('[{"op":"delete"}]')
    r = run(tmp_path, *args, "--ops", str(old), rem=rem)
    assert r.returncode == 2 and r.stderr.strip() and "Traceback" not in r.stderr
    if args[1] != "2026-13-01":  # a bad date is refused before any file is looked at
        assert json.loads(old.read_text()) == []


def test_the_changes_file_can_never_overwrite_an_input(tmp_path):
    r = run(tmp_path, "--date", "2026-12-22", "--ops", str(tmp_path / "rem.json"))
    assert r.returncode == 2 and json.loads((tmp_path / "rem.json").read_text())["lists"]["Today"]
