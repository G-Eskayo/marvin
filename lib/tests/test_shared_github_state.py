"""shared_github_state (marvin#1499): merged PRs now come from the feed."""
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
    """Isolate all state paths to tmp_path; stub direct reads to prevent real GitHub calls."""
    monkeypatch.setattr(sgs, "FEED_PATH", tmp_path / "github-feed.json")
    monkeypatch.setattr(sgs, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(sgs, "LOG_PATH", tmp_path / "logs" / "reads.jsonl")

    direct_reads = []

    def stub_direct_issues(repo):
        direct_reads.append(("issues", repo))
        raise sgs.gh_etag_cache.GhListError("stubbed; this should not be called")

    def stub_direct_prs(repo, state):
        direct_reads.append(("prs", repo, state))
        raise sgs.gh_etag_cache.GhListError("stubbed; this should not be called")

    monkeypatch.setattr(sgs, "_direct_open_issues", stub_direct_issues)
    monkeypatch.setattr(sgs, "_direct_prs", stub_direct_prs)

    return tmp_path, direct_reads


def test_feed_kinds_includes_merged_prs():
    """FEED_KINDS now includes merged PRs as a third kind."""
    assert "merged PRs" in sgs.FEED_KINDS
    assert len(sgs.FEED_KINDS) == 3
    assert sgs.FEED_KINDS == ("open issues", "open PRs", "merged PRs")


def test_pr_states_mapping():
    """PR_STATES maps open and merged correctly."""
    assert sgs.PR_STATES["open"] == "open PRs"
    assert sgs.PR_STATES["merged"] == "merged PRs"


def test_merged_prs_now_come_from_the_feed_when_fresh(clock, monkeypatch, isolated_paths):
    """merged PRs are read from the feed when it's fresh."""
    tmp_path, direct_reads = isolated_paths
    feed_path = tmp_path / "github-feed.json"
    merged_prs_data = [_gh_pr(10), _gh_pr(11)]
    feed_data = feed({REPO: {"merged_prs": merged_prs_data}})
    feed_path.write_text(json.dumps(feed_data))

    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)

    result = sgs.prs(REPO, "merged")
    assert len(result) == 2
    assert result[0]["number"] == 10
    assert result[1]["number"] == 11
    # Verify no direct read was made
    assert len(direct_reads) == 0


def test_fallback_tolerance_includes_merged_prs():
    """Fallback tolerance is configured for merged PRs (10 min)."""
    assert "merged PRs" in sgs.FALLBACK_TOLERANCE_S
    assert sgs.FALLBACK_TOLERANCE_S["merged PRs"] == 10 * 60


def test_merged_prs_malformed_in_feed_returns_none_from_from_feed(clock, monkeypatch, isolated_paths):
    """Malformed merged_prs in feed returns None from _from_feed, triggering fallback."""
    tmp_path, _ = isolated_paths
    feed_data = feed({REPO: {"merged_prs": "not_a_list"}})  # malformed
    result = sgs._from_feed(feed_data, REPO, "merged PRs")
    assert result is None


def test_failed_merged_fetch_returns_none(clock, monkeypatch, isolated_paths):
    """A merged list whose last fetch failed (the writer's error marker) returns None, triggering fallback."""
    # Set up a feed where merged_prs.at is older than the tolerance window (10 min)
    ms_now = int(NOW.timestamp() * 1000)
    ms_stale = ms_now - (11 * 60 * 1000)  # 11 minutes old, older than tolerance
    feed_data = {
        "version": 1, "host": "mac-mini-1", "alive_at": ms_now,
        "repos": {
            REPO: {
                "prs": {"at": ms_now, "value": [_gh_pr(1)]},
                "merged_prs": {"at": ms_stale, "value": [_gh_pr(10), _gh_pr(11)], "error": "gh: HTTP 502", "error_at": ms_now},
                "board": {"at": ms_now, "value": {"issues": [], "prs": [], "holdComments": {}}}
            }
        }
    }
    result = sgs._from_feed(feed_data, REPO, "merged PRs")
    # Should return None because the timestamp is stale, forcing a fallback
    assert result is None


