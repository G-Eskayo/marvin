"""Tests for ticket_policy.py -- the pure rules behind the ticket agents.
Run via: ~/.agents/venv/bin/python -m pytest lib/tests/test_ticket_policy.py -v
"""
from __future__ import annotations
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import ticket_policy as tp  # noqa: E402

NOW = datetime(2026, 10, 5, 12, tzinfo=timezone.utc)


def iso(days_ago=0.0, hours_ago=0.0):
    return (NOW - timedelta(days=days_ago, hours=hours_ago)).isoformat()


def issue(n=1, labels=(), body="", title="T", created=0, updated=0):
    return {"number": n, "title": title, "labels": [{"name": l} for l in labels], "body": body,
            "createdAt": iso(created), "updatedAt": iso(updated)}


# ── blockers ────────────────────────────────────────────────────────────────

def test_blockers_read_both_the_inline_and_the_section_form_and_ignore_none():
    assert tp.parse_blocked_by("Blocked by #7") == {7}
    assert tp.parse_blocked_by("## Blocked by\n\n- #12 the schema\n- #13\n\n## Notes\nsee #99") == {12, 13}
    assert tp.parse_blocked_by("## Blocked by\n\nNone - can start immediately") == set()


def test_open_blockers_only_counts_blockers_that_are_still_open():
    t = issue(body="## Blocked by\n\n- #7\n- #8")
    assert tp.open_blockers(t, {1, 7}) == [7]
    assert tp.open_blockers(t, {1}) == []


# ── stale claims ────────────────────────────────────────────────────────────

def test_a_claim_idle_for_two_days_is_stale_and_names_the_machine():
    s = tp.stale_claim(issue(labels=["claimed:mac-mini"], updated=3), NOW)
    assert s["machine"] == "mac-mini" and s["idle_hours"] >= 72


def test_a_recently_touched_claim_or_an_unclaimed_ticket_is_not_stale():
    assert tp.stale_claim(issue(labels=["claimed:mac-mini"], updated=0.5), NOW) is None
    assert tp.stale_claim(issue(labels=["ready-for-agent"], updated=30), NOW) is None


# ── priority ────────────────────────────────────────────────────────────────

def test_what_a_ticket_unblocks_and_a_hard_deadline_raise_its_priority():
    plain = tp.score_ticket(issue(), blocks_count=0, due=None, now=NOW)[0]
    unblocks = tp.score_ticket(issue(), blocks_count=4, due=None, now=NOW)[0]
    hard_soon = tp.score_ticket(issue(), blocks_count=0, due={"date": "2026-10-08", "hard": True}, now=NOW)[0]
    soft_soon = tp.score_ticket(issue(), blocks_count=0, due={"date": "2026-10-08", "hard": False}, now=NOW)[0]
    assert unblocks > plain
    assert hard_soon > soft_soon > plain


def test_bugs_outrank_enhancements_and_old_tickets_creep_up_but_only_so_far():
    bug = tp.score_ticket(issue(labels=["bug"]), 0, None, NOW)[0]
    enh = tp.score_ticket(issue(labels=["enhancement"]), 0, None, NOW)[0]
    old = tp.score_ticket(issue(created=40), 0, None, NOW)[0]
    ancient = tp.score_ticket(issue(created=4000), 0, None, NOW)[0]
    assert bug > enh
    assert old > tp.score_ticket(issue(created=1), 0, None, NOW)[0]
    assert ancient == tp.score_ticket(issue(created=50), 0, None, NOW)[0]  # age stops counting after 50 days


def test_scores_come_with_human_readable_reasons():
    _score, reasons = tp.score_ticket(issue(labels=["bug"]), blocks_count=3, due={"date": "2026-10-10", "hard": True}, now=NOW)
    text = " ".join(reasons)
    assert "unblocks 3" in text and "hard deadline" in text and "bug" in text


