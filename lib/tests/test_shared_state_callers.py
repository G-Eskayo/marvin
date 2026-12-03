"""marvin#1499: the ticket queue and the rework checker answer from the shared GitHub state, and their answers are the
same as a direct read gives (fixture comparison); an unreadable state reads as unknown; the calls drop (measured the way
gh-calls.jsonl counts them, through github_usage.summarize_recent)."""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gh_env  # noqa: E402
import gh_etag_cache  # noqa: E402
import rework_status as rs  # noqa: E402
import shared_github_state as sgs  # noqa: E402
import ticket_evidence  # noqa: E402
import ticket_pipeline as tp  # noqa: E402
import ticket_queue as tq  # noqa: E402

REPO = "o/app"   # not marvin itself: its evidence check would `git fetch` the real ~/.agents clone

# One canonical set of tickets and PRs. Each source below is derived from it in that source's own shape.
TICKETS = [
    # number, title, labels, body, state, created
    (1, "Ready p1", ["ready-for-agent", "priority:p1"], "", "OPEN", "2026-10-01T00:00:00Z"),
    (2, "Ready bug", ["ready-for-agent", "bug"], "", "OPEN", "2026-10-02T00:00:00Z"),
    (3, "Blocked", ["ready-for-agent"], "Blocked by #4", "OPEN", "2026-10-03T00:00:00Z"),
    (4, "Ready p0", ["ready-for-agent", "priority:p0"], "", "OPEN", "2026-10-04T00:00:00Z"),
    (5, "Claimed", ["ready-for-agent", "claimed:mac-mini"], "", "OPEN", "2026-10-05T00:00:00Z"),
    (6, "Held", ["ready-for-agent", "held"], "", "OPEN", "2026-10-06T00:00:00Z"),
    (7, "Sent back, ready", ["ready-for-agent", "needs-reengagement"], "", "OPEN", "2026-10-07T00:00:00Z"),
    (8, "Sent back, parked", ["needs-reengagement"], "", "OPEN", "2026-10-08T00:00:00Z"),
    (9, "Has an open PR", ["ready-for-agent"], "", "OPEN", "2026-10-09T00:00:00Z"),
    (10, "Merged PR claims it", ["ready-for-agent"], "", "OPEN", "2026-10-10T00:00:00Z"),
    (11, "Research", ["ready-for-agent", "research"], "", "OPEN", "2026-10-11T00:00:00Z"),
    (12, "Closed but still labelled", ["ready-for-agent"], "", "CLOSED", "2026-09-01T00:00:00Z"),
    (14, "Sent back, blocked", ["ready-for-agent", "needs-reengagement"], "## Blocked by\n- #1\n", "OPEN", "2026-10-14T00:00:00Z"),
]
OPEN_PRS = [{"number": 20, "body": "Closes #9", "headRefName": "pipeline/o/app#9"},
            {"number": 21, "body": "Rework", "headRefName": "pipeline/o/app#7"}]   # a sent-back ticket's own PR
MERGED_PRS = [{"number": 30, "body": "Fixes #10", "headRefName": "feature/x"}]


def rest_page():
    """GET repos/{repo}/issues as REST gives it: snake_case dates, a PR mixed in, open tickets only."""
    out = [{"number": n, "title": t, "labels": [{"id": 1, "name": l, "color": "fff"} for l in ls], "body": b,
            "state": "open", "created_at": c, "updated_at": "2026-10-20T00:00:00Z"}
           for n, t, ls, b, st, c in TICKETS if st == "OPEN"]
    out.append({"number": 13, "title": "a PR", "labels": [], "body": "", "pull_request": {"url": "x"},
                "created_at": "2026-10-13T00:00:00Z", "updated_at": "2026-10-20T00:00:00Z"})
    return sorted(out, key=lambda i: i["created_at"], reverse=True)


