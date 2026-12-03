"""ETag conditional reads for issue lists (marvin#1501), driven through a fake `gh` that answers the way the real one does.

The real `gh api --include` prints the status line and headers (Go canonical case: `Etag:`, `Link:`), a blank line, then
the body. On a 304 it prints the headers with no body, writes `gh: HTTP 304` to stderr and EXITS 1, like any status above
299. The gh gate (bin/gh) defers a background call with exit 75 and "API rate limit" on stderr. The fake below does all of
that, so these tests check the parser and the error paths against gh's real shape, not an imagined one.
"""
from __future__ import annotations

import json
import multiprocessing
import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gh_etag_cache as cache  # noqa: E402

API = "https://api.github.com/"

FAKE_GH = r'''#!{python}
"""A fake gh: `gh api --include <path> [-H "If-None-Match: X"]`, answered from server.json beside it."""
import json, sys
from pathlib import Path
here = Path(__file__).resolve().parent
args = sys.argv[1:]
inm = None
for i, a in enumerate(args):
    if a == "-H" and args[i + 1].lower().startswith("if-none-match:"):
        inm = args[i + 1].split(":", 1)[1].strip()
path = [a for a in args if a.startswith(("repos/", "repositories/"))][0]
with open(here / "calls.log", "a") as f:
    f.write(json.dumps({"path": path, "inm": inm}) + "\n")
server = json.loads((here / "server.json").read_text())
page = server.get(path)
if page is None:
    sys.stdout.write("HTTP/2.0 404 Not Found\nContent-Type: application/json\n\n{\"message\": \"Not Found\"}")
    sys.stderr.write("gh: Not Found (HTTP 404)\n")
    sys.exit(1)
if "rc" in page:
    sys.stderr.write(page.get("stderr", "") + "\n")
    sys.exit(page["rc"])
status = page.get("status", 200)
headers = ["Content-Type: application/json; charset=utf-8"]
if page.get("etag"):
    headers.append("Etag: " + page["etag"])
if page.get("link"):
    headers.append("Link: " + page["link"])
if status == 200 and inm and inm == page.get("etag"):
    sys.stdout.write("HTTP/2.0 304 Not Modified\n" + "\n".join(headers) + "\n\n")
    sys.stderr.write("gh: HTTP 304\n")
    sys.exit(1)
if status != 200:
    sys.stdout.write("HTTP/2.0 %d Oops\n" % status + "\n".join(headers) + "\n\n" + page.get("raw", ""))
    sys.stderr.write("gh: HTTP %d\n" % status)
    sys.exit(1)
body = page["raw"] if "raw" in page else json.dumps(page["body"])
sys.stdout.write("HTTP/2.0 200 OK\n" + "\n".join(headers) + "\n\n" + body)
'''


def rest_issue(n, created="2026-10-01T00:00:00Z", updated=None, labels=(), body="text", is_pr=False, title=None):
    """An issue exactly as GitHub's REST /issues list returns it (snake_case, labels as objects, PRs mixed in)."""
    d = {
        "url": f"https://api.github.com/repos/o/a/issues/{n}", "id": 1000 + n, "node_id": f"I_{n}", "number": n,
        "title": title or f"ticket {n}", "user": {"login": "someone"}, "state": "open", "locked": False,
        "labels": [{"id": 1, "name": l, "color": "ededed", "default": False, "description": ""} for l in labels],
        "assignees": [], "comments": 0, "created_at": created, "updated_at": updated or created, "closed_at": None,
        "author_association": "OWNER", "body": body,
    }
    if is_pr:
        d["pull_request"] = {"url": f"https://api.github.com/repos/o/a/pulls/{n}", "merged_at": None}
    return d


class FakeGitHub:
    def __init__(self, d: Path):
        self.d = d
        self.server: dict = {}

    def page(self, path, body=None, etag=None, link=None, **extra):
        self.server[path] = {"body": body, "etag": etag, "link": link, **extra}
        (self.d / "server.json").write_text(json.dumps(self.server))

    def calls(self):
        log = self.d / "calls.log"
        return [json.loads(l) for l in log.read_text().splitlines()] if log.exists() else []


@pytest.fixture
def gh(tmp_path, monkeypatch):
    d = tmp_path / "fakegh"
    d.mkdir()
    f = d / "gh"
    f.write_text(FAKE_GH.replace("{python}", sys.executable))
    f.chmod(f.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{d}:{os.environ['PATH']}")
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "gh-etag")
    return FakeGitHub(d)