def test_thresholds_map_scores_to_p0_through_p3():
    assert tp.priority_for(25) == "priority:p0"
    assert tp.priority_for(12) == "priority:p1"
    assert tp.priority_for(5) == "priority:p2"
    assert tp.priority_for(0) == "priority:p3"


def test_existing_priority_label_is_read_as_a_rank():
    assert tp.priority_rank(issue(labels=["priority:p1"])) == 1
    assert tp.priority_rank(issue(labels=["bug"])) is None


# ── rank_by (generic ranking helper) ───────────────────────────────────────

def test_rank_by_finds_index_in_a_list():
    order = ["stale_claims", "refeed", "revisit", "triage", "prioritize", "project_tag"]
    assert tp.rank_by("stale_claims", order) == 0
    assert tp.rank_by("refeed", order) == 1
    assert tp.rank_by("project_tag", order) == 5


def test_rank_by_returns_len_order_for_missing_values_in_list():
    order = ["a", "b", "c"]
    assert tp.rank_by("missing", order) == 3
    assert tp.rank_by("x", order) == 3


def test_rank_by_first_match_wins_in_a_list():
    order = ["a", "b", "a", "c"]
    assert tp.rank_by("a", order) == 0  # first "a" is at index 0


def test_rank_by_handles_empty_list():
    assert tp.rank_by("x", []) == 0  # len([]) == 0
    assert tp.rank_by("anything", []) == 0


def test_rank_by_finds_value_in_a_dict():
    order = {"impact": 1, "effort": 2, "status": 3}
    assert tp.rank_by("impact", order) == 1
    assert tp.rank_by("effort", order) == 2
    assert tp.rank_by("status", order) == 3


def test_rank_by_returns_len_order_for_missing_dict_key_no_default():
    order = {"a": 1, "b": 2}
    assert tp.rank_by("missing", order) == 2  # len(order) == 2


def test_rank_by_uses_explicit_default_in_dict():
    order = {"a": 1, "b": 2}
    assert tp.rank_by("missing", order, default=99) == 99
    assert tp.rank_by("a", order, default=99) == 1


def test_rank_by_handles_empty_dict():
    assert tp.rank_by("x", {}) == 0  # len({}) == 0


# ── triage ──────────────────────────────────────────────────────────────────

GOOD = "## What to build\n\nA thing.\n\n## How we'll try to break it\n\nEmpty input, a dependency down.\n\n## Acceptance criteria\n\n- [ ] works\n- [ ] tested\n"


def test_a_fully_specified_ticket_is_ready_for_an_agent():
    v = tp.triage_verdict(issue(labels=["needs-triage"], body=GOOD, title="Add the thing"))
    assert v["state"] == "ready-for-agent" and v["category"] == "enhancement"


def test_a_ticket_that_needs_a_person_is_ready_for_human_once_it_says_what_to_do():
    task = "\n## Your task\n**What I need from you:** a decision.\n**Where:** here.\n**How:** think.\n**What to send back:** a reply.\n"
    v = tp.triage_verdict(issue(body=GOOD + task, title="Design session: decide on retention"))
    assert v["state"] == "ready-for-human"


def test_a_thin_ticket_needs_info_and_says_what_is_missing():
    v = tp.triage_verdict(issue(body="make it better"))
    assert v["state"] == "needs-info"
    assert "acceptance criteria" in v["missing"]


def test_bug_wording_picks_the_bug_category():
    assert tp.triage_verdict(issue(body=GOOD, title="Crash when the file is empty"))["category"] == "bug"


def test_already_triaged_tickets_are_left_alone():
    for lab in ("ready-for-agent", "ready-for-human", "needs-info", "wontfix", "needs-reengagement"):
        assert tp.triage_verdict(issue(labels=[lab], body=GOOD)) is None
    assert tp.triage_verdict(issue(labels=["pinned"], body=GOOD)) is None


