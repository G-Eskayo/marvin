"""Shipped tickets don't come back (marvin#1702).

2026-12-10: six tickets (56, 960, 998, 1070, 1094, 1542) had shipped from their pipeline branch, but each PR said
"Part of #N" (it started as a review-held draft and was finished by hand), so GitHub never closed the ticket. The
pickup guard skipped them as "looks-done: a human closes it" every scan and nobody did; five still carried stale claims.
A merged PR on the pipeline's own branch for a ticket (`pipeline/<owner>/<repo>#N`) built the whole ticket by
construction, so the scan closes it, and the merge queue rewrites "Part of" to "Closes" before it merges.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import gh_etag_cache  # noqa: E402
import ticket_evidence as te  # noqa: E402
import ticket_pipeline as tp  # noqa: E402

REPO = "G-Eskayo/marvin"
MERGED_AT = "2026-12-07T18:39:00Z"


def _facts(*merged, repo=REPO, prs=()):
    return {"repo": repo, "prs": list(prs), "merged": list(merged), "branches": [], "rescue": [], "commits": []}


def _merged(number, branch, body="Part of G-Eskayo/marvin#1542", merged_at=MERGED_AT):
    return {"number": number, "headRefName": branch, "body": body, "mergedAt": merged_at}


def _issue(number, labels=("ready-for-agent",), closed_at=None):
    return {"number": number, "title": "t", "createdAt": "2026-12-01T00:00:00Z", "body": "", "closedAt": closed_at,
            "labels": [{"name": l} for l in labels]}


# ── evidence: a merged PR on the ticket's pipeline branch is done-evidence, whatever its body says ──

def test_a_merged_pipeline_branch_pr_saying_part_of_is_done_evidence():
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"))
    ev = te.evidence_for(1542, facts)
    assert any(e["kind"] == "merged-pr" and e["ref"] == "PR #1558" for e in ev)
    assert te.verdict(ev) == "looks-done"


def test_a_hand_branch_part_of_pr_is_partial_work_not_done():
    facts = _facts(_merged(900, "fix/workshop-search-box", body="Part of #1542"))
    assert te.shipped_by(1542, facts) is None
    assert not any(e["kind"] == "merged-pr" for e in te.evidence_for(1542, facts))


def test_another_repos_pipeline_branch_never_ships_this_repos_ticket():
    facts = _facts(_merged(77, "pipeline/g-eskayo/clarity-captions#1542"))
    assert te.shipped_by(1542, facts) is None


def test_a_longer_number_on_the_branch_is_not_this_ticket():
    facts = _facts(_merged(77, "pipeline/g-eskayo/marvin#15420"))
    assert te.shipped_by(1542, facts) is None


def test_shipped_by_names_the_pr_and_when_it_merged():
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"))
    assert te.shipped_by(1542, facts) == {"number": 1558, "mergedAt": MERGED_AT}


def test_an_open_pipeline_pr_is_not_shipped():
    facts = _facts(prs=[{"number": 5, "headRefName": "pipeline/g-eskayo/marvin#1542", "body": "Part of #1542"}])
    assert te.shipped_by(1542, facts) is None


def test_facts_without_a_repo_never_ship_anything():
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"))
    facts.pop("repo")
    assert te.shipped_by(1542, facts) is None


# ── which open tickets to close ──

def test_shipped_tickets_lists_open_tickets_with_a_merged_pipeline_pr():
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"), _merged(1528, "pipeline/g-eskayo/marvin#998"))
    issues = [_issue(1542), _issue(998, labels=("ready-for-agent", "claimed:mac-mini")), _issue(5)]
    assert sorted(te.shipped_tickets(issues, facts)) == [(998, 1528), (1542, 1558)]


def test_a_ticket_a_person_reopened_after_the_merge_is_left_open():
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"))
    assert te.shipped_tickets([_issue(1542, closed_at="2026-12-08T09:00:00Z")], facts) == []


def test_a_ticket_reopened_before_the_rebuild_merged_is_closed():
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"))
    assert te.shipped_tickets([_issue(1542, closed_at="2026-12-01T09:00:00Z")], facts) == [(1542, 1558)]


@pytest.mark.parametrize("label", ["held", "pinned", "regression"])
def test_held_pinned_or_regressed_tickets_are_left_to_a_person(label):
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"))
    assert te.shipped_tickets([_issue(1542, labels=("ready-for-agent", label))], facts) == []


def test_no_facts_means_nothing_is_closed():
    assert te.shipped_tickets([_issue(1542)], None) == []


def test_gather_reads_merge_times_and_names_the_repo(monkeypatch):
    seen = []

    def sh(args, cwd=None):
        seen.append(args)
        return "[]"
    monkeypatch.setattr(te, "_sh", sh)
    facts = te.gather(REPO, None)
    assert facts["repo"] == REPO
    merged_call = next(a for a in seen if "merged" in a)
    assert "mergedAt" in merged_call[merged_call.index("--json") + 1]
    assert len(seen) == 2                     # still two calls: no new polling


def test_the_issue_list_keeps_when_a_ticket_was_last_closed():
    out = gh_etag_cache._remap_issue({"number": 3, "title": "x", "labels": [], "closed_at": "2026-12-08T09:00:00Z"})
    assert out["closedAt"] == "2026-12-08T09:00:00Z"


# ── the scan closes them, using the facts pickup already gathered ──

class _Gh:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, args, **kw):
        self.calls.append(args)
        return SimpleNamespace(returncode=1 if self.fail else 0, stdout="", stderr="boom" if self.fail else "")


@pytest.fixture
def scanned(monkeypatch):
    facts = _facts(_merged(1558, "pipeline/g-eskayo/marvin#1542"))
    issues = [_issue(1542, labels=("ready-for-agent", "claimed:mac-mini")), _issue(7)]
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: facts)
    monkeypatch.setattr(tp, "_score_ready", lambda *a, **k: None)
    tp._LAST_FACTS.clear()
    ready = tp._unclaimed_ready_tickets(repo=REPO, issues=issues)
    return ready


def test_pickup_never_dispatches_a_shipped_ticket(scanned):
    assert [t["number"] for t in scanned] == [7]


def test_the_scan_closes_a_shipped_ticket_with_the_pr_named_and_drops_its_claim(scanned):
    gh = _Gh()
    assert tp._close_shipped(REPO, run=gh) == [1542]
    close = next(c for c in gh.calls if c[:3] == ["gh", "issue", "close"])
    assert "1542" in close and "completed" in close and any("#1558" in a for a in close)
    edit = next(c for c in gh.calls if c[:3] == ["gh", "issue", "edit"])
    assert "claimed:mac-mini" in edit[edit.index("--remove-label") + 1]


def test_a_failed_close_is_tried_again_next_scan_not_reported_closed(scanned):
    assert tp._close_shipped(REPO, run=_Gh(fail=True)) == []


def test_without_facts_from_this_scan_the_closer_does_nothing():
    tp._LAST_FACTS.clear()
    gh = _Gh()
    assert tp._close_shipped(REPO, run=gh) == [] and gh.calls == []


def test_a_read_only_caller_of_the_ready_list_never_closes_anything(scanned, monkeypatch):
    # rework_status and ticket_queue read the ready list for display: selecting must not close tickets by itself
    calls = []
    monkeypatch.setattr(tp.subprocess, "run", lambda *a, **k: calls.append(a) or SimpleNamespace(returncode=0, stdout="", stderr=""))
    tp._unclaimed_ready_tickets(repo=REPO, issues=[_issue(1542), _issue(7)])
    assert not any("close" in (a[0] if a else []) for a in calls)
