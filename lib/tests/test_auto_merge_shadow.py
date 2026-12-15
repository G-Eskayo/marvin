"""Tests for auto_merge_shadow.py (ADR 0064, #341): shadow mode, the 3-day report, and switch-on only on Gil's yes.
Written to break it: no PRs in the window, a PR Gil closed that shadow would have merged, a revert, the window not
over, switch-on twice or too early or with disagreements, a corrupt state file, a missing mutation score, a PR seen
many times, a PR that changes between runs.

    ~/.agents/venv/bin/python -m pytest lib/tests/test_auto_merge_shadow.py -v
"""
from __future__ import annotations
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import auto_merge_shadow as sh  # noqa: E402

DAY = 86400.0
T0 = 1_800_000_000.0
M = "G-Eskayo/marvin"


def pr(n, files=(("lib/x.py", 10), ("lib/tests/test_x.py", 10)), body="Mutation score: 90%", url=None):
    return {"number": n, "repo": M, "url": url or f"https://github.com/{M}/pull/{n}", "title": f"PR {n}", "body": body,
            "files": [{"path": p, "additions": a, "deletions": 0, "status": "modified", "previous_path": None} for p, a in files]}


FACTS = {"existing_top_level": {"lib", "docs", "dashboard", "config", "bin"}, "new_top_level_this_week": 0,
         "ramp_open": True, "render_check_passed": False}


@pytest.fixture
def state(tmp_path):
    return tmp_path / "shadow.json"


def test_the_mutation_score_is_read_from_the_pr_and_missing_means_wait():
    assert sh.mutation_score("blah\nMutation score: 87%\n") == 87
    assert sh.mutation_score("## Mutation check\n\n**Score:** 92 %") == 92
    assert sh.mutation_score("no score here") is None
    assert sh.mutation_score("Mutation score: 950%") is None          # nonsense isn't a score


def test_a_verdict_needs_the_policy_and_a_score_of_80():
    v = sh.verdict(pr(1), FACTS)
    assert v["verdict"] == "auto"
    low = sh.verdict(pr(2, body="Mutation score: 70%"), FACTS)
    assert low["verdict"] == "ask" and any("70%" in r for r in low["reasons"])
    none = sh.verdict(pr(3, body=""), FACTS)
    assert none["verdict"] == "ask" and any("pending" in r for r in none["reasons"])
    core = sh.verdict(pr(4, files=(("dashboard/webhook-server/merge.js", 5),)), FACTS)
    assert core["verdict"] == "ask"


def test_shadow_starts_on_the_first_run_and_records_each_pr_once_with_its_first_verdict(state):
    sh.observe([pr(1), pr(2, body="")], FACTS, path=state, now=T0)
    sh.observe([pr(1, body="")], FACTS, path=state, now=T0 + 3600)      # changed later: the first verdict stays
    st = json.loads(state.read_text())
    assert st["mode"] == "shadow" and st["started_at"] == T0
    assert st["prs"][pr(1)["url"]]["verdict"] == "auto" and st["prs"][pr(1)["url"]]["seen"] == 2


def test_what_gil_did_is_recorded(state):
    sh.observe([pr(1), pr(2)], FACTS, path=state, now=T0)
    sh.record_outcome(pr(1)["url"], "merged", path=state)
    sh.record_outcome(pr(2)["url"], "closed", path=state)
    st = json.loads(state.read_text())
    assert st["prs"][pr(1)["url"]]["outcome"] == "merged" and st["prs"][pr(2)["url"]]["outcome"] == "closed"


def test_the_report_waits_three_days(state):
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    assert sh.report(path=state, now=T0 + 2.9 * DAY)["ready"] is False
    assert sh.report(path=state, now=T0 + 3.1 * DAY)["ready"] is True


def test_the_report_counts_and_flags_what_gil_would_have_disagreed_with(state):
    sh.observe([pr(1), pr(2), pr(3, body="")], FACTS, path=state, now=T0)
    sh.record_outcome(pr(1)["url"], "merged", path=state)
    sh.record_outcome(pr(2)["url"], "closed", path=state)               # shadow would have merged it: a disagreement
    sh.record_outcome(pr(3)["url"], "closed", path=state)               # shadow would have asked: fine
    r = sh.report(path=state, now=T0 + 4 * DAY)
    assert r["seen"] == 3 and r["would_merge"] == 2 and [d["number"] for d in r["disagreements"]] == [2]
    assert "#2" in r["line"] and "closed or reverted" in r["line"] and "tighten" in r["line"]