def test_triage_leaves_parent_prds_and_claimed_tickets_alone():
    prd = "## Problem Statement\n\nx\n\n## Solution\n\ny\n\n## User Stories\n\n1. as a user"
    assert tp.triage_verdict(issue(body=prd, title="Add the board")) is None
    assert tp.triage_verdict(issue(body="thin", title="PRD: MARVIN Activity Board")) is None
    assert tp.triage_verdict(issue(labels=["claimed:mac-mini"], body="thin")) is None


def test_is_parent_prd_recognizes_prd_by_title():
    assert tp.is_parent_prd(issue(title="PRD: The feature")) is True
    assert tp.is_parent_prd(issue(title="prd something")) is True
    assert tp.is_parent_prd(issue(title="  PRD when whitespace leads")) is True
    assert tp.is_parent_prd(issue(title="This is not a PRD yet")) is False


def test_is_parent_prd_recognizes_prd_by_problem_statement():
    prd = "## Problem Statement\n\nThe problem.\n"
    assert tp.is_parent_prd(issue(body=prd, title="Add something")) is True
    assert tp.is_parent_prd(issue(body="no problem here", title="Fix it")) is False


def test_is_parent_prd_recognizes_prd_by_user_stories():
    prd = "## User Stories\n\n- As a user, I want\n"
    assert tp.is_parent_prd(issue(body=prd, title="The feature")) is True
    assert tp.is_parent_prd(issue(body="no stories here", title="Just fix")) is False


def test_is_parent_prd_case_insensitive():
    assert tp.is_parent_prd(issue(body="## PROBLEM STATEMENT\n\nX")) is True
    assert tp.is_parent_prd(issue(body="## user stories\n\nX")) is True
    assert tp.is_parent_prd(issue(title="Prd: something")) is True


def test_is_parent_prd_returns_false_for_similar_but_not_matching():
    assert tp.is_parent_prd(issue(title="This is not about PRDs")) is False
    assert tp.is_parent_prd(issue(body="## Problems\n\nNot the exact heading")) is False


def test_is_parent_prd_rejects_child_ticket_sections():
    # Child tickets generated from a PRD carry a "## User stories addressed" section.
    # This should NOT match as a parent PRD (would exclude child tickets from dispatch).
    assert tp.is_parent_prd(issue(body="## User stories addressed\n\nFrom #123\n")) is False
    assert tp.is_parent_prd(issue(body="## Problem Statement for context\n\nMore text")) is False


def test_is_parent_prd_rejects_non_level_two_headings():
    # Only level-2 headings (##) count; level-3 (###) or deeper do not.
    assert tp.is_parent_prd(issue(body="### User Stories\n\nDetails here\n")) is False
    assert tp.is_parent_prd(issue(body="### Problem Statement\n\nContext\n")) is False


def test_is_parent_prd_exact_match_only():
    # The heading must be exact: "## Problem Statement" or "## User Stories", nothing appended.
    assert tp.is_parent_prd(issue(body="## Problem Statement: The Main Issue\n\nText")) is False
    assert tp.is_parent_prd(issue(body="## User Stories (from the PRD)\n\nAs a user")) is False


# ── tickets marked for a person must say exactly what to do ─────────────────

GOOD_TASK = """## What to build
Check the supported languages on the phone.

## Your task
**What I need from you:** the list of speech languages on your iPhone.
**Where:** your iPhone 17 Pro, in the Seal app, Settings > Speech languages.
**How:**
1. Install the newest build from TestFlight.
2. Open Settings > Speech languages and tap Copy.
**What to send back:** paste the copied text as a reply on this ticket.

## Acceptance criteria
- [ ] The list is recorded
"""


def test_a_complete_your_task_section_has_no_gaps():
    assert tp.human_task_gaps(GOOD_TASK) == []


def test_missing_or_empty_fields_are_named():
    assert tp.human_task_gaps("## What to build\nx\n") == ["a 'Your task' section", ]
    body = GOOD_TASK.replace("**Where:** your iPhone 17 Pro, in the Seal app, Settings > Speech languages.\n", "**Where:**\n")
    assert tp.human_task_gaps(body) == ["Where"]
    body = GOOD_TASK.replace("**What to send back:** paste the copied text as a reply on this ticket.\n", "")
    assert tp.human_task_gaps(body) == ["What to send back"]


