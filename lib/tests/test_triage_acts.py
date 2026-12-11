"""Triage acts again (marvin#1220), as the owner decided on 2026-12-02:

- triage-act: "Act now with labels only: apply the state label, post no template comment; needs-info tickets get one
  short comment naming what's missing"
- backlog-needs-info: "All at once, sorted by priority"

Triage was propose-only from 2026-10-21 because every ticket-agents pass crashed from 10-09 to 10-21 (a date-only
Revisit line in the revisit agent), so nothing was applied for 12 days. These tests try to break the act path.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LIB))

import ticket_agents as ta  # noqa: E402

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
REPO = "G-Eskayo/marvin"
GOOD = "## What to build\n\nA thing.\n\n## How we'll try to break it\n\nEmpty input.\n\n## Acceptance criteria\n\n- [ ] works\n"
ACT = {"mode": "act", "agents": {"prioritize": "off", "project_tag": "off", "stale_claims": "off", "refeed": "off"}}


def issue(n, labels=(), body="make it better", title="Ticket"):
    return {"number": n, "title": title, "labels": [{"name": l} for l in labels], "body": body,
            "createdAt": (NOW - timedelta(days=3)).isoformat(), "updatedAt": (NOW - timedelta(hours=1)).isoformat()}


class Gh:
    def __init__(self, fail_on=None):
        self.calls, self.fail_on = [], fail_on

    def __call__(self, args):
        if self.fail_on and self.fail_on(args):
            raise RuntimeError("HTTP 502 bad gateway")
        self.calls.append(args)
        return "[]"


def run(tmp_path, issues, gh=None, cfg=ACT, audit=None, **kw):
    gh = gh or Gh()
    res = ta.run(snapshot={REPO: {"issues": issues, "prs": []}}, gh=gh, cfg=cfg, now=NOW,
                 audit_path=audit or tmp_path / "audit.jsonl", proposals_path=tmp_path / "proposals.json",
                 in_flight=lambda repo: set(), due_for=lambda repo: None, project_rules={"projects": {}}, **kw)
    return res, gh


def comments(gh, n=None):
    return [c for c in gh.calls if c[:2] == ["issue", "comment"] and (n is None or c[2] == str(n))]


def edits(gh, n):
    return [c for c in gh.calls if c[:2] == ["issue", "edit"] and c[2] == str(n)]


# ── the decision, exactly ────────────────────────────────────────────────────

def test_the_shipped_config_has_triage_acting_and_no_park_left():
    cfg = json.loads((LIB.parent / "config" / "ticket_agents.json").read_text())
    assert cfg["agents"]["triage"] == "act"
    assert "triage" not in (cfg.get("parked") or {})
    assert ta.effective_mode(cfg, "triage", NOW) == "act"


def test_a_ready_ticket_gets_labels_and_no_comment(tmp_path):
    _, gh = run(tmp_path, [issue(5, labels=["needs-triage"], body=GOOD, title="Add widget")])
    assert comments(gh) == []
    assert any("ready-for-agent" in c for c in edits(gh, 5))


def test_a_needs_info_ticket_gets_one_short_comment_naming_what_is_missing(tmp_path):
    _, gh = run(tmp_path, [issue(6)])
    (c,) = comments(gh, 6)
    body = c[c.index("--body") + 1]
    assert "acceptance criteria" in body.lower()
    assert len(body) < 600 and body.count("\n- ") >= 1


def test_the_needs_info_comment_is_never_posted_twice(tmp_path):
    audit = tmp_path / "audit.jsonl"
    _, gh1 = run(tmp_path, [issue(6)], audit=audit)
    assert len(comments(gh1, 6)) == 1
    # a person takes needs-info off without adding anything: triage labels it again, but says nothing again
    _, gh2 = run(tmp_path, [issue(6)], audit=audit)
    assert comments(gh2, 6) == []
    assert any("needs-info" in c for c in edits(gh2, 6))


def test_the_comment_from_a_crashed_era_pass_counts_as_already_said(tmp_path):
    audit = tmp_path / "audit.jsonl"
    audit.write_text(json.dumps({"agent": "triage", "repo": REPO, "number": 6, "op": "comment", "arg": "x",
                                 "status": "applied", "at": "2026-10-09T10:00:00+00:00"}) + "\n")
    _, gh = run(tmp_path, [issue(6)], audit=audit)
    assert comments(gh, 6) == []


def test_a_failed_comment_is_tried_again_next_pass(tmp_path):
    audit = tmp_path / "audit.jsonl"
    run(tmp_path, [issue(6)], gh=Gh(fail_on=lambda a: a[:2] == ["issue", "comment"]), audit=audit)
    _, gh = run(tmp_path, [issue(6)], audit=audit)
    assert len(comments(gh, 6)) == 1


# ── never fight a person ─────────────────────────────────────────────────────

def test_a_ticket_a_person_labelled_after_the_proposal_is_left_alone(tmp_path):
    # proposed needs-info at 09:00; at 10:00 Gil labelled it ready-for-human; the act pass reads labels live
    _, gh = run(tmp_path, [issue(6, labels=["ready-for-human"])])
    assert gh.calls == []


def test_pinned_held_and_claimed_tickets_are_never_triaged(tmp_path):
    _, gh = run(tmp_path, [issue(1, labels=["pinned"]), issue(2, labels=["held", "claimed:mac-mini"]),
                           issue(3, labels=["claimed:macbook-pro"])])
    assert [c for c in gh.calls if c[:1] == ["issue"]] == []


def test_a_ticket_that_already_has_a_state_is_untouched(tmp_path):
    _, gh = run(tmp_path, [issue(n, labels=[s]) for n, s in
                           enumerate(["ready-for-agent", "needs-info", "needs-reengagement", "wontfix"], start=1)])
    assert [c for c in gh.calls if c[:1] == ["issue"]] == []


# ── no half-applied ticket ───────────────────────────────────────────────────

def test_the_state_label_goes_on_before_needs_triage_comes_off(tmp_path):
    _, gh = run(tmp_path, [issue(5, labels=["needs-triage"], body=GOOD, title="Add widget")])
    e = edits(gh, 5)
    add = next(i for i, c in enumerate(e) if "ready-for-agent" in c)
    rm = next(i for i, c in enumerate(e) if "--remove-label" in c)
    assert add < rm


def test_a_failure_mid_ticket_stops_that_ticket_and_records_the_rest_as_skipped(tmp_path):
    audit = tmp_path / "audit.jsonl"
    gh = Gh(fail_on=lambda a: a[:2] == ["issue", "edit"] and a[2] == "5" and "--remove-label" in a)
    res, _ = run(tmp_path, [issue(5, labels=["needs-triage"], body=GOOD, title="Add widget"), issue(9)], gh=gh, audit=audit)
    rows = [json.loads(l) for l in audit.read_text().splitlines()]
    five = [r for r in rows if r["number"] == 5]
    assert [r["status"] for r in five][:2] == ["applied", "failed"]
    assert all(r["status"] == "skipped" for r in five[2:])
    assert any(r["number"] == 9 and r["status"] == "applied" for r in rows)   # one bad ticket never stops the rest
    assert res["failed"] == 1


def test_the_budget_never_splits_a_ticket_across_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(ta, "MAX_ACTIONS_PER_RUN", 4)
    tickets = [issue(n) for n in range(1, 6)]   # each needs-info ticket: label + comment (+ category maybe)
    res, gh = run(tmp_path, tickets)
    touched = {c[2] for c in gh.calls if c[:1] == ["issue"]}
    for n in touched:   # every ticket started was finished
        assert comments(gh, n), f"ticket {n} labelled but its comment was deferred"
    assert res["deferred"] > 0


# ── backlog: all at once, sorted by priority ─────────────────────────────────

def test_the_backlog_goes_highest_priority_first(tmp_path, monkeypatch):
    monkeypatch.setattr(ta, "MAX_ACTIONS_PER_RUN", 4)   # one needs-info ticket is 3 changes: only one fits
    tickets = [issue(1, labels=["priority:p3"]), issue(2, labels=["priority:p0"]), issue(3), issue(4, labels=["priority:p1"])]
    _, gh = run(tmp_path, tickets)
    assert {c[2] for c in gh.calls if c[:1] == ["issue"]} == {"2"}


# ── the 10-09 → 10-21 crash ──────────────────────────────────────────────────

def test_a_crash_in_another_agent_never_stops_triage(tmp_path, monkeypatch):
    # 10-09 to 10-21: the revisit agent crashed on a date-only Revisit line and took every agent down with it
    def boom(*a, **k):
        raise TypeError("'NoneType' object has no attribute 'strip'")
    monkeypatch.setattr(ta, "plan_revisit", boom)
    reports = []
    res, gh = run(tmp_path, [issue(6), issue(7, labels=["hold"])], report=lambda *a, **k: reports.append(a))
    assert len(comments(gh, 6)) == 1
    assert any("revisit" in str(r) and "crashed" in str(r) for r in reports)


def test_a_date_only_revisit_line_on_a_held_ticket_does_not_crash_the_pass(tmp_path):
    class HoldGh(Gh):
        def __call__(self, args):
            self.calls.append(args)
            if args[:2] == ["issue", "list"]:
                return json.dumps([{"number": 7, "comments": [{"body": "Revisit by: 2026-12-01"}]}])
            return "[]"
    res, gh = run(tmp_path, [issue(6), issue(7, labels=["hold"])], gh=HoldGh())
    assert len(comments(gh, 6)) == 1


def test_a_ticket_bigger_than_the_whole_budget_still_goes_on_a_fresh_pass(tmp_path, monkeypatch):
    monkeypatch.setattr(ta, "MAX_ACTIONS_PER_RUN", 2)
    _, gh = run(tmp_path, [issue(6)])
    assert len(comments(gh, 6)) == 1


def test_proposals_mode_still_records_every_change_and_applies_none(tmp_path):
    res, gh = run(tmp_path, [issue(6), issue(5, labels=["needs-triage"], body=GOOD)],
                  cfg={**ACT, "agents": {**ACT["agents"], "triage": "propose"}})
    assert [c for c in gh.calls if c[:1] == ["issue"]] == [] and res["proposed"] >= 4
