"""Tests for ask_check.py, the bin/gh gate on needs-info (#1234). Run via:
    ~/.agents/venv/bin/python -m pytest lib/tests/test_ask_check.py -v
"""
from __future__ import annotations
import sys
from pathlib import Path

import pytest

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import ask_check  # noqa: E402

REAL_ASK = "## What we still need from you\n\n- Which signing certificate should the release use?\n"
NO_ASK = "## What to build\n\nA thing.\n"


class Rec:
    """say/log/ask recorders: `ask` answers `issue view` from a dict of issue number -> {body, comments}."""
    def __init__(self, issues=None, boom=None):
        self.said, self.logged, self.asked = [], [], []
        self.issues, self.boom = issues or {}, boom

    def say(self, m):
        self.said.append(m)

    def log(self, e):
        self.logged.append(e)

    def ask(self, args):
        self.asked.append(args)
        if self.boom:
            raise self.boom
        n = next(a for a in args[2:] if a.isdigit())
        return self.issues[n]

    def gate(self, argv, env=None, read_file=None):
        return ask_check.gate(argv, self.say, self.log, env=env or {}, ask=self.ask, read_file=read_file)


# ── which calls the rule looks at ──────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("argv", [
    ["issue", "edit", "123", "--add-label", "needs-info"],
    ["issue", "edit", "123", "--add-label=needs-info"],
    ["issue", "edit", "123", "--add-label", "bug,needs-info"],
    ["issue", "edit", "123", "--add-label=needs-info,bug"],
    ["issue", "edit", "--add-label", "needs-info", "123"],
])
def test_every_way_of_adding_needs_info_is_seen(argv):
    call = ask_check._body_call(argv)
    assert call and call["issues"] == ["123"]


@pytest.mark.parametrize("argv", [
    ["issue", "edit", "123", "--add-label", "bug"],
    ["issue", "edit", "123", "--remove-label", "needs-info"],
    ["issue", "edit", "123", "--title", "needs-info", "--add-label", "bug"],  # a flag's value is not a label
    ["issue", "view", "123", "--add-label", "needs-info"],
    ["pr", "edit", "123", "--add-label", "needs-info"],
    ["issue", "edit", "123", "--add-label", "needs-info", "--help"],
    ["issue"], [],
])
def test_other_calls_are_not_looked_at(argv):
    assert ask_check._body_call(argv) is None


def test_the_call_is_parsed_whatever_the_flag_order():
    call = ask_check._body_call(["issue", "edit", "-R", "o/r", "7", "--title", "T", "--add-label", "needs-info",
                                 "--body-file", "f.md", "8"])
    assert call == {"cmd": "issue edit", "issues": ["7", "8"], "repo": "o/r", "body": None, "body_file": "f.md"}
    call = ask_check._body_call(["issue", "edit", "7", "--repo=o/r", "--add-label", "needs-info", "--body=Q"])
    assert (call["repo"], call["body"]) == ("o/r", "Q")


def test_another_label_call_never_fetches_anything():
    r = Rec()
    assert r.gate(["issue", "edit", "5", "--add-label", "bug"]) is None
    assert r.asked == [] and r.said == [] and r.logged == []


# ── the rule ───────────────────────────────────────────────────────────────────────────────────────────────────────

def test_needs_info_with_no_ask_anywhere_is_refused_and_logged():
    r = Rec({"28": {"body": NO_ASK, "comments": [{"body": "Pipeline failed at build."}]}})
    assert r.gate(["issue", "edit", "28", "--repo", "o/r", "--add-label", "needs-info"]) == 1
    assert any("ASK_MISSING" in s for s in r.said)
    assert r.logged and r.logged[-1]["rc"] == 1
    assert r.asked == [["issue", "view", "28", "--json", "body,comments", "--repo", "o/r"]]


