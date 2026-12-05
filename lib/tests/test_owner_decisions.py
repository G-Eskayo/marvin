"""Owner decisions waiting on MARVIN (marvin#607): tests try to break it."""
import json
import subprocess
from datetime import datetime, timedelta, timezone

import owner_decisions as od
import supersession

REPO = "G-Eskayo/marvin"
T0 = datetime(2026, 10, 22, 5, 4, 28, tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def decisions(answers=None, raw_json=None, cid=1001, at=T0, author="G-Eskayo"):
    block = raw_json if raw_json is not None else json.dumps({"answers": answers or {"overview": {"choices": ["c"], "note": ""}}})
    body = (f"{od.HEADING}\n\n- **Which overview?** c\n\n<details><summary>machine-readable</summary>\n\n"
            f"```marvin-decisions\n{block}\n```\n</details>")
    return {"databaseId": cid, "url": f"https://github.com/{REPO}/pull/577#issuecomment-{cid}", "createdAt": iso(at),
            "body": body, "author": {"login": author}}


def comment(body, at, author="G-Eskayo", cid=2002):
    return {"databaseId": cid, "url": "u", "createdAt": iso(at), "body": body, "author": {"login": author}}


def pr(comments, last_commit=T0 - timedelta(minutes=10), number=577, repo=REPO):
    return {"repo": repo, "number": number, "title": "Vitals design v3", "url": f"https://github.com/{repo}/pull/{number}",
            "headRefName": "design/vitals", "last_commit_at": iso(last_commit) if last_commit else None,
            "comments": comments}


QUESTION = {"notes": {"text": "Do you think this is a good way to visualize this system? Is there better ways"}}


# ── _fresh_status and pr_built_status (merge-time re-checks) ──────────────────────────────────────────────

def test_fresh_status_gives_the_current_state_without_grace():
    # Test 1: _fresh_status ignores grace period and always reports current state
    p = pr([decisions()])
    s = od._fresh_status(p, T0 + timedelta(hours=1))
    assert s["overdue"] is False  # No grace period in _fresh_status
    assert s["addressed_by"] is None


def test_fresh_status_includes_as_built_answers():
    # Test 2: _fresh_status checks as-built answers at merge time
    p = {**pr([decisions()]), "body": "x"}
    real = od._as_built
    od._as_built = lambda body: True
    try:
        s = od._fresh_status(p, T0 + timedelta(hours=5))
        assert s["addressed_by"] == "as-built"
    finally:
        od._as_built = real


def test_pr_built_status_reports_whether_answers_are_built():
    # Test 3: pr_built_status returns the merge-gate status dict
    p = pr([decisions()], last_commit=T0 - timedelta(minutes=10))  # commit BEFORE decisions
    built = od.pr_built_status(p, T0 + timedelta(hours=5))
    assert built["number"] == 577
    assert built["url"] == f"https://github.com/{REPO}/pull/577"
    assert not built["built"]  # no work after decisions yet


def test_pr_built_status_counts_a_reply_as_built():
    # Test 4: pr_built_status sees a marked reply as evidence of building
    p = pr([decisions(), comment(f"Done.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=1))])
    built = od.pr_built_status(p, T0 + timedelta(hours=5))
    assert built["built"]


def test_pr_built_status_counts_as_built_answers_as_built():
    # Test 5: pr_built_status sees as-built answers as not needing work
    p = {**pr([decisions()]), "body": "x"}
    real = od._as_built
    od._as_built = lambda body: True
    try:
        built = od.pr_built_status(p, T0 + timedelta(hours=5))
        assert built["built"]
    finally:
        od._as_built = real


def test_pr_built_status_checks_built_since_work_after_decisions():
    # Test 5b: pr_built_status considers built_since (work commit after answers) as built
    p = {**pr([decisions()], last_commit=T0 + timedelta(hours=1)), "last_work_at": od.last_work_at([node(T0 + timedelta(hours=1))])}
    built = od.pr_built_status(p, T0 + timedelta(hours=5))
    assert built["built"] is True  # built_since=True makes it built


def test_pr_built_status_returns_none_for_prs_with_no_decisions():
    # Test 6: pr_built_status returns None when there are no decisions
    p = pr([])
    assert od.pr_built_status(p) is None


def test_pr_built_status_counts_completed_follow_ups_as_built():
    # Test 6b: pr_built_status passes completed_comments and sees "follow-up" as built
    p = pr([decisions()])
    built = od.pr_built_status(p, T0 + timedelta(hours=5), completed_comments={1001})
    assert built["addressed_by"] == "follow-up" and built["built"] is True


# ── status ─────────────────────────────────────────────────────────────────────────────────────────────────────

def test_a_commit_alone_is_not_an_answer_the_owner_can_see():
    # marvin #733: on clarity-captions #155 a fix landed as a commit and the owner couldn't tell whether the screenshots
    # were redone. Only a reply saying what changed counts; the commit is recorded so the follow-up can say so.
    s = od.pr_status(pr([decisions()], last_commit=T0 + timedelta(hours=1)), T0 + timedelta(hours=10), 4)
    assert s["addressed_by"] is None and s["overdue"] and s["committed_since"]
    marked = comment(f"Done.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=2))
    s = od.pr_status(pr([decisions(), marked], last_commit=T0 + timedelta(hours=1)), T0 + timedelta(hours=10), 4)
    assert s["addressed_by"] == "reply" and not s["overdue"]


def test_decisions_then_nothing_is_flagged_only_after_n_hours():
    p = pr([decisions()])
    assert not od.pr_status(p, T0 + timedelta(hours=3, minutes=59), 4)["overdue"]
    assert od.pr_status(p, T0 + timedelta(hours=4), 4)["overdue"]  # exactly N hours counts


def test_a_commit_dated_before_the_comment_does_not_count():
    s = od.pr_status(pr([decisions()], last_commit=T0 - timedelta(seconds=1)), T0 + timedelta(hours=5), 4)
    assert s["overdue"] and s["addressed_by"] is None


def test_a_plain_later_owner_comment_is_not_an_answer_but_a_marked_reply_is():
    plain = comment("## Owner idea: bring Activity into Vitals", T0 + timedelta(hours=1))
    assert od.pr_status(pr([decisions(), plain]), T0 + timedelta(hours=5), 4)["overdue"]
    marked = comment(f"Answers below.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=1))
    assert od.pr_status(pr([decisions(), marked]), T0 + timedelta(hours=5), 4)["addressed_by"] == "reply"


def test_a_non_owner_cannot_post_decisions_or_silence_them():
    assert od.pr_status(pr([decisions(author="drive-by")]), T0 + timedelta(hours=9), 4) is None
    fake_ack = comment(od.ADDRESSED_MARKER, T0 + timedelta(hours=1), author="drive-by")
    assert od.pr_status(pr([decisions(), fake_ack]), T0 + timedelta(hours=9), 4)["overdue"]


def test_owner_login_case_does_not_matter():
    assert od.pr_status(pr([decisions(author="g-eskayo")]), T0 + timedelta(hours=9), 4)["overdue"]


def test_newer_decisions_after_a_commit_start_the_clock_again():
    later = T0 + timedelta(hours=6)
    p = pr([decisions(), decisions(cid=1002, at=later)], last_commit=T0 + timedelta(hours=1))
    s = od.pr_status(p, later + timedelta(hours=5), 4)
    assert s["comment_id"] == 1002 and s["overdue"]


def test_a_completed_follow_up_for_that_comment_counts_as_acted_on():
    s = od.pr_status(pr([decisions()]), T0 + timedelta(hours=9), 4, completed_comments={1001})
    assert s["addressed_by"] == "follow-up" and not s["overdue"]


def test_garbage_comments_never_crash():
    junk = [None, {}, {"createdAt": "not a date", "body": od.HEADING}, {"createdAt": iso(T0), "body": None,
            "author": None}, decisions()]
    assert od.pr_status(pr(junk), T0 + timedelta(hours=9), 4)["overdue"]
    assert od.pr_status({"comments": None}, T0, 4) is None


# ── parsing and question detection ─────────────────────────────────────────────────────────────────────────────

def test_question_is_detected_in_notes_and_text_answers():
    assert od.parse_decisions_comment(decisions(QUESTION)["body"])["question"]
    assert od.parse_decisions_comment(decisions({"a": {"choices": ["x"], "note": "why not both?"}})["body"])["question"]


def test_a_question_without_a_question_mark_still_counts():
    assert od.has_question(["I like it. Is there a better way to show this in 3D"])


def test_no_question_in_plain_answers_urls_or_code():
    assert not od.parse_decisions_comment(decisions({"a": {"choices": ["Medium"], "note": "Go with medium."}})["body"])["question"]
    assert not od.has_question(["See https://example.com/x?y=1 and `a ? b : c`", "It is there.", "", None, 5])


def test_malformed_json_still_counts_and_reads_the_prose():
    p = od.parse_decisions_comment(decisions(raw_json="{not json")["body"])
    assert p["malformed"] and not p["question"]
    asked = od.HEADING + "\n\n- **Anything else?** Should we add a brain view\n\n```marvin-decisions\n[1,2\n```"
    assert od.parse_decisions_comment(asked)["question"]
    assert od.parse_decisions_comment(od.HEADING + "\n- answers, no block")["malformed"]
    assert od.parse_decisions_comment(decisions(raw_json='{"answers": "x"}')["body"])["malformed"]


def test_only_a_decisions_record_is_parsed():
    assert od.parse_decisions_comment("Decisions from the owner were great") is None
    assert od.parse_decisions_comment(None) is None


def test_grace_hours_is_configurable_and_rejects_nonsense():
    assert od.grace_hours({}) == od.DEFAULT_GRACE_HOURS
    assert od.grace_hours({"MARVIN_DECISIONS_GRACE_HOURS": "12"}) == 12
    for bad in ("0", "-3", "abc", "1e9", "nan"):
        assert od.grace_hours({"MARVIN_DECISIONS_GRACE_HOURS": bad}) == od.DEFAULT_GRACE_HOURS


# ── GitHub: a fake gh that behaves like the real one (shared state across "Macs") ──────────────────────────────

class FakeGitHub:
    def __init__(self, prs, issues=None, fail=()):
        self.prs, self.issues, self.fail, self.calls = prs, issues or [], set(fail), []
        self.next_number = 900

    def node(self, p):
        return {"number": p["number"], "title": p["title"], "url": p["url"], "headRefName": p["headRefName"],
                "body": p.get("body"), "repository": {"nameWithOwner": p["repo"]},
                "commits": {"nodes": p["commit_nodes"] if "commit_nodes" in p else
                            [{"commit": {"committedDate": p["last_commit_at"]}}] if p["last_commit_at"] else []},
                "comments": {"nodes": p["comments"]}}

    def __call__(self, cmd, **kw):
        args = cmd[1:]
        self.calls.append(args[:2])
        kind = " ".join(args[:2])
        if kind in self.fail:
            return subprocess.CompletedProcess(cmd, 1, "", "boom")
        if kind == "api graphql":
            fu = [{"number": i["number"], "title": i["title"], "url": "", "state": i["state"],
                   "stateReason": i.get("stateReason"), "body": i["body"], "repository": {"nameWithOwner": i["repo"]}}
                  for i in self.issues]
            data = {"prs": {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [self.node(p) for p in self.prs]},
                    "followups": {"nodes": fu}}
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"data": data}), "")
        if kind == "issue list":
            repo = args[args.index("--repo") + 1]
            rows = [{"number": i["number"], "state": i["state"], "body": i["body"]} for i in self.issues if i["repo"] == repo]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(rows), "")
        if kind == "issue create":
            repo = args[args.index("--repo") + 1]
            body = open(args[args.index("--body-file") + 1]).read()
            self.next_number += 1
            labels = [args[i + 1] for i, a in enumerate(args) if a == "--label"]
            self.issues.append({"repo": repo, "number": self.next_number, "title": args[args.index("--title") + 1],
                                "state": "OPEN", "body": body, "labels": labels})
            return subprocess.CompletedProcess(cmd, 0, f"https://github.com/{repo}/issues/{self.next_number}\n", "")
        if kind == "issue close":
            n = int(args[2])
            for i in self.issues:
                if i["number"] == n:
                    i["state"] = "CLOSED"
                    i["stateReason"] = "NOT_PLANNED" if "not planned" in args else "COMPLETED"
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    def open_followups(self):
        return [i for i in self.issues if i["state"] == "OPEN"]


LATE = T0 + timedelta(hours=5)


def test_overdue_decisions_file_one_ready_for_agent_follow_up_linked_to_the_pr():
    gh = FakeGitHub([pr([decisions(QUESTION)])])
    r = od.sync([REPO], now=LATE, run=gh, grace=4)
    [fu] = gh.open_followups()
    assert fu["title"] == "Act on owner decisions on PR #577"
    assert {"ready-for-agent", od.FOLLOWUP_LABEL}.issubset(fu["labels"])
    assert "https://github.com/G-Eskayo/marvin/pull/577" in fu["body"] and "issuecomment-1001" in fu["body"]
    assert "owner asked a question" in fu["body"] and od.followup_marker(fu["body"])["question"]
    assert "## What to build" in fu["body"] and "- [ ]" in fu["body"] and "## How we'll try to break it" in fu["body"]
    assert r["filed"][0]["result"].startswith("filed")


def test_a_commit_without_a_reply_files_a_follow_up_that_asks_for_the_reply():
    gh = FakeGitHub([pr([decisions()], last_commit=T0 + timedelta(minutes=30))])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    body = gh.issues[0]["body"]
    assert "already has commits" in body and "what changed" in body.lower() and "screenshots" in body.lower()


def test_the_follow_up_asks_whether_screenshots_were_retaken_and_pinned():
    gh = FakeGitHub([pr([decisions()])])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    body = gh.issues[0]["body"].lower()
    assert "screenshots" in body and "pinned" in body and "why not" in body


def test_not_yet_overdue_files_nothing():
    gh = FakeGitHub([pr([decisions()])])
    od.sync([REPO], now=T0 + timedelta(hours=1), run=gh, grace=4)
    assert gh.issues == []


def test_repeated_scans_file_once():
    gh = FakeGitHub([pr([decisions()])])
    for _ in range(3):
        od.sync([REPO], now=LATE, run=gh, grace=4)
    assert len(gh.issues) == 1


def test_two_macs_racing_end_with_exactly_one_open_follow_up():
    gh = FakeGitHub([pr([decisions()])])
    # Both Macs read GitHub before either files: simulate by filing twice from the same stale view.
    sts = od.statuses(od.fetch([REPO], gh), LATE, 4)
    od._file(sts[0], gh, False)
    gh.issues.append({**gh.issues[0], "number": 950})   # the other Mac's create landed too
    od._dedupe(REPO, 1001, gh)
    assert [i["number"] for i in gh.open_followups()] == [901]


def test_a_follow_up_closed_as_done_is_never_refiled_for_the_same_comment():
    gh = FakeGitHub([pr([decisions()])])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    gh.issues[0].update(state="CLOSED", stateReason="NOT_PLANNED")
    od.sync([REPO], now=LATE + timedelta(hours=3), run=gh, grace=4)
    assert len(gh.issues) == 1


def test_follow_up_closes_itself_when_the_reply_lands_not_on_a_bare_commit():
    p = pr([decisions()])
    gh = FakeGitHub([p])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    p["last_commit_at"] = iso(LATE + timedelta(minutes=5))
    od.sync([REPO], now=LATE + timedelta(hours=1), run=gh, grace=4)
    assert len(gh.open_followups()) == 1
    p["comments"].append(comment(f"Changed X; screenshots retaken.\n{od.ADDRESSED_MARKER}", LATE + timedelta(minutes=10)))
    r = od.sync([REPO], now=LATE + timedelta(hours=2), run=gh, grace=4)
    assert gh.open_followups() == [] and "addressed" in r["closed"][0]["why"]


def test_sync_does_a_fresh_check_before_closing_a_follow_up_for_a_missing_pr():
    # Test 9: when a follow-up's PR is not in the list, fetch_pr re-checks before closing (not just list truncation)
    p = pr([decisions()])
    gh = FakeGitHub([p])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    # PR is now missing from the list, but fetch_pr still finds it
    gh.prs = []
    orig_fetch = od.fetch_pr
    od.fetch_pr = lambda repo, num, run=None: p  # Still finds the PR
    try:
        r = od.sync([REPO], now=LATE, run=gh, grace=4)
        assert gh.open_followups() != []  # Not closed: PR still exists
    finally:
        od.fetch_pr = orig_fetch


def test_sync_does_not_close_on_api_error_during_fresh_check():
    # Test 9b: when a follow-up's PR is missing but fresh check fails with API error, don't close
    p = pr([decisions()])
    gh = FakeGitHub([p])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    # PR is now missing from the list, fresh check fails with API error
    gh.prs = []
    orig_fetch = od.fetch_pr
    od.fetch_pr = lambda repo, num, run=None: (_ for _ in ()).throw(od._GitHubError("transient error"))
    try:
        r = od.sync([REPO], now=LATE, run=gh, grace=4)
        assert gh.open_followups() != []  # Not closed: API error, not PR gone
        assert r["closed"] == []
    finally:
        od.fetch_pr = orig_fetch


def test_sync_closes_follow_up_when_missing_pr_fresh_check_shows_addressed():
    # Test 9b: when a follow-up's PR is missing from list but fresh check shows it's addressed, close it
    p_addressed = {**pr([decisions()]), "comments": [decisions(), comment(f"Done.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=1))]}
    p_unaddressed = pr([decisions()])
    gh = FakeGitHub([p_unaddressed])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    # PR is now missing, but fresh check shows it's addressed
    gh.prs = []
    orig_fetch = od.fetch_pr
    od.fetch_pr = lambda repo, num, run=None: p_addressed  # Fresh check finds it addressed
    try:
        r = od.sync([REPO], now=LATE, run=gh, grace=4)
        # Should be closed because fresh check shows it's addressed
        assert gh.open_followups() == [] and r["closed"]
    finally:
        od.fetch_pr = orig_fetch


def test_follow_up_closes_when_the_pr_closes_but_not_when_the_list_was_cut_short():
    gh = FakeGitHub([pr([decisions()])])
    od.sync([REPO], now=LATE, run=gh, grace=4)
    gh.prs = []
    orig = gh.__call__
    # A truncated PR list must not close anything.
    def truncated(cmd, **kw):
        out = orig(cmd, **kw)
        if cmd[1:3] == ["api", "graphql"]:
            d = json.loads(out.stdout)
            d["data"]["prs"]["pageInfo"] = {"hasNextPage": True, "endCursor": "x"}
            out = subprocess.CompletedProcess(cmd, 0, json.dumps(d), "")
        return out
    od.sync([REPO], now=LATE, run=truncated, grace=4)
    assert len(gh.open_followups()) == 1
    od.sync([REPO], now=LATE, run=gh, grace=4)
    assert gh.open_followups() == []


def test_github_failing_files_and_closes_nothing():
    gh = FakeGitHub([pr([decisions()])], fail={"api graphql"})
    r = od.sync([REPO], now=LATE, run=gh, grace=4)
    assert not r["ok"] and gh.issues == []
    gh = FakeGitHub([pr([decisions()])], fail={"issue list"})
    r = od.sync([REPO], now=LATE, run=gh, grace=4)
    assert gh.issues == [] and "could not list" in r["filed"][0]["result"]


def test_dry_run_writes_nothing():
    gh = FakeGitHub([pr([decisions()])])
    r = od.sync([REPO], now=LATE, run=gh, grace=4, dry_run=True)
    assert gh.issues == [] and r["filed"][0]["result"] == "would file"


def test_unregistered_repos_are_ignored_and_one_call_reads_everything():
    gh = FakeGitHub([pr([decisions()], repo="someone/else"), pr([decisions()], number=12)])
    r = od.sync([REPO], now=T0 + timedelta(hours=1), run=gh, grace=4)
    assert [s["number"] for s in r["waiting"]] == [12]
    assert gh.calls == [["api", "graphql"]]


def test_waiting_lists_decided_prs_of_any_age():
    gh = FakeGitHub([pr([decisions()]), pr([], number=12)])
    rows = od.waiting([REPO], now=T0 + timedelta(minutes=5), run=gh)
    assert [r["number"] for r in rows] == [577]


def test_fetch_pr_reads_a_single_pr(tmp_path):
    # Test 7: fetch_pr gets one PR via single-PR GraphQL query
    class SinglePrGitHub:
        def __init__(self):
            self.calls = []

        def __call__(self, cmd, **kw):
            args = cmd[1:]
            self.calls.append(args)
            if " ".join(args[:2]) == "api graphql" and "owner=G-Eskayo" in args:
                # Validate that number is passed with -F (for Int type), not -f (string)
                if "-f" in args and f"number=" in " ".join(args):
                    # Find if number was passed with -f
                    for i, arg in enumerate(args):
                        if arg == "-f" and i + 1 < len(args) and args[i + 1].startswith("number="):
                            # This is the bug: -f passes as string, should be -F
                            return subprocess.CompletedProcess(cmd, 1, "", "Variable $number of type Int! was provided invalid value")

                p = pr([decisions()])
                n = p
                data = {"repository": {"pullRequest": {
                    "number": n["number"], "title": n["title"], "url": n["url"], "headRefName": n["headRefName"],
                    "body": n.get("body"), "repository": {"nameWithOwner": n["repo"]},
                    "commits": {"nodes": [{"commit": {"committedDate": n["last_commit_at"], "authoredDate": n["last_commit_at"], "parents": {"totalCount": 1}}}]},
                    "comments": {"nodes": n["comments"]}
                }}}
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"data": data}), "")
            return subprocess.CompletedProcess(cmd, 1, "", "error")
    gh = SinglePrGitHub()
    result = od.fetch_pr(REPO, 577, gh)
    assert result["number"] == 577 and result["url"] == f"https://github.com/{REPO}/pull/577"
    # Verify that -F was used (which passes the number as a JSON number, not a string)
    assert any(arg == "-F" and i + 1 < len(gh.calls[-1]) and gh.calls[-1][i + 1].startswith("number=")
               for i, arg in enumerate(gh.calls[-1]))


def test_fetch_pr_raises_on_github_error():
    # Test 8: fetch_pr raises _GitHubError when GitHub fails (distinguish from "PR doesn't exist")
    class FailingGitHub:
        def __call__(self, cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "error")
    import pytest
    with pytest.raises(od._GitHubError):
        od.fetch_pr(REPO, 577, FailingGitHub())
    # Bad repo format returns None (input validation, not API call)
    assert od.fetch_pr("badrepo", 577, FailingGitHub()) is None  # no "/" in repo


def test_the_scan_step_never_breaks_dispatch(monkeypatch):
    import ticket_pipeline
    monkeypatch.setattr(od, "_registered_repos", lambda: [REPO])
    monkeypatch.setattr(od, "sync", lambda repos: (_ for _ in ()).throw(RuntimeError("kaboom")))
    assert ticket_pipeline._owner_decisions().startswith("skipped (kaboom")
    monkeypatch.setattr(od, "sync", lambda repos: {"ok": True, "filed": [{"repo": REPO, "pr": 577, "result": "filed x"}],
                                                   "closed": [], "waiting": [1]})
    assert ticket_pipeline._owner_decisions() == "1 PR(s) waiting on MARVIN; marvin PR #577: filed x"


# ── the real gh, outside any git repo (launchd runs the hourly scan from /) ──────────────────────────────────────

def test_the_search_reaches_github_from_outside_a_git_repo(tmp_path):
    """-F treats "q=…label:owner-decisions sort:updated-desc…" as a magic value and runs git to resolve it; from /
    (where launchd starts the scan) that fails in 36 ms before any request, so every hourly scan read nothing.
    The real gh, pointed at a closed port with a throwaway HOME, must get as far as the network."""
    import shutil
    import pytest
    gh = shutil.which("gh", path="/opt/homebrew/bin:/usr/local/bin")  # past conftest's stub; never reaches GitHub
    if not gh:
        pytest.skip("gh not installed")
    env = {"HOME": str(tmp_path), "PATH": "/usr/bin:/bin", "GH_HOST": "127.0.0.1:1", "GH_ENTERPRISE_TOKEN": "x",
           "GIT_CEILING_DIRECTORIES": str(tmp_path.parent)}
    seen = []

    def real(cmd, **kw):
        r = subprocess.run([gh, *cmd[1:]], capture_output=True, text=True, timeout=30, cwd=tmp_path, env=env)
        seen.append(r.stdout + r.stderr)
        return r

    od.fetch([REPO, "G-Eskayo/clarity-captions"], real)
    assert seen and "error parsing" not in seen[0] and "not a git repository" not in seen[0], seen[0]
    assert "127.0.0.1:1" in seen[0], seen[0]


# ── marvin#231: "your answers aren't built yet" (the merge queue reads built_since) ─────────────────────────────

def node(authored, committed=None, parents=1):
    return {"commit": {"authoredDate": iso(authored), "committedDate": iso(committed or authored), "parents": {"totalCount": parents}}}


def test_merging_main_in_after_the_answers_is_not_building_them():
    # #941/#942 on 2026-10-30: the only commits after the owner's answers merged main (and the stacked base) in.
    nodes = [node(T0 - timedelta(hours=2)), node(T0 + timedelta(hours=5), parents=2)]
    assert od.last_work_at(nodes) == iso(T0 - timedelta(hours=2))
    p = {**pr([decisions()], last_commit=T0 + timedelta(hours=5)), "last_work_at": od.last_work_at(nodes)}
    s = od.pr_status(p, LATE, 4)
    assert s["committed_since"] and not s["built_since"]


def test_a_rebase_that_recommits_old_work_is_not_new_work_but_a_new_commit_is():
    rebased = [node(T0 - timedelta(hours=1), committed=T0 + timedelta(hours=3))]   # author date kept by the rebase
    assert not od.pr_status({**pr([decisions()]), "last_work_at": od.last_work_at(rebased)}, LATE, 4)["built_since"]
    built = rebased + [node(T0 + timedelta(hours=4))]
    assert od.pr_status({**pr([decisions()]), "last_work_at": od.last_work_at(built)}, LATE, 4)["built_since"]


def test_no_commits_at_all_and_junk_nodes_are_not_work():
    assert od.last_work_at([]) is None and od.last_work_at(None) is None
    assert od.last_work_at([{}, {"commit": {}}, {"commit": {"authoredDate": "not a date"}}]) is None


def test_fetch_carries_last_work_at_from_github():
    p = pr([decisions()], last_commit=T0 + timedelta(hours=5))
    p["commit_nodes"] = [node(T0 - timedelta(hours=2)), node(T0 + timedelta(hours=5), parents=2)]
    [row] = od.fetch([REPO], FakeGitHub([p]))["prs"]
    assert row["last_work_at"] == iso(T0 - timedelta(hours=2))
    assert not od.statuses({"prs": [row], "followups": []}, LATE, 4)[0]["built_since"]


def test_request_files_the_follow_up_now_without_the_grace_hours_and_only_once():
    gh = FakeGitHub([pr([decisions()])])
    first = od.request(REPO, 577, now=T0 + timedelta(minutes=5), run=gh)
    assert first.startswith("filed") and len(gh.open_followups()) == 1
    assert od.request(REPO, 577, now=T0 + timedelta(minutes=6), run=gh) == "already filed"
    od.sync([REPO], now=LATE, run=gh, grace=4)          # the hourly scan later: still one
    assert len(gh.issues) == 1


def test_request_on_an_addressed_pr_or_one_without_decisions_files_nothing():
    marked = comment(f"Done.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=1))
    gh = FakeGitHub([pr([decisions(), marked]), pr([], number=578)])
    assert od.request(REPO, 577, now=LATE, run=gh).startswith("nothing to request")
    assert od.request(REPO, 578, now=LATE, run=gh).startswith("nothing to request")
    assert gh.issues == []


def test_request_when_github_is_unreadable_says_so_and_files_nothing():
    gh = FakeGitHub([pr([decisions()])], fail={"api graphql"})
    assert od.request(REPO, 577, now=LATE, run=gh).startswith("skipped")
    assert gh.issues == []


# ── owner decision on PR #987: answers that only pick what is built count as built (one rule with decisions.js) ──

import pytest  # noqa: E402
from pathlib import Path  # noqa: E402
import decisions_check  # noqa: E402

AS_BUILT = Path(__file__).resolve().parents[2] / "dashboard" / "test" / "fixtures" / "as_built"
EXPECTED = json.loads((AS_BUILT / "expected.json").read_text())
needs_node = pytest.mark.skipif(not decisions_check.find_node(), reason="node isn't installed")


@needs_node
@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_python_agrees_with_the_dashboard_on_the_same_bodies(name):
    # dashboard/test/answers_as_built.test.js asserts the same expected.json against decisions.js directly.
    assert decisions_check.as_built((AS_BUILT / name).read_text()) is EXPECTED[name]


@needs_node
def test_956_counts_as_built_and_981_with_a_note_still_waits_on_marvin():
    def status(name):
        p = {**pr([decisions()]), "body": (AS_BUILT / name).read_text()}
        return od.pr_status(p, LATE, 4)
    s956, s981 = status("pr956.md"), status("pr981.md")
    assert s956["addressed_by"] == "as-built" and not s956["overdue"]
    assert s981["addressed_by"] is None and s981["overdue"]


def test_as_built_fails_closed_without_node():
    assert decisions_check.as_built("anything", node=None) is False
    assert decisions_check.as_built("", node="/bin/false") is False
    assert decisions_check.as_built("x", node="/bin/false") is False


def test_fetch_pr_distinguishes_missing_pr_from_api_error():
    # Test 10: fetch_pr returns None when PR genuinely doesn't exist, raises _GitHubError on API error
    class MissingPr:
        def __call__(self, cmd, **kw):
            p = pr([decisions()])
            data = {"repository": {"pullRequest": None}}  # PR doesn't exist
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"data": data}), "")
    assert od.fetch_pr(REPO, 999, MissingPr()) is None  # PR not found, returns None