def test_triage_sends_a_person_ticket_without_instructions_back_for_info_instead_of_to_the_person():
    issue = {"title": "Decide the launch languages", "labels": [],
             "body": "## What to build\nPick them.\n\n## Acceptance criteria\n- [ ] picked\n"}
    v = tp.triage_verdict(issue)
    assert v["state"] == "needs-info" and "Your task" in v["why"]
    issue["body"] = GOOD_TASK
    assert tp.triage_verdict(issue)["state"] == "ready-for-human"


def test_a_hard_deadline_weeks_away_already_outweighs_ordinary_work():
    # Gil, 2026-10-06: deadline tickets should beat non-deadline ones well before the final fortnight,
    # as a strong weight, not a strict tier.
    hard_19_days = tp.score_ticket(issue(), 0, {"date": "2026-10-24", "hard": True}, NOW)[0]
    old_feature_unblocking_two = tp.score_ticket(issue(labels=["enhancement"], created=50), 2, None, NOW)[0]
    assert hard_19_days > old_feature_unblocking_two


def test_bugs_share_a_tier_with_a_deadline_weeks_away_and_lose_to_one_within_two_weeks():
    # Gil, 2026-10-07 (#237, ADR 0054): bugs before features. A hard deadline 15-30 days out scores p1, the same tier
    # as a bare bug (dispatch then puts the bug first); within 14 days it scores p0 and goes ahead of bugs.
    bug = tp.score_ticket(issue(labels=["bug"]), 0, None, NOW)[0]
    assert tp.priority_for(tp.score_ticket(issue(), 0, {"date": "2026-10-24", "hard": True}, NOW)[0]) == tp.priority_for(bug) == "priority:p1"
    assert tp.priority_for(tp.score_ticket(issue(), 0, {"date": "2026-10-15", "hard": True}, NOW)[0]) == "priority:p0"


def test_a_high_leverage_bug_can_still_beat_a_distant_hard_deadline():
    # Weighting, not a tier: something genuinely urgent elsewhere can slip in ahead.
    hard_45_days = tp.score_ticket(issue(), 0, {"date": "2026-11-19", "hard": True}, NOW)[0]
    bug_unblocking_three = tp.score_ticket(issue(labels=["bug"], created=10), 3, None, NOW)[0]
    assert bug_unblocking_three > hard_45_days


def test_hard_deadline_weight_grows_as_the_date_nears():
    pts = [tp.score_ticket(issue(), 0, {"date": d, "hard": True}, NOW)[0]
           for d in ("2026-12-30", "2026-11-19", "2026-10-24", "2026-10-15", "2026-10-07")]
    assert pts == sorted(pts) and len(set(pts)) == len(pts)


# ── a deadline covers the project's launch work, not everything in its backlog ──

DUE = {"date": "2026-10-24", "hard": True}


def test_a_ticket_in_an_excluded_bucket_gets_no_deadline_weight():
    """clarity-captions' bucket V (iPad, Mac, Watch, Android) is post-launch: the birthday deadline must not make it urgent."""
    launch = tp.score_ticket(issue(title="[E] Paid developer account"), 0, {**DUE, "excludes": ["V"]}, NOW)
    later = tp.score_ticket(issue(title="[V] Apple Watch companion"), 0, {**DUE, "excludes": ["V"]}, NOW)
    assert launch[0] > later[0]
    assert not any("deadline" in w for w in later[1])
    assert any("deadline" in w for w in launch[1])


def test_with_no_excluded_buckets_every_ticket_keeps_the_deadline_weight():
    for title in ("[V] Apple Watch companion", "[E] Paid developer account", "no bucket at all"):
        assert any("deadline" in w for w in tp.score_ticket(issue(title=title), 0, DUE, NOW)[1])


