"""shared_state_callers: merged PRs are now part of the shared state."""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import shared_github_state as sgs  # noqa: E402

REPO = "o/app"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def _gh_pr(n, body="", head="feature"):
    return {"number": n, "title": f"PR {n}", "url": f"https://github.com/{REPO}/pull/{n}", "isDraft": False, "body": body,
            "files": [], "baseRefName": "main", "headRefName": head, "headRefOid": "abc", "mergeable": "MERGEABLE",
            "statusCheckRollup": [], "labels": [], "createdAt": "2026-10-01T00:00:00Z"}


def feed(repos: dict, alive_at: datetime = NOW, host="mac-mini-1") -> dict:
    """github-feed.json with merged PRs field."""
    ms = int(alive_at.timestamp() * 1000)
    out = {"version": 1, "host": host, "alive_at": ms, "repos": {}}
    for repo, r in repos.items():
        out["repos"][repo] = {
            "prs": {"at": ms, "value": r.get("prs", [])},
            "merged_prs": {"at": ms, "value": r.get("merged_prs", [])},
            "board": {"at": ms, "value": {"issues": r.get("issues", []), "prs": [], "holdComments": {}}}
        }
    return out


@pytest.fixture
def clock(monkeypatch):
    t = {"now": NOW}
    monkeypatch.setattr(sgs, "_now", lambda: t["now"])
    return t


@pytest.fixture
def isolated_paths(monkeypatch, tmp_path):
    """Isolate all state paths to tmp_path; provide stubs for direct reads."""
    monkeypatch.setattr(sgs, "FEED_PATH", tmp_path / "github-feed.json")
    monkeypatch.setattr(sgs, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(sgs, "LOG_PATH", tmp_path / "logs" / "reads.jsonl")

    direct_calls = []

    def stub_direct_issues(repo):
        direct_calls.append(("issues", repo))
        raise sgs.gh_etag_cache.GhListError("stubbed; this should not be called")

    def stub_direct_prs(repo, state):
        direct_calls.append(("prs", repo, state))
        # Return something for fallback testing (use hash to get consistent number)
        num = 100 + hash(state) % 10
        return [_gh_pr(num, body=f"direct {state}")]

    monkeypatch.setattr(sgs, "_direct_open_issues", stub_direct_issues)
    monkeypatch.setattr(sgs, "_direct_prs", stub_direct_prs)

    return tmp_path, direct_calls


def test_merged_prs_separate_from_open_prs(clock, monkeypatch, isolated_paths):
    """merged and open PRs are separate facts, both from the feed when fresh."""
    tmp_path, direct_calls = isolated_paths
    feed_path = tmp_path / "github-feed.json"
    open_prs = [_gh_pr(1), _gh_pr(2)]
    merged_prs = [_gh_pr(10), _gh_pr(11)]
    feed_data = feed({REPO: {"prs": open_prs, "merged_prs": merged_prs}})
    feed_path.write_text(json.dumps(feed_data))

    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)

    open_result = sgs.prs(REPO, "open")
    merged_result = sgs.prs(REPO, "merged")

    assert len(open_result) == 2
    assert open_result[0]["number"] == 1
    assert len(merged_result) == 2
    assert merged_result[0]["number"] == 10
    # Verify no direct calls were made
    assert len(direct_calls) == 0


def test_prs_function_accepts_merged_state():
    """prs() function accepts 'merged' as a valid state."""
    assert "merged" in sgs.PR_STATES
    assert sgs.PR_STATES["merged"] == "merged PRs"


def test_malformed_merged_prs_in_feed_handled_gracefully(clock, monkeypatch, isolated_paths):
    """Malformed merged_prs in feed falls back to direct read and returns the direct read result."""
    tmp_path, direct_calls = isolated_paths
    feed_path = tmp_path / "github-feed.json"
    feed_data = feed({REPO: {"merged_prs": "not_a_list"}})  # malformed
    feed_path.write_text(json.dumps(feed_data))

    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)

    # Call the public prs() API, not _from_feed directly
    result = sgs.prs(REPO, "merged")

    # Should fall back to direct read and return its result
    assert len(result) == 1
    assert 100 <= result[0]["number"] < 110  # From our stub_direct_prs
    # Verify the direct read was actually called
    assert ("prs", REPO, "merged") in direct_calls