def gh_cli_board_issues():
    """The board's issue lists as `gh issue list --json ...` gives them: open AND recently closed, newest first."""
    return sorted([{"number": n, "title": t, "state": st, "stateReason": None,
                    "labels": [{"id": "x", "name": l, "description": "", "color": "fff"} for l in ls], "body": b,
                    "url": "u", "createdAt": c, "updatedAt": "2026-10-20T00:00:00Z", "closedAt": None}
                   for n, t, ls, b, st, c in TICKETS], key=lambda i: i["createdAt"], reverse=True)


def gh_cli_full_prs():
    return [{**p, "title": "t", "url": "u", "isDraft": False, "files": [], "baseRefName": "main", "headRefOid": "a",
             "mergeable": "MERGEABLE", "statusCheckRollup": [], "labels": [], "createdAt": "2026-10-01T00:00:00Z"}
            for p in OPEN_PRS]


def write_fresh_feed(now=None):
    ms = int((now or datetime.now(timezone.utc)).timestamp() * 1000)
    data = {"version": 1, "host": "mac-mini-1", "alive_at": ms,
            "repos": {REPO: {"prs": {"at": ms, "value": gh_cli_full_prs()},
                             "board": {"at": ms, "value": {"issues": gh_cli_board_issues(), "prs": [], "holdComments": {}}}}}}
    Path(sgs.FEED_PATH).parent.mkdir(parents=True, exist_ok=True)
    Path(sgs.FEED_PATH).write_text(json.dumps(data))


@pytest.fixture
def github(monkeypatch):
    """A fake GitHub behind every direct path (part 2's ETag pages, ticket_evidence's gh, the shared state's gh) that
    counts what it was asked."""
    calls = []

    def conditional_get(rest_path, transform=None):
        calls.append(("issues", rest_path))
        page = rest_page()
        return (transform(page) if transform else page), ""

    def prs_for(cmd):
        state = cmd[cmd.index("--state") + 1]
        calls.append((f"prs:{state}", cmd))
        return json.dumps(OPEN_PRS if state == "open" else MERGED_PRS)

    def sh(args, cwd=None):
        if args[:3] == ["gh", "pr", "list"]:
            return prs_for(args)
        raise AssertionError(f"unexpected command {args}")

    def run(cmd, check=True, **kw):
        if cmd[:3] == ["gh", "pr", "list"]:
            return subprocess.CompletedProcess(cmd, 0, prs_for(cmd), "")
        raise AssertionError(f"unexpected gh {cmd}")

    monkeypatch.setattr(gh_etag_cache, "conditional_get", conditional_get)
    monkeypatch.setattr(ticket_evidence, "_sh", sh)
    monkeypatch.setattr(gh_env, "run", run)
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo, list_prs=None: ticket_evidence.gather(repo, None, list_prs=list_prs))
    monkeypatch.setattr(tp, "_due_for", lambda repo: None)
    monkeypatch.setattr(tp, "_attempts", lambda repo, n: 0)
    return calls


def direct_queue():
    """The scanner's own path, untouched by this ticket: every list read straight from GitHub."""
    return tq.build_queue([REPO], ready=lambda r: tp._unclaimed_ready_tickets(r), machines=lambda r: [])


# --- fixture comparison: the same answers from shared state as from a direct read ---

def test_the_queue_from_the_shared_feed_is_the_scanners_own_order(github):
    expected = direct_queue()
    assert [r["number"] for r in expected] == [4, 1, 2, 7, 11]  # the fixture is doing real work: tiers, bugs, blockers, claims, holds, evidence skips
    del github[:]
    write_fresh_feed()
    got = tq.current_queue(repos=[REPO])
    assert github == [("prs:merged", github[0][1])]  # merged PRs aren't in the feed: the one direct read left
    assert [{**r, "machines": []} for r in got] == expected


def test_the_queue_with_no_shared_state_is_the_same_too(github):
    expected = direct_queue()
    got = tq.current_queue(repos=[REPO])   # no feed: the one-read fallback
    assert [{**r, "machines": []} for r in got] == expected