def test_merged_prs_fresh_per_entry_timestamp_returns_data(clock, monkeypatch, isolated_paths):
    """Fresh merged_prs.at (within tolerance) returns data from _from_feed."""
    ms_now = int(NOW.timestamp() * 1000)
    ms_recent = ms_now - (5 * 60 * 1000)  # 5 minutes old, within 10-minute tolerance
    feed_data = {
        "version": 1, "host": "mac-mini-1", "alive_at": ms_now,
        "repos": {
            REPO: {
                "prs": {"at": ms_now, "value": [_gh_pr(1)]},
                "merged_prs": {"at": ms_recent, "value": [_gh_pr(10), _gh_pr(11)]},  # Fresh!
                "board": {"at": ms_now, "value": {"issues": [], "prs": [], "holdComments": {}}}
            }
        }
    }
    result = sgs._from_feed(feed_data, REPO, "merged PRs")
    # Should return the data because the timestamp is within tolerance
    assert result is not None
    assert len(result) == 2
    assert result[0]["number"] == 10


# --- review round: the module's other edges (nothing here reads GitHub, ssh or the real ~/.claude) ---

def test_the_peer_feed_comes_from_the_first_desktops_tailscale_name(monkeypatch):
    asked = []
    monkeypatch.setattr(sgs.brief_fallback, "read_remote", lambda path, host: asked.append(host) or "{}")
    monkeypatch.setattr(sgs, "_registry", lambda: {"box": {"kind": "linux", "tailscale_hostname": "box"},
                                                   "mini": {"kind": "desktop", "tailscale_hostname": "mini-ts"}})
    assert sgs._real_peer_feed_text() == "{}" and asked == ["mini-ts"]
    monkeypatch.setattr(sgs, "_registry", lambda: {"mini": {"kind": "desktop"}})
    assert sgs._real_peer_feed_text() is None
    monkeypatch.setattr(sgs, "_registry", lambda: {"box": {"kind": "linux", "tailscale_hostname": "box"}})
    assert sgs._real_peer_feed_text() is None and asked == ["mini-ts"]


class _R:
    def __init__(self, rc=0, out="[]", err=None):
        self.returncode, self.stdout, self.stderr = rc, out, err


def test_a_failed_direct_pr_read_says_gh_last_line_or_its_exit_code(monkeypatch):
    import gh_env
    monkeypatch.setattr(gh_env, "run", lambda cmd, check: _R(1, "", "warning: x\nHTTP 502: Bad Gateway\n"))
    with pytest.raises(sgs.gh_etag_cache.GhListError, match="failed: HTTP 502: Bad Gateway$"):
        sgs._real_direct_prs(REPO, "merged")
    monkeypatch.setattr(gh_env, "run", lambda cmd, check: _R(4, "", None))
    with pytest.raises(sgs.gh_etag_cache.GhListError, match="failed: exit 4$"):
        sgs._real_direct_prs(REPO, "merged")
    monkeypatch.setattr(gh_env, "run", lambda cmd, check: _R(0, '{"not": "a list"}'))
    with pytest.raises(sgs.gh_etag_cache.GhListError, match="expected a list, got dict"):
        sgs._real_direct_prs(REPO, "open")
    seen = []
    monkeypatch.setattr(gh_env, "run", lambda cmd, check: seen.append(cmd) or _R(0, '[{"number": 3}]'))
    assert sgs._real_direct_prs(REPO, "merged") == [{"number": 3}]
    assert seen[0][-1] == "number,body,headRefName" and "merged" in seen[0]


def test_the_feed_is_reparsed_when_the_file_changes(tmp_path):
    p = tmp_path / "feed.json"
    p.write_text(json.dumps({"repos": {"a": {}}}))
    assert sgs._load_feed(p) == {"repos": {"a": {}}}
    p.write_text(json.dumps({"repos": {"a": {}, "bb": {}}}))
    assert sgs._load_feed(p) == {"repos": {"a": {}, "bb": {}}}
    p.write_text("[1]")
    assert sgs._load_feed(p) is None