def test_a_ticket_without_a_bucket_prefix_is_never_excluded():
    assert any("deadline" in w for w in tp.score_ticket(issue(title="Plain title"), 0, {**DUE, "excludes": ["V"]}, NOW)[1])


def test_bucket_matching_is_exact_and_case_insensitive():
    why = tp.score_ticket(issue(title="[v] lower case"), 0, {**DUE, "excludes": ["V"]}, NOW)[1]
    assert not any("deadline" in w for w in why)
    assert any("deadline" in w for w in tp.score_ticket(issue(title="[VV] two letters"), 0, {**DUE, "excludes": ["V"]}, NOW)[1])


# ── bugs first (#237) ───────────────────────────────────────────────────────

def test_a_bare_bug_scores_into_p1_ahead_of_ordinary_features():
    # Gil, 2026-10-07: bugs are finished before new features and enhancements.
    bug = tp.score_ticket(issue(labels=["bug"]), 0, None, NOW)[0]
    assert tp.priority_for(bug) == "priority:p1"
    feature_unblocking_two = tp.score_ticket(issue(labels=["enhancement"]), 2, None, NOW)[0]
    assert tp.priority_for(feature_unblocking_two) == "priority:p2"


def test_foundation_work_is_weighted_with_its_reason_but_a_near_hard_deadline_still_wins():
    # Design session 2026-10-08 (#276): scaffolding other work builds on weighs strongly next to "unblocks N";
    # hard deadlines (ADR 0047) keep their strong weight.
    plain = tp.score_ticket(issue(labels=["enhancement"]), 0, None, NOW)
    foundation = tp.score_ticket(issue(labels=["enhancement", "foundation"]), 0, None, NOW)
    assert foundation[0] - plain[0] == tp.FOUNDATION_WEIGHT
    assert any("foundation" in why for why in foundation[1])
    assert tp.priority_for(foundation[0]) == "priority:p2"
    hard_19_days = tp.score_ticket(issue(), 0, {"date": "2026-10-24", "hard": True}, NOW)[0]
    assert hard_19_days > tp.score_ticket(issue(labels=["foundation"]), 1, None, NOW)[0]


# 2026-10-09: #240, #218, #230, #217 sat in needs-info with full Problem / Solution / Acceptance write-ups.
def test_a_solution_or_approach_section_counts_as_what_to_build_and_acceptance_needs_no_criteria_word():
    body = "## Problem\n\nx\n\n## Solution\n\ndo y\n\n## Acceptance\n\n- [ ] it works\n\n## How we'll try to break it\n\nbad input\n"
    assert tp.triage_verdict(issue(body=body))["state"] == "ready-for-agent"
    body2 = "## Approach\n\ndo y\n\n## Acceptance criteria\n\n- [ ] it works\n\n## How we'll try to break it\n\nbad input\n"
    assert tp.triage_verdict(issue(body=body2))["state"] == "ready-for-agent"


def test_a_placeholder_is_still_not_ready():
    v = tp.triage_verdict(issue(body="## What this is\n\nA placeholder to stake out a thread, not a spec."))
    assert v["state"] == "needs-info"


def test_recheck_looks_again_at_a_needs_info_ticket():
    body = "## Solution\n\ndo y\n\n## Acceptance\n\n- [ ] it works\n\n## How we'll try to break it\n\nbad input\n"
    assert tp.triage_verdict(issue(labels=["needs-info"], body=body)) is None          # normal pass: left alone
    assert tp.triage_verdict(issue(labels=["needs-info"], body=body), recheck=True)["state"] == "ready-for-agent"


def test_problem_what_or_convention_with_acceptance_criteria_is_ready():
    for head in ("Problem", "What", "Convention (agreed with Gil 2026-10-07)"):
        body = f"## {head}\n\nx\n\n## Acceptance criteria\n\n- [ ] it works\n\n## How we'll try to break it\n\nbad input\n"
        assert tp.triage_verdict(issue(body=body))["state"] == "ready-for-agent", head
    assert tp.triage_verdict(issue(body="## Whatever\n\nx\n\n## Acceptance\n\n- [ ] y\n"))["state"] == "needs-info"