def test_a_real_ask_in_the_body_or_the_latest_comment_lets_it_through():
    for issue in ({"body": REAL_ASK, "comments": []},
                  {"body": NO_ASK, "comments": [{"body": "old"}, {"body": REAL_ASK}]}):
        r = Rec({"28": issue})
        assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"]) is None
        assert r.said == []


def test_only_the_latest_comment_counts():
    r = Rec({"28": {"body": NO_ASK, "comments": [{"body": REAL_ASK}, {"body": "Answered, thanks."}]}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"]) == 1


def test_a_filler_ask_is_refused():
    """The inverted gate let this through and refused real asks (review finding)."""
    r = Rec({"28": {"body": "## What we still need from you\n- more info?\n", "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"]) == 1


def test_a_body_in_the_same_call_is_quality_checked_not_just_present(tmp_path):
    """Review finding: any non-empty --body used to pass without ask_quality."""
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info", "--body", "Some text"]) == 1
    f = tmp_path / "ask.md"
    f.write_text(REAL_ASK)
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info", "--body-file", str(f)]) is None
    assert r.asked == []  # the new body carries the ask: nothing fetched


def test_a_bare_new_body_can_lean_on_the_tickets_latest_comment():
    r = Rec({"28": {"body": "replaced", "comments": [{"body": REAL_ASK}]}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info", "--body", "New description."]) is None


def test_every_issue_in_the_call_needs_its_own_ask():
    r = Rec({"1": {"body": REAL_ASK, "comments": []}, "2": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "1", "2", "--add-label", "needs-info"]) == 1
    assert any("#2" in s for s in r.said) and not any("#1 " in s for s in r.said)


def test_the_override_lets_one_call_through_logged_but_an_empty_one_does_not():
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"], env={"MARVIN_ASK_OK": "parked build failure"}) is None
    assert r.logged == [{"cmd": "issue edit", "ask_override": "parked build failure"}] and r.asked == []
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"], env={"MARVIN_ASK_OK": "   "}) == 1


def test_a_person_at_a_terminal_is_refused_the_same_way():
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"], env={"TERM": "xterm-256color"}) == 1


# ── fails open: the rule must never break gh itself ────────────────────────────────────────────────────────────────

def test_a_fetch_that_fails_lets_it_through_with_a_warning():
    r = Rec(boom=RuntimeError("HTTP 502"))
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"]) is None
    assert any("couldn't check" in s and "HTTP 502" in s for s in r.said)


def test_no_issue_number_or_no_fetcher_lets_it_through():
    r = Rec()
    assert r.gate(["issue", "edit", "--add-label", "needs-info"]) is None and r.asked == []
    assert ask_check.gate(["issue", "edit", "28", "--add-label", "needs-info"], r.say, r.log, env={}) is None


def test_a_body_on_stdin_or_a_missing_file_lets_gh_answer():
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info", "--body-file", "-"]) is None
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info", "--body-file", "/nope/missing.md"]) is None
    assert r.asked == []


def test_a_strange_answer_from_gh_fails_open():
    r = Rec({"28": ["not", "a", "dict"]})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info"]) is None


def test_a_body_file_without_an_ask_is_refused_and_stdin_is_never_read(tmp_path):
    f = tmp_path / "plain.md"
    f.write_text("Just a new description.")
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info", "--body-file", str(f)]) == 1
    read = []
    r = Rec({"28": {"body": NO_ASK, "comments": []}})
    assert r.gate(["issue", "edit", "28", "--add-label", "needs-info", "--body-file", "-"],
                  read_file=lambda p: read.append(p) or "") is None
    assert read == [] and r.asked == [] and r.said == []


def test_nothing_to_fetch_lets_it_through_quietly():
    r = Rec()
    assert ask_check.gate(["issue", "edit", "28", "--add-label", "needs-info"], r.say, r.log, env={}, ask=None) is None
    assert ask_check.gate(["issue", "edit", "--add-label", "needs-info"], r.say, r.log, env={}, ask=r.ask) is None
    assert r.said == [] and r.asked == [] and r.logged == []