def test_open_prs_with_no_body_or_branch_read_as_empty_strings():
    f = feed({REPO: {"prs": [{"number": 1, "body": None, "headRefName": None}]}})
    assert sgs._from_feed(f, REPO, "open PRs") == [{"number": 1, "body": "", "headRefName": ""}]


def test_records_are_one_file_per_key_and_only_items_or_an_error_count(isolated_paths, clock):
    a, b = sgs._record_path("open PRs|o/a"), sgs._record_path("open PRs|o/b")
    assert a != b and len(a.stem) == 20 and a.parent == sgs.STATE_DIR
    sgs._write_record("open PRs|o/a", 60, items=[{"number": 1}])
    assert sgs._read_record("open PRs|o/a")["items"] == [{"number": 1}]
    sgs._write_record("open PRs|o/a", 60, something="else")
    assert sgs._read_record("open PRs|o/a") is None
    sgs._write_record("open PRs|o/a", 60, error={"message": "x"})
    assert sgs._read_record("open PRs|o/a")["error"] == {"message": "x"}


def test_a_lock_held_past_the_wait_is_an_error_not_a_second_reader(isolated_paths, monkeypatch):
    import fcntl
    monkeypatch.setattr(sgs, "LOCK_WAIT_S", 0.2)
    path = sgs.STATE_DIR / f"{sgs._slug('k')}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as holder:
        fcntl.flock(holder, fcntl.LOCK_EX)
        with pytest.raises(sgs.SharedStateError, match="over 0.2s"):
            with sgs._locked("k"):
                pass
    with sgs._locked("k"):
        pass  # free again: no error


def test_a_repo_missing_from_a_fresh_feed_is_read_directly_not_from_the_peer(isolated_paths, clock, monkeypatch):
    """The feed is fresh, so the peer's copy would be no newer: go straight to one direct read."""
    sgs.FEED_PATH.write_text(json.dumps(feed({"other/repo": {}})))
    sgs._parsed.clear()
    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: False)
    peer = []
    monkeypatch.setattr(sgs, "_from_peer", lambda repo, kind: peer.append(repo) or ([{"number": 7}], ""))
    monkeypatch.setattr(sgs, "_direct_prs", lambda repo, state: [{"number": 8, "body": "", "headRefName": ""}])
    assert sgs.prs(REPO, "merged") == [{"number": 8, "body": "", "headRefName": ""}] and peer == []


def test_a_lock_freed_within_the_wait_is_taken(isolated_paths, monkeypatch):
    import fcntl
    import threading
    monkeypatch.setattr(sgs, "LOCK_WAIT_S", 5)
    path = sgs.STATE_DIR / f"{sgs._slug('k2')}.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    holder = open(path, "a")
    fcntl.flock(holder, fcntl.LOCK_EX)
    t = threading.Timer(0.2, lambda: (fcntl.flock(holder, fcntl.LOCK_UN), holder.close()))
    t.start()
    try:
        with sgs._locked("k2"):
            got_it = True
    finally:
        t.join()
    assert got_it


def test_a_failed_direct_read_is_logged_as_not_ok_and_recorded(isolated_paths, clock, monkeypatch):
    monkeypatch.setattr(sgs, "_this_mac_is_producer", lambda: True)
    with pytest.raises(sgs.SharedStateError, match="stubbed"):
        sgs.prs(REPO, "merged")
    lines = [json.loads(x) for x in sgs.LOG_PATH.read_text().splitlines()]
    assert lines[-1]["ok"] is False and lines[-1]["list"] == "merged PRs" and "stubbed" in lines[-1]["error"]
    with pytest.raises(sgs.SharedStateError, match="stubbed"):  # the recorded failure answers the next caller
        sgs.prs(REPO, "merged")