# ADR 0063 gate 1 (#335): a build ticket says how we'll try to break it, or it isn't ready.
NO_BREAK = "## What to build\n\nA thing.\n\n## Acceptance criteria\n\n- [ ] works\n"


def test_a_build_ticket_without_a_break_it_section_needs_info_naming_it():
    v = tp.triage_verdict(issue(body=NO_BREAK))
    assert v["state"] == "needs-info" and any("break it" in m for m in v["missing"])


def test_common_spellings_of_the_section_count():
    for head in ("How we'll try to break it", "How we will try to break it", "How we\u2019ll break it", "Misuse cases"):
        body = NO_BREAK + f"\n## {head}\n\nA dependency failing.\n"
        assert tp.triage_verdict(issue(body=body))["state"] == "ready-for-agent", head


def test_an_empty_or_tbd_section_does_not_count():
    for filler in ("", "TBD", "  tbd.  ", "- [ ] TBD", "N/A", "\n\n"):
        body = NO_BREAK + f"\n## How we'll try to break it\n\n{filler}\n"
        assert tp.triage_verdict(issue(body=body))["state"] == "needs-info", repr(filler)


def test_the_heading_inside_a_code_block_does_not_count():
    body = NO_BREAK + "\n```\n## How we'll try to break it\nbad input\n```\n"
    assert tp.triage_verdict(issue(body=body))["state"] == "needs-info"


def test_research_and_decision_tickets_are_exempt():
    assert tp.triage_verdict(issue(body=NO_BREAK, labels=["research"]))["state"] == "ready-for-agent"
    task = "\n## Your task\n**What I need from you:** a decision.\n**Where:** here.\n**How:** think.\n**What to send back:** a reply.\n"
    assert tp.triage_verdict(issue(body=NO_BREAK + task, title="Design session: decide retention"))["state"] == "ready-for-human"


def test_a_huge_body_is_handled():
    body = NO_BREAK + "\n## How we'll try to break it\n\n" + ("x " * 200_000)
    assert tp.triage_verdict(issue(body=body))["state"] == "ready-for-agent"


def test_the_next_section_ends_the_break_it_section():
    body = "## What to build\n\nA thing.\n\n## How we'll try to break it\n\n## Acceptance criteria\n\n- [ ] works\n"
    assert tp.triage_verdict(issue(body=body))["state"] == "needs-info"  # empty section, followed by another heading


# ── retry backoff (P6, 2026-10-21) ─────────────────────────────────────────
from datetime import timedelta as _td  # noqa: E402


def test_backoff_doubles_per_attempt_and_stops_at_the_cap():
    waits = [tp.retry_backoff_s(n) for n in range(1, 8)]
    assert waits[:5] == [900, 1800, 3600, 7200, 14400]
    assert waits[5:] == [14400, 14400]


def test_backoff_stretches_with_machine_load_but_never_shrinks_or_explodes():
    assert tp.retry_backoff_s(1, 2.5) == 2250            # a loaded M4 waits longer
    assert tp.retry_backoff_s(1, 0.2) == 900             # an idle machine never waits less than the base
    assert tp.retry_backoff_s(9, 50.0) == 14400 * 4      # load is capped, so is the result
    assert tp.retry_backoff_s(1, -3) == 900


def test_backoff_takes_garbage_as_the_minimum_wait():
    for attempt, load in ((0, None), (-5, None), (None, None), ("x", None), (10 ** 9, None),
                          (1, float("nan")), (1, float("inf")), (1, "high"), (1, [1])):
        w = tp.retry_backoff_s(attempt, load)
        assert 900 <= w <= 14400, (attempt, load, w)


def test_retry_marker_round_trips_and_the_latest_wins():
    now = datetime(2026, 10, 21, 20, 0, tzinfo=timezone.utc)
    a, b = now + _td(minutes=15), now + _td(minutes=45)
    comments = [{"body": "x " + tp.retry_marker(b)}, {"body": tp.retry_marker(a) + " later text"}]
    assert tp.retry_not_before(comments, now) == b