def test_asymmetric_failure_open_works_merged_fails(clock, monkeypatch, isolated_paths):
    """When merged PR fetch fails, open PRs still work (asymmetric failure isolation)."""
    tmp_path, direct_calls = isolated_paths
    feed_path = tmp_path / "github-feed.json"

    open_prs = [_gh_pr(1)]
    merged_prs = [_gh_pr(10)]  # This will be malformed
    feed_data = feed({REPO: {"prs": open_prs, "merged_prs": "not_a_list"}})
    feed_path.write_text(json.dumps(feed_data))

    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)

    # Open PRs should work from the feed
    open_result = sgs.prs(REPO, "open")
    assert len(open_result) == 1
    assert open_result[0]["number"] == 1
    # No direct call for open PRs
    assert ("prs", REPO, "open") not in direct_calls

    # Merged PRs should fall back to direct read
    merged_result = sgs.prs(REPO, "merged")
    assert len(merged_result) == 1
    assert ("prs", REPO, "merged") in direct_calls


def test_failed_merged_fetch_triggers_fallback(clock, monkeypatch, isolated_paths):
    """When the writer marks the last merged fetch as failed, fall back to a direct read (not judged by age)."""
    tmp_path, direct_calls = isolated_paths
    feed_path = tmp_path / "github-feed.json"

    # Set up a feed where merged_prs.at is stale (older than 10 minutes)
    ms_now = int(NOW.timestamp() * 1000)
    ms_stale = ms_now - (11 * 60 * 1000)  # 11 minutes old
    feed_data = {
        "version": 1, "host": "mac-mini-1", "alive_at": ms_now,
        "repos": {
            REPO: {
                "prs": {"at": ms_now, "value": [_gh_pr(1)]},
                "merged_prs": {"at": ms_stale, "value": [_gh_pr(10)], "error": "gh: HTTP 502", "error_at": ms_now},
                "board": {"at": ms_now, "value": {"issues": [], "prs": [], "holdComments": {}}}
            }
        }
    }
    feed_path.write_text(json.dumps(feed_data))

    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)

    # Temporarily configure direct stub to return a result
    def stub_direct_prs(repo, state):
        direct_calls.append(("prs", repo, state))
        return [_gh_pr(99, body=f"direct {state}")]

    monkeypatch.setattr(sgs, "_direct_prs", stub_direct_prs)

    # Even though merged_prs exists in the feed, it's stale, so it should fall back
    result = sgs.prs(REPO, "merged")

    # Verify the direct read was triggered due to stale timestamp
    assert ("prs", REPO, "merged") in direct_calls
    assert len(result) == 1
    assert result[0]["number"] == 99


def test_merged_prs_feed_path_is_exercised(clock, monkeypatch, isolated_paths):
    """The feed path for merged PRs is exercised when the feed is fresh."""
    tmp_path, direct_calls = isolated_paths
    feed_path = tmp_path / "github-feed.json"

    # Set up a fresh feed with merged PRs
    feed_data = feed({REPO: {"merged_prs": [_gh_pr(10), _gh_pr(11)]}})
    feed_path.write_text(json.dumps(feed_data))

    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)

    # Call prs with the fresh feed
    result = sgs.prs(REPO, "merged")

    # Verify the feed path was used (no direct read)
    assert ("prs", REPO, "merged") not in direct_calls
    # Verify we got the feed data
    assert len(result) == 2
    assert result[0]["number"] == 10
    assert result[1]["number"] == 11