def test_the_rework_list_from_the_shared_feed_matches_a_direct_read(github):
    from_direct = rs.collect(repos=[REPO])   # no feed: every list read from GitHub
    assert set(from_direct) == {f"{REPO}#7", f"{REPO}#8", f"{REPO}#14"}
    write_fresh_feed()
    for p in Path(sgs.STATE_DIR).glob("*.json"):   # forget the write-back: the feed alone must answer
        p.unlink()
    del github[:]
    from_feed = rs.collect(repos=[REPO])
    assert from_feed == from_direct
    assert [c[0] for c in github] == ["prs:merged"]
    assert from_feed[f"{REPO}#7"]["state"] == "queued" and from_feed[f"{REPO}#14"]["state"] == "blocked"


def test_rework_and_queue_reading_together_share_one_read_of_each_list(github):
    tq.current_queue(repos=[REPO])
    rs.collect(repos=[REPO])
    tq.current_queue(repos=[REPO])
    assert sorted(c[0] for c in github) == ["issues", "prs:merged", "prs:open"]


# --- unreadable is unknown, never "no tickets" ---

def test_an_unreadable_repo_is_named_in_the_queue_output_not_silently_empty(monkeypatch):
    # No feed and the conftest gh refuses everything: the queue can't be read.
    monkeypatch.setattr(sgs, "_direct_open_issues", lambda repo: (_ for _ in ()).throw(gh_etag_cache.GhListError("HTTP 502", 1, "HTTP 502")))
    monkeypatch.setattr("running_tickets.current", lambda *a, **k: [])
    out = tq.current(repos=[REPO])
    assert out["queue"] == []
    assert REPO in out["unreadable"] and "502" in out["unreadable"][REPO]


def test_the_cli_fails_loudly_when_no_repo_could_be_read(monkeypatch, capsys):
    monkeypatch.setattr(sgs, "_direct_open_issues", lambda repo: (_ for _ in ()).throw(gh_etag_cache.GhListError("HTTP 502", 1, "HTTP 502")))
    monkeypatch.setattr("running_tickets.current", lambda *a, **k: [])
    monkeypatch.setattr(tq, "_repos", lambda: [REPO])
    with pytest.raises(SystemExit) as e:
        tq.main()
    # A message exit (status 1, text on stderr): the dashboard then says "Could not read the ticket queue", never "nothing next".
    assert isinstance(e.value.code, str) and "couldn't read" in e.value.code and "502" in e.value.code
    assert capsys.readouterr().out == ""   # no JSON that could be taken for an empty queue


def test_the_cli_still_prints_the_readable_part_when_one_repo_fails(monkeypatch, capsys, github):
    def issues(repo):
        if repo == "o/bad":
            raise gh_etag_cache.GhListError("HTTP 502", 1, "HTTP 502")
        return sgs._real_direct_open_issues(repo)
    monkeypatch.setattr(sgs, "_direct_open_issues", issues)
    monkeypatch.setattr("running_tickets.current", lambda *a, **k: [])
    monkeypatch.setattr(tq, "_repos", lambda: [REPO, "o/bad"])
    tq.main()
    out = json.loads(capsys.readouterr().out)
    assert [r["number"] for r in out["queue"]] == [4, 1, 2, 7, 11]
    assert list(out["unreadable"]) == ["o/bad"]


def test_rework_skips_an_unreadable_repo_and_keeps_the_others(monkeypatch, github):
    real = sgs._real_direct_open_issues

    def issues(repo):
        if repo == "o/bad":
            raise gh_etag_cache.GhListError("HTTP 502", 1, "HTTP 502")
        return real(repo)
    monkeypatch.setattr(sgs, "_direct_open_issues", issues)
    out = rs.collect(repos=[REPO, "o/bad"])
    assert set(out) == {f"{REPO}#7", f"{REPO}#8", f"{REPO}#14"}


def test_rework_cli_fails_loudly_when_nothing_could_be_read(monkeypatch):
    monkeypatch.setattr(sgs, "_direct_open_issues", lambda repo: (_ for _ in ()).throw(gh_etag_cache.GhListError("HTTP 502", 1, "HTTP 502")))
    monkeypatch.setattr(sys, "argv", ["rework_status.py", "report"])
    monkeypatch.setattr(rs, "_repos", lambda: [REPO])
    with pytest.raises(SystemExit) as e:
        rs.main()
    assert e.value.code not in (0, None)