def test_retry_markers_that_are_garbage_or_absurdly_far_ahead_are_ignored():
    now = datetime(2026, 10, 21, 20, 0, tzinfo=timezone.utc)
    forged = now + _td(days=400)
    comments = [None, "text", 5, {"body": None}, {"body": 7}, {}, {"body": "<!-- marvin:retry-after not-a-date -->"},
                {"body": "<!-- marvin:retry-after 2026-13-45T99:00:00Z -->"}, {"body": tp.retry_marker(forged)},
                {"body": "<!--marvin:retry-after-->"}]
    assert tp.retry_not_before(comments, now) is None
    assert tp.retry_not_before(None, now) is None and tp.retry_not_before("x", now) is None
    assert tp.retry_not_before([{"body": "<!-- marvin:retry-after 2026-10-21T21:00:00Z -->"}], now) == now + _td(hours=1)


def test_a_huge_comment_is_scanned_without_trouble():
    now = datetime(2026, 10, 21, 20, 0, tzinfo=timezone.utc)
    big = "<!-- " * 200_000 + tp.retry_marker(now + _td(minutes=5))
    assert tp.retry_not_before([{"body": big}], now) == now + _td(minutes=5)


# ── one needs-a-person state, and whose comment it is (#605) ──

def test_needs_person_is_either_label_and_survives_garbage():
    import ticket_policy as pol
    assert pol.needs_person({"ready-for-human", "ready-for-agent"}) and pol.needs_person(["needs-info"])
    assert not pol.needs_person({"ready-for-agent", "needs-reengagement", "hold"})
    assert not pol.needs_person(None) and not pol.needs_person([])


def test_is_held_checks_all_hold_labels():
    import ticket_policy as pol
    assert pol.is_held(["hold"]) and pol.is_held(["held"]) and pol.is_held(["pinned"])
    assert pol.is_held(["hold", "ready-for-agent"]) and pol.is_held({"pinned", "ready-for-human"})
    assert not pol.is_held(["ready-for-agent", "needs-reengagement"])
    assert not pol.is_held(None) and not pol.is_held([])


def test_triage_verdict_skips_held_tickets():
    import ticket_policy as pol
    for hold_label in ["hold", "held", "pinned"]:
        result = pol.triage_verdict(issue(labels=[hold_label], body="## What to build\nFoo\n## Acceptance\n- [ ] Done"))
        assert result is None, f"should skip {hold_label}-labeled tickets"


def test_automated_comment_kinds():
    import ticket_policy as pol
    assert pol.automated_comment(f"{pol.AGENT_COMMENT_PREFIX} re-queued") == "bot"
    assert pol.automated_comment(f"  {pol.TRIAGE_DISCLAIMER}\n\nmissing") == "bot"
    assert pol.automated_comment("PR #3 now conflicts with main. " + pol.SENT_BACK_MARKER + " rebuild") == "bot"
    assert pol.automated_comment(f"{pol.PASSED_MARKER}: https://x") == "passed"
    assert pol.automated_comment(f"anything\n{pol.HANDOFF_MARKER}") == "handoff"
    for person in ("try again", "", None, 7, f"I disagree with: {pol.SENT_BACK_MARKER}", "PR #3 looks fine to me"):
        assert pol.automated_comment(person) is None, person


# ── ask_quality (#1234): [] only when the owner is really being asked something ─────────────────────────────────────

def _decisions(*qs):
    return "## Decisions\n<!-- marvin:decisions -->\n" + "\n".join(qs) + "\n"