def test_a_revert_counts_as_a_disagreement(state):
    sh.observe([pr(5)], FACTS, path=state, now=T0)
    sh.record_outcome(pr(5)["url"], "merged", path=state)
    sh.record_outcome(pr(5)["url"], "reverted", path=state)
    assert [d["number"] for d in sh.report(path=state, now=T0 + 4 * DAY)["disagreements"]] == [5]


def test_no_prs_in_the_window_says_so_and_keeps_shadowing(state):
    sh.observe([], FACTS, path=state, now=T0)
    r = sh.report(path=state, now=T0 + 4 * DAY)
    assert r["ready"] is True and r["seen"] == 0 and "no PRs" in r["line"]
    with pytest.raises(sh.SwitchOnRefused):
        sh.switch_on("Gil", path=state, now=T0 + 4 * DAY)


def test_switch_on_only_when_ready_without_disagreements_and_only_once(state):
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    sh.record_outcome(pr(1)["url"], "merged", path=state)
    with pytest.raises(sh.SwitchOnRefused):
        sh.switch_on("Gil", path=state, now=T0 + DAY)                    # too early
    sh.switch_on("Gil", path=state, now=T0 + 4 * DAY)
    assert sh.mode(path=state) == "on"
    assert sh.switch_on("Gil", path=state, now=T0 + 5 * DAY) == "already on"


def test_switch_on_is_refused_while_there_are_disagreements(state):
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    sh.record_outcome(pr(1)["url"], "closed", path=state)
    with pytest.raises(sh.SwitchOnRefused) as e:
        sh.switch_on("Gil", path=state, now=T0 + 4 * DAY)
    assert "#1" in str(e.value)


def test_a_corrupt_state_file_means_shadow_never_on_and_is_not_overwritten(state):
    state.write_text("{not json")
    assert sh.mode(path=state) == "shadow"
    with pytest.raises(ValueError):
        sh.observe([pr(1)], FACTS, path=state, now=T0)
    assert state.read_text() == "{not json"


def test_the_report_line_for_people_says_what_to_do(state):
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    sh.record_outcome(pr(1)["url"], "merged", path=state)
    line = sh.report(path=state, now=T0 + 4 * DAY)["line"]
    assert "would have merged 1" in line and "switch on auto-merge" in line


def test_a_revert_stays_recorded_even_if_a_merged_outcome_arrives_later(state):
    sh.observe([pr(6)], FACTS, path=state, now=T0)
    sh.record_outcome(pr(6)["url"], "reverted", path=state)
    sh.record_outcome(pr(6)["url"], "merged", path=state)          # the hourly run catching up must not erase it
    assert [d["number"] for d in sh.report(path=state, now=T0 + 4 * DAY)["disagreements"]] == [6]


# Scoring moved here from Approve (review of #339 / PR #351): one unscored PR per hourly run.
def test_the_score_line_written_by_the_mutation_check_is_read():
    assert sh.mutation_score("## Mutation Score\n\n**Score:** 87% (7/8) of planted bugs caught by this PR's tests.\n") == 87
    assert sh.mutation_score("## Mutation Score\n\n**Score:** 100% (0/0): no mutable lines\n") == 100
    assert sh.mutation_score("## Mutation Score\n\nScore: unknown (no test file for it). Auto-merge waits.\n") is None


def test_one_pr_is_picked_for_scoring_the_oldest_without_a_score_for_its_current_commit():
    prs = [{"url": "u3", "number": 3, "body": "", "headRefOid": "c3"},
           {"url": "u1", "number": 1, "body": "**Score:** 90% (9/10)", "headRefOid": "c1"},
           {"url": "u2", "number": 2, "body": "", "headRefOid": "c2"}]
    assert sh.pick_unscored(prs, scored={})["url"] == "u2"
    assert sh.pick_unscored(prs, scored={"u2": "c2"})["url"] == "u3"          # already scored at this commit
    assert sh.pick_unscored(prs, scored={"u2": "old", "u3": "c3"})["url"] == "u2"   # a new commit gets a new score
    assert sh.pick_unscored(prs[1:2], scored={}) is None