P1 = "repos/o/a/issues?state=open&per_page=100"
P2 = "repositories/42/issues?state=open&per_page=100&page=2"
LINK1 = f'<{API}{P2}>; rel="next", <{API}{P2}>; rel="last"'
LINK2 = f'<{API}{P1}>; rel="prev", <{API}{P1}>; rel="first"'


# ── 200, 304 and what callers get back ───────────────────────────────────────

def test_a_304_reuses_the_cached_body_and_is_not_an_error(gh):
    gh.page(P1, body=[rest_issue(1)], etag='W/"one"')
    first = cache.cached_issue_list("o/a")
    second = cache.cached_issue_list("o/a")  # the real gh exits 1 on this 304; it must still read as "unchanged"
    assert first == second and [i["number"] for i in second] == [1]
    assert gh.calls() == [{"path": P1, "inm": None}, {"path": P1, "inm": 'W/"one"'}]


def test_rest_fields_come_back_under_the_names_callers_read(gh):
    gh.page(P1, body=[rest_issue(7, created="2026-09-01T00:00:00Z", updated="2026-09-02T00:00:00Z",
                                 labels=("ready-for-agent",), body=None)], etag='"e"')
    for _ in range(2):  # the 200 and then the 304 must give the same shape
        [i] = cache.cached_issue_list("o/a")
        assert i["createdAt"] == "2026-09-01T00:00:00Z" and i["updatedAt"] == "2026-09-02T00:00:00Z"
        assert i["body"] == "" and i["title"] == "ticket 7" and i["number"] == 7
        assert [l["name"] for l in i["labels"]] == ["ready-for-agent"]
        assert "created_at" not in i and "updated_at" not in i


def test_rest_shaped_tickets_flow_through_the_real_consumers_without_a_key_error(gh, monkeypatch):
    import ticket_pipeline as tp
    import ticket_queue as tq
    monkeypatch.setattr(tp, "_evidence_facts", lambda repo: None)
    monkeypatch.setattr(tp, "_due_for", lambda repo: None)
    gh.page(P1, body=[rest_issue(3, created="2026-03-01T00:00:00Z", labels=("ready-for-agent",)),
                      rest_issue(2, created="2026-01-01T00:00:00Z", labels=("ready-for-agent",)),
                      rest_issue(9, created="2026-02-01T00:00:00Z", labels=("ready-for-agent",), is_pr=True)],
            etag='"e"')
    issues = cache.cached_issue_list("o/a")
    ready = tp._unclaimed_ready_tickets(repo="o/a", issues=issues)
    assert [i["number"] for i in ready] == [2, 3]  # the PR is not a ticket; oldest first
    q = tq.build_queue(["o/a"], ready=lambda r: ready, machines=lambda r: [])
    assert sorted(r["createdAt"] for r in q) == ["2026-01-01T00:00:00Z", "2026-03-01T00:00:00Z"]


def test_pull_requests_in_the_rest_issue_list_are_left_out(gh):
    gh.page(P1, body=[rest_issue(1), rest_issue(2, is_pr=True)], etag='"e"')
    assert [i["number"] for i in cache.cached_issue_list("o/a")] == [1]


def test_a_changed_list_returns_the_new_body_never_the_stale_one(gh):
    gh.page(P1, body=[rest_issue(1)], etag='"v1"')
    assert [i["number"] for i in cache.cached_issue_list("o/a")] == [1]
    gh.page(P1, body=[rest_issue(1), rest_issue(2)], etag='"v2"')
    assert [i["number"] for i in cache.cached_issue_list("o/a")] == [1, 2]
    assert [i["number"] for i in cache.cached_issue_list("o/a")] == [1, 2]  # and the new one is what's cached
    assert [c["inm"] for c in gh.calls()] == [None, '"v1"', '"v2"']


def test_an_empty_repo_is_cached_as_empty_not_as_missing(gh):
    gh.page(P1, body=[], etag='"empty"')
    assert cache.cached_issue_list("o/a") == []
    assert cache.cached_issue_list("o/a") == []
    assert gh.calls()[-1]["inm"] == '"empty"'