OPEN_Q = "### cert: Which signing certificate?\n- [ ] Apple Distribution\n- [ ] Developer ID"
ANSWERED_Q = "### cert: Which signing certificate?\n- [x] Apple Distribution\n- [ ] Developer ID"
OPTIONAL_Q = "### cert: Which signing certificate? (optional)\n- [ ] Apple Distribution\n- [ ] Developer ID"
ONE_OPTION_Q = "### cert: Which signing certificate?\n- [ ] Apple Distribution"
NEED = "## What we still need from you\n\n"
TASK = ("## Your task\n\n**What I need from you:** renew the signing certificate\n**Where:** developer.apple.com\n"
        "**How:** Certificates > + > Apple Distribution\n**What to send back:** say it's renewed\n")


def test_an_open_required_decision_is_a_real_ask():
    assert tp.ask_quality("Intro.\n\n" + _decisions(OPEN_Q)) == []


def test_answered_optional_or_broken_decisions_are_not_an_ask():
    for q in (ANSWERED_Q, OPTIONAL_Q, ONE_OPTION_Q):
        assert tp.ask_quality(_decisions(q)), q


def test_a_decisions_block_the_parser_cant_read_fails_closed_without_crashing(monkeypatch):
    import decisions_check
    monkeypatch.setattr(decisions_check, "parse", lambda body, *a, **k: None)
    problems = tp.ask_quality(_decisions(OPEN_Q))
    assert problems and any("couldn't be read" in p for p in problems)


def test_a_list_of_specific_questions_is_a_real_ask():
    body = NEED + "- Which signing certificate should the release use?\n- Should the Mac build ship this week?\n"
    assert tp.ask_quality(body) == []


def test_filler_or_non_questions_in_the_list_are_not_an_ask():
    for items in ("- more info?\n", "- Anything else?\n- Which cert?\n", "- Please provide context\n", "- tbd\n", ""):
        problems = tp.ask_quality(NEED + items)
        assert problems, items


def test_the_list_inside_a_code_fence_does_not_count():
    assert tp.ask_quality("```\n" + NEED + "- Which signing certificate?\n```\n")


def test_lines_under_blockers_or_unclear_are_not_asks():
    """Review finding: any non-filler line under these headings used to be re-posted as 'needs answering'."""
    for head in ("## Blockers", "## Unclear", "## Open questions"):
        assert tp.ask_quality(f"{head}\n\n- Answered: we use Developer ID (Gil, 12-01)\n"), head


def test_a_complete_your_task_is_an_ask_and_an_incomplete_one_is_not():
    assert tp.ask_quality(TASK) == []
    gap = TASK.replace("**Where:** developer.apple.com\n", "**Where:**\n")
    assert any("Where" in p for p in tp.ask_quality(gap))


def test_nothing_at_all_is_not_an_ask_and_never_crashes():
    for body, comment in (("", ""), (None, None), ("Just a description.", "")):
        assert tp.ask_quality(body, comment)


def test_the_ask_can_be_in_the_comment_or_the_body():
    ask = NEED + "- Which signing certificate should the release use?\n"
    assert tp.ask_quality("A bare body.", ask) == []
    assert tp.ask_quality(ask, "A bare comment.") == []


def test_crlf_deeper_headings_curly_apostrophes_and_huge_bodies():
    assert tp.ask_quality((NEED + "- Which signing certificate?\n").replace("\n", "\r\n")) == []
    assert tp.ask_quality("### What we still need from you\n- Which signing certificate?\n") == []
    assert tp.ask_quality("## What we’ll still need from you\n- Which signing certificate?\n") == []
    huge = ("filler line\n" * 6000) + NEED + "- Which signing certificate?\n"
    assert len(huge) > 60_000 and tp.ask_quality(huge) == []


def test_ask_quality_is_pure():
    body = NEED + "- more info?\n"
    assert tp.ask_quality(body) == tp.ask_quality(body)


def test_a_long_parser_complaint_is_cut_short(monkeypatch):
    import decisions_check
    monkeypatch.setattr(decisions_check, "parse", lambda body, *a, **k: {"present": True, "problems": ["x" * 500], "pending": []})
    [why] = tp.ask_quality(_decisions(OPEN_Q))
    assert why.startswith("the Decisions section doesn't parse: ") and len(why) == len("the Decisions section doesn't parse: ") + 200