def test_a_pr_whose_score_is_stale_after_a_new_push_is_rescored():
    pr_ = {"url": "u1", "number": 1, "body": "**Score:** 90% (9/10)", "headRefOid": "new"}
    assert sh.pick_unscored([pr_], scored={"u1": "old"})["url"] == "u1"


def test_a_bot_pr_is_scored_ask_through_the_shadow_verdict():
    import auto_merge_shadow as sh
    pr = {"repo": "G-Eskayo/marvin", "author": "MARVIN-bot-gil", "body": "",
          "files": [{"path": "lib/new_helper.py", "additions": 5, "deletions": 0, "status": "added", "previous_path": None}]}
    facts = {"existing_top_level": {"lib"}, "new_top_level_this_week": 0, "ramp_open": True}
    v = sh.verdict(pr, facts)
    assert any("mac-mini-2012" in r for r in v.get("reasons", []))


# ── the bot's own trust ramp (ADR 0069 rule 5, #952) ─────────────────────────────────────────────────────────────

BOT = "MARVIN-bot-gil"


def bot_pr(n=1, author=BOT, labels=()):
    return {**pr(n), "author": author, "labels": list(labels)}


def test_a_bot_pr_auto_merges_through_shadow_only_with_its_author_ramp_open():
    assert sh.verdict(bot_pr(), FACTS)["verdict"] == "ask"
    assert sh.verdict(bot_pr(), {**FACTS, "author_ramp_open": False})["verdict"] == "ask"
    assert sh.verdict(bot_pr(), {**FACTS, "author_ramp_open": True})["verdict"] == "auto"


def test_a_from_box_label_on_someone_elses_pr_changes_no_verdict():
    assert sh.verdict(bot_pr(author="G-Eskayo", labels=["from-box"]), FACTS)["verdict"] == "auto"
    assert sh.verdict(bot_pr(labels=["from-box"]), FACTS)["verdict"] == "ask"


def view(state, merged_by=None, reviews=(), author=BOT, n=1, closed="2026-10-30T10:00:00Z"):
    return {"number": n, "state": state, "author": {"login": author}, "closedAt": closed,
            "mergedBy": {"login": merged_by} if merged_by else None,
            "reviews": [{"author": {"login": a}, "state": s} for a, s in reviews]}


@pytest.mark.parametrize("v,event", [
    (view("MERGED", "G-Eskayo"), "approved-merge"),                         # the dashboard's Approve merges as Gil
    (view("MERGED", "g-eskayo"), "approved-merge"),
    (view("MERGED", BOT, [("G-Eskayo", "APPROVED")]), "approved-merge"),
    (view("MERGED", BOT), "manual-merge"),                                  # merged around Gil: counts for nothing
    (view("MERGED", BOT, [("someone", "APPROVED")]), "manual-merge"),
    (view("MERGED", BOT, [("G-Eskayo", "APPROVED"), ("G-Eskayo", "CHANGES_REQUESTED")]), "manual-merge"),
    (view("MERGED", BOT, [("G-Eskayo", "CHANGES_REQUESTED"), ("G-Eskayo", "APPROVED"), ("G-Eskayo", "COMMENTED")]),
     "approved-merge"),
    (view("CLOSED"), "deny"),
    (view("CLOSED", None, [("G-Eskayo", "APPROVED")]), "deny"),
    (view("OPEN"), None),
    ({}, None),
    ({"state": "MERGED", "mergedBy": None, "reviews": None}, "manual-merge"),
])
def test_a_closed_bot_pr_becomes_a_ramp_event(v, event):
    assert sh.ramp_event(v) == event


def fake_gh(prs_by_author):
    calls = []

    def gh(args):
        calls.append(args)
        login = args[args.index("--author") + 1]
        return json.dumps(prs_by_author.get(login, []))
    gh.calls = calls
    return gh


RULES_BOT = {"ramp_authors": [BOT]}