def test_headers_are_read_whatever_their_case():
    # gh prints Go's canonical "Etag"; a proxy or another gh build may say "ETag", "etag" or "LINK".
    out = f"HTTP/2.0 200 OK\r\nETAG: \"x\"\r\nlInK: <{API}{P2}>; rel=\"next\"\r\n\r\n[]"
    status, headers, body = cache._parse_included(out)
    assert status == 200 and headers["etag"] == '"x"' and cache._next_path(headers["link"]) == P2 and body == "[]"


def test_an_etag_in_any_case_is_cached_and_sent_back(gh, monkeypatch):
    real = cache._parse_included

    def shout(out):
        return real(out.replace("Etag:", "ETAG:").replace("Link:", "LINK:"))
    monkeypatch.setattr(cache, "_parse_included", shout)
    gh.page(P1, body=[rest_issue(1)], etag='"v1"')
    cache.cached_issue_list("o/a")
    cache.cached_issue_list("o/a")
    assert gh.calls()[-1]["inm"] == '"v1"'


# ── pagination ──────────────────────────────────────────────────────────────

def test_two_pages_both_304_still_return_both_pages(gh):
    gh.page(P1, body=[rest_issue(n) for n in range(200, 100, -1)], etag='"p1"', link=LINK1)
    gh.page(P2, body=[rest_issue(n) for n in range(100, 50, -1)], etag='"p2"', link=LINK2)
    first = cache.cached_issue_list("o/a", limit=1000)
    second = cache.cached_issue_list("o/a", limit=1000)  # both pages answer 304
    assert len(first) == 150 and second == first
    assert [(c["path"], c["inm"]) for c in gh.calls()[2:]] == [(P1, '"p1"'), (P2, '"p2"')]


def test_only_the_changed_page_is_refetched(gh):
    gh.page(P1, body=[rest_issue(n) for n in range(200, 100, -1)], etag='"p1"', link=LINK1)
    gh.page(P2, body=[rest_issue(100)], etag='"p2"', link=LINK2)
    cache.cached_issue_list("o/a", limit=1000)
    gh.page(P2, body=[rest_issue(100), rest_issue(99)], etag='"p2b"', link=LINK2)
    out = cache.cached_issue_list("o/a", limit=1000)
    assert [i["number"] for i in out][-2:] == [100, 99] and len(out) == 102


def test_the_limit_stops_paging(gh):
    gh.page(P1, body=[rest_issue(n) for n in range(200, 100, -1)], etag='"p1"', link=LINK1)
    gh.page(P2, body=[rest_issue(100)], etag='"p2"', link=LINK2)
    assert len(cache.cached_issue_list("o/a", limit=100)) == 100
    assert [c["path"] for c in gh.calls()] == [P1]


def test_a_link_loop_does_not_page_forever(gh):
    gh.page(P1, body=[rest_issue(1)], etag='"p1"', link=f'<{API}{P1}>; rel="next"')
    assert [i["number"] for i in cache.cached_issue_list("o/a", limit=1000)] == [1]


# ── failures raise, never read as "no tickets" ──────────────────────────────

def test_a_gate_deferral_raises_with_the_exit_code_and_reason(gh):
    gh.page(P1, rc=75, stderr="gh-gate: API rate limit: background call deferred, cooldown until 09:29 (burst)")
    with pytest.raises(cache.GhListError) as e:
        cache.cached_issue_list("o/a")
    assert e.value.returncode == 75 and "rate limit" in e.value.stderr.lower()


@pytest.mark.parametrize("status", [403, 404, 500, 502])
def test_an_error_status_raises_and_leaves_the_cache_alone(gh, status):
    gh.page(P1, body=[rest_issue(1)], etag='"v1"')
    cache.cached_issue_list("o/a")
    before = cache._cache_path(P1, "issues_only").read_bytes()
    gh.page(P1, status=status, raw='{"message": "nope"}')
    with pytest.raises(cache.GhListError) as e:
        cache.cached_issue_list("o/a")
    assert str(status) in str(e.value)
    assert cache._cache_path(P1, "issues_only").read_bytes() == before


def test_a_failure_on_page_two_raises_instead_of_returning_page_one(gh):
    gh.page(P1, body=[rest_issue(n) for n in range(200, 100, -1)], etag='"p1"', link=LINK1)
    gh.page(P2, status=502, raw="")
    with pytest.raises(cache.GhListError):
        cache.cached_issue_list("o/a", limit=1000)