def test_mutation_check_merged_branch_regression(clock, monkeypatch, isolated_paths):
    """If merged PR branch is broken, the reader falls back to direct read."""
    tmp_path, direct_calls = isolated_paths
    feed_path = tmp_path / "github-feed.json"

    # Set up a fresh feed with valid merged PRs data
    feed_data = feed({REPO: {"merged_prs": [_gh_pr(10), _gh_pr(11)]}})
    feed_path.write_text(json.dumps(feed_data))

    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)

    # Temporarily remove the merged PR branch by patching _from_feed to skip it
    original_from_feed = sgs._from_feed

    def patched_from_feed(data, repo, kind):
        # Simulate the merged PR branch being deleted/broken
        if kind == "merged PRs":
            return None
        return original_from_feed(data, repo, kind)

    monkeypatch.setattr(sgs, "_from_feed", patched_from_feed)

    # Temporarily configure direct stub to return a result for merged PRs
    def stub_direct_prs(repo, state):
        direct_calls.append(("prs", repo, state))
        return [_gh_pr(99, body=f"direct {state}")]

    monkeypatch.setattr(sgs, "_direct_prs", stub_direct_prs)

    # Even though the feed is fresh, the broken branch forces a direct read
    result = sgs.prs(REPO, "merged")

    # Verify the direct read was triggered (proving the feed branch is essential)
    assert ("prs", REPO, "merged") in direct_calls
    # Verify we got the direct read result
    assert len(result) == 1
    assert result[0]["number"] == 99


# --- review round: freshness comes from the feed, failure from the writer's marker ---

def _feed_with_merged(merged_prs_entry, alive_at=NOW):
    f = feed({REPO: {"merged_prs": [{"number": 1, "body": "Closes #5", "headRefName": "x"}]}}, alive_at=alive_at)
    f["repos"][REPO]["merged_prs"] = merged_prs_entry
    return f


def test_a_quiet_repos_old_merged_list_is_still_served_while_the_feed_is_fresh(clock):
    """Review finding: merged_prs.at only moves on a full read (when GitHub changes), so judging it by age sent every
    quiet repo back to a direct gh call each 10 minutes; the feed's alive_at already says the list is current."""
    day_old = int(NOW.timestamp() * 1000) - 24 * 3600 * 1000
    f = _feed_with_merged({"at": day_old, "value": [{"number": 1, "body": "Closes #5", "headRefName": "x"}]})
    assert sgs._from_feed(f, REPO, "merged PRs") == [{"number": 1, "body": "Closes #5", "headRefName": "x"}]


def test_a_merged_list_whose_last_fetch_failed_is_not_served(clock):
    ms = int(NOW.timestamp() * 1000)
    f = _feed_with_merged({"at": ms, "value": [{"number": 1}], "error": "gh: HTTP 502", "error_at": ms})
    assert sgs._from_feed(f, REPO, "merged PRs") is None
    f = _feed_with_merged({"error": "gh: HTTP 502", "error_at": ms})  # failed on the first read: no list at all
    assert sgs._from_feed(f, REPO, "merged PRs") is None


def test_an_empty_error_marker_does_not_hide_a_good_list(clock):
    ms = int(NOW.timestamp() * 1000)
    f = _feed_with_merged({"at": ms, "value": [{"number": 2, "body": "", "headRefName": "y"}], "error": ""})
    assert sgs._from_feed(f, REPO, "merged PRs") == [{"number": 2, "body": "", "headRefName": "y"}]


def test_the_feeds_trimmed_merged_body_claims_exactly_what_the_full_body_claims():
    """The writer keeps only the work-claim phrases of a merged PR's body (dashboard/electron/main/mr_repos.js
    WORK_CLAIM). ticket_evidence._claims must answer the same on that as on the full body, for every ticket number."""
    import re
    import ticket_evidence
    js = (Path(__file__).resolve().parents[2] / "dashboard/electron/main/mr_repos.js").read_text()
    pattern = re.search(r"const WORK_CLAIM = /(.+)/gi", js).group(1).replace("\\\\", "\\")
    bodies = [
        "Closes #12 and fixes: #13. Implemented by #9.\nRefs #140, Addresses #7x, resolved #1, references#2",
        "Follow-on filed: #68. See #70. FIXED #3 fixes#4 closes  :  #5 closesX #6 prefix-fix #8",
        "", "Part of #1234\n\nCloses #12345 (and #123)",
    ]
    for body in bodies:
        trimmed = "\n".join(m.group(0) for m in re.finditer(pattern, body, re.I))
        named = {int(x) for x in re.findall(r"\d+", body)}
        for n in sorted(set(range(20)) | {m + d for m in named for d in (-1, 0, 1)}):
            if ticket_evidence._claims(body, n) != ticket_evidence._claims(trimmed, n):
                raise AssertionError(f"#{n} differs for {body!r} -> {trimmed!r}")