def test_status_cli_with_completed_follow_up_recognizes_addressed():
    # Test 11: pr_built_status recognizes completed follow-up when passed completed_comments
    p = pr([decisions()])
    built = od.pr_built_status(p, T0 + timedelta(hours=5), completed_comments={1001})
    assert built["addressed_by"] == "follow-up" and built["built"] is True


def test_an_as_built_pr_files_no_follow_up_and_closes_an_open_one():
    gh = FakeGitHub([{**pr([decisions()]), "body": "x"}])
    od.sync([REPO], now=LATE, run=gh, grace=4)          # body not as built yet (stubbed below): one follow-up
    assert len(gh.open_followups()) == 1
    real = od._as_built
    od._as_built = lambda body: True
    try:
        r = od.sync([REPO], now=LATE + timedelta(hours=1), run=gh, grace=4)
    finally:
        od._as_built = real
    assert gh.open_followups() == [] and r["closed"]


# ── reply-file handoff (marvin#1481): consume_reply, validate_earlier_answers, already_posted ─────────────────────

def test_already_posted_detects_addressed_marker_on_owner_account():
    # An owner comment with the addressed marker counts as already posted
    p = pr([decisions(), comment(f"Done.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=1))])
    assert od.already_posted(p)


def test_already_posted_ignores_marker_from_non_owner():
    # A non-owner account cannot post the addressed marker
    p = pr([decisions(), comment(f"Done.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=1), author="someone-else")])
    assert not od.already_posted(p)


def test_already_posted_returns_false_when_no_comments():
    p = pr([])
    assert not od.already_posted(p)


def test_earlier_keys_extracts_checkpoint_paths():
    # _earlier_keys extracts backtick-wrapped paths from earlier-answers section
    section = """## Earlier answers to the same question

- [x] `docs/adr/0042.md`:`10`
- [ ] `CONTEXT.md`:`5`
- [ ] `docs/plans/vitals.md`:`42`"""
    keys = od._earlier_keys(section)
    assert keys == {"`docs/adr/0042.md`", "`CONTEXT.md`", "`docs/plans/vitals.md`"}


def test_earlier_keys_handles_empty_section():
    # No lines with [x] or [ ] patterns returns empty set
    section = """## Earlier answers to the same question

No items listed."""
    assert od._earlier_keys(section) == set()


def test_earlier_keys_ignores_incomplete_lines():
    # Lines that don't match the [x] or [ ] pattern are ignored
    section = """## Earlier answers to the same question

- this is not a checkbox
- [incomplete
- [ ] `docs/file.md`:`1`"""
    assert od._earlier_keys(section) == {"`docs/file.md`"}


def test_validate_earlier_answers_matches_pr_and_reply():
    # When PR and reply have the same earlier-answers list, validation passes
    section_heading = supersession.SECTION_HEADING
    pr_body = f"""{section_heading}
- [x] `docs/adr/0042.md`:10 some change
- [ ] `CONTEXT.md`:5 another change

## Something else"""
    reply_body = f"""{section_heading}
- [x] `docs/adr/0042.md`:10 some change
- [ ] `CONTEXT.md`:5 another change

My reply."""
    is_valid, error = od.validate_earlier_answers(reply_body, pr_body)
    assert is_valid and error is None


def test_validate_earlier_answers_detects_mismatch():
    # When lists differ, validation fails with an error message
    section_heading = supersession.SECTION_HEADING
    pr_body = f"""{section_heading}
- [x] `docs/adr/0042.md`:10 some change
- [ ] `CONTEXT.md`:5 another change

## Something else"""
    reply_body = f"""{section_heading}
- [x] `docs/adr/0042.md`:10 some change

My reply."""
    is_valid, error = od.validate_earlier_answers(reply_body, pr_body)
    assert not is_valid and error and "mismatch" in error.lower()


def test_validate_earlier_answers_ok_when_pr_has_no_earlier_section():
    # If PR has no earlier-answers section, any reply is valid (no section to match)
    pr_body = "## Something else\n\nNo earlier section here."
    section_heading = supersession.SECTION_HEADING
    reply_body = f"""{section_heading}
- [x] `docs/file.md`:1 some change

My reply."""
    is_valid, error = od.validate_earlier_answers(reply_body, pr_body)
    assert is_valid and error is None


def test_validate_earlier_answers_requires_match_when_pr_has_section():
    # If PR has earlier-answers section, reply must have the same keys
    section_heading = supersession.SECTION_HEADING
    pr_body = f"""{section_heading}
- [x] `docs/file.md`:1 some change

## Something else"""
    reply_body = "My reply without earlier answers section."
    is_valid, error = od.validate_earlier_answers(reply_body, pr_body)
    assert not is_valid  # Validation fails: PR has keys, reply doesn't


def test_validate_earlier_answers_ok_when_neither_has_section():
    # If neither PR nor reply has earlier-answers section, validation passes
    pr_body = "## Something else\n\nNo earlier section."
    reply_body = "My reply also without earlier answers section."
    is_valid, error = od.validate_earlier_answers(reply_body, pr_body)
    assert is_valid and error is None


def test_consume_reply_returns_none_when_file_not_found(tmp_path):
    # consume_reply gracefully returns None when reply file doesn't exist
    result = od.consume_reply(f"{REPO}#577", tmp_path)
    assert result is None


def test_consume_reply_returns_none_when_file_is_empty(tmp_path):
    # consume_reply returns None for empty reply file
    reply_file = tmp_path / od.REPLY_FILE
    reply_file.write_text("")
    result = od.consume_reply(f"{REPO}#577", tmp_path)
    assert result is None


def test_consume_reply_returns_none_for_invalid_ticket_ref(tmp_path):
    # consume_reply returns None when ticket_ref format is invalid (can't extract repo)
    reply_file = tmp_path / od.REPLY_FILE
    reply_file.write_text("my reply")
    result = od.consume_reply("invalid#577", tmp_path)
    assert result is None


def test_consume_reply_validates_earlier_answers(tmp_path):
    # consume_reply checks earlier-answers list matches PR body
    reply_file = tmp_path / od.REPLY_FILE
    section_heading = supersession.SECTION_HEADING
    reply_body = f"""{section_heading}
- [x] `docs/file.md`:1 amended

Done."""
    reply_file.write_text(reply_body)

    class FakeGh:
        def __call__(self, cmd, **kw):
            args = cmd[1:]
            if args[0:2] == ["pr", "view"]:
                # PR body has different earlier-answers list
                pr_body = f"""{section_heading}
- [x] `docs/file.md`:1 amended
- [x] `docs/adr/0042.md`:10 kept

PR content."""
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": pr_body, "comments": [], "number": 577, "url": "https://example.com/pr", "repo": REPO}), "")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    result = od.consume_reply(f"{REPO}#577", tmp_path, run=FakeGh())
    assert result and result.get("skipped") and "mismatch" in result.get("error", "").lower()
    # File should not be deleted on validation failure
    assert reply_file.exists()


def test_consume_reply_skips_when_already_posted(tmp_path):
    # consume_reply skips posting when marker is already on PR
    reply_file = tmp_path / od.REPLY_FILE
    reply_file.write_text("My reply.")

    class FakeGh:
        def __call__(self, cmd, **kw):
            args = cmd[1:]
            if args[0:2] == ["pr", "view"]:
                # PR already has the addressed marker
                pr_body = f"Earlier stuff.\n{od.ADDRESSED_MARKER}"
                comments = [{"author": {"login": "G-Eskayo"}, "body": f"Existing.\n{od.ADDRESSED_MARKER}"}]
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": pr_body, "comments": comments, "number": 577, "url": "https://example.com/pr", "repo": REPO}), "")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    result = od.consume_reply(f"{REPO}#577", tmp_path, run=FakeGh())
    assert result and result.get("already_posted") and result.get("skipped")
    assert reply_file.exists()  # Not deleted


def test_consume_reply_posts_reply_and_deletes_file(tmp_path):
    # consume_reply successfully posts reply, adds marker, and deletes file
    reply_file = tmp_path / od.REPLY_FILE
    reply_body = "Done. Screenshots retaken."
    reply_file.write_text(reply_body)

    class FakeGh:
        def __init__(self):
            self.calls = []

        def __call__(self, cmd, **kw):
            args = cmd[1:]
            self.calls.append(args[0:3])
            if args[0:2] == ["pr", "view"]:
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": "PR body", "comments": [], "number": 577, "url": "https://github.com/G-Eskayo/marvin/pull/577"}), "")
            elif args[0:3] == ["pr", "comment", "577"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    gh = FakeGh()
    result = od.consume_reply(f"{REPO}#577", tmp_path, run=gh)
    assert result["posted"] and result["pr_number"] == 577
    assert not reply_file.exists()  # File deleted after posting


def test_consume_reply_skips_on_gh_pr_view_failure(tmp_path):
    # consume_reply returns None when gh pr view fails
    reply_file = tmp_path / od.REPLY_FILE
    reply_file.write_text("my reply")

    class FailingGh:
        def __call__(self, cmd, **kw):
            return subprocess.CompletedProcess(cmd, 1, "", "error reading PR")

    result = od.consume_reply(f"{REPO}#577", tmp_path, run=FailingGh())
    assert result is None  # Returns None on gh failure
    assert reply_file.exists()  # File not deleted on failure


def test_consume_reply_skips_on_gh_pr_comment_failure(tmp_path):
    # consume_reply skips and doesn't delete file when posting fails
    reply_file = tmp_path / od.REPLY_FILE
    reply_body = "my reply"
    reply_file.write_text(reply_body)

    class PartialFailGh:
        def __call__(self, cmd, **kw):
            args = cmd[1:]
            if args[0:2] == ["pr", "view"]:
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": "PR body", "comments": [], "number": 577, "url": "https://github.com/G-Eskayo/marvin/pull/577"}), "")
            elif args[0:3] == ["pr", "comment", "577"]:
                return subprocess.CompletedProcess(cmd, 1, "", "GitHub error")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    result = od.consume_reply(f"{REPO}#577", tmp_path, run=PartialFailGh())
    assert result["skipped"] and "Could not post reply" in result["error"]
    assert reply_file.exists()  # File not deleted on post failure


def test_consume_reply_handles_malformed_json_from_gh(tmp_path):
    # consume_reply gracefully handles malformed JSON from gh
    reply_file = tmp_path / od.REPLY_FILE
    reply_file.write_text("my reply")

    class BadJsonGh:
        def __call__(self, cmd, **kw):
            return subprocess.CompletedProcess(cmd, 0, "{bad json", "")

    result = od.consume_reply(f"{REPO}#577", tmp_path, run=BadJsonGh())
    assert result["skipped"]
    assert reply_file.exists()


def test_consume_reply_handles_read_errors(tmp_path):
    # consume_reply handles file read errors
    reply_file = tmp_path / od.REPLY_FILE
    reply_file.write_text("content")
    reply_file.chmod(0o000)  # Make unreadable
    try:
        result = od.consume_reply(f"{REPO}#577", tmp_path)
        assert result is None
    finally:
        reply_file.chmod(0o644)  # Restore for cleanup


# ── marvin#1481: reply-file handoff fixes ────────────────────────────────────────────────────────────────

def test_consume_reply_resolves_pr_from_followup_marker(tmp_path):
    # Bug fix: consume_reply resolves PR from follow-up ticket marker, not from ticket_ref number
    reply_file = tmp_path / od.REPLY_FILE
    reply_file.write_text("My reply.")

    class FollowupAwareGh:
        def __init__(self):
            self.calls = []

        def __call__(self, cmd, **kw):
            args = cmd[1:]
            self.calls.append(args[0:3])
            if args[0:2] == ["issue", "view"]:
                # Follow-up ticket 901 contains marker pointing to PR 577
                follow_up_body = od.followup_title(577) + "\n" + \
                    f"<!-- marvin:owner-decisions pr=577 comment=1001 since={iso(T0)} question=no -->"
                return subprocess.CompletedProcess(cmd, 0, json.dumps({"body": follow_up_body}), "")
            elif args[0:2] == ["pr", "view"]:
                # This is called with PR 577, not 901
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": "PR body", "comments": [], "number": 577, "url": "https://example.com/pr/577"}), "")
            elif args[0:3] == ["pr", "comment", "577"]:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    gh = FollowupAwareGh()
    # Pass follow-up ticket 901, should resolve to PR 577
    result = od.consume_reply(f"{REPO}#901", tmp_path, run=gh)
    assert result["posted"] and result["pr_number"] == 577
    # Verify it called pr view with 577, not 901
    assert any(args[0:3] == ["pr", "view", "577"] for args in gh.calls)


def test_consume_reply_appends_addressed_marker(tmp_path):
    # Bug fix: pipeline appends ADDRESSED_MARKER when posting reply
    reply_file = tmp_path / od.REPLY_FILE
    original_reply = "Done."
    reply_file.write_text(original_reply)

    class CapturingGh:
        def __init__(self):
            self.posted_body = None

        def __call__(self, cmd, **kw):
            args = cmd[1:]
            if args[0:2] == ["issue", "view"]:
                return subprocess.CompletedProcess(cmd, 1, "", "")  # Not a follow-up
            elif args[0:2] == ["pr", "view"]:
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": "PR body", "comments": [], "number": 577, "url": "https://example.com/pr"}), "")
            elif args[0:3] == ["pr", "comment", "577"]:
                # Capture the body being posted
                body_idx = args.index("--body") if "--body" in args else -1
                if body_idx >= 0:
                    self.posted_body = args[body_idx + 1]
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    gh = CapturingGh()
    result = od.consume_reply(f"{REPO}#577", tmp_path, run=gh)
    assert result["posted"]
    # Verify the posted body includes the marker
    assert od.ADDRESSED_MARKER in gh.posted_body
    assert original_reply in gh.posted_body


def test_consume_reply_deletes_file_on_all_paths(tmp_path):
    # Bug fix: reply file deleted on validation error, already_posted, and gh failures
    reply_file = tmp_path / od.REPLY_FILE

    # Test 1: validation failure
    reply_file.write_text("My reply")
    class FailValidation:
        def __call__(self, cmd, **kw):
            args = cmd[1:]
            if args[0:2] == ["issue", "view"]:
                return subprocess.CompletedProcess(cmd, 1, "", "")
            elif args[0:2] == ["pr", "view"]:
                # PR body has earlier-answers section
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": "## Earlier answers\n- [x] `file.md`", "comments": [], "number": 577, "url": "x"}), "")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    od.consume_reply(f"{REPO}#577", tmp_path, run=FailValidation())
    assert not reply_file.exists(), "File should be deleted on validation failure"

    # Test 2: already_posted
    reply_file.write_text("My reply")
    class AlreadyPosted:
        def __call__(self, cmd, **kw):
            args = cmd[1:]
            if args[0:2] == ["issue", "view"]:
                return subprocess.CompletedProcess(cmd, 1, "", "")
            elif args[0:2] == ["pr", "view"]:
                comments = [{"author": {"login": "G-Eskayo"}, "body": f"Old reply\n{od.ADDRESSED_MARKER}", "createdAt": iso(T0 + timedelta(hours=1))}]
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": "PR body", "comments": comments, "number": 577, "url": "x"}), "")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    od.consume_reply(f"{REPO}#577", tmp_path, run=AlreadyPosted())
    assert not reply_file.exists(), "File should be deleted when already posted"

    # Test 3: gh failure
    reply_file.write_text("My reply")
    class GhFailure:
        def __call__(self, cmd, **kw):
            args = cmd[1:]
            if args[0:2] == ["issue", "view"]:
                return subprocess.CompletedProcess(cmd, 1, "", "")
            elif args[0:2] == ["pr", "view"]:
                return subprocess.CompletedProcess(cmd, 0,
                    json.dumps({"body": "PR body", "comments": [], "number": 577, "url": "x"}), "")
            elif args[0:3] == ["pr", "comment", "577"]:
                return subprocess.CompletedProcess(cmd, 1, "", "GitHub error")
            return subprocess.CompletedProcess(cmd, 1, "", "unexpected call")

    od.consume_reply(f"{REPO}#577", tmp_path, run=GhFailure())
    assert not reply_file.exists(), "File should be deleted on gh failure"


def test_already_posted_uses_since_to_filter_stale_markers(tmp_path):
    # Bug fix: already_posted checks marker is after the given timestamp (stale-marker test)
    since = iso(T0)
    old_marker = comment(f"Old.\n{od.ADDRESSED_MARKER}", T0 - timedelta(hours=1))
    fresh_marker = comment(f"Fresh.\n{od.ADDRESSED_MARKER}", T0 + timedelta(hours=1))

    # Old marker is before since: should not count as posted
    p = pr([decisions(), old_marker])
    assert not od.already_posted(p, REPO, since=since)

    # Fresh marker is after since: should count as posted
    p = pr([decisions(), fresh_marker])
    assert od.already_posted(p, REPO, since=since)

    # Both present: fresh one counts
    p = pr([decisions(), old_marker, fresh_marker])
    assert od.already_posted(p, REPO, since=since)