def test_closed_bot_prs_are_recorded_in_order_and_once(tmp_path):
    import trust_ramp as tr
    ramp = tmp_path / "ramp.json"
    closed = [view("MERGED", "G-Eskayo", n=n, closed=f"2026-10-{20 + n}T00:00:00Z") for n in (4, 2, 3, 1)]
    gh = fake_gh({BOT: closed})
    for _ in range(3):                                                       # hourly runs: repeats count once
        sh.record_author_ramps(M, RULES_BOT, gh=gh, ramp_path=ramp)
    assert tr.author_streak(BOT, path=ramp) == 4 and not tr.author_is_open(BOT, path=ramp)
    gh = fake_gh({BOT: closed + [view("MERGED", "G-Eskayo", n=5, closed="2026-10-29T00:00:00Z")]})
    sh.record_author_ramps(M, RULES_BOT, gh=gh, ramp_path=ramp)
    assert tr.author_is_open(BOT, path=ramp)


def test_a_deny_at_four_resets_the_bot_to_zero_whatever_order_github_lists_them(tmp_path):
    import trust_ramp as tr
    ramp = tmp_path / "ramp.json"
    prs = [view("MERGED", "G-Eskayo", n=n, closed=f"2026-10-2{n}T00:00:00Z") for n in (1, 2, 3, 4)]
    prs.insert(0, view("CLOSED", n=5, closed="2026-10-29T00:00:00Z"))       # newest first, as gh lists them
    sh.record_author_ramps(M, RULES_BOT, gh=fake_gh({BOT: prs}), ramp_path=ramp)
    assert tr.author_streak(BOT, path=ramp) == 0 and not tr.author_is_open(BOT, path=ramp)


def test_a_pr_by_someone_else_is_never_recorded_into_the_bots_ramp(tmp_path):
    import trust_ramp as tr
    ramp = tmp_path / "ramp.json"
    impostors = [view("MERGED", "G-Eskayo", author="G-Eskayo", n=n) for n in range(1, 8)]
    impostors += [view("MERGED", "G-Eskayo", author="MARVIN-bot-gi1", n=n) for n in range(8, 15)]
    sh.record_author_ramps(M, RULES_BOT, gh=fake_gh({BOT: impostors}), ramp_path=ramp)
    assert tr.author_streak(BOT, path=ramp) == 0
    assert not ramp.exists() or "G-Eskayo" not in json.dumps(json.loads(ramp.read_text()).get("authors"))


def test_recording_is_best_effort(tmp_path):
    ramp = tmp_path / "ramp.json"
    ramp.write_text("{corrupt")

    def broken(args):
        raise RuntimeError("gh down")
    assert sh.record_author_ramps(M, RULES_BOT, gh=broken, ramp_path=ramp) == []
    closed = [view("MERGED", "G-Eskayo", n=1)]
    assert sh.record_author_ramps(M, RULES_BOT, gh=fake_gh({BOT: closed}), ramp_path=ramp) == []
    assert ramp.read_text() == "{corrupt"
    assert sh.record_author_ramps(M, RULES_BOT, gh=lambda a: "not json", ramp_path=tmp_path / "r2.json") == []
    assert sh.record_author_ramps(M, {"ask_all": True}, gh=fake_gh({BOT: closed}), ramp_path=tmp_path / "r3.json") == []


def test_the_facts_for_a_pr_carry_its_authors_ramp(tmp_path):
    import trust_ramp as tr
    ramp = tmp_path / "ramp.json"
    base = dict(FACTS)
    f = sh.author_facts(base, {"author": BOT}, RULES_BOT, ramp_path=ramp)
    assert f["author_ramp_open"] is False and f["author_ramp_streak"] == 0
    for n in range(1, 6):
        tr.record_author(BOT, n, "approved-merge", path=ramp)
    assert sh.author_facts(base, {"author": "marvin-bot-GIL"}, RULES_BOT, ramp_path=ramp)["author_ramp_open"] is True
    assert sh.author_facts(base, {"author": "G-Eskayo"}, RULES_BOT, ramp_path=ramp)["author_ramp_open"] is False
    assert base == FACTS                                                      # the shared facts are not changed


# ── machine detection and ssh remoting (ADR 0064 amendment, Mini state handling) ───────────────────────────────

def test_is_mini_returns_bool():
    """_is_mini() must return a bool (True on Mini, False elsewhere, never raises)."""
    result = sh._is_mini()
    assert isinstance(result, bool)