def test_a_truncated_200_body_raises_a_list_error(gh):
    gh.page(P1, raw='[{"number": 1, "tit', etag='"t"')
    with pytest.raises(cache.GhListError):
        cache.cached_issue_list("o/a")
    assert not cache._cache_path(P1, "issues_only").exists()


def test_gh_missing_from_path_raises_a_list_error(gh, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(cache.GhListError):
        cache.cached_issue_list("o/a")


def test_the_suites_blocked_gh_raises_too():
    # No fake installed: conftest's blocked gh is first on PATH and fails like an offline gh.
    with pytest.raises(cache.GhListError):
        cache.cached_issue_list("o/a")


# ── a bad cache file falls back to a plain read, logged ─────────────────────

@pytest.mark.parametrize("junk", ["", "{not json", "[1, 2]", '{"etag": "\\"v1\\""}',
                                  '{"v": 1, "etag": 5, "body": [], "link": ""}',
                                  '{"v": 999, "etag": "x", "body": [], "link": ""}'])
def test_a_corrupt_or_hand_edited_cache_file_means_a_plain_read_logged(gh, junk, capsys):
    gh.page(P1, body=[rest_issue(1)], etag='"v1"')
    path = cache._cache_path(P1, "issues_only")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(junk)
    assert [i["number"] for i in cache.cached_issue_list("o/a")] == [1]
    assert gh.calls()[-1]["inm"] is None
    assert "unreadable" in capsys.readouterr().err
    assert cache._read_cache(path)["etag"] == '"v1"'  # and repaired


def test_a_missing_cache_file_means_a_plain_read_logged(gh, capsys):
    gh.page(P1, body=[rest_issue(1)], etag='"v1"')
    cache.cached_issue_list("o/a")
    assert gh.calls()[-1]["inm"] is None and "no cached copy" in capsys.readouterr().err


def test_an_unwritable_cache_still_returns_the_fresh_list(gh, capsys):
    gh.page(P1, body=[rest_issue(1)], etag='"v1"')
    blocker = cache.CACHE_DIR
    blocker.parent.mkdir(parents=True, exist_ok=True)
    blocker.write_text("a file where the cache folder should be")
    assert [i["number"] for i in cache.cached_issue_list("o/a")] == [1]
    assert "couldn't save" in capsys.readouterr().err


# ── two processes at once ───────────────────────────────────────────────────

def _hammer(args):
    cache_dir, n, rounds = args
    cache.CACHE_DIR = Path(cache_dir)
    path = cache._cache_path(P1, "issues_only")
    torn = 0
    for i in range(rounds):
        cache._write_cache(path, f'"w{n}-{i}"', [{"number": n, "title": "x" * 2000}] * 20, "")
        if cache._read_cache(path) is None:
            torn += 1
    return torn


def test_two_processes_writing_the_same_page_never_tear_the_file(tmp_path, monkeypatch):
    ctx = multiprocessing.get_context("spawn")
    with ctx.Pool(4) as pool:
        torn = pool.map(_hammer, [(str(tmp_path / "c"), n, 150) for n in range(4)])
    assert torn == [0, 0, 0, 0]
    monkeypatch.setattr(cache, "CACHE_DIR", tmp_path / "c")
    assert cache._read_cache(cache._cache_path(P1, "issues_only"))["etag"].startswith('"w')
    assert not [p for p in (tmp_path / "c").iterdir() if p.suffix != ".json"]  # no temp files left behind


def _real_home() -> Path:
    import pwd
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def test_the_suite_never_writes_the_real_cache(tmp_path_factory):
    # conftest's _isolate_gh_etag_cache: a temp folder per test, never the real ~/.claude/cache/gh-etag
    assert cache.CACHE_DIR != _real_home() / ".claude" / "cache" / "gh-etag"
    assert str(cache.CACHE_DIR).startswith(str(tmp_path_factory.getbasetemp()))


def test_the_suite_cannot_reach_real_github(tmp_path_factory):
    # conftest's _no_real_github: the first gh on PATH is a temp stand-in that fails.
    import shutil
    import subprocess
    gh = shutil.which("gh")
    assert gh and Path(gh).resolve().is_relative_to(Path(tmp_path_factory.getbasetemp()).resolve())
    p = subprocess.run([gh, "api", "rate_limit"], capture_output=True, text=True, timeout=10)
    assert p.returncode != 0 and "in tests" in p.stderr