def test_the_running_list_reads_titles_from_the_shared_state(github):
    write_fresh_feed()
    out = tq.running_tickets([{"repo": REPO, "number": 4, "machine": "m"}], tq._fetch_open)
    assert out[0]["title"] == "Ready p0" and github == []


def test_the_scan_itself_still_reads_github_directly(github):
    # Dispatch is the authority: a fresh feed must not change what the hourly scan reads (claims race on it).
    write_fresh_feed()
    tp._unclaimed_ready_tickets(REPO)
    assert [c[0] for c in github] == ["issues", "prs:open", "prs:merged"]


# --- the measurement: callers' counts in gh-calls.jsonl drop ---

FAKE_GH = r'''#!{python}
import json, os, sys, time
args = sys.argv[1:]
cmd = "api" if args[0] == "api" else " ".join(args[:2])
with open(os.environ["FAKE_GH_LOG"], "a") as f:
    f.write(json.dumps({{"t": time.time(), "caller": os.environ["FAKE_GH_CALLER"], "device": "test-mac", "cmd": cmd, "rc": 0}}) + "\n")
if args[0] == "api":
    page = [{{"number": 1, "title": "Ready", "labels": [{{"name": "ready-for-agent"}}], "body": "",
             "created_at": "2026-10-01T00:00:00Z", "updated_at": "2026-10-01T00:00:00Z"}}]
    sys.stdout.write('HTTP/2.0 200 OK\nEtag: "e1"\n\n' + json.dumps(page))
else:
    sys.stdout.write("[]")
'''


@pytest.fixture
def logged_gh(tmp_path, monkeypatch):
    """A gh on PATH that answers and logs each call like the gate does (one gh-calls.jsonl line per call)."""
    d = tmp_path / "bin"
    d.mkdir()
    gh = d / "gh"
    gh.write_text(FAKE_GH.format(python=sys.executable))
    gh.chmod(0o755)
    log = tmp_path / "gh-calls.jsonl"
    monkeypatch.setenv("PATH", f"{d}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo, list_prs=None: ticket_evidence.gather(repo, None, list_prs=list_prs))
    monkeypatch.setattr(tp, "_due_for", lambda repo: None)
    monkeypatch.setattr("running_tickets.current", lambda *a, **k: [{"repo": REPO, "number": 1, "machine": "m"}])
    return log


def _counts(log):
    import github_usage
    calls = [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []
    out = github_usage.summarize_recent(calls, datetime.now(timezone.utc), 30)
    return {c: v["calls"] for dev in out["devices"].values() for c, v in dev["callers"].items()}


def test_measured_ten_queue_runs_drop_from_forty_calls_to_one(logged_gh, monkeypatch):
    runs = 10   # the dashboard asks at most once a minute: ten minutes of one Mac's Activity tab
    monkeypatch.setenv("FAKE_GH_CALLER", "before.py")
    for _ in range(runs):   # what ticket_queue did before: the scan's direct path, plus its own running-list read
        tq.build_queue([REPO], ready=lambda r: tp._unclaimed_ready_tickets(r), machines=lambda r: [])
        tq.running_tickets([{"repo": REPO, "number": 1, "machine": "m"}], lambda r: gh_etag_cache.cached_issue_list(r, state="open", limit=200))
    write_fresh_feed()
    monkeypatch.setenv("FAKE_GH_CALLER", "after.py")
    for _ in range(runs):
        tq.current(repos=[REPO])
    counts = _counts(logged_gh)
    assert counts["before.py"] == runs * 4   # issues, open PRs, merged PRs, running-list issues
    assert counts["after.py"] == 1           # merged PRs, once for the window


def test_measured_with_the_shared_state_stale_ten_runs_still_make_one_read_per_list(logged_gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_CALLER", "after.py")
    for _ in range(10):
        tq.current(repos=[REPO])
        rs.collect(repos=[REPO])
    assert _counts(logged_gh)["after.py"] == 3   # open issues, open PRs, merged PRs: one each, shared by both callers