def test_mode_reads_local_path_when_explicitly_overridden(state):
    """When path is explicitly passed (not default STATE_PATH), read it locally even on laptop."""
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    sh.switch_on("Gil", path=state, now=T0 + 4 * DAY)
    assert sh.mode(path=state) == "on"


def test_mode_returns_local_when_is_mini_true(state, monkeypatch):
    """When _is_mini() returns True, read state locally (no ssh)."""
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    sh.switch_on("Gil", path=state, now=T0 + 4 * DAY)
    monkeypatch.setattr(sh, "_is_mini", lambda: True)
    assert sh.mode(path=state) == "on"


def test_mode_defaults_to_shadow_on_missing_path(state):
    """When path does not exist, return 'shadow' as default."""
    nonexistent = state.parent / "nonexistent.json"
    assert sh.mode(path=nonexistent) == "shadow"


def test_mode_uses_ssh_when_not_mini_and_path_not_overridden(state, monkeypatch):
    """When _is_mini() is False and using default STATE_PATH, ssh to Mini (mocked here)."""
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    sh.switch_on("Gil", path=state, now=T0 + 4 * DAY)

    ssh_calls = []
    def mock_ssh(args, **kwargs):
        ssh_calls.append(args)
        # Simulate Mini returning the state as JSON
        return type('obj', (), {'stdout': json.dumps({"mode": "on", "started_at": T0, "prs": {}})})()

    monkeypatch.setattr(sh, "_is_mini", lambda: False)
    monkeypatch.setattr("subprocess.run", mock_ssh)

    result = sh.mode(path=sh.STATE_PATH)
    assert result == "on"
    assert ssh_calls  # ssh was called


def test_mode_defaults_to_shadow_on_ssh_timeout(monkeypatch):
    """When ssh times out or fails, default to 'shadow' without raising."""
    def mock_ssh_fail(*args, **kwargs):
        raise TimeoutError("ssh timeout")

    monkeypatch.setattr(sh, "_is_mini", lambda: False)
    monkeypatch.setattr("subprocess.run", mock_ssh_fail)

    result = sh.mode(path=sh.STATE_PATH)
    assert result == "shadow"


def test_report_line_anywhere_reads_locally_when_is_mini_true(state, monkeypatch):
    """When _is_mini() is True, read report from local state (not ssh)."""
    sh.observe([pr(1)], FACTS, path=state, now=T0)
    sh.record_outcome(pr(1)["url"], "merged", path=state)

    ssh_calls = []
    def mock_ssh_should_not_be_called(*args, **kwargs):
        ssh_calls.append(args)
        raise AssertionError("ssh should not be called when _is_mini() is True")

    monkeypatch.setattr(sh, "_is_mini", lambda: True)
    monkeypatch.setattr(sh, "STATE_PATH", state)
    monkeypatch.setattr("subprocess.run", mock_ssh_should_not_be_called)

    # Since report is not ready, should return None, but should not have called ssh
    line = sh.report_line_anywhere(host="fake-mini")
    assert line is None  # Report not ready until 3 days pass
    assert not ssh_calls  # SSH should not have been called


def test_report_line_anywhere_uses_ssh_when_not_mini(monkeypatch):
    """When _is_mini() is False, ssh to Mini and read report from there."""
    ssh_calls = []
    def mock_ssh(args, **kwargs):
        ssh_calls.append(args)
        report_json = {"ready": True, "mode": "shadow", "line": "Auto-merge shadow report ready: would have merged 1"}
        return type('obj', (), {'stdout': json.dumps(report_json), 'returncode': 0})()

    monkeypatch.setattr(sh, "_is_mini", lambda: False)
    monkeypatch.setattr("subprocess.run", mock_ssh)

    line = sh.report_line_anywhere()
    assert line is not None
    assert "shadow report" in line
    assert ssh_calls  # ssh was called


def test_report_line_anywhere_returns_none_on_ssh_failure(monkeypatch):
    """When ssh fails and no local state, return None gracefully."""
    def mock_ssh_fail(*args, **kwargs):
        raise Exception("ssh unreachable")

    monkeypatch.setattr(sh, "_is_mini", lambda: False)
    monkeypatch.setattr("subprocess.run", mock_ssh_fail)
    monkeypatch.setattr(sh, "STATE_PATH", Path("/nonexistent/path"))

    line = sh.report_line_anywhere()
    assert line is None
