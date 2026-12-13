"""Tests for auto_merge_executor.py (ADR 0064, marvin#343): MARVIN merges fully eligible PRs itself, one at a time,
only on a green main, only on the primary; a red main pauses it, and at most one automatic revert per incident.

Written to break it (the ticket's list): two PRs eligible at once, main pending or unreadable, the queue busy (a merge
server restarting mid-merge leaves its inflight item queued), GitHub refusing, a PR changing after its verdict (the
re-check), a fork PR or an unknown author touching only owned paths, a revert that itself fails, red main caused by
something else (pause, no revert), both Macs running it (only the primary acts), a corrupt state file.

    ~/.agents/venv/bin/python -m pytest lib/tests/test_auto_merge_executor.py -v
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auto_merge_executor as ex  # noqa: E402

M = "G-Eskayo/marvin"
T0 = 1_800_000_000.0
GREEN_ROLLUP = [{"__typename": "CheckRun", "name": "tests", "status": "COMPLETED", "conclusion": "SUCCESS"},
                {"__typename": "StatusContext", "context": "merge-gate", "state": "SUCCESS"}]


def pr(n, author="G-Eskayo", fork=False, draft=False, mergeable="MERGEABLE", rollup=None, body="Closes #1"):
    return {"number": n, "url": f"https://github.com/{M}/pull/{n}", "title": f"PR {n}", "body": body,
            "author": {"login": author}, "isCrossRepository": fork, "isDraft": draft, "mergeable": mergeable,
            "statusCheckRollup": GREEN_ROLLUP if rollup is None else rollup, "headRefOid": f"sha{n}"}


class FakeIO:
    """GitHub, the merge server, notify and git, as the executor sees them."""

    def __init__(self, tmp_path, prs=(), verdicts=None):
        self.state_path = tmp_path / "executor.json"
        self.rules = {"ramp_authors": ["marvin-box-bot"]}
        self._mode = "on"
        self.primary = True
        self.busy = False
        self.main = ("green", "main1")
        self.prs = list(prs)
        self.verdicts = verdicts if verdicts is not None else {}
        self.approved, self.notes, self.reverts = [], [], []
        self.merge_info = {}
        self.red_tickets = []
        self.revert_fails = False
        self.t = T0

    def mode(self):
        return self._mode

    def is_primary(self):
        return self.primary

    def queue_busy(self, repo):
        return self.busy

    def main_status(self, repo):
        return self.main

    def open_prs(self, repo):
        return self.prs

    def pr(self, url):
        return next((p for p in self.prs if p["url"] == url), None)

    def verdict(self, p):
        return {"verdict": self.verdicts.get(p["number"], "auto"), "reasons": ["a core file"]}

    def approve(self, url):
        self.approved.append(url)

    def notify(self, title, message, url=None):
        self.notes.append((title, message, url))

    def pr_merge(self, url):
        return self.merge_info.get(url, {"state": "OPEN"})

    def open_red_tickets(self, repo):
        return self.red_tickets

    def open_revert(self, merge, fixes):
        if self.revert_fails:
            raise RuntimeError("git revert: conflict")
        url = f"https://github.com/{M}/pull/9{merge['number']}"
        self.reverts.append((merge, fixes, url))
        return url

    def _gh(self, args):
        # Minimal gh stub for manual_revert dry-run
        if args[0] == "pr" and args[1] == "list":
            return "[]"
        return ""

    def now(self):
        return self.t


# ── what is eligible ─────────────────────────────────────────────────────────

def test_checks_green_needs_every_check_passed_and_at_least_one():
    assert ex.checks_green(GREEN_ROLLUP)
    assert not ex.checks_green([])                                        # no checks at all: not proof of anything
    assert not ex.checks_green(None)
    assert not ex.checks_green([{"__typename": "CheckRun", "status": "IN_PROGRESS", "conclusion": None}])
    assert not ex.checks_green([{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}])
    assert not ex.checks_green([{"__typename": "StatusContext", "state": "PENDING"}])
    assert ex.checks_green([{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "SKIPPED"}])


def test_a_fork_pr_touching_only_owned_paths_still_asks():
    reasons = ex.blockers(pr(5, fork=True), {"verdict": "auto"}, {"g-eskayo"})
    assert any("fork" in r for r in reasons)


def test_an_author_not_on_the_allowlist_asks_even_with_an_auto_verdict():
    allowed = ex.allowed_authors({"ramp_authors": ["marvin-box-bot"]})
    assert allowed == {"g-eskayo", "marvin-box-bot"}
    assert any("author" in r for r in ex.blockers(pr(5, author="stranger"), {"verdict": "auto"}, allowed))
    assert any("author" in r for r in ex.blockers(pr(5, author=""), {"verdict": "auto"}, allowed))
    assert ex.blockers(pr(5, author="MARVIN-Box-Bot"), {"verdict": "auto"}, allowed) == []   # logins ignore case


def test_a_malformed_author_list_allows_only_the_owner():
    assert ex.allowed_authors({"ramp_authors": "oops"}) == {"g-eskayo"}
    assert ex.allowed_authors({}) == {"g-eskayo"}


@pytest.mark.parametrize("p,why", [
    (pr(5, draft=True), "draft"),
    (pr(5, mergeable="CONFLICTING"), "conflict"),
    (pr(5, rollup=[{"__typename": "CheckRun", "status": "COMPLETED", "conclusion": "FAILURE"}]), "checks"),
])
def test_drafts_conflicts_and_red_checks_wait(p, why):
    assert any(why in r for r in ex.blockers(p, {"verdict": "auto"}, {"g-eskayo"}))


def test_an_ask_verdict_waits_and_says_why():
    reasons = ex.blockers(pr(5), {"verdict": "ask", "reasons": ["touches a core file"]}, {"g-eskayo"})
    assert reasons and "core file" in reasons[0]


def test_main_ci_reads_github_check_runs():
    ok = {"status": "completed", "conclusion": "success"}
    assert ex.main_ci([ok, {"status": "completed", "conclusion": "skipped"}]) == "green"
    assert ex.main_ci([ok, {"status": "completed", "conclusion": "failure"}]) == "red"
    assert ex.main_ci([ok, {"status": "completed", "conclusion": "timed_out"}]) == "red"
    assert ex.main_ci([ok, {"status": "in_progress", "conclusion": None}]) == "pending"
    assert ex.main_ci([]) == "pending"                                   # CI hasn't posted yet: wait, not green


# ── one at a time, only when everything says go ──────────────────────────────

def test_two_eligible_prs_only_the_oldest_is_queued_and_marked_auto(tmp_path):
    io = FakeIO(tmp_path, [pr(12), pr(7)])
    out = ex.run(io, M)
    assert io.approved == [pr(7)["url"]]
    assert out["queued"] == pr(7)["url"]


def test_nothing_is_queued_while_the_merge_queue_is_busy(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    io.busy = True                                                        # e.g. restarted mid-merge, item still queued
    assert ex.run(io, M)["queued"] is None and io.approved == []


def test_a_second_run_does_not_queue_another_before_the_first_has_merged(tmp_path):
    io = FakeIO(tmp_path, [pr(7), pr(8)])
    ex.run(io, M)
    io.t += 60
    io.busy = True                                                        # the queue is merging #7
    ex.run(io, M)
    io.busy = False
    io.main = ("pending", "m7")                                           # #7 merged; CI on main not done yet
    io.prs = [pr(8)]
    io.merge_info[pr(7)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m7"}}
    ex.run(io, M)
    assert io.approved == [pr(7)["url"]]


@pytest.mark.parametrize("main", [("pending", "m2"), ("unreachable", None), ("red", "m2")])
def test_main_not_green_queues_nothing(tmp_path, main):
    io = FakeIO(tmp_path, [pr(7)])
    io.main = main
    assert ex.run(io, M)["queued"] is None and io.approved == []


def test_shadow_mode_or_a_standby_mac_queues_nothing(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    io._mode = "shadow"
    assert ex.run(io, M)["queued"] is None
    io._mode, io.primary = "on", False
    out = ex.run(io, M)
    assert out["queued"] is None and "primary" in out["why"]
    assert io.approved == []


def test_github_refusing_the_approve_is_reported_not_raised(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    def refuse(url):
        raise RuntimeError("merge server unreachable")
    io.approve = refuse
    out = ex.run(io, M)
    assert out["queued"] is None and "unreachable" in out["why"]
    assert ex.read_state(io.state_path)["enqueued"] == []                # not counted as queued: next run tries again


def test_a_merged_auto_pr_is_recorded_with_its_merge_commit(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    ex.run(io, M)
    io.prs = []
    io.merge_info[pr(7)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m7"}}
    io.t += 120
    ex.run(io, M)
    st = ex.read_state(io.state_path)
    assert st["enqueued"] == []
    assert st["merges"] == [{"url": pr(7)["url"], "number": 7, "sha": "m7", "at": T0 + 120}]


def test_an_auto_pr_closed_or_failed_out_of_the_queue_frees_the_slot(tmp_path):
    io = FakeIO(tmp_path, [pr(7), pr(8)])
    ex.run(io, M)
    io.merge_info[pr(7)["url"]] = {"state": "CLOSED"}
    io.prs = [pr(8)]
    ex.run(io, M)
    assert io.approved == [pr(7)["url"], pr(8)["url"]]


def test_a_pr_the_queue_failed_out_is_not_tried_again_on_the_same_commit(tmp_path):
    io = FakeIO(tmp_path, [pr(7), pr(8)])
    ex.run(io, M)                                                         # queued #7; the gate sends it back
    ex.run(io, M)                                                         # queue idle, #7 still open: it left unmerged
    ex.run(io, M)                                                         # #8 queued; #7 not again
    assert io.approved == [pr(7)["url"], pr(8)["url"]]
    io.prs = [{**pr(7), "headRefOid": "new"}]                             # a new commit on #7: it may try again
    ex.read_state(io.state_path)
    io.merge_info[pr(8)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m8"}}
    ex.run(io, M)
    ex.run(io, M)
    assert io.approved[-1] == pr(7)["url"] and len(io.approved) == 3


def test_a_corrupt_state_file_fails_closed_and_queues_nothing(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    io.state_path.write_text("{not json")
    out = ex.run(io, M)
    assert out["queued"] is None and "state" in out["why"]


# ── the re-check right before the merge ──────────────────────────────────────

def test_recheck_passes_an_unchanged_eligible_pr(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    assert ex.recheck(io, pr(7)["url"]) == (True, "eligible")


def test_recheck_refuses_a_pr_whose_new_push_made_it_ask(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    io.verdicts[7] = "ask"                                                # the new commit touches a core file
    ok, why = ex.recheck(io, pr(7)["url"])
    assert not ok and "core file" in why


def test_recheck_refuses_when_main_went_red_or_auto_merge_was_switched_off(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    io.main = ("red", "m2")
    assert not ex.recheck(io, pr(7)["url"])[0]
    io.main, io._mode = ("green", "m2"), "shadow"
    assert not ex.recheck(io, pr(7)["url"])[0]


def test_recheck_refuses_a_closed_or_unknown_pr(tmp_path):
    io = FakeIO(tmp_path, [])
    assert not ex.recheck(io, pr(7)["url"])[0]


def test_recheck_lets_this_incidents_own_revert_through_on_a_red_main(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    ex.run(io, M)
    io.prs, io.main = [], ("red", "m7")
    io.merge_info[pr(7)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m7"}}
    io.t += 300
    ex.run(io, M)
    revert_url = io.reverts[0][2]
    io.prs = [{**pr(97), "url": revert_url}]
    assert ex.recheck(io, revert_url) == (True, "this incident's revert")
    assert not ex.recheck(io, pr(8)["url"])[0]


# ── red main: pause, and at most one revert per incident ─────────────────────

def _merged_then_red(tmp_path, minutes_later=5, red_sha="m7"):
    io = FakeIO(tmp_path, [pr(7)])
    ex.run(io, M)
    io.prs = []
    io.merge_info[pr(7)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m7"}}
    io.t += 60
    io.main = ("pending", "m7")
    ex.run(io, M)                                                         # recorded as merged
    io.t += minutes_later * 60
    io.main = ("red", red_sha)
    return io


def test_red_on_the_auto_merge_commit_within_30_min_reverts_it_once(tmp_path):
    io = _merged_then_red(tmp_path)
    io.red_tickets = [1800]
    ex.run(io, M)
    ex.run(io, M)                                                         # same incident: no second revert
    assert len(io.reverts) == 1
    merge, fixes, url = io.reverts[0]
    assert merge["number"] == 7 and fixes == [1800]
    assert url in io.approved                                             # the revert goes through the queue too
    assert any("#7" in t + m for t, m, _ in io.notes)


def test_a_revert_that_fails_is_not_retried_and_gil_is_told(tmp_path):
    io = _merged_then_red(tmp_path)
    io.revert_fails = True
    ex.run(io, M)
    io.revert_fails = False
    ex.run(io, M)
    assert io.reverts == []
    assert any("revert" in (t + m).lower() and "conflict" in (t + m) for t, m, _ in io.notes)


def test_red_caused_by_something_else_pauses_without_reverting(tmp_path):
    io = _merged_then_red(tmp_path, red_sha="someone-elses-commit")
    ex.run(io, M)
    assert io.reverts == []
    assert ex.read_state(io.state_path)["paused"] is not None
    assert any("#7" in t + m for t, m, _ in io.notes)                    # still names the likely PR


def test_red_long_after_the_auto_merge_pauses_without_reverting(tmp_path):
    io = _merged_then_red(tmp_path, minutes_later=45)
    ex.run(io, M)
    assert io.reverts == []
    assert ex.read_state(io.state_path)["paused"] is not None


def test_one_notification_per_incident(tmp_path):
    io = _merged_then_red(tmp_path, red_sha="other")
    ex.run(io, M)
    n = len(io.notes)
    ex.run(io, M)
    ex.run(io, M)
    assert len(io.notes) == n


def test_green_again_resumes_when_no_auto_merge_caused_it(tmp_path):
    io = FakeIO(tmp_path, [pr(8)])
    io.main = ("red", "other")
    ex.run(io, M)
    assert ex.read_state(io.state_path)["paused"] is not None
    io.main = ("green", "fixed")
    out = ex.run(io, M)
    assert ex.read_state(io.state_path)["paused"] is None
    assert out["queued"] == pr(8)["url"]


def test_after_an_auto_merge_broke_main_it_stays_paused_until_gil_resumes(tmp_path):
    io = _merged_then_red(tmp_path)
    ex.run(io, M)
    io.main = ("green", "reverted")
    io.prs = [pr(8)]
    out = ex.run(io, M)
    assert out["queued"] is None and "resume" in out["why"]
    ex.resume(io.state_path, by="owner")
    assert ex.run(io, M)["queued"] == pr(8)["url"]


def test_state_file_round_trips_as_json(tmp_path):
    io = FakeIO(tmp_path, [pr(7)])
    ex.run(io, M)
    json.loads(io.state_path.read_text())


# ── the glue to the real world ───────────────────────────────────────────────

def test_the_verdict_is_asked_with_the_pr_as_the_policy_reads_it(monkeypatch):
    import auto_merge_shadow as sh
    seen = {}
    monkeypatch.setattr(sh, "verdict", lambda shaped, facts: seen.update(pr=shaped, facts=facts) or {"verdict": "auto"})
    monkeypatch.setattr(sh, "author_facts", lambda facts, shaped, rules: {**facts, "author": shaped["author"]})
    io = object.__new__(ex.RealIO)
    io.rules, io._facts = {}, {"ramp_open": True}
    p = {**pr(7, author="marvin-box-bot"), "body": None,
         "files": [{"path": "lib/x.py", "additions": 3, "deletions": 1}]}
    assert io.verdict(p) == {"verdict": "auto"}
    assert seen["pr"]["author"] == "marvin-box-bot" and seen["facts"]["author"] == "marvin-box-bot"
    assert seen["pr"]["repo"] == M and seen["pr"]["body"] == ""
    assert seen["pr"]["files"] == [{"path": "lib/x.py", "additions": 3, "deletions": 1, "status": "modified", "previous_path": None}]
    p2 = {**pr(8), "author": None}
    io.verdict(p2)
    assert seen["pr"]["author"] == ""                                     # unreadable author: "" (fails closed)


def test_a_status_without_a_type_name_is_judged_by_its_state():
    assert not ex.checks_green([{"context": "ci", "state": "FAILURE"}])


# ── brief_line: auto-merge status report ────────────────────────────────────

def test_brief_line_returns_none_when_mode_is_not_on(tmp_path, monkeypatch):
    import auto_merge_shadow
    monkeypatch.setattr(auto_merge_shadow, "mode", lambda: "shadow")
    assert ex.brief_line() is None


def test_brief_line_reports_unreadable_state(tmp_path, monkeypatch):
    import auto_merge_shadow
    monkeypatch.setattr(auto_merge_shadow, "mode", lambda: "on")
    monkeypatch.setattr(ex, "STATE_PATH", tmp_path / "missing.json")
    line = ex.brief_line(now=T0)
    assert "unreadable" in line


def test_brief_line_reports_paused_when_caused_by_auto_merge(tmp_path, monkeypatch):
    import auto_merge_shadow
    monkeypatch.setattr(auto_merge_shadow, "mode", lambda: "on")
    io = FakeIO(tmp_path)
    ex.run(io, M)
    io.prs = []
    io.merge_info[pr(7)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m7"}}
    io.t += 60
    io.main = ("red", "m7")
    ex.run(io, M)

    line = ex.brief_line(now=T0 + 60)
    assert line and "broke main" in line and "#7" in line


def test_brief_line_reports_merge_count_when_running_normally(tmp_path, monkeypatch):
    import auto_merge_shadow
    monkeypatch.setattr(auto_merge_shadow, "mode", lambda: "on")
    monkeypatch.setattr(ex, "STATE_PATH", tmp_path / "executor.json")
    io = FakeIO(tmp_path)
    ex.run(io, M)
    io.approved = []
    io.prs = []
    io.merge_info[pr(7)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m7"}}
    io.t += 120
    ex.run(io, M)

    line = ex.brief_line(now=T0 + 120)
    assert line and "1" in line and "auto-merged" in line


# ── manual_revert: dashboard-initiated revert of auto-merged PRs ─────────────

def test_manual_revert_errors_on_missing_pr(tmp_path, monkeypatch):
    io = FakeIO(tmp_path)
    io.pr = lambda url: None
    result = ex.manual_revert(99, M, "testing", io)
    assert result["status"] == "error"
    assert "not found" in result.get("reason", "")


def test_manual_revert_errors_on_unmerged_pr(tmp_path, monkeypatch):
    io = FakeIO(tmp_path)
    io.prs = [pr(7)]
    io.merge_info[pr(7)["url"]] = {"state": "OPEN"}
    result = ex.manual_revert(7, M, "testing", io)
    assert result["status"] == "error"
    assert "not merged" in result.get("reason", "")


def test_manual_revert_dry_run_returns_dependents(tmp_path, monkeypatch):
    import conflict_repair
    io = FakeIO(tmp_path)
    io.prs = [pr(7)]
    io.merge_info[pr(7)["url"]] = {"state": "MERGED", "mergeCommit": {"oid": "m7"}}
    monkeypatch.setattr(conflict_repair, "where", lambda repo: (str(tmp_path), "main"))
    result = ex.manual_revert(7, M, "testing", io, dry_run=True)
    assert result["status"] == "preview"
    assert isinstance(result["dependents"], list)
    assert ex.checks_green([{"context": "ci", "state": "SUCCESS"}])


def test_the_cli_runs_recheck_and_status(monkeypatch, tmp_path, capsys):
    io = FakeIO(tmp_path, [pr(7)])
    monkeypatch.setattr(ex, "RealIO", lambda: io)
    assert ex.main(["run"]) == 0
    assert json.loads(capsys.readouterr().out)["queued"] == pr(7)["url"]
    assert ex.main(["recheck", pr(7)["url"]]) == 0
    io.verdicts[7] = "ask"
    assert ex.main(["recheck", pr(7)["url"]]) == 1
    monkeypatch.setattr(ex, "STATE_PATH", io.state_path)
    monkeypatch.setattr(ex.read_state, "__defaults__", (io.state_path,))
    capsys.readouterr()
    assert ex.main(["status"]) == 0 and pr(7)["url"] in capsys.readouterr().out


def test_open_prs_asks_github_for_every_field_the_rules_read(monkeypatch):
    io = object.__new__(ex.RealIO)
    asked = []
    monkeypatch.setattr(ex.RealIO, "_gh", lambda self, args: asked.append(args) or json.dumps([pr(7)]))
    assert io.open_prs(M) == [pr(7)]
    fields = asked[0][asked[0].index("--json") + 1].split(",")
    for f in ("isCrossRepository", "author", "isDraft", "mergeable", "statusCheckRollup", "headRefOid", "files", "body"):
        assert f in fields
